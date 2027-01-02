#!/usr/bin/env python3
"""Resolve the session that runs after the one closing out, across sprints.

`/planwise run` closeout (Step 4.1) calls this once, before Step 4.3 marks
the current session COMPLETE. The script reads the nearest Master Plan's
`## Session Completion Tracking` table, together with the tables of its
`-Master-Plan-Part-N-` files (first, in Part-number order, because the
rows of closed sprints move there), treats the closing session as
complete, and picks the first later row whose status is not COMPLETE. It
then maps that row to its orchestration file on disk, so the run can end
with a copy-ready command even when the next session sits in the next
sprint.

This script is non-mutating: it reads files and prints its result lines.

Usage (placeholder forms only):
    python resolve_next_session.py --config {planwise_root}/config.yaml \\
        --orchestration {session-folder}/{Abbrev}-S{XX}-{YY}-Orchestration.md

Output: the first line is exactly one of these.
    NEXT: /planwise:planwise run @{project-relative orchestration path}
    NEXT_UNSCAFFOLDED: {Sprint cell} {Session cell}
    NEXT: none
The function first_open_session() has one more first line, which this script
never prints. It returns it when open sessions exist and its caller holds each
one of them:
    NEXT_HELD: {label}; {label}
When a session ordered before the closing one is not COMPLETE, an
`Unfinished earlier: {label}; {label}` line follows and names each one. It
never changes the first line.
When a session counts as open and its status holds the word COMPLETE further
on, a `Counts as open: {label} ({status}); ...` line names it, because a
finished session with an odd status would otherwise be run again unseen.
When the Master Plan is absent, when no file of the plan holds a tracking
table, or when a file's table starts but does not parse, a `Coverage:` line
comes last and names the fallback used. Session order then comes from the
orchestration file names, and status from each orchestration's `Status:`.

Exit code: 0, and the first line carries the result. A plan with a fields copy
that has two folders or two files for one number gives no result: one
`REFUSED:` line names both paths, and the exit code is 2. A file or a folder
that cannot be read gives the same exit code and one `REFUSED:` line.
"""

import argparse
import re
import sys
from pathlib import Path

# Fix Windows cp1252 stdout encoding
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__
from check_prior_sprint_outputs import (
    is_complete,
    only_mentions_complete,
    plan_group_files,
    read_plan_tracking_rows,
)
from config_loader import load_config
from plan_copies import DoubleFolder, check_folders

_ORCH_RE = re.compile(r"-S(\d+)-(\d+)-Orchestration\.md$")
_SPRINT_CELL_RE = re.compile(r"Sprint[-\s](\d+)|\bS(\d+)\b")
_SESSION_CELL_RE = re.compile(r"Session[-\s](\d+)|\bS\d+-(\d+)\b")
_STATUS_LINE_RE = re.compile(r"^\**Status:?\**:?\s*([^\r\n][^\n]*?)(?=\r?$)", re.MULTILINE)

RUN_PREFIX = "/planwise:planwise run @"


def _first_int(match: re.Match | None) -> int | None:
    if match is None:
        return None
    for group in match.groups():
        if group is not None:
            return int(group)
    return None


def session_key(sprint_cell: str, session_cell: str) -> tuple[int, int] | None:
    """Return (sprint, session) numbers from a tracking-table row, or None."""
    sprint = _first_int(_SPRINT_CELL_RE.search(sprint_cell))
    session = _first_int(_SESSION_CELL_RE.search(session_cell))
    if sprint is None or session is None:
        return None
    return sprint, session


def find_master_plan(orchestration: Path) -> Path | None:
    """Return the Master Plan in the nearest ancestor folder that holds one."""
    for folder in orchestration.parents:
        plans = sorted(folder.glob("*-Master-Plan.md"))
        if plans:
            return plans[0]
    return None


def scan_orchestrations(plan_dir: Path) -> dict[tuple[int, int], Path]:
    """Map (sprint, session) to each orchestration file under plan_dir. Two folders or files of one number raise `DoubleFolder`."""
    check_folders(plan_dir)
    found: dict[tuple[int, int], Path] = {}
    for path in sorted(plan_dir.glob("Sprint-*/Session-*/*-Orchestration.md")):
        match = _ORCH_RE.search(path.name)
        if match:
            found[(int(match.group(1)), int(match.group(2)))] = path
    return found


def _orchestration_status(path: Path) -> str:
    text = path.read_text(encoding="utf-8", errors="replace")
    match = _STATUS_LINE_RE.search(text)
    return match.group(1).strip() if match else ""


def display_path(path: Path, project_root: Path) -> str:
    """Project-relative path with forward slashes, or absolute when outside."""
    resolved = path.resolve()
    try:
        return resolved.relative_to(project_root.resolve()).as_posix()
    except ValueError:
        return resolved.as_posix()


def _file_label(key: tuple[int, int]) -> str:
    """Return the label of a session that only its orchestration file names."""
    return f"Sprint-{key[0]:02d} Session-{key[1]:02d}"


def _open_rows(rows: list[tuple]) -> list[tuple[tuple[int, int], str]]:
    """Return (key, label) for each tracking-table row that is not COMPLETE."""
    return [
        (key, f"{sprint} {session}")
        for key, sprint, session, status in rows
        if not is_complete(status)
    ]


def _odd_status_notes(statuses: list[tuple[str, str]]) -> list[str]:
    """Name each (label, status) that only mentions the word COMPLETE, on one line."""
    odd = [f"{label} ({status.strip()})" for label, status in statuses if only_mentions_complete(status)]
    return [f"Counts as open: {'; '.join(odd)}"] if odd else []


def resolve(orchestration: Path, project_root: Path) -> list[str]:
    """Return the outcome line, then any unfinished-earlier, counts-as-open and coverage lines."""
    match = _ORCH_RE.search(orchestration.name)
    if match is None or not orchestration.is_file():
        return [
            "NEXT: none",
            (
                f"Coverage: {orchestration.as_posix()} is not an existing "
                "*-S{XX}-{YY}-Orchestration.md file; nothing resolved."
            ),
        ]
    current = (int(match.group(1)), int(match.group(2)))

    master_plan = find_master_plan(orchestration)
    plan_dir = master_plan.parent if master_plan else orchestration.parent.parent.parent
    on_disk = scan_orchestrations(plan_dir)
    rows = None
    if master_plan is not None:
        rows = read_plan_tracking_rows(plan_group_files(master_plan))

    coverage: list[str] = []
    if rows is not None:
        keyed = []
        for cells in rows:
            if len(cells) < 3:
                continue
            key = session_key(cells[0], cells[1])
            if key is not None:
                keyed.append((key, cells[0].strip(), cells[1].strip(), cells[2]))
        positions = [i for i, row in enumerate(keyed) if row[0] == current]
        if positions:
            earlier = keyed[:positions[0]]
            later = keyed[positions[0] + 1:]
        else:
            earlier = [row for row in keyed if row[0] < current]
            later = [row for row in keyed if row[0] > current]
        candidates = _open_rows(later)
        unfinished = [label for _, label in _open_rows(earlier)]
        statuses = [(f"{sprint} {session}", status) for _, sprint, session, status in earlier + later]
    else:
        reason = "no Master Plan" if master_plan is None else (
            f"no Session Completion Tracking table in {master_plan.name} or its Part files"
        )
        coverage.append(
            f"Coverage: {reason}; sessions ordered by orchestration file name, "
            "status read from each orchestration's Status: line."
        )
        open_sessions = [
            (key, _file_label(key))
            for key in sorted(on_disk)
            if key != current and not is_complete(_orchestration_status(on_disk[key]))
        ]
        candidates = [row for row in open_sessions if row[0] > current]
        unfinished = [label for key, label in open_sessions if key < current]
        statuses = [(label, _orchestration_status(on_disk[key])) for key, label in open_sessions]

    notes = [f"Unfinished earlier: {'; '.join(unfinished)}"] if unfinished else []
    notes += _odd_status_notes(statuses) + coverage
    if not candidates:
        return ["NEXT: none", *notes]
    key, label = candidates[0]
    path = on_disk.get(key)
    if path is None:
        return [f"NEXT_UNSCAFFOLDED: {label}", *notes]
    return [f"NEXT: {RUN_PREFIX}{display_path(path, project_root)}", *notes]


def first_open_session(master_plan: Path, project_root: Path, *, held: frozenset = frozenset()) -> list[str]:
    """Return the NEXT line for the first session of a plan that is not COMPLETE.

    Takes the Master Plan path directly, so a caller that holds no closing
    session can ask where a plan starts. The first line uses the same forms
    as resolve(): `NEXT: /planwise:planwise run @{path}`,
    `NEXT_UNSCAFFOLDED: {Sprint cell} {Session cell}` or `NEXT: none`.

    `held` is a set of (sprint, session) number pairs, the keys that
    session_key() returns. An open session in the set is passed over. When open
    sessions exist and each one is held, the first line is
    `NEXT_HELD: {label}; {label}`. It names each open row once, in plan order,
    so the plan is not finished. A `Counts as open:` line still names a held
    session.

    A `Counts as open:` line follows when an open session's status only
    mentions the word COMPLETE.
    A `Coverage:` line follows when the tracking table is absent. Session
    order and status then come from the orchestration files on disk.
    """
    if not master_plan.is_file():
        return [
            "NEXT: none",
            (
                f"Coverage: {master_plan.as_posix()} is not an existing Master Plan; "
                "nothing resolved."
            ),
        ]
    plan_dir = master_plan.parent
    on_disk = scan_orchestrations(plan_dir)
    rows = read_plan_tracking_rows(plan_group_files(master_plan))
    if rows is None:
        notes = [
            (
                f"Coverage: no Session Completion Tracking table in {master_plan.name} "
                "or its Part files; "
                "sessions ordered by orchestration file name, status read from "
                "each orchestration's Status: line."
            )
        ]
        statuses = {key: _orchestration_status(on_disk[key]) for key in sorted(on_disk)}
        notes = _odd_status_notes(
            [(_file_label(key), status) for key, status in statuses.items()]
        ) + notes
        open_keys = [key for key, status in statuses.items() if not is_complete(status)]
        for key in open_keys:
            if key not in held:
                return [f"NEXT: {RUN_PREFIX}{display_path(on_disk[key], project_root)}", *notes]
        if open_keys:
            return [f"NEXT_HELD: {'; '.join(_file_label(key) for key in open_keys)}", *notes]
        return ["NEXT: none", *notes]

    keyed = []
    for cells in rows:
        if len(cells) < 3:
            continue
        key = session_key(cells[0], cells[1])
        if key is not None:
            keyed.append((key, cells[0].strip(), cells[1].strip(), cells[2]))
    open_rows = _open_rows(keyed)
    if not open_rows:
        return ["NEXT: none"]
    notes = _odd_status_notes([(f"{sprint} {session}", status) for _, sprint, session, status in keyed])
    free_rows = [row for row in open_rows if row[0] not in held]
    if not free_rows:
        return [f"NEXT_HELD: {'; '.join(label for _, label in open_rows)}", *notes]
    key, label = free_rows[0]
    path = on_disk.get(key)
    if path is None:
        return [f"NEXT_UNSCAFFOLDED: {label}", *notes]
    return [f"NEXT: {RUN_PREFIX}{display_path(path, project_root)}", *notes]


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Print the run command for the session after the one "
        "closing out, resolved across sprint boundaries. Never writes."
    )
    parser.add_argument("--config", required=True, help="Path to config.yaml")
    parser.add_argument(
        "--orchestration",
        required=True,
        help="The closing session's *-Orchestration.md file",
    )
    args = parser.parse_args()

    config = load_config(Path(__file__))
    project_root: Path = config["_project_root"]

    orchestration = Path(args.orchestration)
    if not orchestration.is_absolute() and not orchestration.exists():
        orchestration = project_root / orchestration
    try:
        lines = resolve(orchestration.resolve(), project_root)
    except DoubleFolder as exc:
        print(f"REFUSED: {exc}")
        sys.exit(2)
    except OSError as exc:
        print(f"REFUSED: a file could not be read: {exc}")
        sys.exit(2)
    for line in lines:
        print(line)
    sys.exit(0)


if __name__ == "__main__":
    main()
