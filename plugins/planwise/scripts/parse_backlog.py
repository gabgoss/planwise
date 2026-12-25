#!/usr/bin/env python3
"""Parse the backlog index markdown and output filtered items."""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path

# Fix Windows cp1252 stdout encoding
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")

# Import shared config loader
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__
from backlog_index_scan import _strip_inline_comment
from backlog_index_schema import _shard_id_range
from config_loader import load_config
from constants import (
    AWAITING_CHECK_REASON,
    CLOSED_STATUSES,
    HOLD_STATUSES,
    IN_A_CYCLE,
    NOT_IN_INDEX_REASON,
    PLANNING_REASON,
    PLANNING_STATUS,
    UNREADABLE_BODY_REASON,
)
from frontmatter_parser import parse_frontmatter_map, split_frontmatter_block
from generate_backlog_index import (
    GeneratorError,
    _index_naming,
    _iter_item_files,
    _read_frontmatter_map,
    _strip_quotes,
    is_generated_index_file,
)
from item_frontmatter import read_item_frontmatter, strip_comment_lines
from item_shape import compute_item_shape
from markdown_parser import (
    id_number,
    normalize_id,
    parse_markdown_table,
)
from migrate_backlog_support import dependency_cell_parts
from worktree_scan import sibling_dirs

# The heading a hand-authored legacy index carries above its table.
# generate_backlog_index.py's hub/overflow-leaf/Archive-shard output never
# emits this heading -- its table starts at the file's own first
# `| ID | ... |` row. `with_section_heading` (defined below -- public, no
# leading underscore) splices it onto content that lacks it, so
# `parse_markdown_table`'s existing header/separator/stop-condition walk
# handles both shapes without a second table-walking path.
# `score_backlog.py` imports `with_section_heading` directly to apply the
# same splice to its own reader/writer, rather than re-deriving the
# pattern. This constant itself keeps its leading underscore -- it is
# imported nowhere else.
_BACKLOG_SECTION_HEADER = "## Backlog Items"


def with_section_heading(content: str) -> str:
    """Prepend `_BACKLOG_SECTION_HEADER` when `content` doesn't carry it.

    A hand-authored index already has it; a generated hub, overflow leaf,
    or Archive shard never does.
    """
    if _BACKLOG_SECTION_HEADER in content:
        return content
    return f"{_BACKLOG_SECTION_HEADER}\n\n{content}"


def _parse_row_blocks_cell(raw: str) -> list[str]:
    """Parse a 9-column generated row's Blocks cell into a list of id
    strings, exactly as rendered.

    Mirrors ``generate_backlog_index._render_blocks_cell``'s own format --
    the only shape this cell is ever written in: ``""`` for no blocks, or
    ``"[007, 009]"`` for one or more. Ids are returned exactly as rendered
    (zero-padded, un-normalized); ``build_blocked_by_map`` normalizes at
    consumption, matching ``_dependency_row_processor``'s own zero-padded-on-
    parse / normalized-on-read convention.
    """
    text = raw.strip()
    if not text or text == "[]":
        return []
    inner = text.strip("[]")
    return [part.strip() for part in inner.split(",") if part.strip()]


def _backlog_row_processor(cells: list[str], line_number: int, header_info: dict) -> dict | None:
    """Process a backlog table row into an item dict.

    Score and Files are read position-RELATIVE to the row's own width
    (``cells[-2]`` / ``cells[-1]``), matching score_backlog.py's existing
    convention and generate_backlog_index.py's own asserted contract
    (``COL_SCORE == COLUMN_COUNT - 2``, ``COL_FILE == COLUMN_COUNT - 1``) --
    a 7- or 9-column row resolves correctly with no per-width branch. The
    leading four columns (ID, Title, Priority, Status) stay at their
    absolute positions 0-3: update_backlog.py:41 pins Status at index 3
    across every shape, so a relative read there would disagree with the
    one writer that already exists.

    A 6-column row -- the oldest legacy shape -- carries no Score column
    at all; ``cells[-2]`` on a 6-cell row would misread the Abbrev cell as
    Score, so that width keeps its own branch: Score is absent (0) and
    Files is still the last cell.

    A 9-column generated row also carries a Blocks cell at ``cells[-3]``
    (``generate_backlog_index.COL_BLOCKS == COLUMN_COUNT - 3``), parsed into
    ``item["blocks"]`` via ``_parse_row_blocks_cell``. Neither legacy width
    (6 or 7 columns) has a Blocks cell at all, so both keep ``blocks: []``.
    """
    if len(cells) < 6:
        return None

    if len(cells) >= 7:
        try:
            score = int(cells[-2]) if cells[-2] else 0
        except ValueError:
            score = 0
    else:
        score = 0
    files_raw = cells[-1]
    blocks = _parse_row_blocks_cell(cells[-3]) if len(cells) >= 9 else []

    file_links = re.findall(r"\[(\d+)\]\(([^)]+)\)", files_raw)
    files = [{"label": label, "path": path} for label, path in file_links]

    return {
        "id": cells[0],
        "feature": cells[1],
        "priority": cells[2],
        "status": cells[3],
        "abbrev": cells[4],
        "score": score,
        "files": files,
        "blocks": blocks,
    }


def parse_backlog_table(content: str) -> list[dict]:
    """Parse the Backlog Items markdown table into a list of dicts.

    Accepts both on-disk shapes without special-casing either: a
    hand-authored legacy index (6- or 7-column rows under an explicit
    "## Backlog Items" heading), and a generate_backlog_index.py-produced
    hub, hub overflow leaf, or Archive shard (9-column rows with no
    section heading at all). ``with_section_heading`` normalizes the
    second shape onto the first before the shared table walker runs.
    ``with_section_heading`` is public because ``score_backlog.py`` imports
    it directly rather than re-deriving the splice.

    A row whose cell count differs from the header's now aborts the parse
    outright (``strict=True``) instead of being warned about and silently
    dropped -- two rows in this repo stayed wrong for months under the old
    warn-and-skip behavior, invisible to every prioritisation pass. The
    parsed-row count is then asserted against the table's own row count as
    a second, independent check: this should be unreachable once
    ``strict``'s cell-count gate is doing its job, and exists only to
    catch a bug in the row processor itself (e.g. a header so malformed
    its own cell count reads as too low), not a malformed data row.
    """
    stats: dict = {}
    items = parse_markdown_table(
        with_section_heading(content),
        _BACKLOG_SECTION_HEADER,
        _backlog_row_processor,
        stats=stats,
        strict=True,
    )
    if len(items) != stats["rows_present"]:
        print(
            f"Error: parsed {len(items)} row(s) but {stats['rows_present']} "
            f"were present in the '{_BACKLOG_SECTION_HEADER}' table -- a row "
            f"was silently dropped despite strict parsing. This indicates a "
            f"bug in the row processor, not a malformed row (those now abort "
            f"directly).",
            file=sys.stderr,
        )
        sys.exit(1)
    return items


def _dependency_id(prefix: str | None, digits: str) -> str:
    """Render one ``dependency_cell_parts`` id pair as ``PREFIX-NNN`` or ``NNN``."""
    return f"{prefix}-{digits}" if prefix else digits


def _dependency_row_processor(cells: list[str], line_number: int, header_info: dict) -> dict | None:
    """Process a dependency table row into a dep dict.

    The Blocks cell is read with ``migrate_backlog_support.dependency_cell_parts``,
    the same grammar the migrator applies: ids (each with an optional ``PREFIX-``)
    separated by whitespace, ``,`` or ``;``, then at most one trailing
    parenthetical note. Every id is enforced and zero-padded to three digits
    (``build_blocked_by_map`` normalizes at consumption). The note is dropped, so
    a comma inside it cannot mint an id. A dash, ``none`` or an empty cell is a
    deliberate empty cell: no edge and no warning. A cell that does not fit the
    grammar enforces nothing, and a ``Warning:`` line on stderr names the table
    line and the cell, because a silently inert row lets a blocked item through.

    The ID cell must name exactly one item. When it does not, the row keeps the
    blocker text as written (zero-padded) and a warning prints, so a row that
    blocks today is never dropped by this check.
    """
    if len(cells) < 2:
        return None

    blocker_parts = dependency_cell_parts(cells[0])
    if blocker_parts is not None and len(blocker_parts[0]) == 1:
        blocker_id = _dependency_id(*blocker_parts[0][0])
    else:
        blocker_id = cells[0].zfill(3)
        print(
            f"Warning: Dependencies table line {line_number + 1}: ID cell "
            f"'{cells[0]}' does not name exactly one item id -- using it as written.",
            file=sys.stderr,
        )

    blocked_parts = dependency_cell_parts(cells[1])
    if blocked_parts is None:
        blocked_ids: list[str] = []
        print(
            f"Warning: Dependencies table line {line_number + 1}: Blocks cell "
            f"'{cells[1]}' is not a list of item ids with an optional trailing "
            f"(note) -- enforcing no dependency from it.",
            file=sys.stderr,
        )
    else:
        blocked_ids = [_dependency_id(prefix, digits) for prefix, digits in blocked_parts[0]]
    return {
        "blocker_id": blocker_id,
        "blocked_ids": blocked_ids,
    }


def parse_dependencies_table(content: str) -> list[dict]:
    """Parse the Dependencies table from the index.

    Returns list of dicts with keys: blocker_id, blocked_ids (list of str).
    ``blocked_ids`` holds the ids the row's Blocks cell names, parsed by
    ``_dependency_row_processor``; a cell that does not parse yields an empty
    list and a stderr warning, never a guessed id.
    Only parses hard blockers -- stops at "Soft dependencies" or next section.
    Read-if-present: a generated hub never carries a ``## Dependencies``
    section, so ``require_section=False`` returns an empty list rather than
    erroring, and ``build_blocked_by_map`` unions whatever this returns with
    the row-level Blocks column instead of depending on it existing.
    """
    return parse_markdown_table(
        content, "## Dependencies", _dependency_row_processor,
        stop_before="**Soft dependencies", require_section=False,
    )


# --------------------------------------------------------------------------
# Hub + overflow-leaf + Archive-shard resolution.
#
# A generate_backlog_index.py corpus is never one file: open items live in
# the hub `00-Index-Backlog.md` and, once the hub exceeds its token budget,
# in hub overflow leaves beside it; closed items live in Archive shards.
# `is_generated_index_file` is the generator's own test of a generated
# filename, and `_shard_id_range` is the inverse of its shard namer, so the
# reader and the generator cannot drift on what a filename means.
#
# PINNED: a row's File cell (`item["files"][*]["path"]`) is ALWAYS relative
# to `backlog_dir`, regardless of which of these files the row was read
# from -- including a row read out of an Archive shard, whose own file
# lives one directory deeper (`backlog_dir/Archive/...`). Resolve every
# File cell as `backlog_dir / path`, never relative to the shard/leaf file
# that yielded the row. See `references/backlog-schema.md`'s File-column
# note for the accepted cost this pins (a human clicking the link from
# inside a shard lands one directory too deep).
# --------------------------------------------------------------------------


def _enumerate_generated_files(directory: Path, naming) -> list[Path]:
    """Every on-disk file under `directory` that `is_generated_index_file`
    recognizes under `naming` -- the hub plus its overflow leaves when
    `directory` is `backlog_dir`, or every Archive shard when `directory`
    is `archive_dir`. A hand-authored legacy index also matches (its name
    equals `naming.hub_name` by construction), so this enumerates a
    single-file legacy corpus unchanged. Sorted for a deterministic read
    order.
    """
    if not directory.is_dir():
        return []
    return sorted(
        path for path in directory.iterdir()
        if path.is_file() and is_generated_index_file(path.name, naming)
    )


def _read_backlog_items(path: Path) -> list[dict]:
    """Parse one file's Backlog Items table -- hub, leaf, shard, or a
    hand-authored legacy index. Returns [] for a file that no longer
    exists rather than raising, since callers enumerate a directory
    listing that can race a concurrent write.
    """
    try:
        content = path.read_text(encoding="utf-8")
    except OSError:
        return []
    return parse_backlog_table(content)


def collect_all_known_ids(config: dict) -> list[str]:
    """Every id visible anywhere: the hub, every hub overflow leaf, and
    every Archive shard. `--next-id` unions across all three (Execution
    Step 5) -- a hub-only max would reissue an id that already exists in a
    shard, the collision this whole resolution exists to prevent.

    The union also covers the same backlog and Archive folders of every
    other linked git worktree of the repository (`worktree_scan.sibling_dirs`),
    so two worktrees do not allocate the same id. Only local worktree
    folders are read. A remote branch or a fetched ref is never read.
    """
    naming = _index_naming(config["_index_path"])
    ids: list[str] = []
    for path in _enumerate_generated_files(config["_backlog_dir"], naming):
        ids.extend(item["id"] for item in _read_backlog_items(path))
    for path in _enumerate_generated_files(config["_archive_dir"], naming):
        ids.extend(item["id"] for item in _read_backlog_items(path))
    sibling_folders = sibling_dirs(config["_backlog_dir"]) + sibling_dirs(config["_archive_dir"])
    for folder in sibling_folders:
        for path in _enumerate_generated_files(folder, naming):
            ids.extend(item["id"] for item in _read_backlog_items(path))
    return ids


def iter_disk_item_ids(backlog_dir: Path, archive_dir: Path, index_path: Path):
    """Yield (path, item_id, from_name) for every on-disk item file.

    The one id reading the allocator and the duplicate guard share, so the two
    can never drift. The frontmatter id wins. When the frontmatter cannot be
    read, or carries no id, `from_name` is True and the id comes from a file
    name matching `_ITEM_FILE_RE`. A frontmatter id with no number, such as an
    unfilled `NNN`, also yields to a matching file name. `item_id` is None when
    neither source gives an id. Reads through the generator's own item-file
    iterator, so a "00-" file and a generated index file are never counted as
    items.

    For counting ids only. A caller that modifies a file must not use the
    file-name fallback to pick it.
    """
    for path in _iter_item_files(backlog_dir, archive_dir, index_path):
        yield (path, *_read_item_id(path))


def _read_item_id(path: Path) -> tuple[str | None, bool]:
    """Return (item_id, from_name) for one item file, as `iter_disk_item_ids` reads it."""
    try:
        item_id = frontmatter_item_id(_read_frontmatter_map(path))
    except (GeneratorError, OSError, UnicodeDecodeError):
        item_id = None
    match = _ITEM_FILE_RE.match(path.name)
    if item_id and (id_number(item_id) is not None or not match):
        return item_id, False
    return normalize_id(match.group(2)) if match else None, True


def collect_disk_item_ids(config: dict) -> list[str]:
    """Every id an on-disk item file holds, in `Backlog/` and `Archive/`.

    `collect_all_known_ids` reads only generated index files, and those change
    only when `generate_backlog_index.py --write` runs. An item file filed
    between two index writes has no row anywhere, so the index read alone
    prints its id again. `iter_disk_item_ids` says where each id comes from.
    Prints one stderr warning per file with no readable frontmatter id.
    """
    ids: list[str] = []
    for path, item_id, from_name in iter_disk_item_ids(
        config["_backlog_dir"], config["_archive_dir"], config["_index_path"]
    ):
        if from_name:
            _warn_unreadable_id(path, item_id)
        if item_id:
            ids.append(item_id)
    return ids


def _warn_unreadable_id(path: Path, item_id: str | None) -> None:
    """Name on stderr an item file whose id could not come from its frontmatter."""
    outcome = (
        f"counted id {item_id} from its file name."
        if item_id
        else "no id could be taken from its file name, so the next id may repeat its id."
    )
    print(f"WARNING: no readable frontmatter id in {path}; {outcome}", file=sys.stderr)


def sibling_item_ids(backlog_dir: Path, archive_dir: Path, index_path: Path) -> dict[str, str]:
    """Map each id held by an item file that only another linked worktree has
    to the path of one such file.

    An item filed in another worktree has no row there until that worktree
    regenerates its index, so `collect_all_known_ids` cannot see it yet. Only
    a file name that this worktree's folders do not hold is opened. The local
    copy of a shared name is already counted, and opening every sibling file
    would hold the creation lock past its timeout on a large backlog. The
    folders are listed directly for the same reason: resolving each path, as
    `_iter_item_files` does, costs more than the rest of the scan. A folder
    that cannot be listed is named on stderr and skipped, and so is a file with
    no readable frontmatter id, as in this worktree.
    """
    folders = sibling_dirs(backlog_dir) + sibling_dirs(archive_dir)
    if not folders:
        return {}
    naming = _index_naming(index_path)
    local_names = {
        path.name for folder in (backlog_dir, archive_dir) for path in folder.glob("*.md")
    }
    found: dict[str, str] = {}
    for folder in folders:
        try:
            # `iterdir`, not `glob`: `glob` swallows a listing error.
            listed = sorted(path for path in folder.iterdir() if fnmatch(path.name, "*.md"))
        except OSError as exc:
            print(
                f"WARNING: could not read all item files in linked worktree folder {folder}: {exc}",
                file=sys.stderr,
            )
            continue
        for path in listed:
            name = path.name
            if name in local_names or name.startswith("00-"):
                continue
            if is_generated_index_file(name, naming):
                continue
            item_id, from_name = _read_item_id(path)
            if from_name:
                _warn_unreadable_id(path, item_id)
            if item_id:
                found.setdefault(item_id, str(path))
    return found


def frontmatter_item_id(fm_map: dict) -> str | None:
    """Return an item file's frontmatter id, normalized, or None.

    The one reading the allocator and the duplicate guard share, so the two
    can never drift: strip the raw value, drop an inline YAML comment the way
    the index generator does, drop the enclosing quotes, then `normalize_id`.
    `id: 047  # split from 012` reads as 047. Returns None when the id is
    absent or empty.
    """
    raw = fm_map.get("id")
    if raw is None:
        return None
    text = _strip_quotes(_strip_inline_comment(str(raw).strip()).strip())
    return normalize_id(text) or None


def warn_if_no_numeric_id(all_ids: list[str]) -> None:
    """Warn on stderr when ids were collected but none carries a number.

    `next_free_id` then allocates 001, which is right for an empty backlog
    and suspicious for a non-empty one whose id column has another format.
    """
    if all_ids and all(id_number(i) is None for i in all_ids):
        print(
            f"WARNING: {len(set(all_ids))} row(s) parsed but none carried a numeric ID; "
            f"allocating 001. Check the index's ID column format.",
            file=sys.stderr,
        )


def next_free_id(config: dict) -> tuple[int, list[str]]:
    """Return the next free id as an int, with the union of index ids and
    item-file ids it was derived from, other linked worktrees included. The
    next id is the highest numeric component plus one, or 1 when no id carries
    a number.
    """
    all_ids = collect_all_known_ids(config) + collect_disk_item_ids(config)
    all_ids += sibling_item_ids(
        config["_backlog_dir"], config["_archive_dir"], config["_index_path"]
    )
    numbers = [n for n in (id_number(i) for i in all_ids) if n is not None]
    return max(numbers, default=0) + 1, all_ids


def resolve_closed_item_shard(item_id: str, config: dict) -> Path | None:
    """Locate the Archive shard file holding a closed item's row, or None.

    The generator names a shard by the lowest and highest id of its own
    rows, and one century can split into several shards. So this reads the
    range out of each Archive filename, and never builds a name. A leftover
    shard from a merge can cover the same ids as a current one, so a file
    counts only when it holds the id's row.
    """
    numeric_id = id_number(item_id)
    if numeric_id is None:
        return None

    wanted = normalize_id(item_id)
    naming = _index_naming(config["_index_path"])
    for path in _enumerate_generated_files(config["_archive_dir"], naming):
        span = _shard_id_range(naming, path.name)
        if not span or not span[0] <= numeric_id <= span[1]:
            continue
        if any(normalize_id(row["id"]) == wanted for row in _read_backlog_items(path)):
            return path
    return None


def collect_archived_closed_ids(config: dict) -> frozenset[str]:
    """Normalized ids of every COMPLETE/CLOSED row in an Archive shard.

    `build_blocked_by_map` receives hub-family items only, so a closed
    blocker that has moved to an Archive shard is invisible to its status
    lookup. This set supplies the missing fact. Only a shard row whose
    status is closed counts, so an id found nowhere stays unknown.
    """
    naming = _index_naming(config["_index_path"])
    closed: set[str] = set()
    for path in _enumerate_generated_files(config["_archive_dir"], naming):
        for item in _read_backlog_items(path):
            if item["status"] in CLOSED_STATUSES:
                closed.add(normalize_id(item["id"]))
    return frozenset(closed)


def build_blocked_by_map(
    dependencies: list[dict],
    items: list[dict],
    archived_closed_ids: frozenset[str] = frozenset(),
) -> dict[str, list[str]]:
    """Build reverse dependency map: blocked_item_id -> [open blocker IDs].

    Unions two edge sources: the hand-authored ``## Dependencies`` table
    (``dependencies``), read-if-present via ``parse_dependencies_table``,
    and each item's own 9-column row-level Blocks cell (``item["blocks"]``,
    from ``_backlog_row_processor``). The generator never writes a
    ``## Dependencies`` section, so a generated corpus (no such section;
    ``dependencies`` is
    empty) blocks from the Blocks column alone, exactly as before this
    union was restored. A consumer upgraded from an older release but not
    yet migrated carries a 6/7-column legacy index with no Blocks column at
    all -- its only edges live in ``## Dependencies``, and without this
    union ``--show-blocked`` would report nothing and every blocked item
    would silently become routable. Both sources share the same
    open-blocker-only guard: a CLOSED/COMPLETE blocker's edge is already
    resolved and must not still hold a blocked item back.

    ``items`` is the hub family, so a closed blocker that moved to an
    Archive shard has no entry in the status map. ``archived_closed_ids``
    (from ``collect_archived_closed_ids``) names those blockers, and a
    ``## Dependencies`` edge from one of them is resolved. A blocker found
    in neither place stays open, because a typo in a hand-authored row
    must not silently unblock its items.
    """
    status_map = {normalize_id(item["id"]): item["status"] for item in items}
    blocked_by: dict[str, list[str]] = {}

    for dep in dependencies:
        blocker = normalize_id(dep["blocker_id"])
        if blocker not in status_map and blocker in archived_closed_ids:
            continue
        if status_map.get(blocker, "") not in CLOSED_STATUSES:
            for blocked_id in dep["blocked_ids"]:
                blocked_by.setdefault(normalize_id(blocked_id), []).append(blocker)

    for item in items:
        blocker = normalize_id(item["id"])
        if status_map.get(blocker, "") in CLOSED_STATUSES:
            continue
        for blocked_id in item.get("blocks", []):
            normalized_blocked = normalize_id(blocked_id)
            existing = blocked_by.setdefault(normalized_blocked, [])
            if blocker not in existing:
                existing.append(blocker)

    return blocked_by


def open_blocker_map(
    config: dict,
    rows: list[dict] | None = None,
    index_text: str | None = None,
) -> dict[str, list[str]]:
    """The map of each blocked item id to its open blocker ids, joined in one place.

    Joins the hub-family rows (which carry ``blocks``), the legacy
    ``## Dependencies`` table and the archived-closed ids, then calls
    ``build_blocked_by_map``. A caller that already holds the rows or the
    index text passes them. ``rows=None`` reads the hub family. ``index_text=None``
    reads ``config["_index_path"]``, and an unreadable index counts as empty.
    The Archive shards are read only when a ``## Dependencies`` table exists,
    so a generated corpus pays no extra read.
    """
    if rows is None:
        naming = _index_naming(config["_index_path"])
        rows = []
        for path in _enumerate_generated_files(config["_backlog_dir"], naming):
            rows.extend(_read_backlog_items(path))
    text: str = ""
    if index_text is not None:
        text = index_text
    else:
        try:
            text = config["_index_path"].read_text(encoding="utf-8")
        except OSError:
            text = ""
    dependencies = parse_dependencies_table(text)
    archived_closed_ids = collect_archived_closed_ids(config) if dependencies else frozenset()
    return build_blocked_by_map(dependencies, rows, archived_closed_ids)


def blocking_rows_map(
    config: dict,
    rows: list[dict] | None = None,
) -> dict[str, list[tuple[str, str]]]:
    """The map of each normalized parent id to the rows whose ``blocks`` name it.

    Each value is a list of ``(row id, status)`` pairs, the row id spelled as
    its row writes it. Unlike ``open_blocker_map``, closed rows stay in: the
    route report needs to see that every row blocking a parent has closed.
    The rows come from the hub family and from every Archive shard, because a
    closed sub-item moves to a shard. A caller that already holds the hub rows
    passes them. ``rows=None`` reads the hub family. The shards are always read.
    """
    naming = _index_naming(config["_index_path"])
    if rows is None:
        rows = []
        for path in _enumerate_generated_files(config["_backlog_dir"], naming):
            rows.extend(_read_backlog_items(path))
    shard_rows: list[dict] = []
    for path in _enumerate_generated_files(config["_archive_dir"], naming):
        shard_rows.extend(_read_backlog_items(path))
    blocking: dict[str, list[tuple[str, str]]] = {}
    for row in [*rows, *shard_rows]:
        for blocked_id in row.get("blocks", []):
            blocking.setdefault(normalize_id(blocked_id), []).append((row["id"], row["status"]))
    return blocking


def blocker_closure(ids: list[str], blocked_by: dict[str, list[str]]) -> list[str]:
    """``ids`` in their order, then every open blocker up their chains not yet listed.

    The blockers follow in discovery order. A cycle ends the walk where it
    comes back to a listed id.
    """
    closure = list(dict.fromkeys(ids))
    listed = set(closure)
    for item_id in closure:  # the list grows while it is walked
        for blocker in blocked_by.get(item_id, []):
            if blocker not in listed:
                listed.add(blocker)
                closure.append(blocker)
    return closure


def cycle_members(ids: list[str], blocked_by: dict[str, list[str]]) -> set[str]:
    """The ids among ``ids`` that reach themselves through ``blocked_by``."""
    return {
        item_id for item_id in ids
        if item_id in blocker_closure(blocked_by.get(item_id, []), blocked_by)
    }


def order_with_blockers(
    base_order: list[str],
    blocked_by: dict[str, list[str]],
    accept=None,
    limit: int | None = None,
) -> tuple[list[str], list[str]]:
    """Order one run's ids so that every blocker comes before the id that waits for it.

    ``base_order`` holds the ids the run may take, in the order the caller
    prefers. ``blocked_by`` is the map ``build_blocked_by_map`` returns, with
    the same id spelling as ``base_order``. Returns ``(order, left_out)``.

    Admission comes first. An id with no blocker is in. A waiting id is in
    once every blocker is in and ``accept(id)`` returns true. ``accept`` is
    called at most once per id, and only when every blocker is in, so an id
    whose blockers never join the run is never examined. A blocker outside
    ``base_order`` therefore leaves its waiting ids out, and so does a cycle,
    because no member of a cycle can go first. ``left_out`` lists those ids
    in base order.

    The order then walks ``base_order`` over the admitted ids only. An id
    keeps its place, and its blockers that are not yet placed move ahead of
    it. With ``limit``, an id is taken together with those blockers when they
    all fit, and is passed over otherwise, so the result never holds an id
    without its blockers.
    """
    position = {item_id: index for index, item_id in enumerate(base_order)}
    admitted = {item_id for item_id in base_order if not blocked_by.get(item_id)}
    refused: set[str] = set()
    changed = True
    while changed:
        changed = False
        for item_id in base_order:
            if item_id in admitted or item_id in refused:
                continue
            if not all(blocker in admitted for blocker in blocked_by.get(item_id, [])):
                continue
            if accept is None or accept(item_id):
                admitted.add(item_id)
            else:
                refused.add(item_id)
            changed = True

    def with_blockers(item_id: str, placed: set[str]) -> list[str]:
        """`item_id` behind its blockers that are not placed yet, blockers in base order."""
        needed: list[str] = []
        for blocker in sorted(set(blocked_by.get(item_id, [])), key=position.__getitem__):
            if blocker not in placed:
                needed.extend(with_blockers(blocker, placed))
        placed.add(item_id)
        needed.append(item_id)
        return needed

    order: list[str] = []
    placed: set[str] = set()
    for item_id in base_order:
        if item_id not in admitted or item_id in placed:
            continue
        trial = set(placed)
        needed = with_blockers(item_id, trial)
        if limit is not None and len(order) + len(needed) > limit:
            continue
        order.extend(needed)
        placed = trial
    return order, [item_id for item_id in base_order if item_id not in admitted]


def run_order(ids_arg: str, rows: list[dict], config: dict, index_text: str) -> None:
    """Print the blocker-first order of one session's picked ids, then one JSON line.

    The order holds the picked ids and every open blocker up their chains. An id
    cannot be ordered when it is in no row, closed, on hold, owned by a plan,
    built and waiting for a user check, or in a ``blocks:`` cycle. Neither can
    an id that waits for one. A blocker is added only while an ordered pick
    waits for it. Ids print as their rows write them.
    """
    typed = [raw for raw in re.split(r"[,\s]+", ids_arg) if raw]
    if not typed:
        print("Error: --order names no id", file=sys.stderr)
        sys.exit(2)
    blocked_by = open_blocker_map(config, rows=rows, index_text=index_text)
    row_of = {normalize_id(row["id"]): row for row in rows}
    spelling = {normalize_id(raw): raw for raw in typed}
    picked = list(spelling)
    for key in picked:
        # A closed pick's row may have moved to an Archive shard.
        if key not in row_of:
            shard = resolve_closed_item_shard(spelling[key], config)
            if shard is not None:
                for row in _read_backlog_items(shard):
                    if normalize_id(row["id"]) == key:
                        row_of[key] = row

    def shown(key: str) -> str:
        return row_of[key]["id"] if key in row_of else spelling.get(key, key)

    def own_reason(key: str) -> str | None:
        """Why this id cannot be worked, whatever its blockers do."""
        row = row_of.get(key)
        if row is None:
            return NOT_IN_INDEX_REASON
        path = find_item_file(row["id"], config)
        try:
            frontmatter = read_item_frontmatter(path) if path else {}
        except UnicodeDecodeError:
            frontmatter = {}
        # The item file's status first, as the loop reads it.
        status = str(frontmatter.get("status") or row["status"]).strip().upper()
        if status in CLOSED_STATUSES:
            return f"closed, status {status}"
        if status in HOLD_STATUSES:
            return f"on hold, status {status}"
        if status == PLANNING_STATUS:
            return PLANNING_REASON
        if path and "_body" not in frontmatter:
            return UNREADABLE_BODY_REASON  # the loop leaves such an item out too
        if path and "held" in compute_item_shape(frontmatter)["user_check_states"].values():
            return AWAITING_CHECK_REASON
        return IN_A_CYCLE if cycle_members([key], blocked_by) else None

    closure = blocker_closure(picked, blocked_by)
    reasons = {key: own_reason(key) for key in closure}
    # A held or unknown id with no blocker of its own would be admitted, so the
    # pool drops it first.
    admitted_order, _ = order_with_blockers([key for key in closure if reasons[key] is None], blocked_by)
    ordered_picks = [key for key in picked if key in admitted_order]
    needed = set(blocker_closure(ordered_picks, blocked_by))
    order = [key for key in admitted_order if key in needed]
    added = [key for key in order if key not in spelling]

    print(f"Order: {', '.join(map(shown, order)) or '(none)'}")
    for blocker in added:
        ahead = [shown(key) for key in ordered_picks if blocker in blocker_closure([key], blocked_by)]
        print(f"note: added blocker {shown(blocker)} ahead of {', '.join(ahead)}.")
    left_out = [key for key in picked if key not in order]
    for key in left_out:
        reason = reasons[key]
        if reason is None:
            roots = [
                f"{shown(b)} ({reasons[b]})"
                for b in blocker_closure(blocked_by.get(key, []), blocked_by)
                if reasons[b]
            ]
            reason = f"blocked by {', '.join(roots)}"
        print(f"cannot order: {shown(key)} ({reason})")
    print(json.dumps({
        "order": [shown(key) for key in order],
        "added": [shown(key) for key in added],
        "left_out": [shown(key) for key in left_out],
    }))


@dataclass
class FilterCriteria:
    """Bundle of filter parameters for backlog item selection."""
    status: str | None = None
    priority: str | None = None
    abbrev: str | None = None
    item_id: str | None = None
    include_closed: bool = False
    show_blocked: bool = False


def filter_items(
    items: list[dict],
    criteria: FilterCriteria,
    blocked_by_map: dict[str, list[str]] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Filter items by provided criteria. Returns (selectable_items, blocked_items)."""
    filtered = []
    blocked = []
    for item in items:
        if not criteria.include_closed and item["status"] in CLOSED_STATUSES:
            continue
        if criteria.status and item["status"].upper() != criteria.status.upper():
            continue
        if criteria.priority and item["priority"].lower() != criteria.priority.lower():
            continue
        if criteria.abbrev and item["abbrev"].upper() != criteria.abbrev.upper():
            continue
        if criteria.item_id and normalize_id(item["id"]) != normalize_id(criteria.item_id):
            continue

        if not criteria.show_blocked:
            if item["status"].upper() in HOLD_STATUSES:
                blocked.append(item)
                continue
            if blocked_by_map and blocked_by_map.get(normalize_id(item["id"])):
                blocked.append(item)
                continue

        filtered.append(item)

    return filtered, blocked


def format_table(items: list[dict], sort_by: str = "score") -> str:
    """Format items as a readable table."""
    if not items:
        return "No items match filters."

    if sort_by == "score":
        items = sorted(items, key=lambda x: (-x.get("score", 0), x["id"]))
    else:
        items = sorted(items, key=lambda x: x["id"])

    id_w = max(len(item["id"]) for item in items)
    id_w = max(id_w, 2)
    feat_w = max(len(item["feature"]) for item in items)
    feat_w = min(max(feat_w, 7), 55)
    pri_w = max(len(item["priority"]) for item in items)
    pri_w = max(pri_w, 8)
    stat_w = max(len(item["status"]) for item in items)
    stat_w = max(stat_w, 6)
    abbr_w = max(len(item["abbrev"]) for item in items)
    abbr_w = max(abbr_w, 6)
    score_w = 5
    files_w = 5

    header = (
        f"{'ID':<{id_w}} | {'Feature':<{feat_w}} | {'Priority':<{pri_w}} | "
        f"{'Status':<{stat_w}} | {'Abbrev':<{abbr_w}} | {'Score':>{score_w}} | {'Files':<{files_w}}"
    )
    separator = (
        f"{'-' * id_w}-+-{'-' * feat_w}-+-{'-' * pri_w}-+-"
        f"{'-' * stat_w}-+-{'-' * abbr_w}-+-{'-' * score_w}-+-{'-' * files_w}"
    )

    lines = [header, separator]

    for item in items:
        feature = item["feature"]
        if len(feature) > 55:
            feature = feature[:52] + "..."
        file_count = str(len(item["files"]))
        score_str = str(item.get("score", 0))

        lines.append(
            f"{item['id']:<{id_w}} | {feature:<{feat_w}} | {item['priority']:<{pri_w}} | "
            f"{item['status']:<{stat_w}} | {item['abbrev']:<{abbr_w}} | {score_str:>{score_w}} | {file_count:<{files_w}}"
        )

    lines.append(f"\n{len(items)} item(s) found.")
    return "\n".join(lines)


def format_blocked_summary(
    blocked_items: list[dict],
    blocked_by_map: dict[str, list[str]],
    id_to_title: dict[str, str] | None = None,
) -> str:
    """Format a summary of blocked items with their blockers or hold status.

    `id_to_title` is an optional normalize_id-keyed lookup of blocker id ->
    feature title, built by the caller from data it already has in memory
    (the already-parsed item list) -- no second read or parse of the index.
    When absent, or when a given blocker id has no entry, that blocker
    renders as a bare id (`blocked by: 100`) rather than failing; ids alone
    are strictly better than an empty summary, so a missing title is never
    fatal.
    """
    if not blocked_items:
        return ""

    lines = ["", "--- Blocked Items (each waits for the blockers or the hold named) ---"]

    for item in sorted(blocked_items, key=lambda x: (-x.get("score", 0), x["id"])):
        blockers = blocked_by_map.get(normalize_id(item["id"]), [])
        if blockers:
            named = []
            for blocker_id in blockers:
                title = (id_to_title or {}).get(blocker_id)
                if title:
                    if len(title) > 30:
                        title = title[:27] + "..."
                    named.append(f"{blocker_id} ({title})")
                else:
                    named.append(blocker_id)
            reason = f"blocked by: {', '.join(named)}"
        else:
            reason = f"held (status: {item['status']})"
        feature = item["feature"]
        if len(feature) > 45:
            feature = feature[:42] + "..."
        score_str = str(item.get("score", 0))
        lines.append(
            f"  {item['id']} | {feature:<45} | {score_str:>3} pts | {reason}"
        )

    lines.append(f"\n{len(blocked_items)} item(s) blocked.")
    return "\n".join(lines)


def write_json(items: list[dict]) -> str:
    """Write items to a JSON temp file and return the path."""
    tmp_dir = tempfile.mkdtemp(prefix="backlog-")
    json_path = os.path.join(tmp_dir, "items.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(items, f, indent=2)
    return json_path


def duplicate_row_ids(items: list[dict]) -> list[list[str]]:
    """Group the rows of one id: one list of spellings per id that repeats.

    Ids compare through `normalize_id`, so `001` and `1` count as one id. A
    caller runs this before anything keys rows by id: a repeated id would
    otherwise collapse to whichever copy a dict kept last.
    """
    spellings_by_id: dict[str, list[str]] = {}
    for item in items:
        spellings_by_id.setdefault(normalize_id(item["id"]), []).append(item["id"])
    return [spellings for spellings in spellings_by_id.values() if len(spellings) > 1]


def duplicate_row_ids_message(duplicates: list[list[str]]) -> str:
    """The one error text every reader of the backlog index prints for a repeated id."""
    named = "; ".join(", ".join(spellings) for spellings in duplicates)
    return (
        f"Error: duplicate row id(s) in the backlog index: {named} -- "
        f"each id must appear on exactly one row."
    )


# --- Item-file reader shared by --clusters, --cross-cutting and --in-flight ---

# Item files carry either the `BB-` or the `BLI-` prefix (doctor_probes reads both).
ITEM_FILE_PREFIXES = ("BB", "BLI")
_ITEM_FILE_RE = re.compile(r"^(BB|BLI)-(\d+)-.*\.md$")
# The literal text `Surfaced by`, an optional colon, then the value to the end
# of the line. Case-sensitive; read from the frontmatter or the body.
_SURFACED_RE = re.compile(r"Surfaced by:?[ \t]*([^\r\n]*)")
_PATH_RE = re.compile(
    r"[A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]+)*\.(?:py|md|json|ya?ml|txt|toml|template|sh|ini)\b"
)
_HEADING_RE = re.compile(r"^(#+)\s")
_SYMBOL_RE = re.compile(r"`([A-Za-z_][A-Za-z0-9_]*)(?:\(\))?`")


def _item_dirs(config: dict) -> list[Path]:
    return [config["_backlog_dir"], config["_archive_dir"]]


def find_item_file(item_id: str, config: dict) -> Path | None:
    """Resolve an id to its item file: `BB-<id>-*.md` or `BLI-<id>-*.md` in the
    backlog directory or its Archive subdirectory (id zero-padded as the
    filenames carry it)."""
    number = id_number(item_id)
    if number is None:
        return None
    for directory in _item_dirs(config):
        if directory.is_dir():
            matches = sorted(
                path for prefix in ITEM_FILE_PREFIXES for path in directory.glob(f"{prefix}-{number:03d}-*.md")
            )
            if matches:
                return matches[0]
    return None


def read_item_file(path: Path) -> tuple[str | None, str | None, str]:
    """Return (created, surfaced_by, body) for one item file."""
    text = path.read_text(encoding="utf-8", errors="replace")
    created = None
    body = text
    split = split_frontmatter_block(text)
    if split is not None:
        front = parse_frontmatter_map(strip_comment_lines(split[0])) or {}
        created = front.get("created", "").strip().strip("'\"") or None
        body = split[1]
    match = _SURFACED_RE.search(text)
    surfaced = match.group(1).strip() if match else None
    return created, surfaced or None, body


def find_clusters(config: dict) -> tuple[list[tuple[list[int], str, str]], int, int]:
    """Group items by (Surfaced by, created); a run of 2+ ids differing by 1
    is a cluster. Returns (clusters, items_scanned, items_with_surfaced_by)."""
    items: dict[int, Path] = {}
    for directory in _item_dirs(config):
        if directory.is_dir():
            for path in sorted(directory.glob("*.md")):
                match = _ITEM_FILE_RE.match(path.name)
                if match:
                    items.setdefault(int(match.group(2)), path)
    groups: dict[tuple[str, str], list[int]] = {}
    with_surfaced = 0
    for number, path in items.items():
        created, surfaced, _ = read_item_file(path)
        if surfaced:
            with_surfaced += 1
            if created:
                groups.setdefault((surfaced, created), []).append(number)
    clusters: list[tuple[list[int], str, str]] = []
    for (surfaced, created), numbers in sorted(groups.items()):
        run: list[int] = []
        for number in sorted(numbers) + [None]:
            if run and (number is None or number != run[-1] + 1):
                if len(run) >= 2:
                    clusters.append((run, surfaced, created))
                run = []
            if number is not None:
                run.append(number)
    return clusters, len(items), with_surfaced


def cross_cutting_section(body: str) -> str:
    """First line mentioning `cross-cutting` (case-insensitive) through the
    end of its block: the next heading of the same or higher level when it is
    a heading, else the next blank line."""
    out: list[str] = []
    level: int | None = None
    collecting = False
    for line in body.split("\n"):
        heading = _HEADING_RE.match(line)
        if not collecting:
            if "cross-cutting" in line.lower():
                collecting = True
                level = len(heading.group(1)) if heading else None
                out.append(line)
            continue
        if level is not None:
            if heading and len(heading.group(1)) <= level:
                break
        elif not line.strip():
            break
        out.append(line)
    return "\n".join(out)


def extract_paths(text: str) -> list[str]:
    """File-shaped paths in `text`, forward-slashed, in first-seen order."""
    seen: dict[str, None] = {}
    for found in _PATH_RE.findall(text.replace("\\", "/")):
        seen.setdefault(found, None)
    return list(seen)


def _path_listed(candidate: str, listed: list[str]) -> bool:
    return any(
        candidate == p or p.endswith("/" + candidate) or candidate.endswith("/" + p)
        for p in listed
    )


def _item_symbol(body: str) -> str | None:
    match = _SYMBOL_RE.search(body)
    return match.group(1) if match else None


def _locate_on_disk(path_text: str, config: dict) -> Path | None:
    project_root = config["_backlog_dir"].parent.parent
    candidates = [Path(path_text), project_root / path_text, config["_backlog_dir"].parent / path_text]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def _git_log(path: Path) -> str:
    """`git log -n 5 --oneline -- <path>` against the repository holding the path."""
    try:
        result = subprocess.run(
            ["git", "-C", str(path.resolve().parent), "log", "-n", "5", "--oneline", "--", path.name],
            capture_output=True, text=True, timeout=30, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return f"git unavailable ({exc})"
    if result.returncode != 0:
        return "outside any repository"
    return result.stdout.strip() or "(no commits)"


def _item_prefix(number: int, config: dict) -> str:
    """The filename prefix (`BB` or `BLI`) of item `number`'s file, `BB` when none is found."""
    path = find_item_file(str(number), config)
    match = _ITEM_FILE_RE.match(path.name) if path else None
    return match.group(1) if match else ITEM_FILE_PREFIXES[0]


def run_clusters(config: dict) -> int:
    clusters, scanned, with_surfaced = find_clusters(config)
    for numbers, surfaced, created in clusters:
        ids = ", ".join(f"{_item_prefix(n, config)}-{n:03d}" for n in numbers)
        print(f"cluster: {ids} | surfaced by: {surfaced} | created: {created}")
    print(f"{scanned} items scanned, {with_surfaced} with Surfaced by")
    return 0


def run_cross_cutting(item_id: str, prompt_file: str | None, config: dict) -> int:
    if not prompt_file:
        print("Error: --cross-cutting requires --prompt <file>", file=sys.stderr)
        return 2
    item_path = find_item_file(item_id, config)
    if item_path is None:
        print(f"Error: no item file for id {item_id}", file=sys.stderr)
        return 2
    try:
        prompt_text = Path(prompt_file).read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        print(f"Error: cannot read prompt file: {exc}", file=sys.stderr)
        return 2
    _, _, body = read_item_file(item_path)
    candidates = extract_paths(cross_cutting_section(body))
    listed = extract_paths(prompt_text)
    unlisted = [c for c in candidates if not _path_listed(c, listed)]
    for candidate in unlisted:
        print(f"unlisted: {candidate}")
    print(f"{len(candidates)} cross-cutting paths, {len(unlisted)} not in the prompt")
    return 1 if unlisted else 0


def run_in_flight(item_id: str, config: dict) -> int:
    item_path = find_item_file(item_id, config)
    if item_path is None:
        print(f"Error: no item file for id {item_id}", file=sys.stderr)
        return 2
    _, _, body = read_item_file(item_path)
    print("git log (last 5 commits per artifact path):")
    for path_text in extract_paths(body):
        located = _locate_on_disk(path_text, config)
        print(f"  {path_text}: " + ("not found on disk" if located is None else _git_log(located).replace("\n", "\n    ")))
    symbol = _item_symbol(body)
    print(f"backlog search for symbol {symbol!r}:" if symbol else "backlog search: no symbol named in the item")
    if symbol:
        hits = 0
        for directory in _item_dirs(config):
            if not directory.is_dir():
                continue
            for path in sorted(directory.glob("*.md")):
                if path == item_path:
                    continue
                count = path.read_text(encoding="utf-8", errors="replace").count(symbol)
                if count:
                    hits += 1
                    print(f"  {path.name}: {count}")
        if not hits:
            print("  (no other backlog file names it)")
    return 0


def main():
    parser = argparse.ArgumentParser(
        description="Parse the backlog index and output filtered items."
    )
    parser.add_argument("--config", type=str, default=None, help="Path to config.yaml; overrides default config search.")
    parser.add_argument("--status", help="Filter by status (e.g., NOT_STARTED, IN_PROGRESS)")
    parser.add_argument("--priority", help="Filter by priority (e.g., High, Medium, Low)")
    parser.add_argument("--abbrev", help="Filter by abbreviation")
    parser.add_argument("--id", help="Filter by specific item ID (e.g., 003)")
    parser.add_argument("--include-closed", action="store_true", help="Include COMPLETE and CLOSED items")
    parser.add_argument("--show-blocked", action="store_true", help="Include items blocked by open dependencies")
    parser.add_argument("--sort", choices=["score", "id"], default="score", help="Sort order (default: score descending)")
    parser.add_argument("--next-id", action="store_true", help="Print the next available BLI ID (NNN form, zero-padded) and exit.")
    parser.add_argument("--clusters", action="store_true", help="Print runs of adjacent ids sharing Surfaced by and created, then exit 0.")
    parser.add_argument("--cross-cutting", metavar="ID", help="Exit 1 when the item's Cross-cutting note names a file the --prompt file does not list.")
    parser.add_argument("--prompt", metavar="FILE", help="Fix prompt file read by --cross-cutting.")
    parser.add_argument("--in-flight", metavar="ID", help="Print git log -n 5 per artifact path and a backlog search for the item's symbol, then exit 0.")
    parser.add_argument("--order", metavar="IDS", help="Print the blocker-first order of these comma-separated ids, with each open blocker they need, then exit 0.")

    args = parser.parse_args()

    # Load config
    config = load_config(Path(__file__))
    index_path = config["_index_path"]

    # The item-file flags read item files, not the index table.
    if args.clusters:
        sys.exit(run_clusters(config))
    if args.cross_cutting:
        sys.exit(run_cross_cutting(args.cross_cutting, args.prompt, config))
    if args.in_flight:
        sys.exit(run_in_flight(args.in_flight, config))

    if not index_path.exists():
        print(f"Error: Backlog index not found at {index_path}", file=sys.stderr)
        sys.exit(1)

    content = index_path.read_text(encoding="utf-8")

    if args.next_id:
        # Union across the hub, every hub overflow leaf, every Archive
        # shard and every on-disk item file -- a hub-only max would reissue
        # an id a shard already holds, and an index-only max would reissue
        # the id of an item file filed since the last index write.
        next_n, all_ids = next_free_id(config)
        warn_if_no_numeric_id(all_ids)
        print(f"{next_n:03d}")
        return

    # Union across the hub and every hub overflow leaf -- an open item
    # living in a leaf must be visible to every filter, not just a direct
    # hub read. `_enumerate_generated_files` matches a hand-authored legacy
    # index by its own filename too, so a single-file corpus's union is
    # exactly that one file and behaves exactly as before.
    naming = _index_naming(index_path)
    hub_family_files = _enumerate_generated_files(config["_backlog_dir"], naming)
    all_items = []
    for path in hub_family_files:
        all_items.extend(_read_backlog_items(path))

    # Count ids before anything below keys rows by id.
    duplicates = duplicate_row_ids(all_items)
    if duplicates:
        print(duplicate_row_ids_message(duplicates), file=sys.stderr)
        sys.exit(1)

    if args.order is not None:
        run_order(args.order, all_items, config, content)
        return

    if args.id and normalize_id(args.id) not in {normalize_id(i["id"]) for i in all_items}:
        # Not in the hub family -- the id may be a closed item living in an
        # Archive shard, invisible to every hub-family file. A miss here
        # (shard_path is None) just means the id genuinely doesn't exist
        # anywhere, and the existing "no items match" path below handles it.
        shard_path = resolve_closed_item_shard(args.id, config)
        if shard_path is not None:
            all_items.extend(_read_backlog_items(shard_path))

    blocked_by_map = open_blocker_map(config, rows=all_items, index_text=content)

    criteria = FilterCriteria(
        status=args.status,
        priority=args.priority,
        abbrev=args.abbrev,
        item_id=args.id,
        include_closed=args.include_closed,
        show_blocked=args.show_blocked,
    )
    filtered, blocked = filter_items(all_items, criteria, blocked_by_map)

    print(format_table(filtered, sort_by=args.sort))

    if blocked:
        # Built from all_items, already parsed above -- no second read of
        # the index. Missing/duplicate titles degrade to a bare id inside
        # format_blocked_summary rather than raising.
        id_to_title = {normalize_id(i["id"]): i["feature"] for i in all_items}
        print(format_blocked_summary(blocked, blocked_by_map, id_to_title))

    # Combine both buckets: a direct `--id` lookup on a held or dependency-blocked
    # item must still resolve the item's data (status included) so the caller can
    # surface the hold before routing, rather than finding nothing.
    if filtered or blocked:
        json_path = write_json(filtered + blocked)
        print(f"JSON: {json_path}")


if __name__ == "__main__":
    main()
