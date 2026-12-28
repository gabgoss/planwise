#!/usr/bin/env python3
"""Detect and reconcile lessons-index "Next available ID" counter drift.

The lessons index carries a `**Next available ID:** LL-{NNN}` line that is a
denormalized cache of one fact: the highest lesson ID that exists anywhere. It
has exactly one writer — capture mode, which bumps it after writing a lesson.
Every other route that creates a lesson (a hand-authored closeout capture, a
task-runner producing one as a sprint deliverable) leaves it untouched, and no
read path reconciles it. The curate workflow *reads* the line as a sanity
boundary, so a stale counter is consumed as authoritative by the very workflow
best positioned to notice. The next capture then reads a value below the true
max and either reuses an existing ID or forces a manual fix.

This module is the single, testable source of that drift logic so multiple
callers (`doctor`, `lessons curate`, `lessons capture`) detect it the same way
instead of each re-deriving the comparison — the lessons-index analogue of
`reconcile_plans.py` (plans index) and `reconcile_backlog.py` (backlog index).

The invariant: the stated counter equals `max(LL-NNN across the working lessons
directory, `Archive/`, and the index Master Table) + 1`, or `LL-001` when no
lesson exists anywhere. All three sources are unioned — a lesson archived at
capture is absent from the working directory, and a Master-Table row can outlive
a deleted file, so no single source is authoritative alone.

Four operations:
  - compute_next_id(config): read-only. Returns the true next ID plus the
    per-source breakdown behind it. Delegates to `parse_lessons.compute_next_id`.
  - detect_drift(config): read-only. Reports a counter that is BEHIND the true
    next ID as drift, and reports five separate conditions as anomalies — a
    missing counter line, a counter AHEAD of the true next ID, a Master-Table
    row whose file exists in neither directory, a lesson file on disk with
    no Master-Table row, and a lesson id claimed by more than one file on disk.
  - reconcile(config): re-reads the index fresh (race-safe against a concurrent
    writer that may have bumped the counter since a prior detect call) and
    rewrites the counter line's value only when it is still behind and the
    index is a legacy Master Table; a generated index is never edited here.
  - renumber(config, old, new): moves one lesson to a new id. The frontmatter
    `id:`, the H1, the filename, the lesson's `Scripts/LL-{NNN}/` folder and its
    `scripts:` entries change in one verified transaction. An error puts them
    all back. The rules for that folder and those entries are defined once, in
    `lesson_scripts.py`, and imported here.

The ID-cell regex (`MASTER_ROW_RE`) and the lesson-filename regex
(`LESSON_FILE_RE`) are defined once, in `parse_lessons.py`, and imported here
rather than carried as a near-duplicate.

> The counter only ever moves FORWARD. A counter *ahead* of the true max is
  reported as an anomaly and never lowered: an ID can be retired deliberately
  (a lesson deleted along with its row), and reusing a retired ID would break
  every cross-reference that still names it. Likewise, an anomaly is never
  healed — a Master-Table row with no file, or a file with no row, needs a human
  to decide which side is right, and fabricating either would invent content.
"""

import argparse
import contextlib
import json
import os
import re
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

# Fix Windows cp1252 stdout encoding
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")

# Import shared config loader
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__
from config_loader import load_config
from lesson_scripts import (
    LIST_KEY,
    SCRIPTS_DIR,
    Lesson,
    _claimants,
    _may_list_scripts,
    _on_disk,
    _other_lessons,
    _others_problem,
    _own_name,
    _points_into,
    location_problem,
    parse_lesson,
    read_lesson,
)
from parse_lessons import (
    LESSON_FILE_RE,
    LESSON_ROW_RE,
    collect_all_known_ids,
    detect_index_shape,
    duplicate_ids,
    format_id,
    lesson_files,
    parse_index,
    parse_legacy_master_table,
)
from parse_lessons import compute_next_id as _parse_lessons_compute_next_id
from reconcile_common import (
    AnchoredEdit,
    AnchoredWriteError,
    Rename,
    apply_anchored_edits,
    not_undone,
    prose_mentions,
    read_text_preserving_newlines,
    regenerate_index,
)

# Re-exported for backward-compatible external access (a caller or test that
# still reads reconcile_lessons.LESSON_FILE_RE) even though this module no
# longer uses it directly — the definition lives once, in parse_lessons.py.
__all__ = [
    "LESSON_FILE_RE",
    "MASTER_ROW_RE",
    "compute_next_id",
    "detect_drift",
    "reconcile",
    "renumber",
]

# Import-bound alias — the single ID-cell regex is defined once, in
# parse_lessons.py; this module never carries its own near-duplicate.
MASTER_ROW_RE = LESSON_ROW_RE

# The counter line. Group 1 is everything up to the digits and is preserved
# verbatim on write; only the digits are replaced, so the line's original
# trailing whitespace and line ending survive untouched.
COUNTER_RE = re.compile(
    r"^([ \t]*(?:\*\*)?Next available ID:(?:\*\*)?[ \t]*)LL-(\d+)", re.MULTILINE
)


def _dir_lesson_ids(directory: Path | None) -> dict:
    """Map {int id: filename} for `LL-NNN*.md` files directly in `directory`.

    Thin wrapper over `parse_lessons.lesson_files`, kept dict-shaped
    (first-seen-wins) because every existing caller reads this as a lookup
    table. A duplicate id within `directory` is NOT reported here: the
    whole on-disk corpus (working directory plus `Archive/` together) is
    checked independently in `_sources`/`detect_drift`, which report it as
    the `duplicate_id` anomaly (count rows before keying, never collapse
    into one entry). A missing directory (no `Archive/` yet on a young
    project) yields {}.
    """
    found: dict[int, str] = {}
    if directory is None:
        return found
    for lesson_id, path in lesson_files(directory, None):
        found.setdefault(lesson_id, path.name)
    return found


def _master_table_ids(config: dict, content: str) -> set:
    """Extract every lesson ID the on-disk index carries as a row, shape-aware.

    On a `legacy` index, delegates to `parse_lessons.parse_legacy_master_table`,
    scoped to the `## Master Table` heading region so a row in another table
    that happens to lead with a lesson ID (the Rule Promotion Log) is never
    read as a Master-Table entry.

    On a `generated` index, the rows live across the whole generated family
    (hub, overflow leaves, Archive shards), not in a `## Master Table`
    heading the generator never writes — reading only `content` (the hub
    file alone) would therefore see zero rows and every lesson would read as
    `file_without_row`. Delegates instead to `parse_lessons.parse_index`,
    which already walks the whole family.

    On an `empty` index (no lessons yet, or an unrecognized file), no shape
    has a row set to read, so this returns the empty set.
    """
    # `row.id != -1` alone in both branches, matching `compute_next_id`:
    # a malformed row whose id cell WAS parseable (a cell-count mismatch,
    # not a missing id) still claims that id for allocation purposes.
    shape = detect_index_shape(content)
    if shape == "generated":
        parsed = parse_index(config)
        return {row.id for row in parsed.rows if row.id != -1}
    if shape == "legacy":
        rows = parse_legacy_master_table(content)
        return {row.id for row in rows if row.id != -1}
    return set()


def _sources(config: dict) -> dict:
    """Read the three ID sources. Returns working/archive/master + the index
    text, plus the on-disk duplicate-id map (a lesson id claimed by more
    than one file, working directory and `Archive/` combined)."""
    lessons_dir = config.get("_lessons_dir")
    index_path = config.get("_lessons_index")
    archive_dir = (lessons_dir / "Archive") if lessons_dir else None

    content = index_path.read_text(encoding="utf-8") if index_path and index_path.exists() else ""

    working_pairs = lesson_files(lessons_dir, None)
    archive_pairs = lesson_files(None, archive_dir)
    dup_on_disk = duplicate_ids(working_pairs + archive_pairs)

    return {
        "working": _dir_lesson_ids(lessons_dir),
        "archive": _dir_lesson_ids(archive_dir),
        "master": _master_table_ids(config, content),
        "content": content,
        "duplicates_on_disk": dup_on_disk,
    }


def compute_next_id(config: dict, *, include_siblings: bool = False) -> dict:
    """Compute the true next lesson ID from the union of every known source.

    Delegates to `parse_lessons.compute_next_id` — the union-of-sources
    derivation is defined once there. Read-only. Returns:
        {"next": int, "next_id": "LL-NNN", "max_found": int | None,
         "found_in": [source names carrying that max],
         "counts": {"working": N, "archive": N, "master": N, "generated": N}}
    `max_found` is None and `next` is 1 on a fresh project with no lessons
    anywhere — the seed index's starting `LL-001` is then correct, not drifted.

    An id allocator passes `include_siblings`, which adds the ids of the other
    linked worktrees and the `found_in` label "linked worktree". The drift
    check and the counter write leave it off, so they read this tree alone.
    """
    return _parse_lessons_compute_next_id(config, include_siblings=include_siblings)


def detect_drift(config: dict) -> dict:
    """Compare the stated counter against the true next ID; collect anomalies.

    Read-only. Never writes. Returns:
        {"drifts": [{"field", "stated", "expected", "max_found", "found_in",
                     "reason"}],
         "anomalies": [{"kind", "id", "file", "reason"}, ...],
         "next_id": "LL-NNN"}
    `drifts` holds at most one entry — the counter is a single field — but stays
    a list so the JSON shape matches the plans/backlog reconcilers every caller
    already reads. Only a counter that is BEHIND the true next ID is drift; a
    counter ahead of it is an anomaly (see the module docstring). `anomalies`
    also reports a missing counter line, a Master-Table row whose file exists
    in neither directory, a lesson file on disk with no Master-Table row, and
    a lesson id claimed by more than one file on disk (`duplicate_id`).
    """
    src = _sources(config)
    working, archive, master = set(src["working"]), set(src["archive"]), src["master"]
    computed = compute_next_id(config)
    expected = computed["next"]

    drifts = []
    anomalies = []

    # --- The counter itself -------------------------------------------------
    match = COUNTER_RE.search(src["content"])
    if match is None:
        anomalies.append(
            {
                "kind": "missing_counter_line",
                "id": None,
                "file": None,
                "reason": (
                    "index has no 'Next available ID:' line — nothing to reconcile "
                    f"against; the true next ID is {computed['next_id']}"
                ),
            }
        )
    else:
        stated = int(match.group(2))
        if stated < expected:
            drifts.append(
                {
                    "field": "next_available_id",
                    "stated": format_id(stated),
                    "expected": computed["next_id"],
                    "max_found": (
                        format_id(computed["max_found"])
                        if computed["max_found"] is not None
                        else None
                    ),
                    "found_in": computed["found_in"],
                    "reason": (
                        "counter is behind the highest lesson ID found "
                        f"({format_id(computed['max_found'])} in "
                        f"{', '.join(computed['found_in'])}) — a lesson was authored "
                        "outside capture mode"
                    ),
                }
            )
        elif stated > expected:
            anomalies.append(
                {
                    "kind": "counter_ahead",
                    "id": format_id(stated),
                    "file": None,
                    "reason": (
                        f"counter is ahead of the true next ID ({computed['next_id']}) "
                        "— an ID may have been retired; never lowered automatically"
                    ),
                }
            )

    # --- Cross-source consistency ------------------------------------------
    on_disk = working | archive
    for lesson_id in sorted(master - on_disk):
        anomalies.append(
            {
                "kind": "row_without_file",
                "id": format_id(lesson_id),
                "file": None,
                "reason": "master-table row has no lesson file in the lessons dir or Archive/",
            }
        )
    for lesson_id in sorted(on_disk - master):
        anomalies.append(
            {
                "kind": "file_without_row",
                "id": format_id(lesson_id),
                "file": src["working"].get(lesson_id) or src["archive"].get(lesson_id),
                "reason": "lesson file on disk has no master-table row",
            }
        )

    # --- Duplicate ids on disk -----------------------------------------------
    # Count rows before keying: a lesson id claimed by more than one file is
    # reported by id, with every path — never last-wins, never collapsed into
    # one entry.
    for lesson_id in sorted(src["duplicates_on_disk"]):
        paths = src["duplicates_on_disk"][lesson_id]
        scripts_dir = Path(__file__).resolve().parent.as_posix()
        fix = (
            f'. Fix: python "{scripts_dir}/reconcile_lessons.py" --renumber {format_id(lesson_id)}'
            f" <next free id> --file {paths[0].name}"
        )
        anomalies.append(
            {
                "kind": "duplicate_id",
                "id": format_id(lesson_id),
                "file": ", ".join(p.name for p in paths),
                "reason": (
                    f"{len(paths)} lesson files claim {format_id(lesson_id)} — "
                    f"reported by id, never last-wins{fix}"
                ),
            }
        )

    return {"drifts": drifts, "anomalies": anomalies, "next_id": computed["next_id"]}


def reconcile(config: dict) -> dict:
    """Re-read the index and bump the counter only if it is still behind.

    Race-safe: reads the index fresh from disk and recomputes the true next ID
    against that just-read copy rather than trusting a previously computed
    result, so a counter already bumped by a concurrent capture between detect
    and write is read as non-drifted and left untouched.

    Only the counter line's digits are rewritten; the label, its surrounding
    whitespace, every other line, and the file's original line endings are
    preserved (read/write with newline="" so a CRLF index round-trips
    untranslated, matching the plans/backlog reconcilers' destructive-write
    discipline). Anomalies are never healed and the counter never moves
    backwards.

    Returns {"written": bool, "from": "LL-NNN" | None, "to": "LL-NNN" | None}.
    (The sibling reconcilers return a row count; a single-field counter has no
    meaningful count, so the before/after values are returned instead.)

    Shape-aware: when the on-disk index is a legacy Master Table, the
    forward-only counter heal above is unchanged. When the index is a
    generated file, the counter line is written by the generator on its next
    run, so this function edits nothing and instead returns the regenerate
    command as the generic condition — never a plan schedule.
    """
    index_path = config.get("_lessons_index")
    if index_path is None or not index_path.exists():
        return {"written": False, "from": None, "to": None}

    with open(index_path, "r", encoding="utf-8", newline="") as fh:
        content = fh.read()

    if detect_index_shape(content) == "generated":
        return {
            "written": False,
            "from": None,
            "to": None,
            "regenerate_command": (
                "the index is generated; nothing to edit here — run "
                "generate_lessons_index.py --config <config> --write to refresh it"
            ),
        }

    expected = compute_next_id(config)["next"]
    match = COUNTER_RE.search(content)
    if match is None:
        return {"written": False, "from": None, "to": None}

    stated = int(match.group(2))
    if stated >= expected:
        return {"written": False, "from": format_id(stated), "to": format_id(stated)}

    # One anchored edit pinned at the counter line's offset. The helper
    # re-reads the file and refuses, writing nothing, when a concurrent
    # writer moved the counter between the read above and the write.
    apply_anchored_edits(
        [AnchoredEdit(index_path, match.group(0), match.group(1) + format_id(expected), at=match.start())]
    )

    return {"written": True, "from": format_id(stated), "to": format_id(expected)}


_MOVED_ONLY = "every file moved, and the index may be stale; run generate_lessons_index.py --write"


class RenumberRefused(Exception):
    """A renumber was refused before any file changed. `main()` exits 2."""


# The frontmatter block, the `id:` line inside it, and the first H1 after it.
_FRONTMATTER_RE = re.compile(r"\A---[ \t]*\r?\n(.*?)^---[ \t]*\r?$", re.DOTALL | re.MULTILINE)
_FRONTMATTER_ID_RE = re.compile(r"^(id:[ \t]*)LL-(\d+)", re.MULTILINE)
_FIRST_H1_RE = re.compile(r"^# [^\r\n]*", re.MULTILINE)
_H1_ID_RE = re.compile(r"# LL-(\d+)")


def _parse_lesson_id(text: str) -> int:
    match = re.fullmatch(r"(?:LL-)?(\d+)", text.strip())
    if match is None:
        raise RenumberRefused(f"{text!r} is not a lesson id (write LL-NNN or NNN)")
    return int(match.group(1))


def _lesson_id_fields(text: str) -> tuple[re.Match | None, re.Match | None, int | None]:
    """Locate the frontmatter `id:` match, the H1 id match and the H1's offset."""
    frontmatter = _FRONTMATTER_RE.match(text)
    if frontmatter is None:
        return None, None, None
    id_match = _FRONTMATTER_ID_RE.search(text, frontmatter.start(1), frontmatter.end(1))
    h1 = _FIRST_H1_RE.search(text, frontmatter.end())
    if h1 is None:
        return id_match, None, None
    return id_match, _H1_ID_RE.match(h1.group(0)), h1.start()


def _plan_folder_move(lessons_dir: Path, lesson: Lesson, old: int, new: int) -> Rename | None:
    """The move of the scripts folder of `lesson`, or None when no folder moves.

    Every refusal that concerns the folder or the `scripts:` entries is here, so it runs
    before the first write. When the folder exists, every other lesson file must be readable,
    so only claimants that were read decide who owns the folder. Only reads.
    """
    old_id, new_id = format_id(old), format_id(new)
    folder = lessons_dir / SCRIPTS_DIR / old_id
    target = lessons_dir / SCRIPTS_DIR / new_id
    name = lesson.path.name
    if _on_disk(target):
        raise RenumberRefused(f"{target} already exists; move or remove it first")
    present = _on_disk(folder)
    entries = [entry for entry in lesson.entries if _points_into(entry, old_id)]
    if lesson.problem is not None and (present or entries or _may_list_scripts(lesson.path)):
        raise RenumberRefused(f"{name} cannot be read ({lesson.problem}), so its {LIST_KEY} list cannot follow the new id")
    foreign = [entry for entry in entries if _own_name(entry, old_id) is None]
    if foreign:
        raise RenumberRefused(
            f"{name} lists {', '.join(foreign)}, which is not a {SCRIPTS_DIR}/{old_id}/{{name}} path; correct the entry first"
        )
    if not present and not entries:
        return None
    problem = location_problem(lessons_dir, folder)
    if problem:
        raise RenumberRefused(problem)
    if not present:
        return None

    others = _other_lessons(_claimants(lessons_dir), lesson.path)
    problem = _others_problem(others, old, "correct that lesson first")
    if problem:
        raise RenumberRefused(problem)
    rivals = [other for number, other in others if number == old]
    if not rivals:
        return Rename(folder, target)
    listing = [rival for rival in rivals if any(_points_into(entry, old_id) for entry in rival.entries)]
    if entries and not listing:
        return Rename(folder, target)
    if len(listing) == 1 and not entries:
        return None  # the folder belongs to the claimant that keeps the old id
    names = ", ".join(f"{path.parent.name}/{path.name}" for path in [lesson.path, *(rival.path for rival in rivals)])
    who = "more than one of them lists" if listing else "none of them lists"
    raise RenumberRefused(f"several files claim {old_id} ({names}), and {who} files of {folder}; resolve that first")


def _plan_entry_edits(lesson: Lesson, old: int, new: int) -> tuple[list[AnchoredEdit], list[str]]:
    """The pinned edits that give each own `scripts:` entry of `lesson` the new id, and the
    entries as they read afterwards. An edit covers the id only, so the quotes, the
    comments and the line endings stay."""
    found = lesson.listing
    if found is None:
        return [], []
    old_id, new_id = format_id(old), format_id(new)
    starts = [0]
    for line in lesson.text.split("\n"):
        starts.append(starts[-1] + len(line) + 1)

    edits, after = [], []
    id_at = len(SCRIPTS_DIR) + 1  # where the id starts in an own entry
    id_end = id_at + len(old_id)
    for index, column, raw, entry in found.items:
        if _own_name(entry, old_id) is None:
            after.append(entry)
            continue
        quote = 1 if raw[0] in "'\"" else 0
        written = raw[quote + id_at : quote + id_end]
        if written != entry[id_at:id_end]:
            raise RenumberRefused(f"{lesson.path.name}: the entry {raw} is written with an escape; write it plain first")
        edits.append(AnchoredEdit(lesson.path, written, new_id, at=starts[index] + column + quote + id_at))
        after.append(entry[:id_at] + new_id + entry[id_end:])
    return edits, after


def _plan_lesson_renumber(lesson: Lesson, old: int, new: int) -> tuple[list[AnchoredEdit], int, Rename, Callable]:
    """Plan the edits, the number of rewritten `scripts:` entries, the rename and the
    invariant that move one lesson file."""
    path = lesson.path
    # Raw text: the pinned offsets below must match the bytes the helper reads.
    text = lesson.text if lesson.problem is None else read_text_preserving_newlines(path)
    id_match, h1_match, h1_start = _lesson_id_fields(text)
    if id_match is None or int(id_match.group(2)) != old:
        raise RenumberRefused(f"{path.name}: frontmatter has no `id: LL-{old:03d}` line")
    if h1_match is None or h1_start is None or int(h1_match.group(1)) != old:
        raise RenumberRefused(f"{path.name}: the first H1 does not start `# LL-{old:03d}`")
    new_name = LESSON_FILE_RE.sub(format_id(new), path.name, count=1)
    entry_edits, entries_after = _plan_entry_edits(lesson, old, new)
    edits = [
        AnchoredEdit(
            path,
            id_match.group(0),
            id_match.group(1) + format_id(new),
            at=id_match.start(),
            expect_pre=lambda now: now == text,
        ),
        AnchoredEdit(path, h1_match.group(0), "# " + format_id(new), at=h1_start),
        *entry_edits,
    ]

    def invariant(planned: dict) -> str | None:
        after_id, after_h1, _ = _lesson_id_fields(planned[path])
        filename = LESSON_FILE_RE.match(new_name)
        numbers = {
            "id:": int(after_id.group(2)) if after_id else None,
            "H1": int(after_h1.group(1)) if after_h1 else None,
            "filename": int(filename.group(1)) if filename else None,
        }
        wrong = [field for field, number in numbers.items() if number != new]
        if wrong:
            return f"{path.name}: {', '.join(wrong)} would not equal {format_id(new)}"
        if entry_edits:
            after = parse_lesson(path.with_name(new_name), planned[path])
            if after.problem is not None or list(after.entries) != entries_after:
                return f"{path.name}: its {LIST_KEY} entries would not read back"
        return None

    return edits, len(entry_edits), Rename(path, path.with_name(new_name)), invariant


def _failed_write_report(path: Path, before: bytes, renames: list[Rename], exc: BaseException) -> str:
    """What the disk holds after a renumber that failed or was interrupted."""
    reason = str(exc) or type(exc).__name__
    left = not_undone(exc)
    if not left and all(_on_disk(rename.dst) and not _on_disk(rename.src) for rename in renames):
        return f"the renumber stopped ({reason}) after its last move: {_MOVED_ONLY}"
    if not left:
        left = [f"{rename.dst} did not go back to {rename.src}" for rename in renames if not _on_disk(rename.src)]
    if not left:
        try:
            restored = path.read_bytes() == before
        except OSError:
            restored = False
        if not restored:
            left.append(f"{path} does not hold its first text")
    if left:
        return f"the renumber failed ({reason}) and was not fully undone: {'; '.join(left)}"
    return f"the renumber failed and every file is back as it was: {reason}"


def _say_state(text: str) -> None:
    """Name the state of the disk on stderr before an interrupt is raised again."""
    with contextlib.suppress(OSError, ValueError):
        print(f"Error: {text}", file=sys.stderr, flush=True)


def renumber(config: dict, old: int, new: int, file_name: str | None = None) -> list[str]:
    """Move one lesson from id `old` to id `new` as one verified transaction.

    Refuses, writing nothing, when the index is a legacy Master Table, when
    `new` is below the next free id or already claimed, when `old` matches
    no file, or when several files claim `old` and `file_name` does not pick
    one. Refuses too when the lesson's scripts folder or its `scripts:`
    entries cannot move with it: see `_plan_folder_move`. Rewrites the
    frontmatter `id:`, the H1, the filename and each `scripts:` entry of the
    lesson's folder, moves that folder, then regenerates the index. Returns
    the moved-location lines followed by the prose-mention rows that still
    name the old id. Raises `RuntimeError` when a write failed, and says there
    whether every file is back. An interrupt prints that on stderr and is raised again.
    """
    lessons_dir = config.get("_lessons_dir")
    index_path = config.get("_lessons_index")
    if lessons_dir is None or index_path is None:
        raise RenumberRefused("config.yaml declares no project.lessons_dir")
    content = index_path.read_text(encoding="utf-8") if index_path.exists() else ""
    if detect_index_shape(content) == "legacy":
        raise RenumberRefused("the lessons index is a legacy Master Table; run /planwise upgrade first")
    floor = compute_next_id(config, include_siblings=True)["next"]
    if new < floor:
        source = "" if compute_next_id(config)["next"] == floor else " (a linked worktree holds a higher id)"
        raise RenumberRefused(f"{format_id(new)} is below the next free id {format_id(floor)}{source}; an id never moves backward")
    known = collect_all_known_ids(config)
    if new in known["disk"] or new in known["index"] or new in known["legacy"]:
        raise RenumberRefused(f"{format_id(new)} is already claimed by a file or an index row")

    archive_dir = lessons_dir / "Archive"
    claimants = [path for number, path in lesson_files(lessons_dir, archive_dir) if number == old]
    if not claimants:
        raise RenumberRefused(f"no lesson file claims {format_id(old)}")
    if file_name is not None:
        claimants = [path for path in claimants if path.name == file_name]
        if not claimants:
            raise RenumberRefused(f"no file named {file_name} claims {format_id(old)}")
    elif len(claimants) > 1:
        names = ", ".join(path.name for path in claimants)
        raise RenumberRefused(f"{len(claimants)} files claim {format_id(old)}: {names}. Name one with --file")

    chosen = claimants[0]
    lesson = read_lesson(chosen)
    try:
        folder_move = _plan_folder_move(lessons_dir, lesson, old, new)
        before = chosen.read_bytes()
    except OSError as exc:
        raise RenumberRefused(f"the scripts folder of {format_id(old)} cannot be checked ({exc})") from exc
    edits, entry_count, rename, invariant = _plan_lesson_renumber(lesson, old, new)
    # The folder goes first: it is the move that an open file or a shell can block.
    renames = [folder_move, rename] if folder_move else [rename]
    try:
        apply_anchored_edits(edits, renames, invariant)
    except AnchoredWriteError as exc:
        raise RenumberRefused(str(exc)) from exc
    except OSError as exc:
        raise RuntimeError(_failed_write_report(chosen, before, renames, exc)) from exc
    except BaseException as exc:
        _say_state(_failed_write_report(chosen, before, renames, exc))
        raise

    moved = [
        f"{rename.dst}: id: {format_id(old)} -> {format_id(new)}",
        f"{rename.dst}: H1 {format_id(old)} -> {format_id(new)}",
        f"{rename.src.name} -> {rename.dst.name}: filename",
    ]
    if folder_move:
        moved.append(f"{SCRIPTS_DIR}/{folder_move.src.name} -> {SCRIPTS_DIR}/{folder_move.dst.name}: scripts folder")
    if entry_count:
        moved.append(f"{rename.dst}: {entry_count} {LIST_KEY} entries {format_id(old)} -> {format_id(new)}")
    try:
        code = regenerate_index("generate_lessons_index.py", config)
    except BaseException as exc:
        _say_state(f"the renumber stopped ({str(exc) or type(exc).__name__}): {_MOVED_ONLY}")
        raise
    if code != 0:
        raise RuntimeError(f"the files moved, but generate_lessons_index.py --write exited {code}")
    mentions = prose_mentions(config["_planwise_root"], format_id(old))
    if mentions:
        moved.append(f"Prose still naming {format_id(old)} (left unchanged):")
        moved.extend(f"  {row}" for row in mentions)
    return moved


def _format_report(result: dict) -> str:
    """Render a human-readable drift + anomaly report."""
    drifts = result["drifts"]
    anomalies = result["anomalies"]
    lines = []

    if not drifts and not anomalies:
        return (
            "No counter drift detected. The lessons index 'Next available ID' "
            f"matches the highest lesson ID on disk and in the master table "
            f"({result['next_id']})."
        )

    if drifts:
        lines.append("Counter drift detected (lessons index 'Next available ID' is stale):")
        for d in drifts:
            lines.append(f"  - stated {d['stated']} — expected {d['expected']}: {d['reason']}")
    else:
        lines.append("No counter drift detected.")

    if anomalies:
        lines.append("")
        lines.append(f"Anomalies ({len(anomalies)}):")
        for a in anomalies:
            label = a["id"] or "index"
            suffix = f" [{a['file']}]" if a.get("file") else ""
            lines.append(f"  - {label}{suffix} — {a['reason']}")

    return "\n".join(lines)


def _write_json(result: dict) -> str:
    """Write the detect result to a JSON temp file and return its path."""
    tmp_dir = tempfile.mkdtemp(prefix="reconcile-lessons-")
    json_path = os.path.join(tmp_dir, "drift.json")
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2)
    return json_path


def main():
    parser = argparse.ArgumentParser(
        description="Detect and reconcile lessons-index 'Next available ID' counter drift."
    )
    parser.add_argument("--config", type=str, default=None, help="Path to config.yaml; overrides default config search.")
    parser.add_argument("--write", action="store_true", help="Bump a stale counter (re-reads the index immediately before writing).")
    parser.add_argument("--json", action="store_true", help="Additionally write a JSON temp file and print its path.")
    parser.add_argument("--next-id", action="store_true", help="Print the true next lesson ID (computed from the union of all sources, NOT read from the counter line) and exit.")

    parser.add_argument("--renumber", nargs=2, metavar=("OLD", "NEW"), default=None, help="Move lesson OLD to the free id NEW (NEW must be at or above the next id): frontmatter id, H1, filename, scripts folder and scripts: entries in one verified transaction, then regenerate the index.")
    parser.add_argument("--file", type=str, default=None, help="With --renumber: the filename to move when several files claim OLD.")

    args = parser.parse_args()

    if args.renumber and (args.write or args.next_id):
        parser.error("--renumber cannot be combined with --write or --next-id")
    if args.file and not args.renumber:
        parser.error("--file is only valid with --renumber")

    config = load_config(Path(__file__))
    lessons_dir = config.get("_lessons_dir")
    index_path = config.get("_lessons_index")

    if lessons_dir is None or index_path is None:
        print(
            "Error: config.yaml declares no project.lessons_dir — nothing to reconcile.",
            file=sys.stderr,
        )
        sys.exit(1)

    if not index_path.exists():
        print(f"Error: Lessons index not found at {index_path}", file=sys.stderr)
        sys.exit(1)

    if args.renumber:
        try:
            old, new = (_parse_lesson_id(value) for value in args.renumber)
            for line in renumber(config, old, new, args.file):
                print(line)
        except RenumberRefused as exc:
            print(f"Refused: {exc}. Nothing was written.", file=sys.stderr)
            sys.exit(2)
        except RuntimeError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            sys.exit(1)
        return

    if args.next_id:
        print(compute_next_id(config, include_siblings=True)["next_id"])
        return

    if args.write:
        try:
            outcome = reconcile(config)
        except AnchoredWriteError as exc:
            print(f"Error: the counter write was refused and nothing was written: {exc}", file=sys.stderr)
            sys.exit(1)
        if outcome["written"]:
            print(f"Reconciled the counter: {outcome['from']} → {outcome['to']}.")
        elif outcome.get("regenerate_command"):
            print(outcome["regenerate_command"])
        else:
            print("Nothing to reconcile — the counter is not behind.")
        if args.json:
            print(f"JSON: {_write_json(detect_drift(config))}")
        return

    result = detect_drift(config)
    print(_format_report(result))

    if args.json:
        print(f"JSON: {_write_json(result)}")


if __name__ == "__main__":
    main()
