#!/usr/bin/env python3
"""Close one session's plan files -- safely and idempotently.

`/planwise run` Phase 4 closes a session by editing several plan files that
must agree. This script is the guarded writer for those edits.

`--orchestration PATH` names the closing session's orchestration file. Its
folder holds the Recovery file, and its name gives the session id. `--session`
names the id alone, and then exactly one Recovery file of that id may exist.
Every lookup skips the `Plan-Build` staging tree, whose copies are not plan
files. Every lookup searches the closing plan's folder before the rest of the
plans folder.

The script reads the session's Recovery file and writes four kinds of change:

  * the status lines: the Recovery `**Session Status:**` and the orchestration
    `**Status:**` become COMPLETE. `--sprint-status` and `--master-status` set
    the sprint plan and Master Plan `**Status:**` to the value the orchestrator
    decided. Each value must be in the config's `plan_statuses`. Only the
    status token moves, as in `flip_plan_status.py`, which supplies the
    locator and the refusals. The one exception: an `awaiting` note is
    dropped when the token moves to COMPLETE, and the report names it.
  * the Master Plan `## Session Completion Tracking` row for this session:
    status `✅ COMPLETE`, the summary path and the date. When the sprint's
    `## Sprint Overview` row holds an `N / M` session count, `N` becomes the
    number of its COMPLETE tracking rows. The row's Status cell records the
    gate verdict, so the script never touches it.
  * the Recovery `## Cross-Task Coordination Flags` rows. Each flag goes to the
    one front door its Downstream Consumer resolves to:
      - a task or session whose orchestration file exists on disk: that
        orchestration file, under `## Pre-Known Cross-Task Coordination Flags`;
      - a task or session not scaffolded yet: its sprint plan, under
        `## Carried-Forward Coordination Flags`;
      - a follow-up plan not yet written (a consumer naming a plan and no id):
        this Master Plan, under `## Carried-Forward Coordination Flags`.
    Each flag becomes a row of one `### From {session} — recorded {date}`
    block, created when missing. A flag is known by its number, source task,
    consumer, observation and action. A row with these five in the block is not
    added again, and one with other words is another flag.
    A block between two `from` comments is generated text, and the next render
    writes it anew. So the row then goes into a block of its own below it, also
    when a row between the comments holds the flag and no render wrote it.
    An existing block for the session with no table (an older list shape) is
    refused, never duplicated. A `./` or `../` path in a flag's Observation or
    Recommended Action is relative to the Recovery folder. A path that resolves
    to a file is re-based to the destination file's folder. A path that does
    not resolve is copied as written. The report names each case.

Without `--apply` the run only reports: it writes nothing. A run refuses, and
writes nothing even with `--apply`, when:

  * the session id names no Recovery file or several, or `--orchestration`
    names no session orchestration file of the plans folder;
  * the plan has a fields copy, and two folders or two task files for one number;
  * a folder of the plan cannot be read;
  * a status is outside `plan_statuses`, or a Status line cannot be located;
  * no tracking row, or more than one, matches the session's sprint and
    session numbers;
  * a sprint has more COMPLETE tracking rows than its Sprint Overview total;
  * a flag id repeats, or a Downstream Consumer resolves to no front door, to
    several, or names a sprint whose sessions are already scaffolded;
  * a file has mixed line endings or is not UTF-8, or changed since it was read.

Line endings are never translated: a CRLF file stays CRLF, an LF file stays LF.
The plans index is not written. Run `generate_plans_index.py --write` after.

Exit codes: 0 = clean (including a dry run); 1 = a refusal or a failed write.
"""

from __future__ import annotations

import argparse
import datetime
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__
from config_loader import load_config
from constants import PLAN_BUILD_DIRNAME
from flip_plan_status import locate_status_span, stale_note_span
from markdown_parser import split_row_cells
from parse_plans import META_MASTER_PLAN_SUFFIX
from plan_copies import DoubleFolder, check_folders
from reconcile_common import write_text_preserving_newlines
from resolve_next_session import is_complete, session_key
from scaffold_render import fence_step, footer_separator

_SESSION_ID_RE = re.compile(r"^(?P<abbrev>[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*?)-S(?P<sprint>\d{2})-(?P<session>\d{2})$")
_ID_IN_TEXT_RE = re.compile(
    r"(?<![A-Za-z0-9-])(?P<abbrev>[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*?)-S(?P<sprint>\d{2})"
    r"(?:-(?P<session>\d{2}))?(?:-(?P<task>\d{2}))?(?![A-Za-z0-9])"
)
_SESSION_STATUS_RE = re.compile(r"^\*\*Session Status:\*\*[ \t]*(\S[^\n]*?)(?=\r?$)", re.MULTILINE)
_FLAG_NUMBER_RE = re.compile(r"^F?(\d+)$")
_STATUS_PREFIX = "**Status:** "
_COMPLETE_ROW_STATUS = "✅ COMPLETE"

_OVERVIEW_SPRINT_RE = re.compile(r"(?:Sprint[-\s]|S)?0*(\d+)(?!\d)")
_SESSION_COUNT_RE = re.compile(r"(\d+)(\s*/\s*)(\d+)")
# A `./` or `../` path token in a flag cell. It ends at whitespace or at markdown punctuation.
_RELATIVE_PATH_RE = re.compile(r"(?<![\w./-])\.\.?/[^\s|()\[\]<>`'\"*]+")
# The line reference a path may end in, such as `:12`, `:12-20` or `:L12`. It names no part of the file.
_LINE_SUFFIX_RE = re.compile(r"(?::L?\d+(?:-L?\d+)?)+$")

_TRACKING_HEADING = "Session Completion Tracking"
_OVERVIEW_HEADING = "Sprint Overview"
_FLAGS_HEADING = "Cross-Task Coordination Flags"
_PAIR_RE = re.compile(r"^<!-- from: (\S+) -->$.*?^<!-- /from: \1 -->$", re.MULTILINE | re.DOTALL)
_PRE_KNOWN_HEADING = "Pre-Known Cross-Task Coordination Flags"
_RENDERED_ROUTE = "\u2705 ROUTED "  # how the render opens the cell `Routed` of each row it writes
_CARRIED_HEADING = "Carried-Forward Coordination Flags"
_FOOTER_LABEL_RE = re.compile(r"\*{1,2}(?:Next Step|Last Updated)\b")  # the footers the templates ship

_PRE_KNOWN_INTRO = (
    "These flags were surfaced and reconciled by upstream session orchestrators. Treat each settled measurement "
    "as a validated record: re-measure it for staleness, never re-argue it. Treat each figure about a live "
    "artifact as a baseline that moves with the source: re-measure at dispatch. Treat each carried inference or "
    "recommendation as an input that a downstream gate may overturn."
)

_ORCH_COLUMNS = ("Flag #", "Source Task", "Consuming Task", "Observation", "Recommended Action", "Routed")
_SPRINT_COLUMNS = ("Flag #", "Source Task", "Consuming Session", "Observation", "Recommended Action")
_MASTER_COLUMNS = ("Flag #", "Source Task", "Destination", "Observation", "Recommended Action")


class CloseoutRefusal(Exception):
    """A condition under which the run writes nothing. Not the migration `Refusal` class."""


class Workspace:
    """The files one run reads and edits, held as LF text with each file's line-ending style remembered."""

    def __init__(self) -> None:
        self.original: dict[Path, bytes] = {}
        self.text: dict[Path, str] = {}
        self.crlf: dict[Path, bool] = {}

    def load(self, path: Path) -> str:
        if path not in self.text:
            try:
                data = path.read_bytes()
                raw = data.decode("utf-8")
            except OSError as exc:
                raise CloseoutRefusal(f"cannot read {path}: {exc}") from None
            except UnicodeDecodeError:
                raise CloseoutRefusal(f"{path} is not UTF-8 text -- edit it by hand") from None
            crlf = raw.count("\r\n")
            if crlf and raw.count("\n") != crlf:
                raise CloseoutRefusal(f"{path} has mixed line endings -- fix them by hand")
            self.original[path] = data
            self.crlf[path] = bool(crlf)
            self.text[path] = raw.replace("\r\n", "\n")
        return self.text[path]

    def final(self, path: Path) -> str:
        text = self.text[path]
        return text.replace("\n", "\r\n") if self.crlf[path] else text

    def changed(self) -> list[Path]:
        return [p for p in self.text if self.final(p).encode("utf-8") != self.original[p]]


def _in_staging(path: Path, plans_dir: Path) -> bool:
    """True for a file under `{plans_dir}/Plan-Build/`, the plan builder's staging tree."""
    return path.relative_to(plans_dir).parts[0] == PLAN_BUILD_DIRNAME


def _plan_hits(plans_dir: Path, bases: tuple[Path, ...], *names: str) -> list[Path]:
    """The plan files named `names` under the first folder of `bases` that holds one. A staging copy is never a hit."""
    for base in bases:
        hits = sorted(
            path for name in names for path in base.glob(f"**/{name}") if not _in_staging(path, plans_dir)
        )
        if hits:
            return hits
    return []


def _sprint_plan_names(abbrev: str, sprint: str) -> tuple[str, str]:
    """The plain and the Meta name of one sprint plan."""
    return f"{abbrev}-S{sprint}-Sprint-Plan.md", f"{abbrev}-META-S{sprint}-Sprint-Plan.md"


def _consumer_bases(plans_dir: Path, plan_dir: Path, abbrev: str, sprint: str) -> tuple[Path, ...]:
    """Where to look for a consumer of sprint `sprint`: the closing plan alone when it holds that sprint.

    A Meta plan and its Exec plan share an abbreviation. A session that the closing plan has not scaffolded yet
    must not resolve to the twin plan's file of the same name."""
    own = _plan_hits(
        plans_dir,
        (plan_dir,),
        *_sprint_plan_names(abbrev, sprint),
        f"{abbrev}-S{sprint}-[0-9][0-9]-Orchestration.md",
    )
    return (plan_dir,) if own else (plan_dir, plans_dir)


def _refuse_double(plan_dir: Path) -> None:
    """Refuse a plan with a fields copy that has two folders or two task files for one number."""
    try:
        check_folders(plan_dir)
    except DoubleFolder as exc:
        raise CloseoutRefusal(str(exc)) from None


def _find_recovery(plans_dir: Path, session_id: str) -> Path:
    """The one Recovery file of `session_id` under the plans folder."""
    name = f"{session_id}-Recovery.md"
    hits = _plan_hits(plans_dir, (plans_dir,), name)
    if len(hits) == 1:
        return hits[0]
    for plan_dir in dict.fromkeys(path.parent.parent.parent for path in hits):
        _refuse_double(plan_dir)  # a renamed session leaves a second file with this name
    if hits:
        raise CloseoutRefusal(f"{len(hits)} files named {name} -- pass --orchestration to name the session's plan")
    raise CloseoutRefusal(f"no file named {name} under {plans_dir}")


def _session_of_orchestration(plans_dir: Path, given: str, project_root: Path) -> tuple[str, Path]:
    """`(session id, Recovery path)` for an `--orchestration` value. A relative path may start at the project root."""
    path = Path(given)
    if not path.is_absolute() and not path.exists():
        path = project_root / path
    path = path.resolve()
    session_id = path.name.removesuffix("-Orchestration.md")
    if session_id == path.name or _SESSION_ID_RE.match(session_id) is None:
        raise CloseoutRefusal(f"{path.name} is not a session orchestration file, such as ABC-S01-02-Orchestration.md")
    if not path.is_file():
        raise CloseoutRefusal(f"no orchestration file at {path}")
    if not path.is_relative_to(plans_dir) or _in_staging(path, plans_dir):
        raise CloseoutRefusal(f"{path} is not a plan file under {plans_dir}")
    recovery = path.parent / f"{session_id}-Recovery.md"
    if not recovery.is_file():
        raise CloseoutRefusal(f"no file named {recovery.name} beside {path.name}")
    return session_id, recovery


def _find_sprint_plan(plans_dir: Path, bases: tuple[Path, ...], abbrev: str, sprint: str) -> Path:
    """The one sprint plan of `abbrev` and `sprint`, under either the plain name or the Meta plan name."""
    plain, meta = _sprint_plan_names(abbrev, sprint)
    hits = _plan_hits(plans_dir, bases, plain, meta)
    if len(hits) == 1:
        return hits[0]
    if hits:
        raise CloseoutRefusal(f"{len(hits)} files named {plain} or {meta} -- resolve by hand")
    raise CloseoutRefusal(f"no file named {plain} or {meta} under {plans_dir}")


def _locate_status(text: str, session_line: bool) -> tuple[str, int, int] | str:
    """`(token, start, end)` of the status token on the Status line, or a refusal reason."""
    if not session_line:
        return locate_status_span(text)
    match = _SESSION_STATUS_RE.search(text)
    if match is None:
        return "no **Session Status:** line found"
    result = locate_status_span(_STATUS_PREFIX + match.group(1))
    if isinstance(result, str):
        return result
    token, start, end = result
    shift = match.start(1) - len(_STATUS_PREFIX)
    return token, start + shift, end + shift


def set_status(ws: Workspace, path: Path, want: str, valid: list[str], *, session_line: bool = False) -> str:
    """Set one Status token. Returns `unchanged`, `changed`, or `changed (dropped stale note: '...')` when
    a move to COMPLETE removed an `awaiting` note. Raises `CloseoutRefusal`."""
    if want not in valid:
        raise CloseoutRefusal(f"{want!r} is not in plan_statuses {valid}")
    text = ws.load(path)
    result = _locate_status(text, session_line)
    if isinstance(result, str):
        raise CloseoutRefusal(f"{path.name}: {result}")
    current, start, end = result
    if current == want:
        return "unchanged"
    stale = stale_note_span(text, end, current, want)
    if stale is not None:
        cut_start, cut_end, note, keep = stale
        ws.text[path] = text[:start] + want + text[end:cut_start] + keep + text[cut_end:]
        return f"changed (dropped stale note: '{note}')"
    ws.text[path] = text[:start] + want + text[end:]
    return "changed"


def _heading_span(text: str, heading: str) -> tuple[int, int] | None:
    """Start and end offsets of the `## heading` section, ending before the next `## ` heading."""
    match = re.search(rf"^## {re.escape(heading)}[^\n]*$", text, re.MULTILINE)
    if match is None:
        return None
    following = re.compile(r"^## ", re.MULTILINE).search(text, match.end())
    return match.start(), following.start() if following else len(text)


def _table_rows(lines: list[str], start: int) -> tuple[int, int] | None:
    """Line indexes `(first data row, end)` of the first table at or after `start`, or None.

    The end index is one past the last row. A table needs a header line and a separator line."""
    index = start
    while index < len(lines) and not lines[index].lstrip().startswith("|"):
        index += 1
    if index + 1 >= len(lines) or not lines[index + 1].lstrip().startswith("|"):
        return None
    first = index + 2
    end = first
    while end < len(lines) and lines[end].lstrip().startswith("|"):
        end += 1
    return first, end


def _row_text(cells: list[str]) -> str:
    return "| " + " | ".join(cell.replace("|", "\\|") for cell in cells) + " |"


def _section_table(text: str, heading: str) -> tuple[list[str], tuple[int, int] | None]:
    """`(lines, row span)` of the first table of `## heading`. The span is None without a section or a table."""
    lines = text.split("\n")
    span = _heading_span(text, heading)
    if span is None:
        return lines, None
    rows = _table_rows(lines, text.count("\n", 0, span[0]) + 1)
    if rows is None or rows[0] > text.count("\n", 0, span[1]) + 1:
        return lines, None
    return lines, rows


def set_tracking_row(ws: Workspace, master: Path, sprint: int, session: int, summary: str, date: str) -> str:
    """Write the COMPLETE tracking row for this session. Returns `changed` or `unchanged`."""
    text = ws.load(master)
    label = f"Sprint-{sprint:02d} Session-{session:02d}"
    if _heading_span(text, _TRACKING_HEADING) is None:
        raise CloseoutRefusal(f"{master.name} has no ## {_TRACKING_HEADING} section")
    lines, rows = _section_table(text, _TRACKING_HEADING)
    if rows is None:
        raise CloseoutRefusal(f"{master.name} has no parseable ## {_TRACKING_HEADING} table")
    matches = []
    for index in range(*rows):
        cells = split_row_cells(lines[index])
        # The same key the readers of this table use, so the writer and they see the same rows.
        if len(cells) > 1 and session_key(cells[0], cells[1]) == (sprint, session):
            matches.append((index, cells))
    if not matches:
        raise CloseoutRefusal(f"no {_TRACKING_HEADING} row for {label} in {master.name} -- add the session's row")
    if len(matches) > 1:
        raise CloseoutRefusal(f"{len(matches)} {_TRACKING_HEADING} rows for {label} in {master.name} -- resolve by hand")
    index, cells = matches[0]
    cells = [*cells, *["-"] * (5 - len(cells))]
    done = [cells[0], cells[1], _COMPLETE_ROW_STATUS, f"`{summary}`"]
    if cells[:4] == done and cells[4] not in ("", "-"):
        return "unchanged"
    lines[index] = _row_text([*done, date, *cells[5:]])
    ws.text[master] = "\n".join(lines)
    return "changed"


def set_overview_count(ws: Workspace, master: Path, sprint: int) -> str:
    """Set the `N` of an `N / M` count in the sprint row's Sessions cell of `## Sprint Overview`.

    `N` is the number of the sprint's sessions with a COMPLETE tracking row. A plain total holds no count to keep.
    Only the column whose header names sessions is read, never the Status verdict. The script never lowers `N`:
    fewer rows than `N` means the tracking table misses a session, so the report says so. Returns `changed`,
    `unchanged`, or a note that names why the count stays."""
    text = ws.load(master)
    lines, rows = _section_table(text, _OVERVIEW_HEADING)
    tracking, tracked = _section_table(text, _TRACKING_HEADING)
    if rows is None or tracked is None:
        return "unchanged"
    header = split_row_cells(lines[rows[0] - 2])
    column = next((i for i, name in enumerate(header) if "session" in name.lower()), None)
    if column is None:
        return "unchanged"
    complete: set[tuple[int, int]] = set()
    for index in range(*tracked):
        cells = split_row_cells(tracking[index])
        key = session_key(cells[0], cells[1]) if len(cells) > 2 else None
        if key is not None and key[0] == sprint and is_complete(cells[2]):
            complete.add(key)
    done = len(complete)
    counted = False
    for index in range(*rows):
        cells = split_row_cells(lines[index])
        if len(cells) <= column:
            continue
        cell = cells[column]
        count = _SESSION_COUNT_RE.search(cell)
        counted = counted or count is not None
        number = _OVERVIEW_SPRINT_RE.match(cells[0].strip("*_` "))
        if number is None or int(number.group(1)) != sprint:
            continue
        if count is None:
            return "unchanged"
        current, total = int(count.group(1)), int(count.group(3))
        if done > total:
            raise CloseoutRefusal(
                f"{done} complete sessions for Sprint-{sprint:02d} exceed its total {total} -- resolve by hand"
            )
        if done == current:
            return "unchanged"
        if done < current:
            return f"kept {current} / {total}: the tracking table shows {done} complete -- check its rows"
        cells[column] = f"{cell[: count.start(1)]}{done}{cell[count.end(1) :]}"
        lines[index] = _row_text(cells)
        ws.text[master] = "\n".join(lines)
        return "changed"
    return f"no row for Sprint-{sprint:02d} -- count not updated" if counted else "unchanged"


class _FlagCell(str):
    """A cell of a flag with its paths re-based. `same` finds the cell again, also when a file that it names came or went since."""

    source: str = ""  # the name of the folder that the paths of the flag count from
    parts: tuple[str, ...] = ()
    paths: tuple[tuple[str, str], ...] = ()  # each path as the flag has it, and as it reads from the other folder
    foreign: frozenset[str] = frozenset()  # each path as the flag has it that no re-basing writes, because it is not in its short form

    def same(self, cell: str, *, generated: bool) -> bool:
        """Whether `cell` is what `rebase_paths` writes for this flag, for any set of files that exist.

        The words of the flag come first, with each path re-based or as written. What stands behind them must equal the list that `_as_written` gives for
        exactly these paths. So words of the flag that look like such a list stay words. The render copies the words of the flag, so its rows need no
        list, and neither does a path of `foreign`. `reads_alike` finds the rows that stay in doubt.
        """
        form = re.escape(self.parts[0]) + "".join(
            f"({re.escape(moved)}|{re.escape(written)}){re.escape(part)}" for (written, moved), part in zip(self.paths, self.parts[1:], strict=True))
        found = re.fullmatch(f"{form}(.*)", cell, re.DOTALL)
        if found is None:
            return False
        *texts, rest = found.groups()
        chosen: dict[str, str] = {}
        if any(chosen.setdefault(written, text) != text for (written, _moved), text in zip(self.paths, texts, strict=True)):
            return False  # one close finds one file or none, so a path that stands there twice reads the same twice
        kept = [written for written, moved in dict(self.paths).items() if chosen[written] != moved]
        return rest == _as_written(cell[: len(cell) - len(rest)], self.source, kept) or (not rest and (generated or bool(kept) and self.foreign.issuperset(kept)))


def _as_written(text: str, source: str, kept: list[str]) -> str:
    """What stands behind the words `text` of a cell: the list of the paths that stay as written.

    Words of the flag can end like a list of this folder. An empty list behind them then says that they are words.
    """
    opening = f" (as written in {source}: "
    if kept or (text.endswith(")") and opening in text):
        return f"{opening}{', '.join(kept) or 'none'})"
    return ""


def rebase_paths(cell: str, source_dir: Path, dest_dir: Path) -> tuple[str, list[str]]:
    """Re-base each `./` or `../` path of `cell` from `source_dir` to `dest_dir`. Returns `(cell, report notes)`.

    A path without a file stays as written, because it can count from another folder. The cell then lists it at its end, so `_FlagCell.same` can tell it from a re-based one.
    """
    notes: list[str] = []
    parts, paths, kept, foreign, at = [], [], [], set(), 0

    def rebase(match: re.Match) -> str:
        nonlocal at
        token = match.group(0).rstrip(".,;:")
        tail = match.group(0)[len(token):]
        path, anchor, fragment = token.partition("#")
        line = _LINE_SUFFIX_RE.search(path)
        suffix = line.group(0) if line else ""
        path = path.removesuffix(suffix)
        target = Path(os.path.normpath(source_dir / path))

        def seen(place: Path) -> str:
            """The path of a file as a re-basing writes it into the other folder."""
            text = Path(os.path.relpath(place, dest_dir)).as_posix()
            return ("" if text.startswith(".") else "./") + text + ("/" if path.endswith("/") else "") + suffix + anchor + fragment

        moved = seen(target)
        if seen(Path(os.path.normpath(dest_dir / path))) != token:
            foreign.add(token)
        parts.append(cell[at : match.start()])
        paths.append((token, moved))
        at = match.start() + len(token)
        if not target.exists():
            notes.append(f"{token} does not resolve from {source_dir.name} -- left as written")
            if moved != token and token not in kept:
                kept.append(token)
            return match.group(0)
        if moved != token:
            notes.append(f"rebased {token} -> {moved}")
        return moved + tail

    text = _RELATIVE_PATH_RE.sub(rebase, cell)
    out = _FlagCell(text + _as_written(text, source_dir.name, kept))
    out.source, out.parts, out.paths, out.foreign = source_dir.name, (*parts, cell[at:]), tuple(paths), frozenset(foreign)
    return out, notes


def read_flags(text: str) -> list[dict[str, str]]:
    """The Recovery flag rows. An absent section, an empty table or a placeholder row gives no flags."""
    span = _heading_span(text, _FLAGS_HEADING)
    if span is None:
        return []
    lines = text.split("\n")
    rows = _table_rows(lines, text.count("\n", 0, span[0]) + 1)
    if rows is None or rows[0] > text.count("\n", 0, span[1]) + 1:
        return []
    flags: list[dict[str, str]] = []
    seen: set[int] = set()
    for index in range(*rows):
        cells = split_row_cells(lines[index])
        if not cells or all(cell in ("", "-") for cell in cells):
            continue
        if len(cells) != 5:
            raise CloseoutRefusal(f"flag row {index + 1} has {len(cells)} cells, expected 5")
        number = _FLAG_NUMBER_RE.match(cells[0])
        if number is None:
            raise CloseoutRefusal(f"flag row {index + 1}: Flag # {cells[0]!r} is not a number")
        if int(number.group(1)) in seen:
            raise CloseoutRefusal(f"duplicate flag id {number.group(1)} -- renumber the later row")
        seen.add(int(number.group(1)))
        flags.append(dict(zip(("number", "source", "consumer", "observation", "action"), cells, strict=True)))
    return flags


class Destination:
    """The one front door a flag goes to."""

    def __init__(self, kind: str, path: Path, consuming: str) -> None:
        self.kind = kind  # "orchestration", "sprint" or "master"
        self.path = path
        self.consuming = consuming


def resolve_consumer(plans_dir: Path, consumer: str, master: Path) -> Destination:
    """Resolve a Downstream Consumer cell to exactly one front door, or raise `CloseoutRefusal`.

    `master` heads the closing plan, and its folder is searched first."""
    plan_dir = master.parent
    found = {}
    for match in _ID_IN_TEXT_RE.finditer(consumer):
        found[match.group(0)] = match
    if not found:
        if re.search(r"\bplan\b", consumer, re.IGNORECASE):
            return Destination("master", master, consumer.strip())
        raise CloseoutRefusal(f"Downstream Consumer {consumer!r} names no task, session, sprint or plan -- name one")
    sessions = {(m["abbrev"], m["sprint"], m["session"]) for m in found.values()}
    if len(sessions) > 1:
        raise CloseoutRefusal(f"Downstream Consumer {consumer!r} names more than one session -- use one row for each")
    abbrev, sprint, session = next(iter(sessions))
    bases = _consumer_bases(plans_dir, plan_dir, abbrev, sprint)
    if session is None:
        scaffolded = _plan_hits(plans_dir, bases, f"{abbrev}-S{sprint}-[0-9][0-9]-Orchestration.md")
        if scaffolded:
            raise CloseoutRefusal(
                f"Downstream Consumer {consumer!r} names a sprint with scaffolded sessions -- name the session"
            )
        return Destination("sprint", _find_sprint_plan(plans_dir, bases, abbrev, sprint), f"{abbrev}-S{sprint}")
    session_id = f"{abbrev}-S{sprint}-{session}"
    orchestrations = _plan_hits(plans_dir, bases, f"{session_id}-Orchestration.md")
    if len(orchestrations) > 1:
        raise CloseoutRefusal(f"{len(orchestrations)} files named {session_id}-Orchestration.md -- resolve by hand")
    if orchestrations:
        tasks = sorted(m.group(0) for m in found.values() if m["task"])
        return Destination("orchestration", orchestrations[0], ", ".join(tasks) if tasks else "session")
    return Destination("sprint", _find_sprint_plan(plans_dir, bases, abbrev, sprint), session_id)


def _table_lines(columns: tuple[str, ...]) -> list[str]:
    return [_row_text(list(columns)), "|" + "|".join("-" * (len(c) + 2) for c in columns) + "|"]


def _footer_start(text: str) -> int:
    """The offset of the file footer's `---`, or `len(text)` when the file has no footer.

    The footer closes the last `## ` section, so only that section is read. These files are
    edited by hand, so the text after the `---` is a footer only when a `Next Step` or
    `Last Updated` line opens it and no heading follows."""
    lines = text.split("\n")
    depth, last_h2 = (), -1
    for index, line in enumerate(lines):
        if not depth and line.startswith("## "):
            last_h2 = index
        depth = fence_step(line, depth)
    cut = footer_separator(lines, last_h2 + 1, len(lines))
    tail = [line for line in lines[cut + 1:] if line.strip()]
    if not tail or not _FOOTER_LABEL_RE.match(tail[0]) or any(line.startswith("#") for line in tail):
        return len(text)
    return sum(len(line) + 1 for line in lines[:cut])


def upsert_flag_block(
    text: str, heading: str, columns: tuple[str, ...], source: str, date: str, rows: list[list[str]], *, before: str,
    intro: str = "",
) -> tuple[str, int]:
    """Add the flag rows to the `### From {source}` block of `## heading`. Returns `(text, rows added)`.

    The section and the block are created when missing. A flag that is already in the block is skipped.
    The file footer stays last."""
    cut = _footer_start(text)
    body, added = _upsert_above_footer(text[:cut], heading, columns, source, date, rows, before=before, intro=intro)
    if not added:
        return text, 0
    if cut == len(text):
        return body, added
    return body.rstrip("\n") + "\n\n" + text[cut:], added


def _generated_spans(section: str) -> list[tuple[int, int]]:
    """The offsets of each text between a `from` comment and its closing one."""
    return [match.span() for match in _PAIR_RE.finditer(section)]


def _is_flag(row: list[str], line: str, *, generated: bool = False) -> bool:
    """Whether a row of the file holds this flag: the same number, source task, consumer, observation and action. Whether a file exists that the flag names does not count."""
    own, held = split_row_cells(_row_text(row))[:5], split_row_cells(line)[:5]
    return len(own) == len(held) and all(
        given.same(cell, generated=generated) if isinstance(given, _FlagCell) else words == cell for given, words, cell in zip(row, own, held, strict=False))


def reads_alike(text: str, heading: str, row: list[str]) -> bool:
    """Whether a row of the section has the words of this flag and is not known to be it.

    A close of an older version wrote a path without a file as it stood, and listed it nowhere. The path of another file reads the same after its re-basing.
    """
    span = _heading_span(text, heading)
    lines = [line for line in text[slice(*span)].split("\n") if line.startswith("|")] if span else []
    return any(_is_flag(row, line, generated=True) and not _is_flag(row, line) for line in lines)


def _generated_rows(section: str) -> list[str]:
    """Each flag row that the render wrote. A row that another writer put between the comments has no such `Routed` cell."""
    lines = [line for start, end in _generated_spans(section) for line in section[start:end].split("\n") if line.startswith("|")]
    return [line for line in lines if any(cell.startswith(_RENDERED_ROUTE) for cell in split_row_cells(line)[5:])]


def _upsert_above_footer(
    text: str, heading: str, columns: tuple[str, ...], source: str, date: str, rows: list[list[str]], *, before: str,
    intro: str,
) -> tuple[str, int]:
    """`upsert_flag_block` on the text above the file footer."""
    span = _heading_span(text, heading)
    block_heading = f"### From {source} — recorded {date}"
    if span is None:
        body = f"## {heading}\n\n" + (intro + "\n\n" if intro else "")
        body += "\n".join([block_heading, "", *_table_lines(columns), *(_row_text(r) for r in rows)]) + "\n"
        anchor = re.search(rf"^## {re.escape(before)}[^\n]*$", text, re.MULTILINE)
        if anchor is None:
            return text.rstrip("\n") + "\n\n---\n\n" + body, len(rows)
        return text[: anchor.start()] + body + "\n---\n\n" + text[anchor.start() :], len(rows)
    start, end = span
    section = text[start:end]
    told = _generated_rows(section)
    rows = [row for row in rows if not any(_is_flag(row, line, generated=True) for line in told)]
    if not rows:
        return text, 0
    generated = _generated_spans(section)
    block = next((match for match in re.finditer(rf"^### From {re.escape(source)}(?![A-Za-z0-9-])[^\n]*$", section, re.MULTILINE)
                  if not any(first <= match.start() < last for first, last in generated)), None)
    if block is None:
        rule = re.search(r"\n---[ \t]*\n+\Z", section)
        cut = start + (rule.start() if rule else len(section.rstrip("\n")))
        addition = "\n\n" + "\n".join([block_heading, "", *_table_lines(columns), *(_row_text(r) for r in rows)])
        tail = text[cut:]
        return text[:cut].rstrip("\n") + addition + ("\n" if rule else "") + tail, len(rows)
    following = re.compile(r"^#{1,3} ", re.MULTILINE).search(section, block.end())
    block_end = following.start() if following else len(section)
    segment = section[block.end() : block_end]
    lines = segment.split("\n")
    table = _table_rows(lines, 0)
    if table is None:
        raise CloseoutRefusal(f"the existing '### From {source}' block has no table to append to -- add the flag by hand")
    fresh = [r for r in rows if not any(_is_flag(r, lines[i]) for i in range(*table))]
    if not fresh:
        return text, 0
    lines[table[1] : table[1]] = [_row_text(r) for r in fresh]
    return text[: start + block.end()] + "\n".join(lines) + section[block_end:] + text[end:], len(fresh)


def _flag_row(destination: Destination, flag: dict[str, str], source_dir: Path) -> tuple[list[str], list[str]]:
    """The destination row of one flag, its paths re-based from `source_dir`, and the report notes."""
    observation, notes = rebase_paths(flag["observation"], source_dir, destination.path.parent)
    action, more = rebase_paths(flag["action"], source_dir, destination.path.parent)
    row = [flag["number"], flag["source"], destination.consuming, observation, action]
    notes += more
    return ([*row, "pending"] if destination.kind == "orchestration" else row), notes


_BLOCK_SHAPES = {
    "orchestration": (_PRE_KNOWN_HEADING, _ORCH_COLUMNS, "Post-Session Checklist", _PRE_KNOWN_INTRO),
    "sprint": (_CARRIED_HEADING, _SPRINT_COLUMNS, "Change Log", ""),
    "master": (_CARRIED_HEADING, _MASTER_COLUMNS, "References", ""),
}


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="closeout_session.py",
        description=(
            "Close one session's plan files: statuses, the Master Plan tracking row and the coordination flags. "
            "A run without --apply only reports and writes nothing."
        ),
        epilog=(
            "Exit 1 when anything is refused or a write fails. A refused run writes nothing, with or without --apply."
        ),
        allow_abbrev=False,
    )
    parser.add_argument("--config", required=True, help="path to the project's config.yaml")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--session", help="the session id, for example ABC-S01-02")
    target.add_argument(
        "--orchestration",
        metavar="PATH",
        help="the closing session's *-Orchestration.md file; scopes the run to that plan",
    )
    parser.add_argument("--apply", action="store_true", help="write the changes (without it the run writes nothing)")
    parser.add_argument("--sprint-status", metavar="STATUS", help="set the sprint plan **Status:** to this value")
    parser.add_argument("--master-status", metavar="STATUS", help="set the Master Plan **Status:** to this value")
    parser.add_argument("--summary-path", metavar="PATH", help="the summary path for the tracking row, relative to the Master Plan folder")
    parser.add_argument("--date", metavar="YYYY-MM-DD", help="the date to write (default: today)")
    args = parser.parse_args()

    config = load_config(Path(__file__))
    plans_dir = Path(config["_plans_dir"]).resolve()
    valid = list(config["plan_statuses"])
    date = args.date or datetime.datetime.now().astimezone().date().isoformat()

    try:
        if args.orchestration:
            session_id, recovery = _session_of_orchestration(plans_dir, args.orchestration, config["_project_root"])
        else:
            session_id, recovery = args.session, None
        own = _SESSION_ID_RE.match(session_id)
        if own is None:
            raise CloseoutRefusal(f"{session_id!r} is not a session id of the form ABC-S01-02")
        abbrev, sprint, session = own["abbrev"], own["sprint"], own["session"]
        recovery = recovery or _find_recovery(plans_dir, session_id)
        session_dir = recovery.parent
        master_dir = session_dir.parent.parent
        _refuse_double(master_dir)
        masters = sorted(master_dir.glob("*-Master-Plan.md"))
        if len(masters) != 1:
            raise CloseoutRefusal(f"{len(masters)} Master Plans in {master_dir} -- expected exactly one")
    except CloseoutRefusal as refusal:
        print(f"REFUSED: {refusal}")
        return 1
    except OSError as exc:
        print(f"REFUSED: a folder could not be read: {exc}")
        return 1
    master = masters[0]
    orchestration = session_dir / f"{session_id}-Orchestration.md"
    meta = "-META" if master.name.endswith(META_MASTER_PLAN_SUFFIX) else ""
    sprint_plan = session_dir.parent / f"{abbrev}{meta}-S{sprint}-Sprint-Plan.md"

    ws = Workspace()
    lines: list[str] = []
    refusals: list[str] = []

    def attempt(label: str, action) -> object:
        try:
            result = action()
        except CloseoutRefusal as refusal:
            refusals.append(f"  {label}: REFUSED: {refusal}")
            return None
        lines.append(f"  {label}: {result}" if isinstance(result, str) else f"  {label}")
        return result

    attempt(f"{recovery.name} Session Status", lambda: set_status(ws, recovery, "COMPLETE", valid, session_line=True))
    attempt(f"{orchestration.name} Status", lambda: set_status(ws, orchestration, "COMPLETE", valid))
    if args.sprint_status:
        attempt(f"{sprint_plan.name} Status", lambda: set_status(ws, sprint_plan, args.sprint_status, valid))
    if args.master_status:
        attempt(f"{master.name} Status", lambda: set_status(ws, master, args.master_status, valid))
    summary = args.summary_path or (session_dir / "Outputs" / f"{session_id}-Summary.md").relative_to(master_dir).as_posix()
    attempt(
        f"{master.name} tracking row",
        lambda: set_tracking_row(ws, master, int(sprint), int(session), summary, date),
    )
    attempt(f"{master.name} Sprint Overview count", lambda: set_overview_count(ws, master, int(sprint)))

    flags: list[dict[str, str]] = []
    try:
        flags = read_flags(ws.load(recovery))
    except CloseoutRefusal as refusal:
        refusals.append(f"  {recovery.name} flags: REFUSED: {refusal}")
    routes: list[str] = []
    for flag in flags:
        try:
            destination = resolve_consumer(plans_dir, flag["consumer"], master)
        except CloseoutRefusal as refusal:
            refusals.append(f"  flag {flag['number']}: REFUSED: {refusal}")
            continue
        heading, columns, before, intro = _BLOCK_SHAPES[destination.kind]

        row, path_notes = _flag_row(destination, flag, session_dir)

        def write_flag(row=row, destination=destination, heading=heading, columns=columns, before=before, intro=intro, number=flag["number"], notes=path_notes):
            alike = reads_alike(ws.load(destination.path), heading, row)
            text, added = upsert_flag_block(
                ws.load(destination.path), heading, columns, session_id, date, [row], before=before, intro=intro,
            )
            ws.text[destination.path] = text
            if added and alike:
                notes.append(f"{destination.path.name} holds a row of flag {number} with the same words, whose path names no folder. "
                             "Compare the two rows, and delete the old one when both name one file")
            return "changed" if added else "unchanged"

        attempt(f"flag {flag['number']} -> {destination.path.name}", write_flag)
        routes.append(f"flag {flag['number']} -> {destination.path.relative_to(plans_dir).as_posix()}")
        routes.extend(f"flag {flag['number']}: {note}" for note in path_notes)

    if refusals:
        print("refused: nothing written")
        for line in [*lines, *refusals]:
            print(line)
        return 1

    changed = ws.changed()
    failed: list[str] = []
    if args.apply:
        for path in changed:
            try:
                if path.read_bytes() != ws.original[path]:
                    failed.append(f"  {path.name}: REFUSED: changed since read -- re-run")
                    continue
                write_text_preserving_newlines(path, ws.final(path))
            except OSError as exc:
                failed.append(f"  {path.name}: FAILED: {exc}")
    print(f"{'changed' if args.apply else 'would change'}: {len(changed) - len(failed)} file(s)")
    for line in lines:
        print(line)
    for route in routes:
        print(f"  {route}")
    for line in failed:
        print(line)
    if not args.apply:
        print("dry run: nothing written. Re-run with --apply to write.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
