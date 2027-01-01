#!/usr/bin/env python3
"""Match each carried-forward flag to a destination row by subject, not by id.

A sprint plan's ``## Carried-Forward Coordination Flags`` section records the
flags it routes to later sessions. Each consuming session's orchestration file
should carry every flag addressed to it under ``## Pre-Known Cross-Task
Coordination Flags``, and each task file should carry the flags that name it
under its own section of that title. Flag ids are sender-scoped and collide
freely, so an id match is not an arrival check. This script compares the
subject text instead, across both hops.

Usage::

    python -B flag_subject_diff.py --sprint-plan <plan.md> \\
        --master-plan <Master-Plan.md> \\
        --orchestration <orchestration.md> --session <session id>

Method:

* In both hops the consuming column is the first header cell containing
  "consum", else the first one containing "destination".
* Carried rows are the table rows inside a Carried-Forward section whose
  consuming-session column names ``--session`` as a whole token,
  case-insensitively. A full session id ``{Abbrev}-S{XX}-{YY}`` also selects a
  cell that writes the short form ``S{XX}-{YY}``, because a table commonly
  writes the short form, and a cell that names one of the session's task ids,
  ``{Abbrev}-S{XX}-{YY}-{##}`` or ``S{XX}-{YY}-{##}``.
* The Carried-Forward sections are read from the sprint plan and, with
  ``--master-plan``, from the Master Plan and each of its
  ``-Master-Plan-Part-N-`` files. Without the argument the script prints a
  ``note:`` line, because the Master Plan's flags were not read.
* A row's subject is the cell under a header named "Subject", "Observation",
  "Topic" or "Content". A table with none of those headers takes the first
  cell after the id cell that is neither the source column nor the consuming
  column.
* The source of a row comes from the cell under the header containing
  "source". It is the first ``{Abbrev}-S{XX}-{YY}-{##}`` task id in that cell,
  so a note such as ``(closeout), user decision {date}`` is not part of it. A
  cell with no task id is the source whole. A reference may wrap the source in
  backticks, bold or a link. In the first hop two different notes under one
  task id are two senders, and a cell with no note matches either.
* Subjects are compared after case folding and whitespace collapsing. A
  carried row matches when some destination row carries the same subject.
  A row that misses the subject but is named by its sender is a reworded hit:
  it counts as routed, prints in its own block for a human to confirm, and
  never changes the exit code. In the first hop the carried row and a
  destination row must carry the same id and the same source. In the second
  hop the task file must carry the back-reference ``Flag {id} from {source}``
  that the task-file template writes as each bullet's lead. The pair is
  sender-qualified, so this is not the id-alone match that sender-scoped ids
  rule out. A table with no source column gets subject-only matching. Each
  unrouted task row prints the reference the script accepts for it.
* The sprint plan's Carried-Forward section, the Master Plan's and the
  orchestration's Pre-Known section are optional. Each is an empty source when
  its heading is absent: the script prints a ``note:`` line and the rows of that
  source count as zero. The Master Plan's note prints only when neither it nor
  a Part file holds the heading. A task file is searched whole, so it needs no
  particular heading.
* Second hop: every sibling task file of the orchestration (a file named
  ``{Abbrev}-S{XX}-{YY}-{##}-{Agent}-{Task}.md``) is checked against the
  orchestration's own Pre-Known rows. A row names a task when its consuming
  cell holds the task id as a whole token, full or in the short form
  ``S{XX}-{YY}-{##}``, or reads ``Task 3`` or
  ``Task 03``. The row is routed when its subject appears anywhere in the task
  file, a substring test, so a flag counts whether the file writes it as a
  bullet, a note or a gate. Rows that name no task are listed for hand routing
  and never change the exit code.

Exit codes: 0 every carried row matched and every named task carries its
flags, 1 a miss in either hop, 2 a file cannot be read.

What this check cannot see: a destination row whose subject was reworded and
which also drops the ``Flag {id} from {source}`` reference reads as unmatched
(the safe direction, a human confirms it). In a task file the loose direction
also holds: a subject or reference mentioned for another reason, such as in an
example or a comment, counts as routed. The ``Flag {id} from {source}``
reference holds the task id only, so in the second hop two notes under one task
id read as one sender. A table whose
consuming-session column is absent contributes no carried rows, and the
script prints how many such tables it skipped. When no row names the session
but a table with a consuming-session column holds rows, the script prints a
``warning:`` line in place of the all-matched line, because the table may write
the session id in a form it cannot read. The exit code stays 0, since a session
with no carried rows is common. When no row names the session and only tables
with no consuming-session column hold rows, the script prints a ``warning:``
line with their row count. When the section holds no body row, it prints
``no carried rows name session {id}; nothing to match``. It never prints the
all-matched line over zero selected rows.

The count line reads ``carried rows for session {id}: {n} of {m} in tables with
a consuming-session column``, so a row that no cell names shows in the total.
When rows are selected and other carried tables have no consuming-session
column, it prints ``warning: {n} more rows sit in carried tables with no
consuming-session column; route them by hand``. In the second hop, before
``rows naming no task``, a Pre-Known table with no consuming-task column prints
``warning: {n} rows sit in Pre-Known tables with no consuming-task column; route
them by hand``. No warning changes the exit code. A consuming cell that lists
several tasks as one number run (``Tasks 01, 03``) names only the first, so
write one ``Task NN`` per task or a full task id.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True

from check_prior_sprint_outputs import plan_group_files
from dispatch_preflight import unfenced
from markdown_parser import split_row_cells
from plan_copies import double_at

CARRIED_HEADING = "carried-forward coordination flags"
DESTINATION_HEADING = "pre-known cross-task coordination flags"
SUBJECT_HEADERS = ("subject", "observation", "topic", "content")
CONSUMER_HEADERS = ("consum", "destination")

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)")
_SEPARATOR_CELL_RE = re.compile(r"^:?-{3,}:?\Z")
_SPACE_RE = re.compile(r"\s+")
# A full session id {Abbrev}-S{XX}-{YY}; group 1 is the short form S{XX}-{YY}.
_SHORT_SESSION_RE = re.compile(r"^[a-z0-9]+-(s\d{2}-\d{2})\Z")
# A full task id {Abbrev}-S{XX}-{YY}-{##} inside a source cell.
_TASK_ID_RE = re.compile(r"(?<![\w-])[A-Za-z0-9]+-S\d{2}-\d{2}-\d{2}(?![\w-])")
# Markdown that may wrap a source id: code, bold, or the opening of a link.
_SOURCE_MARKUP = "`*"
_LINK_TARGET_RE = re.compile(r"\]\([^)]*\)")
_NOTE_MARKUP = str.maketrans("", "", "`*[]")
# A full task id {Abbrev}-S{XX}-{YY}-{##}; group 1 is the short form S{XX}-{YY}-{##}.
_SHORT_TASK_RE = re.compile(r"^[a-z0-9]+-(s\d{2}-\d{2}-\d{2})\Z")
# {Abbrev}-S{XX}-{YY}-{##}-{Agent}-{TaskName}.md, per templates/task-file.md.
_TASK_FILE_RE = re.compile(
    r"^([A-Za-z0-9]+-S\d{2}-\d{2}-(\d{2}))-(?:Haiku|Sonnet|Opus)-[^/\\]+\.md\Z"
)


def normalise(text: str) -> str:
    """Fold case and collapse every whitespace run to one space."""
    return _SPACE_RE.sub(" ", text).strip().casefold()


def names_session(cell: str, session: str) -> bool:
    """True when ``session`` appears in ``cell`` as a whole token.

    A prefix such as ``ABC-`` may precede it. A word character or a dash and a
    digit may not follow it, so ``AB-1`` never selects ``AB-10`` or ``AB-1-02``.
    A full session id of the shape ``{Abbrev}-S{XX}-{YY}`` also matches its short
    form ``S{XX}-{YY}`` when no word character or dash precedes it, so
    ``S06-02`` names ``RFH-S06-02`` while ``XYZ-S06-02`` does not.
    """
    wanted = normalise(session)
    cell_text = normalise(cell)
    pattern = r"(?<!\w)" + re.escape(wanted) + r"(?!\w|-\d)"
    if re.search(pattern, cell_text) is not None:
        return True
    short = _SHORT_SESSION_RE.match(wanted)
    if short is None:
        return False
    short_pattern = r"(?<![\w-])" + re.escape(short.group(1)) + r"(?!\w|-\d)"
    return re.search(short_pattern, cell_text) is not None


def names_session_or_task(cell: str, session: str) -> bool:
    """True when ``cell`` names ``session`` or, for a full session id, one of its tasks.

    A session ``{Abbrev}-S{XX}-{YY}`` is also named by ``{Abbrev}-S{XX}-{YY}-{##}``
    and by the short form ``S{XX}-{YY}-{##}``. ``names_session`` alone reads a
    trailing ``-{##}`` as a longer id and rejects it.
    """
    if names_session(cell, session):
        return True
    wanted = normalise(session)
    short = _SHORT_SESSION_RE.match(wanted)
    if short is None:
        return False
    task = r"-\d{2}(?!\w|-\d)"
    full_form = r"(?<!\w)" + re.escape(wanted) + task
    short_form = r"(?<![\w-])" + re.escape(short.group(1)) + task
    cell_text = normalise(cell)
    return any(re.search(pattern, cell_text) for pattern in (full_form, short_form))


def section_lines(text: str, heading: str) -> list[str] | None:
    """Return the lines under the first heading whose text contains ``heading``.

    The section ends at the next heading of the same or a higher level, so
    nested subsections stay inside it. Fenced code is dropped before the
    heading search, so a heading inside a fence is never found. ``None`` means
    the heading is absent.
    """
    lines = unfenced(text.splitlines())
    start = level = None
    for i, line in enumerate(lines):
        m = _HEADING_RE.match(line)
        if m and heading in normalise(m.group(2)):
            start, level = i + 1, len(m.group(1))
            break
    if start is None:
        return None
    out: list[str] = []
    for line in lines[start:]:
        m = _HEADING_RE.match(line)
        if m and len(m.group(1)) <= level:
            break
        out.append(line)
    return out


def tables(lines: list[str]) -> list[tuple[list[str], list[list[str]]]]:
    """Group consecutive table lines into ``(header cells, body rows)`` pairs."""
    found = []
    block: list[str] = []
    for line in lines + [""]:
        if line.lstrip().startswith("|"):
            block.append(line)
            continue
        if len(block) >= 2:
            header = split_row_cells(block[0])
            rows = [split_row_cells(row) for row in block[1:]]
            rows = [r for r in rows if not all(_SEPARATOR_CELL_RE.match(c) for c in r if c)]
            found.append((header, rows))
        block = []
    return found


def subject_index(header: list[str]) -> int:
    """Index of the subject column: a named header, else the first free cell after the id.

    A free cell is one that is neither the source column nor the consuming column.
    """
    for i, cell in enumerate(header):
        if normalise(cell) in SUBJECT_HEADERS:
            return i
    taken = (source_index(header), consumer_index(header))
    return next((i for i in range(1, len(header)) if i not in taken), 1)


def source_index(header: list[str]) -> int | None:
    """Index of the sender column (a header cell containing "source"), else ``None``."""
    return next((i for i, c in enumerate(header) if "source" in normalise(c)), None)


def source_task_id(cell: str) -> str:
    """The source task id a cell names, as written.

    A cell with no task id is returned whole. Flag ids repeat across senders,
    so dropping a note there could merge two senders, such as two review rounds.
    """
    found = _TASK_ID_RE.search(cell)
    if found:
        return found.group(0)
    return cell.strip().strip(_SOURCE_MARKUP).strip()


def _source_id(cells: list[str], index: int | None) -> str | None:
    """The row's source id as written, or ``None`` when there is no column or no id."""
    if index is None or index >= len(cells):
        return None
    return source_task_id(cells[index]) or None


def _source_cell(cells: list[str], index: int | None) -> tuple[str, str] | None:
    """The sender as ``(normalised source id, normalised note)``, else ``None``.

    The note is what a cell writes beside its task id, without markup and link
    targets. A cell with no task id is the source whole and has no note.
    """
    source = _source_id(cells, index)
    if source is None:
        return None
    text = _LINK_TARGET_RE.sub("]", cells[index])
    found = _TASK_ID_RE.search(text)
    note = text[: found.start()] + text[found.end() :] if found else ""
    return normalise(source), normalise(note.translate(_NOTE_MARKUP))


def _same_sender(left: tuple[str, str], right: tuple[str, str]) -> bool:
    """True when the ids are equal and the notes are equal or one side has none.

    Two different notes under one task id, such as two review rounds, are two
    senders: flag ids repeat across them.
    """
    return left[0] == right[0] and (not left[1] or not right[1] or left[1] == right[1])


def consumer_index(header: list[str]) -> int | None:
    """Index of the consuming column: a "consum" header, else a "destination" header, else ``None``."""
    cells = [normalise(c) for c in header]
    for word in CONSUMER_HEADERS:
        for i, cell in enumerate(cells):
            if word in cell:
                return i
    return None


def carried_rows(lines: list[str], session: str) -> tuple[list[tuple], int]:
    """Return ``([(id, subject, sender)], skipped table count)`` for one session.

    ``sender`` is the ``_source_cell`` pair, or ``None`` for a table with no
    source column.
    """
    rows: list[tuple] = []
    skipped = 0
    for header, body in tables(lines):
        consumer = consumer_index(header)
        if consumer is None:
            skipped += 1
            continue
        subj = subject_index(header)
        src = source_index(header)
        for cells in body:
            if len(cells) <= max(consumer, subj):
                continue
            if names_session_or_task(cells[consumer], session):
                rows.append((cells[0], cells[subj], _source_cell(cells, src)))
    return rows, skipped


def carried_table_rows(lines: list[str]) -> int:
    """Count the body rows of every table that has a consuming-session column."""
    total = 0
    for header, body in tables(lines):
        if consumer_index(header) is not None:
            total += len(body)
    return total


def skipped_table_rows(lines: list[str]) -> int:
    """Count the body rows of every table that has no consuming-session column."""
    return sum(len(body) for header, body in tables(lines) if consumer_index(header) is None)


def destination_rows(lines: list[str]) -> list[tuple]:
    """Every destination row as ``(normalised id, sender or None, normalised subject)``."""
    rows = []
    for header, body in tables(lines):
        subj = subject_index(header)
        src = source_index(header)
        rows.extend(
            (normalise(cells[0]), _source_cell(cells, src), normalise(cells[subj]))
            for cells in body
            if len(cells) > subj
        )
    return rows


def classify_carried(
    carried: list[tuple], destination: list[tuple]
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Split carried rows into ``(reworded, missing)``.

    A row whose normalised subject some destination row carries is matched and
    appears in neither list. A row that misses the subject but has a destination
    row with the same id from the same sender (``_same_sender``) is reworded. Any
    other row is missing. A table with no source column gives subject-only
    matching.
    """
    present = {subj for _, _, subj in destination}
    reworded: list[tuple[str, str]] = []
    missing: list[tuple[str, str]] = []
    for fid, subj, src in carried:
        if normalise(subj) in present:
            continue
        if src is not None and any(
            other is not None and did == normalise(fid) and _same_sender(src, other)
            for did, other, _ in destination
        ):
            reworded.append((fid, subj))
        else:
            missing.append((fid, subj))
    return reworded, missing


def _optional_section(text: str, heading: str, title: str, source: Path) -> list[str]:
    """Lines of an optional section; an absent heading prints a note and is empty."""
    lines = section_lines(text, heading)
    if lines is None:
        print(f"note: no '## {title}' heading in {source}; treated as an empty source")
        return []
    return lines


def _master_sections(master_plan: Path) -> list[list[str]]:
    """The Carried-Forward section of the Master Plan and of each Part file that has one.

    Each section stays its own list, so tables of two files never merge.
    """
    sections = []
    for path in plan_group_files(master_plan):
        lines = section_lines(path.read_text(encoding="utf-8"), CARRIED_HEADING)
        if lines is not None:
            sections.append(lines)
    if not sections:
        print(
            f"note: no '## Carried-Forward Coordination Flags' heading in {master_plan} "
            "or its Part files; treated as an empty source"
        )
    return sections


def task_files(orchestration: Path) -> list[tuple[str, int, Path]]:
    """Sibling task files of the orchestration as ``(task id, ordinal, path)``."""
    found = []
    for path in sorted(orchestration.parent.iterdir()):
        m = _TASK_FILE_RE.match(path.name)
        if m and path.is_file():
            found.append((m.group(1), int(m.group(2)), path))
    return found


def task_rows(orch_lines: list[str]) -> list[tuple[str, str, str, str | None]]:
    """Every Pre-Known row with a consuming cell, as ``(id, subject, consumer, source)``."""
    rows: list[tuple[str, str, str, str | None]] = []
    for header, body in tables(orch_lines):
        consumer = consumer_index(header)
        if consumer is None:
            continue
        subj = subject_index(header)
        src = source_index(header)
        for cells in body:
            if len(cells) > max(consumer, subj):
                rows.append((cells[0], cells[subj], cells[consumer], _source_id(cells, src)))
    return rows


def names_task(cell: str, task_id: str, ordinal: int) -> bool:
    """True when ``cell`` holds the task id as a token, full or short, or ``Task N``."""
    if names_session(cell, task_id):
        return True
    short = _SHORT_TASK_RE.match(normalise(task_id))
    if short and re.search(r"(?<![\w-])" + short.group(1) + r"(?!\w|-\d)", normalise(cell)):
        return True
    pattern = rf"(?<!\w)tasks?\s*#?0*{ordinal}(?!\w)"
    return re.search(pattern, normalise(cell)) is not None


def names_reference(task_text: str, flag_id: str, source: str) -> bool:
    """True when the task text holds the back-reference ``Flag {id} from {source}``.

    Both operands are normalised and matched as whole tokens, so ``Flag 1 from
    up-01`` never selects ``Flag 11 from up-01`` or ``Flag 1 from up-010``.
    """
    fid = re.escape(normalise(flag_id))
    sender = re.escape(normalise(source))
    pattern = rf"(?<!\w)flag\s*#?\s*{fid}\s+from\s+[`*\[]*{sender}(?!\w|-\d)"
    return re.search(pattern, task_text) is not None


def unrouted(
    rows: list[tuple[str, str, str, str | None]], task_text: str, task_id: str, ordinal: int
) -> tuple[list[tuple[str, str]], list[tuple[str, str, str | None]]]:
    """Split the rows naming the task into ``(reworded, missing)``.

    A row whose subject the task file carries is routed and appears in neither
    list. A row that misses the subject but whose source id gives a
    ``Flag {id} from {source}`` reference in the task file is reworded. Any
    other row is missing, and carries its source id so the caller can print
    the reference it accepts.
    """
    reworded: list[tuple[str, str]] = []
    missing: list[tuple[str, str, str | None]] = []
    for fid, subj, consumer, src in rows:
        if not names_task(consumer, task_id, ordinal):
            continue
        if normalise(subj) and normalise(subj) in task_text:
            continue
        if src is not None and names_reference(task_text, fid, src):
            reworded.append((fid, subj))
        else:
            missing.append((fid, subj, src))
    return reworded, missing


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sprint-plan", required=True, type=Path)
    parser.add_argument("--master-plan", type=Path)
    parser.add_argument("--orchestration", required=True, type=Path)
    parser.add_argument("--session", required=True)
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # a console code page cannot crash the verdict

    try:
        plan_text = args.sprint_plan.read_text(encoding="utf-8")
        orch_text = args.orchestration.read_text(encoding="utf-8")
        master_sections = [] if args.master_plan is None else _master_sections(args.master_plan)
    except OSError as exc:
        print(f"error: {exc}")
        return 2
    if said := double_at(args.orchestration, args.sprint_plan):
        print(f"error: {said}")
        return 2
    if args.master_plan is None:
        print("note: no --master-plan given; the Master Plan's Carried-Forward flags were not read")
    plan_lines = _optional_section(plan_text, CARRIED_HEADING, "Carried-Forward Coordination Flags", args.sprint_plan)
    orch_lines = _optional_section(orch_text, DESTINATION_HEADING, "Pre-Known Cross-Task Coordination Flags", args.orchestration)

    carried, skipped = carried_rows(plan_lines, args.session)
    destination = destination_rows(orch_lines)
    table_rows = carried_table_rows(plan_lines)
    skipped_rows = skipped_table_rows(plan_lines)
    master_selected = master_total = 0
    for section in master_sections:
        rows, skipped_tables = carried_rows(section, args.session)
        carried += rows
        skipped += skipped_tables
        master_selected += len(rows)
        master_total += carried_table_rows(section)
        skipped_rows += skipped_table_rows(section)
    table_rows += master_total
    print(
        f"carried rows for session {args.session}: {len(carried)} of {table_rows} "
        "in tables with a consuming-session column"
    )
    if args.master_plan is not None:
        print(f"carried rows from the Master Plan: {master_selected} of {master_total}")
    print(f"destination rows: {len(destination)}")
    print(f"carried tables skipped (no consuming-session column): {skipped}")
    status = 0
    reworded, missing = classify_carried(carried, destination)
    if carried and skipped_rows:
        print(
            f"warning: {skipped_rows} more rows sit in carried tables with no "
            "consuming-session column; route them by hand"
        )
    if not carried and table_rows:
        print(
            f"warning: 0 of {table_rows} carried rows name session {args.session}; "
            "if the table writes the session id in another form, this check could "
            "not see them -- diff by hand"
        )
    elif not carried and skipped_rows:
        print(
            f"warning: 0 carried rows name session {args.session}; {skipped_rows} rows sit in "
            "carried tables with no consuming-session column -- add that column or diff by hand"
        )
    elif not carried:
        print(f"no carried rows name session {args.session}; nothing to match")
    elif not missing:
        print("all carried rows matched by subject" if not reworded else "all carried rows matched")
    else:
        status = 1
        print(f"unmatched carried rows: {len(missing)}")
        for fid, subj in missing:
            print(f"  {fid}: {subj}")
    print(f"carried rows matched by reference, subject reworded (confirm by hand): {len(reworded)}")
    for fid, subj in reworded:
        print(f"  {fid}: {subj}")

    tasks = task_files(args.orchestration)
    print(f"task files: {len(tasks)}")
    if not tasks:
        return status
    rows = task_rows(orch_lines)
    nameless = [
        (fid, subj)
        for fid, subj, consumer, _ in rows
        if not any(names_task(consumer, tid, n) for tid, n, _ in tasks)
    ]
    unread = skipped_table_rows(orch_lines)
    if unread:
        print(
            f"warning: {unread} rows sit in Pre-Known tables with no consuming-task "
            "column; route them by hand"
        )
    print(f"rows naming no task (route by hand): {len(nameless)}")
    for fid, subj in nameless:
        print(f"  {fid}: {subj}")
    misses: list[tuple[str, str, str, str | None]] = []
    rewordings: list[tuple[str, str, str]] = []
    for tid, n, path in tasks:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            print(f"error: {exc}")
            return 2
        task_text = normalise(text)
        task_reworded, task_missing = unrouted(rows, task_text, tid, n)
        rewordings.extend((tid, fid, subj) for fid, subj in task_reworded)
        misses.extend((tid, fid, subj, src) for fid, subj, src in task_missing)
    print(f"unrouted task flags: {len(misses)}")
    for tid, fid, subj, src in misses:
        hint = f' (reference: "Flag {fid} from {src}")' if src else ""
        print(f"  {tid}: {fid}: {subj}{hint}")
    print(f"task flags routed by reference, subject reworded (confirm by hand): {len(rewordings)}")
    for tid, fid, subj in rewordings:
        print(f"  {tid}: {fid}: {subj}")
    return 1 if misses else status


if __name__ == "__main__":
    sys.exit(main())
