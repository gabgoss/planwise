#!/usr/bin/env python3
"""Guard against silently mutating a COMPLETE prior sprint's Outputs/ artifact.

A re-executed producer -- a notebook, a generator script, an --inplace
formatter, a doc emitter -- can overwrite a file a previously completed
sprint already wrote into its Outputs/ folder and still exit 0. Those files
are the artifact of record that later sprints adjudicate against and that
signoffs quote; per-task verification never catches the mutation because
every task checks only its own outputs.

This script is non-mutating: it only inspects `git status` / `git diff` and
prints findings. It never writes, stages, or reverts anything, and it never
clears an override -- an acknowledged override is a human/orchestrator
decision recorded elsewhere (the Recovery file), not a state this script
can see or touch.

Usage (placeholder forms only):
    python check_prior_sprint_outputs.py --config {planwise_root}/config.yaml \\
        --current-session {plans_dir}/{Plan}/{Exec-Abbrev}/Sprint-{XX}-{Name}/Session-{YY}-{Name}

Recommended invocation: closeout-only (run handler Step 4.0), not per-task --
the artifact is not permanent until the session-end commit, and per-task
invocation costs one `git status` per task in long DELEGATED sessions.

A plan is read as one group: its `{X}-Master-Plan.md` together with every
`{X}-Master-Plan-Part-N-{Topic}.md` sibling in the same folder, so tracking
rows that moved to a Part file are still protected. A file whose tracking
table starts but does not parse is named on the coverage line, even when
another file of the same plan holds a table. So is a row whose status holds
the word COMPLETE but does not start with it: it counts as open, and its
Outputs/ folder is not protected.

Exit code: 1 when a BLOCKING finding is printed, 0 otherwise -- including
when git is unavailable or no file of a plan (its Master Plan and Part
files) carries a parseable tracking table. Coverage is always reported,
never inferred: an uncovered plan is counted on the coverage line rather
than silently treated as clean.
"""

import argparse
import glob
import json
import re
import subprocess
import sys
from pathlib import Path

# Fix Windows cp1252 stdout encoding
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")

# Import shared config loader
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__
from config_loader import load_config
from markdown_parser import split_row_cells
from parse_plans import normalize_status

BLOCKING = {"M", "D", "R", "T"}  # modify / delete / rename / typechange

_HEADING_RE = re.compile(r"^##\s+Session Completion Tracking", re.MULTILINE)
# A level-1 or level-2 heading ends the tracking section; a `###` subheading
# does not, so a table under a subheading is still found. Matched on the raw
# line (up to three spaces of indent, as markdown allows), never on a
# stripped one, so an indented code line is not a heading.
_SECTION_END_RE = re.compile(r"^ {0,3}#{1,2}(?:\s|$)")
_FENCE_RE = re.compile(r"^ {0,3}(```|~~~)")
# A table's separator row: pipes around cells of dashes, each with an
# optional colon at either end.
_SEPARATOR_RE = re.compile(r"^\|?(\s*:?-+:?\s*\|)+\s*(:?-+:?\s*)?$")
_ABBREV_RE = re.compile(r"^([A-Za-z0-9]+)-(?:META-)?Master-Plan\.md$")
# A plan's main file and its Part files: group(1) is the shared prefix, and
# group(2) is the Part number (None for the main file).
_PLAN_FILE_RE = re.compile(r"^(.+)-Master-Plan(?:-Part-(\d+)-.+)?\.md$")
_LINK_HREF_RE = re.compile(r"\]\(([^)]+)\)")
_BACKTICK_RE = re.compile(r"`([^`]+)`")


def _scan_tracking_table(text: str) -> tuple[list[list[str]] | None, str]:
    """Return (rows, state) for the Session Completion Tracking table.

    state is "absent" (no heading), "no_table" (no table before the next
    level-1 or level-2 heading or the end of the file), "unparsed" (a table
    starts but its separator row is missing) or "ok". rows is None unless
    state is "ok".

    A heading left over a pointer line reads as "no_table", and a later
    section's table is never taken as the tracking table. Lines inside a
    fenced code block are skipped: a `#` comment there is not a heading,
    and a `|` line there is not the table."""
    heading = _HEADING_RE.search(text)
    if heading is None:
        return None, "absent"
    lines = [line.rstrip("\r") for line in text[heading.end():].split("\n")]
    idx = 1  # lines[0] is the rest of the heading line itself
    in_fence = False
    while idx < len(lines):
        line = lines[idx]
        if _FENCE_RE.match(line):
            in_fence = not in_fence
        elif not in_fence:
            if line.strip().startswith("|"):
                break
            if _SECTION_END_RE.match(line):
                return None, "no_table"
        idx += 1
    if idx >= len(lines):
        return None, "no_table"
    idx += 1  # skip header row
    if idx >= len(lines) or not _SEPARATOR_RE.match(lines[idx].strip()):
        return None, "unparsed"  # no separator row -- malformed table
    idx += 1  # skip separator row
    rows = []
    while idx < len(lines) and lines[idx].strip().startswith("|"):
        # An unescaped-pipe-aware split: a Summary File or Session cell may
        # legitimately carry an escaped pipe, and a naive split there would
        # shift every subsequent column right by one.
        cells = split_row_cells(lines[idx])
        rows.append(cells)
        idx += 1
    return rows, "ok"


def _parse_tracking_table(text: str) -> list[list[str]] | None:
    """Return the Session Completion Tracking table's data rows as cell
    lists, or None when the heading or a parseable table is absent.
    The search rules are those of `_scan_tracking_table`."""
    return _scan_tracking_table(text)[0]


def _summary_cell_path(cell: str) -> str | None:
    """Best-effort extraction of a relative path from a Summary File cell
    (markdown link, backtick-code, or bare text -- all three appear on live
    tracking tables)."""
    m = _LINK_HREF_RE.search(cell)
    if m:
        return m.group(1)
    m = _BACKTICK_RE.search(cell)
    if m:
        return m.group(1)
    cell = cell.strip()
    return cell if cell and cell != "-" else None


def _outputs_dir_from_path(rel_path: str) -> str | None:
    """Return the `.../Outputs` prefix of a relative path, or None if the
    path carries no Outputs component."""
    parts = Path(rel_path.replace("\\", "/")).parts
    if "Outputs" not in parts:
        return None
    return str(Path(*parts[: parts.index("Outputs") + 1]))


def _read_plan_files(files: list[Path]) -> tuple[list[list[str]] | None, list[Path]]:
    """Return (rows, unparsed) for one plan's files: the concatenated rows
    of every file that holds a parseable tracking table (None when no file
    does), and the files whose tracking table starts but does not parse."""
    found = False
    rows: list[list[str]] = []
    unparsed: list[Path] = []
    for path in files:
        parsed, state = _scan_tracking_table(path.read_text(encoding="utf-8", errors="replace"))
        if state == "unparsed":
            unparsed.append(path)
        if parsed is None:
            continue
        found = True
        rows.extend(parsed)
    return (rows if found else None), unparsed


def read_plan_tracking_rows(files: list[Path]) -> list[list[str]] | None:
    """Return the tracking rows of one plan, read from every file of the
    plan (its Master Plan and its Part files) in the order given.

    The rows of every file that holds a parseable tracking table are
    concatenated. A row whose Sprint and Session cells repeat in a later
    row is dropped, so the later copy (the main file's, in the order
    `plan_group_files` gives) is the one every reader sees.

    Returns None when no file holds a parseable table, and also when any
    file's table starts but does not parse: its rows are lost, so the
    caller takes its no-table fallback rather than reading a partial
    plan."""
    rows, unparsed = _read_plan_files(files)
    if rows is None or unparsed:
        return None
    last = {}
    for index, cells in enumerate(rows):
        if len(cells) >= 2:
            last[(cells[0].strip(), cells[1].strip())] = index
    return [
        cells
        for index, cells in enumerate(rows)
        if len(cells) < 2 or last[(cells[0].strip(), cells[1].strip())] == index
    ]


def plan_group_files(master_plan: Path) -> list[Path]:
    """Return the files of the plan whose main file is master_plan.

    The `{prefix}-Master-Plan-Part-N-{Topic}.md` siblings come first, in
    Part-number order, and master_plan comes last. Only the rows of closed
    sprints move to a Part file, so this is the plan's row order. A name
    that is not a Master Plan name returns [master_plan] alone."""
    match = _PLAN_FILE_RE.match(master_plan.name)
    if match is None:
        return [master_plan]
    prefix = match.group(1)
    parts = []
    for path in master_plan.parent.glob(glob.escape(prefix) + "-Master-Plan-Part-*.md"):
        part = _PLAN_FILE_RE.match(path.name)
        if part is None or part.group(1) != prefix or part.group(2) is None:
            continue
        if path != master_plan:
            parts.append((int(part.group(2)), path.name, path))
    parts.sort()
    return [path for _, _, path in parts] + [master_plan]


def _plan_groups(plans_dir: Path) -> list[tuple[Path, str, list[Path]]]:
    """Group the Master Plan and Part files under plans_dir by plan.

    Returns (folder, prefix, files) per plan, where files are in the order
    `plan_group_files` gives: the `{prefix}-Master-Plan-Part-N-{Topic}.md`
    siblings by Part number, then the main `{prefix}-Master-Plan.md` when
    present."""
    groups: dict[tuple[Path, str], list[Path]] = {}
    for path in sorted(plans_dir.glob("**/*-Master-Plan*.md")):
        match = _PLAN_FILE_RE.match(path.name)
        if match is None:
            continue
        groups.setdefault((path.parent, match.group(1)), []).append(path)
    result = []
    for (folder, prefix), files in sorted(groups.items()):
        members = set(files)
        ordered = plan_group_files(folder / f"{prefix}-Master-Plan.md")
        result.append((folder, prefix, [path for path in ordered if path in members]))
    return result


# The word COMPLETE or COMPLETED, also inside `COMPLETE_PENDING_REVIEW`, but not
# in `INCOMPLETE` or after `NOT `.
_COMPLETE_WORD_RE = re.compile(r"(?<!not )(?<![a-z])completed?(?![a-z])", re.IGNORECASE)


def is_complete(status: str) -> bool:
    """True when a status cell or line reads complete.

    Its first word decides, in any case: `COMPLETE` or `COMPLETED`, after an
    emoji or `**`. A later word never counts, so
    `PARTIAL (2 of 3 tasks COMPLETE)` is not complete and
    `COMPLETE, zero incomplete` is. An underscore joins a word, so
    `COMPLETE_PENDING_REVIEW` is another status and not complete.
    """
    return normalize_status(status.upper()) in ("COMPLETE", "COMPLETED")


def only_mentions_complete(status: str) -> bool:
    """True when a status holds the word complete but does not start with it.

    `is_complete` reads such a status as open. A caller that would skip it
    names it, so a finished session with an odd status is not lost unseen.
    `INCOMPLETE` and `NOT COMPLETE` say that they are open, so they do not match
    by themselves. `DONE, all tasks COMPLETE, zero incomplete` does.
    """
    return not is_complete(status) and _COMPLETE_WORD_RE.search(status) is not None


def resolve_complete_outputs_dirs(plans_dir: Path) -> tuple[dict, int]:
    """Scan every plan under plans_dir for COMPLETE sessions.

    A plan is its Master Plan together with its Part files in the same
    folder. Returns (complete_dirs, uncovered) where complete_dirs maps an
    absolute, resolved Outputs/ directory to an owner label
    ("{Abbrev} {Sprint cell} {Session cell}"), and uncovered counts plans
    none of whose files holds a parseable Session Completion Tracking table.
    """
    complete_dirs, uncovered, _unparsed, _mentions = _resolve_coverage(plans_dir)
    return complete_dirs, uncovered


def _resolve_coverage(plans_dir: Path) -> tuple[dict, int, list[Path], list[str]]:
    """resolve_complete_outputs_dirs, plus the files whose tracking table
    starts but does not parse, plus the rows `only_mentions_complete` matches.
    Such a file is reported even when another file of the same plan holds a
    table, so rows lost to a broken table in one Part file never read as a
    clean run. A row is given as "{owner label} ({Status cell})"."""
    complete_dirs: dict[Path, str] = {}
    uncovered = 0
    unparsed_files: list[Path] = []
    mention_rows: list[str] = []
    for plan_dir, prefix, files in _plan_groups(plans_dir):
        rows, unparsed = _read_plan_files(files)
        unparsed_files.extend(unparsed)
        if rows is None:
            uncovered += 1
            continue
        main_name = f"{prefix}-Master-Plan.md"
        abbrev_match = _ABBREV_RE.match(main_name)
        if abbrev_match:
            abbrev = abbrev_match.group(1)
        elif files[-1].name == main_name:
            abbrev = files[-1].stem
        else:
            abbrev = prefix
        for cells in rows:
            if len(cells) < 3:
                continue
            owner = f"{abbrev} {cells[0]} {cells[1]}"
            if not is_complete(cells[2]):
                if only_mentions_complete(cells[2]):
                    mention_rows.append(f"{owner} ({cells[2].strip()})")
                continue
            summary_cell = cells[3] if len(cells) > 3 else ""
            rel_path = _summary_cell_path(summary_cell)
            outputs_rel = _outputs_dir_from_path(rel_path) if rel_path else None
            if outputs_rel is None:
                continue  # row carries no resolvable Outputs/ path -- skip silently
            outputs_dir = (plan_dir / outputs_rel).resolve()
            complete_dirs[outputs_dir] = owner
    return complete_dirs, uncovered, unparsed_files, mention_rows


def _git_context(plans_dir: Path) -> tuple[Path | None, bytes, bool]:
    """Return (repo_root, status_porcelain_z_stdout, is_git_repo).

    `git status --porcelain` always reports paths relative to the
    REPOSITORY ROOT, never relative to the subprocess cwd -- so the root
    must be resolved and carried alongside the status output; every
    consumer needs it to turn a reported path back into a real filesystem
    location. Fails open: any subprocess error (git absent, plans_dir
    outside any repo, etc.) yields (None, b"", False) rather than raising.
    """
    try:
        root_result = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=str(plans_dir),
            capture_output=True,
            check=False,
        )
    except FileNotFoundError:
        return None, b"", False
    if root_result.returncode != 0:
        return None, b"", False
    repo_root = Path(root_result.stdout.decode("utf-8", "replace").strip()).resolve()

    try:
        status_result = subprocess.run(
            ["git", "status", "--porcelain", "-z", "--", "."],
            cwd=str(plans_dir),
            capture_output=True,
            check=False,
        )
    except FileNotFoundError:
        return None, b"", False
    if status_result.returncode != 0:
        return None, b"", False
    return repo_root, status_result.stdout, True


def _parse_porcelain_z(data: bytes):
    """Yield (code, path, orig_path) from `git status --porcelain -z`
    output. orig_path is None except for rename/copy entries, where -z
    emits the new path and the old path as two consecutive NUL fields."""
    tokens = data.split(b"\0")
    i, n = 0, len(tokens)
    while i < n:
        tok = tokens[i]
        i += 1
        if not tok:
            continue
        code = tok[:2].decode("utf-8", "replace")
        path = tok[3:].decode("utf-8", "replace")
        orig_path = None
        if ("R" in code or "C" in code) and i < n:
            orig_path = tokens[i].decode("utf-8", "replace")
            i += 1
        yield code, path, orig_path


def _enclosing_outputs_dir(rel_path: str, base: Path) -> Path | None:
    """Return the absolute, resolved Outputs/ dir enclosing rel_path
    (relative to `base`), or None if no ancestor is named Outputs."""
    outputs_rel = _outputs_dir_from_path(rel_path)
    return (base / outputs_rel).resolve() if outputs_rel else None


def _diffstat(repo_root: Path, rel_path: str) -> str:
    """Best-effort +ins/-del summary for rel_path (repo-root-relative,
    as reported by `git status`), relative to HEAD."""
    try:
        result = subprocess.run(
            ["git", "diff", "HEAD", "--numstat", "--", rel_path],
            cwd=str(repo_root),
            capture_output=True,
            check=False,
        )
    except FileNotFoundError:
        return "unknown"
    line = result.stdout.decode("utf-8", "replace").strip().splitlines()
    if not line:
        return "+0 -0"
    parts = line[0].split("\t")
    if len(parts) < 2 or parts[0] == "-" or parts[1] == "-":
        return "binary"
    return f"+{parts[0]} -{parts[1]}"


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Block session closeout when a COMPLETE prior sprint's "
        "Outputs/ artifact was modified, deleted, renamed, or typechanged."
    )
    parser.add_argument("--config", required=True, help="Path to config.yaml")
    parser.add_argument(
        "--current-session",
        default=None,
        help="Session folder being closed out; its own Outputs/ is excluded",
    )
    parser.add_argument("--json", action="store_true", help="Emit findings as JSON")
    args = parser.parse_args()

    config = load_config(Path(__file__))
    plans_dir: Path = config["_plans_dir"]

    current_session_outputs = None
    if args.current_session:
        current_session_outputs = (Path(args.current_session) / "Outputs").resolve()

    complete_dirs, uncovered, unparsed_files, mention_rows = _resolve_coverage(plans_dir)
    unparsed_names = [p.relative_to(plans_dir).as_posix() for p in unparsed_files]
    repo_root, raw, is_git_repo = _git_context(plans_dir)

    findings = []
    if is_git_repo:
        for code, path, orig_path in _parse_porcelain_z(raw):
            stripped = code.strip()
            if code == "??" or stripped == "A":
                continue  # untracked / added -- not the hazard this guard covers
            if not (set(stripped) & BLOCKING):
                continue
            candidates = [path] if orig_path is None else [path, orig_path]
            reported = set()
            for cand in candidates:
                outputs_dir = _enclosing_outputs_dir(cand, repo_root)
                if outputs_dir is None or outputs_dir in reported:
                    continue
                if outputs_dir == current_session_outputs:
                    continue
                owner = complete_dirs.get(outputs_dir)
                if owner is None:
                    continue
                reported.add(outputs_dir)
                findings.append(
                    {
                        "path": str((repo_root / cand).resolve()),
                        "owner": owner,
                        "code": stripped,
                        "diffstat": _diffstat(repo_root, cand),
                    }
                )

    coverage_line = (
        f"Coverage: {len(complete_dirs)} COMPLETE session Outputs/ dirs checked; "
        f"{uncovered} plan(s) had no parseable tracking table"
    )
    if unparsed_names:
        coverage_line += (
            f"; {len(unparsed_names)} file(s) had a tracking table that did not parse: "
            + ", ".join(unparsed_names)
        )
    if mention_rows:
        coverage_line += (
            f"; {len(mention_rows)} row(s) hold the word COMPLETE but do not start with it, "
            "so they count as open and are not protected: " + ", ".join(mention_rows)
        )
    coverage_line += "."
    if not is_git_repo:
        coverage_line += " Not a git repository -- guard inactive."

    if args.json:
        print(
            json.dumps(
                {
                    "findings": findings,
                    "coverage": {
                        "complete_dirs_checked": len(complete_dirs),
                        "uncovered_plans": uncovered,
                        "unparsed_table_files": unparsed_names,
                        "rows_that_only_mention_complete": mention_rows,
                        "git_repo": is_git_repo,
                    },
                },
                indent=2,
            )
        )
    else:
        for f in findings:
            print(
                "BLOCKING: modified file under a COMPLETE sprint's Outputs/\n"
                f"  path:          {f['path']}\n"
                f"  owning sprint: {f['owner']}  (Status: COMPLETE)\n"
                f"  change:        {f['code']}   ({f['diffstat']})"
            )
        print(coverage_line)

    sys.exit(1 if findings else 0)


if __name__ == "__main__":
    main()
