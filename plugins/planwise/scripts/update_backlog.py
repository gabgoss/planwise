#!/usr/bin/env python3
"""Sync a backlog item's status into its own file, under generation.

The backlog index is a build artifact that `generate_backlog_index.py
--write` produces from every item file's frontmatter, so this script never
reads it to locate an item, and never writes to it. `--status` finds the
item's file(s) on disk by frontmatter `id:` (`backlog_dir`, then
`archive_dir` -- a closed item's file lives only in the latter, and the hub
never carries its row), syncs the YAML `status:` field, and moves the file
into `Archive/` for COMPLETE/CLOSED or back out of `Archive/` for any other
status. A failed sync leaves the file exactly where it was -- frontmatter
is the only record of status, so a failed write is a failed command, never
silently followed by a move. `--create` writes a brand-new item's BLI file
from the backlog-item template (unless the file already exists) and prints
the regenerate command; it never writes an index row itself, and its
duplicate-id guard checks both the generated index files (hub, overflow
leaves, Archive shards) and every on-disk item file's own id, since a
freshly created or not-yet-regenerated file has no row in the former.
`--mark-needs-plan` writes `needs_plan: true` into an item's frontmatter,
`--approve-placement PATH` (repeatable) unions a confirmed destination into
its `placement_approved` list, and `--resolution-file` (with `--status=COMPLETE`) appends the file's text
under a `## Resolution` section of the closed item once it has moved.
`--fixed-in SHA` (repeatable) appends one dated `Fixed in: SHA` line per
fixing commit under the item's `## Notes`, and `--completes SHA` marks the
commit that completes the fix. It runs alone on an item that is already
COMPLETE, archived or not, because the squash-merge commit exists only after
the close, or together with `--status=COMPLETE`. A sha already recorded is
skipped, and every refusal writes nothing.
"""

import argparse
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

# Fix Windows cp1252 stdout/stderr encoding
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")
if sys.stderr.encoding and sys.stderr.encoding.lower() != "utf-8":
    sys.stderr.reconfigure(encoding="utf-8")

# Import shared config loader
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__
from atomic_replace import move_retrying
from backlog_create_lock import CreationLockTimeout, creation_lock
from config_loader import load_config
from constants import ARCHIVE_STATUSES, VALID_STATUSES
from frontmatter_parser import parse_frontmatter_map
from generate_backlog_index import (
    TITLE_MAX_LEN,
    GeneratorError,
    _iter_item_files,
    _read_frontmatter_map,
)
from item_frontmatter import text_level_value
from markdown_parser import infer_predominant_id_form, normalize_id, render_id
from parse_backlog import (
    collect_all_known_ids,
    frontmatter_item_id,
    iter_disk_item_ids,
    next_free_id,
    sibling_item_ids,
    warn_if_no_numeric_id,
)
from reconcile_common import (
    read_text_preserving_newlines,
    write_text_preserving_newlines,
)
from scoped_rules import _approved_paths, fence_flags

# Accepted values for the optional top-level `id_format` config key. An
# unrecognized value is announced on stderr and falls back to "bare" — see
# create_backlog_item. That fallback is deliberate and MUST NOT become fatal:
# the permissive behavior shipped first, and existing configs may carry the
# key.
VALID_ID_FORMATS = ("prefixed", "bare")


def archive_item_files(
    backlog_dir: Path, archive_dir: Path, filenames: list[str]
) -> list[tuple[str, bool, str]]:
    """Move item files from backlog_dir to archive_dir.

    Refuses to overwrite: a destination that already exists is reported as
    a failure and left alone. The check comes before the move, because a
    move can overwrite (a POSIX rename does, and so does the copy across two
    file systems).

    Returns list of (filename, success, message) tuples.
    """
    archive_dir.mkdir(exist_ok=True, parents=True)

    results = []
    for filename in filenames:
        src = backlog_dir / filename
        dst = archive_dir / filename
        if not src.exists():
            if dst.exists():
                results.append((filename, True, "already in Archive"))
            else:
                results.append((filename, False, "file not found"))
            continue
        if dst.exists():
            results.append(
                (filename, False, "refused -- destination already exists in Archive")
            )
            continue
        try:
            move_retrying(src, dst)
            results.append((filename, True, "moved to Archive"))
        except OSError as e:
            results.append((filename, False, str(e)))

    return results


def restore_item_files(
    backlog_dir: Path, archive_dir: Path, filenames: list[str]
) -> list[tuple[str, bool, str]]:
    """Move item files from archive_dir back to backlog_dir (reopening).

    The mirror of archive_item_files, with the same overwrite refusal, for
    a `--status` transition that sets an open status on a file currently
    sitting in `Archive/` -- the closed <=> `Archive/` invariant
    `reconcile_backlog.py` audits holds in either direction.

    Returns list of (filename, success, message) tuples.
    """
    backlog_dir.mkdir(exist_ok=True, parents=True)

    results = []
    for filename in filenames:
        src = archive_dir / filename
        dst = backlog_dir / filename
        if not src.exists():
            if dst.exists():
                results.append((filename, True, "already in Backlog"))
            else:
                results.append((filename, False, "file not found"))
            continue
        if dst.exists():
            results.append(
                (filename, False, "refused -- destination already exists in Backlog")
            )
            continue
        try:
            move_retrying(src, dst)
            results.append((filename, True, "moved to Backlog"))
        except OSError as e:
            results.append((filename, False, str(e)))

    return results


def _reconcile_archive_state(
    backlog_dir: Path, archive_dir: Path, paths: list[Path], new_status: str
) -> list[tuple[str, bool, str]]:
    """Move each of paths into or out of Archive/ to match new_status.

    COMPLETE/CLOSED archives a stranded file (idempotent -- an
    already-archived file reports "already in Archive" and nothing
    changes). Any other status reopens a file still sitting in Archive/,
    since the invariant this module and reconcile_backlog.py both hold is
    closed <=> Archive/. Both directions refuse to overwrite an existing
    destination.

    Returns the per-file (filename, success, message) results so the
    caller can fail the command when a move did not succeed -- printing
    the outcome and silently continuing is what let a failed move go
    unnoticed.
    """
    filenames = [path.name for path in paths]
    mover = archive_item_files if new_status in ARCHIVE_STATUSES else restore_item_files
    results = mover(backlog_dir, archive_dir, filenames)
    for filename, success, message in results:
        prefix = "  +" if success else "  !"
        print(f"{prefix} {filename}: {message}")
    return results


def _blocked_moves(
    backlog_dir: Path, archive_dir: Path, paths: list[Path], new_status: str
) -> list[str]:
    """Names of paths whose required archive/reopen move would collide with
    an existing file at the destination.

    Checked BEFORE any frontmatter write, so a refused move never leaves a
    synced-but-stranded file behind -- an open item whose frontmatter says
    COMPLETE but which never reached Archive/, or a closed item whose
    frontmatter was reopened but which never left Archive/. A path already
    sitting in the correct location needs no move and is never blocked.
    """
    archiving = new_status in ARCHIVE_STATUSES
    blocked = []
    for path in paths:
        if archiving and path.parent != archive_dir:
            if (archive_dir / path.name).exists():
                blocked.append(path.name)
        elif not archiving and path.parent == archive_dir and (backlog_dir / path.name).exists():
            blocked.append(path.name)
    return blocked


class SyncStatusResult(NamedTuple):
    """Outcome of one sync_yaml_status attempt.

    `outcome` is one of:
      - "changed": the frontmatter status line was found and rewritten.
      - "absent_file": item_file_path does not exist.
      - "no_frontmatter": the file does not open with a "---" fence, or
        the fence is never closed.
      - "no_status_key": the frontmatter has no "^status:\\s" line to
        rewrite.
    Every outcome other than "changed" means the file was left
    byte-unchanged. The caller MUST surface it -- collapsing all four
    outcomes into a bare True/False is what let a silent no-op read as
    success.
    """

    outcome: str
    path: Path


# Opening fence: "---" as its own line, right at the start of the content
# (after any BOM has been stripped). Closing fence: "---" as its own line
# anywhere after that -- found by requiring a newline (or the fence being
# the very first thing) before it and a newline-or-end-of-file after it, so
# a value like `title: "A --- B"` can never masquerade as the fence a bare
# substring search would have matched first.
_OPEN_FENCE_RE = re.compile(r"\A---[ \t]*(\r\n|\n)")
_CLOSE_FENCE_RE = re.compile(r"(\r\n|\n)---[ \t]*(\r\n|\n|\Z)")


def sync_yaml_status(item_file_path: Path, new_status: str) -> SyncStatusResult:
    """Update the status field in the item file's YAML frontmatter.

    BOM-tolerant (the same tolerance `_find_items_by_id` gets for free from
    `_read_frontmatter_map`) -- a leading BOM is stripped before the fence
    check and restored verbatim on write, so a BOM'd file that this
    module's own disk lookups can find is not then rejected here as
    "no_frontmatter". The closing fence is matched as a `---` LINE, never a
    bare substring search, so a frontmatter value carrying literal `---`
    text of its own cannot truncate the block early.

    Returns a SyncStatusResult naming what happened rather than a bare
    bool, so a caller can tell "nothing needed changing" apart from
    "the file was not touched because something is wrong with it".
    """
    if not item_file_path.exists():
        return SyncStatusResult("absent_file", item_file_path)

    raw = read_text_preserving_newlines(item_file_path)
    bom = "﻿" if raw.startswith("﻿") else ""
    content = raw[len(bom) :]

    open_match = _OPEN_FENCE_RE.match(content)
    if not open_match:
        return SyncStatusResult("no_frontmatter", item_file_path)

    close_match = _CLOSE_FENCE_RE.search(content, open_match.end())
    if close_match is None:
        return SyncStatusResult("no_frontmatter", item_file_path)

    frontmatter = content[open_match.end() : close_match.start()]
    if not re.search(r"^status:\s", frontmatter, re.MULTILINE):
        return SyncStatusResult("no_status_key", item_file_path)

    # [^\r\n]*, not .*$ -- `.` matches \r, so a `.*$` replacement on a CRLF
    # frontmatter silently ate the line's trailing \r along with the old
    # value, downgrading that one line from CRLF to LF.
    #
    # [ \t]*, not \s* -- `\s` matches a newline too, so on an EMPTY status
    # value (`status: \n` or `status:\n`) `\s*` kept consuming through the
    # line break and into the next key's own leading whitespace, and
    # `[^\r\n]*` then swallowed that whole next line into the match --
    # deleting it. `[ \t]*` cannot cross the line break, so it stops at the
    # value (empty or not) and never touches the next key.
    updated_fm = re.sub(
        r"^status:[ \t]*[^\r\n]*",
        f"status: {new_status}",
        frontmatter,
        count=1,
        flags=re.MULTILINE,
    )
    new_content = (
        bom + content[: open_match.end()] + updated_fm + content[close_match.start() :]
    )
    write_text_preserving_newlines(item_file_path, new_content)
    return SyncStatusResult("changed", item_file_path)


def has_closed_frontmatter(path: Path) -> bool:
    """True when `set_frontmatter_key` can write into the file. Reads only."""
    if not path.exists():
        return False
    content = read_text_preserving_newlines(path).removeprefix("\ufeff")
    open_match = _OPEN_FENCE_RE.match(content)
    return bool(open_match) and _CLOSE_FENCE_RE.search(content, open_match.end()) is not None


def set_frontmatter_key(path: Path, key: str, value: str) -> SyncStatusResult:
    """Set one `key: value` line in the item file's YAML frontmatter.

    The same BOM and fence handling as `sync_yaml_status`. An existing
    `key:` line is replaced in place; otherwise `key: value` is inserted as
    the last frontmatter line, before the closing fence, with that line's
    own line ending. An existing key's continuation lines (each following
    line that starts with whitespace or `- `, the block form of a list) go
    with it: a replacement swaps the key line and those lines for the one
    new line, so no orphan `- ` line stays behind. Outcomes:
      - "changed": the line was rewritten or inserted.
      - "unchanged": the key has no continuation lines and already reads
        that value; nothing written.
      - "absent_file": path does not exist.
      - "no_frontmatter": no opening fence, or the fence is never closed.
    Every outcome other than "changed" leaves the file byte-unchanged.
    """
    if not path.exists():
        return SyncStatusResult("absent_file", path)

    raw = read_text_preserving_newlines(path)
    bom = "﻿" if raw.startswith("﻿") else ""
    content = raw[len(bom) :]

    open_match = _OPEN_FENCE_RE.match(content)
    if not open_match:
        return SyncStatusResult("no_frontmatter", path)
    close_match = _CLOSE_FENCE_RE.search(content, open_match.end())
    if close_match is None:
        return SyncStatusResult("no_frontmatter", path)

    frontmatter = content[open_match.end() : close_match.start()]
    new_line = f"{key}: {value}"
    # [ \t]* and [^\r\n]*, never \s* or .*: neither may cross a line break,
    # so the replacement keeps the line's own CRLF and never eats the next key.
    # The trailing group takes the continuation lines of a block-form value.
    existing = re.search(
        rf"^{re.escape(key)}:[ \t]*([^\r\n]*)(?:(?:\r\n|\n)(?:[ \t]+|-[ \t])[^\r\n]*)*",
        frontmatter,
        flags=re.MULTILINE,
    )
    if existing is not None:
        no_continuation = existing.end(1) == existing.end()
        if no_continuation and existing.group(1).strip() == value:
            return SyncStatusResult("unchanged", path)
        updated_fm = frontmatter[: existing.start()] + new_line + frontmatter[existing.end() :]
    else:
        updated_fm = frontmatter + close_match.group(1) + new_line
    new_content = (
        bom + content[: open_match.end()] + updated_fm + content[close_match.start() :]
    )
    write_text_preserving_newlines(path, new_content)
    return SyncStatusResult("changed", path)


RESOLUTION_HEADING = "## Resolution"


def _section_span(text: str, heading: str) -> tuple[int, int] | None:
    """`(first line, end line)` of the unfenced section under `heading`, or None.

    The section runs from its heading line to the next unfenced heading of
    level 1 or 2, or to the end of the text. The fence rules are the shared
    scanner's (`scoped_rules.fence_flags`), so this writer and the loop's
    writers agree on what is fenced.
    """
    lines = text.split("\n")
    flags = fence_flags(text)
    start = next(
        (n for n, (line, fenced) in enumerate(zip(lines, flags))
         if not fenced and line.rstrip() == heading),
        None,
    )
    if start is None:
        return None
    for n in range(start + 1, len(lines)):
        if not flags[n] and re.match(r"#{1,2}(\s|$)", lines[n]):
            return start, n
    return start, len(lines)


def _resolution_section_span(text: str) -> tuple[int, int] | None:
    """`(first line, end line)` of the unfenced `## Resolution` section, or None."""
    return _section_span(text, RESOLUTION_HEADING)


def _resolution_bodies(lines: list[str], flags: list[bool], span: tuple[int, int]) -> list[str]:
    """The stripped texts of the section: its own text, then each `### Closed` block's.

    A record counts as written only when it equals one of these texts, so a
    short record that merely appears inside the section is still appended.
    """
    bodies: list[list[str]] = [[]]
    for n in range(span[0] + 1, span[1]):
        if not flags[n] and lines[n].startswith("### Closed"):
            bodies.append([])
        else:
            bodies[-1].append(lines[n])
    return ["\n".join(body).strip() for body in bodies]


def resolution_recorded(path: Path, text: str) -> bool:
    """True when the item file's `## Resolution` section already holds text. Reads only.

    The section's own text counts, and so does each of its `### Closed` blocks.
    """
    if not path.exists():
        return False
    lf_raw = read_text_preserving_newlines(path).replace("\r\n", "\n")
    span = _resolution_section_span(lf_raw)
    plain = text.strip().replace("\r\n", "\n").replace("\r", "\n")
    return span is not None and plain in _resolution_bodies(lf_raw.split("\n"), fence_flags(lf_raw), span)


def append_resolution_section(path: Path, text: str) -> SyncStatusResult:
    """Append a `## Resolution` section holding text to the item file.

    Outcomes:
      - "appended": the section was written at the end of the file.
      - "closed_block": a `## Resolution` section already sits outside any
        fenced block, so a dated `### Closed {date}` block holding text was
        written at the end of that section.
      - "exists": the section's own text, or one of its `### Closed`
        blocks, already equals text; nothing written, so a retry never
        stacks a copy.
      - "absent_file": path does not exist.
    The writes use the file's own line endings: a blank line, the heading,
    a blank line, the stripped text, and a final newline.
    """
    if not path.exists():
        return SyncStatusResult("absent_file", path)
    raw = read_text_preserving_newlines(path)
    eol = "\r\n" if "\r\n" in raw else "\n"
    plain = text.strip().replace("\r\n", "\n").replace("\r", "\n")
    body = plain.replace("\n", eol)
    lf_raw = raw.replace("\r\n", "\n")
    span = _resolution_section_span(lf_raw)
    if span is not None:
        if resolution_recorded(path, text):
            return SyncStatusResult("exists", path)
        lines = lf_raw.split("\n")
        # Insert before the next top heading, after the section's own text.
        head = "\n".join(lines[:span[1]]).rstrip("\n").replace("\n", eol)
        tail = "\n".join(lines[span[1]:]).replace("\n", eol)
        date = datetime.now().astimezone().date().isoformat()
        block = eol.join(["", "", f"### Closed {date}", "", body, ""])
        write_text_preserving_newlines(path, head + block + (eol + tail if tail else ""))
        return SyncStatusResult("closed_block", path)
    if raw and not raw.endswith(("\n", "\r")):
        raw += eol
    section = eol.join(["", RESOLUTION_HEADING, "", body, ""])
    write_text_preserving_newlines(path, raw + section)
    return SyncStatusResult("appended", path)


def _frontmatter_id(fm_map: dict) -> str | None:
    """Return a file's frontmatter id, normalized the same prefix-aware way
    the index itself compares ids (`normalize_id`).

    Deliberately NOT the generator's own `_normalize_id_text`: that helper
    raises on anything but a pure-digit value, which would silently drop a
    file carrying a prefixed id (e.g. "PFX-005") from every disk-lookup
    result -- exactly the id form `--create` itself can produce when
    `id_format` infers "prefixed" from an existing hand-authored index.
    `normalize_id` recognizes bare and prefixed forms alike and never
    raises. Returns None only when the file has no id value at all.

    Delegates to `parse_backlog.frontmatter_item_id`, the reading
    `iter_disk_item_ids` also starts from, so `_find_items_by_id` and the
    existing-target check read an id as the allocator and the duplicate guard
    do, an inline YAML comment after it included.
    """
    return frontmatter_item_id(fm_map)


def _scan_item_frontmatter(backlog_dir: Path, archive_dir: Path, index_path: Path):
    """Yield (path, fm_map) for every on-disk item file whose frontmatter
    can be read.

    The scan `_find_items_by_id` builds on. A file whose frontmatter cannot
    be read is left out, because the caller modifies the files it matches.
    """
    for path in _iter_item_files(backlog_dir, archive_dir, index_path):
        try:
            fm_map = _read_frontmatter_map(path)
        except (GeneratorError, OSError, UnicodeDecodeError):
            continue
        yield path, fm_map


def _find_items_by_id(
    backlog_dir: Path, archive_dir: Path, index_path: Path, item_id: str
) -> list[tuple[Path, str]]:
    """Locate every on-disk item file whose frontmatter id matches item_id.

    Scans backlog_dir before archive_dir (`_iter_item_files`'s own scan
    order), so a closed item (Archive/-only, with no hub row) and an item
    not yet folded into any generated index file are both reachable -- the
    hub is never read. Returns (path, status) pairs; a file whose
    frontmatter can't be read is skipped rather than guessed at.
    """
    target = normalize_id(item_id)
    matches: list[tuple[Path, str]] = []
    for path, fm_map in _scan_item_frontmatter(backlog_dir, archive_dir, index_path):
        file_id = _frontmatter_id(fm_map)
        if file_id is None or file_id != target:
            continue
        status = text_level_value("status", fm_map.get("status", "").strip())
        matches.append((path, status))
    return matches


def _known_ids_from_disk(
    backlog_dir: Path, archive_dir: Path, index_path: Path
) -> dict[str, str]:
    """Map every id an on-disk item file holds to that file's path.

    This is the union `--create`'s duplicate guard needs beyond
    `collect_all_known_ids`: a freshly created or freshly renamed item file
    has no row in the hub, an overflow leaf, or an Archive shard until the
    next `--write`. Reads ids through `iter_disk_item_ids`, as the allocator
    does, so a file with no readable frontmatter id holds the id in its file
    name. A frontmatter holder of an id is named before a file-name holder.
    Prints nothing: `--id next` warns through the allocator, and a refusal
    names the file.
    """
    locations: dict[str, str] = {}
    found = iter_disk_item_ids(backlog_dir, archive_dir, index_path)
    # Stable sort on from_name: every frontmatter id claims its slot first.
    for path, file_id, _from_name in sorted(found, key=lambda entry: entry[2]):
        if file_id is not None:
            locations.setdefault(file_id, str(path))
    return locations


def _escape_title(feature: str) -> str:
    """Escape a title for embedding in a double-quoted YAML frontmatter value.

    Backslashes first, so an already-escaped quote is never re-escaped. The
    generator's `_strip_quotes` reads this text back unmodified past the
    outer quote pair -- it never unescapes an inner `\\"` or `\\\\` -- so
    this literal escaped string IS the length the generator measures and
    truncates against.
    """
    return feature.replace("\\", "\\\\").replace('"', '\\"')


def _render_bli_file(
    item_id: str,
    feature: str,
    priority: str,
    status: str,
    abbrev: str,
    files_list: list[str],
) -> str:
    """Render a new BLI file body from the backlog-item template structure.

    The heading stays `# {stem}: {feature}` rather than the template's
    `# BB-{ID}-{Domain}: {Title}` form -- an accepted divergence, since the
    stem already carries the ID and domain.
    """
    stem = files_list[0].removesuffix(".md")
    today = datetime.now().astimezone().date().isoformat()
    title = _escape_title(feature)
    # The first entry is the item file itself, so it takes the template's
    # `[name](file.md) - relationship` link form. Later entries are affected
    # files named from the project root. A link would resolve against the
    # backlog folder and break, so they render as backticked paths.
    related = "\n".join(
        [f"- [{files_list[0]}]({files_list[0]}) - file for this item"]
        + [f"- `{f}` - affected file" for f in files_list[1:]]
    )
    return (
        "---\n"
        f"id: {item_id}\n"
        f'title: "{title}"\n'
        f"priority: {priority}\n"
        f"status: {status}\n"
        f"abbrev: {abbrev}\n"
        f"created: {today}\n"
        "blocks: []\n"
        "---\n"
        "\n"
        f"# {stem}: {feature}\n"
        "\n"
        f"**Priority:** {priority}\n"
        f"**Domain:** {abbrev}\n"
        "\n"
        "---\n"
        "\n"
        "## Summary\n"
        "\n"
        f"{feature}\n"
        "\n"
        "## Problem\n"
        "\n"
        f"{feature}\n"
        "\n"
        "## Proposed Solution\n"
        "\n"
        "{Describe the approach.}\n"
        "\n"
        "## Acceptance Criteria\n"
        "\n"
        f"- [ ] {feature}\n"
        "\n"
        "## Related\n"
        "\n"
        f"{related}\n"
        "\n"
        "---\n"
        "\n"
        f"*Created: {today}*\n"
    )


def _resolve_bli_path(raw: str, backlog_dir: Path, project_root: Path) -> Path | None:
    """Resolve the first `--files` entry to the new item's file, or None.

    A bare file name resolves inside `backlog_dir`. A value with a directory
    part is read as a path from `project_root` (or as an absolute path) and is
    accepted only when it names a file directly inside `backlog_dir`, the one
    folder an item file may be created in. Both `/` and `\\` separate
    directories on every platform, and `..` is collapsed before the check, so
    a path into `Archive/`, outside the backlog folder, or climbing out of it
    returns None. The result is always `backlog_dir / <file name>`, so every
    later comparison sees one spelling of the path.
    """
    value = raw.replace("\\", "/")
    root = os.path.abspath(project_root)
    folder = os.path.abspath(backlog_dir)
    if "/" in value:
        candidate = os.path.abspath(value if os.path.isabs(value) else os.path.join(root, value))
    else:
        candidate = os.path.abspath(os.path.join(folder, value))
    if os.path.normcase(os.path.dirname(candidate)) != os.path.normcase(folder):
        return None
    return backlog_dir / os.path.basename(candidate)


def _folder_from_project_root(folder: Path, project_root: Path) -> str:
    """Return `folder` as a `/`-separated path from `project_root`, for messages."""
    try:
        return os.path.relpath(os.path.abspath(folder), os.path.abspath(project_root)).replace("\\", "/")
    except ValueError:  # different drives: no relative form exists
        return Path(folder).as_posix()


def create_backlog_item(args) -> None:
    """Create a new backlog item: write its BLI file (if absent) and nothing else.

    The index is a build artifact that generate_backlog_index.py --write
    produces from every item file's frontmatter, so --create never appends a
    row to it -- only the item file is written. On success it prints the
    regenerate command, so a hand-run user is told the index is now stale.

    In create mode --status is optional and defaults to NOT_STARTED (the open/not-started
    state) — "Open" is not a member of VALID_STATUSES, and the backlog-item template and
    backlog handler both stamp new items NOT_STARTED, so the file and a regenerated index
    row agree.
    """
    missing = [
        name
        for name, val in (
            ("--id", args.id),
            ("--feature", args.feature),
            ("--priority", args.priority),
            ("--abbrev", args.abbrev),
            ("--files", args.files),
        )
        if not val
    ]
    if missing:
        print(
            f"Error: --create requires {', '.join(missing)}.",
            file=sys.stderr,
        )
        sys.exit(1)

    status = (args.status or "NOT_STARTED").upper()
    if status not in VALID_STATUSES:
        print(
            f"Error: Invalid status '{args.status}'. "
            f"Valid values: {', '.join(sorted(VALID_STATUSES))}",
            file=sys.stderr,
        )
        sys.exit(1)

    feature = args.feature.strip()
    # The funnel for the title cap: measured on the frontmatter-ESCAPED
    # form, matching what the generator's `_strip_quotes` reads back on
    # regeneration -- it strips only the enclosing quote pair and never
    # unescapes an inner `\"` or `\\`, so the escaped string IS the length
    # the generator measures and truncates against. Checking the raw
    # feature length here would let a quote- or backslash-heavy title pass
    # this rejection and still get silently truncated on the next
    # `--write` -- exactly the "never silently truncated" invariant this
    # rejection exists to hold. TITLE_MAX_LEN is the one constant, defined
    # in generate_backlog_index.py and imported here, so the writer's
    # rejection and the generator's own truncation can never drift to two
    # different numbers.
    title = _escape_title(feature)
    if len(title) > TITLE_MAX_LEN:
        print(
            f"Error: --feature escapes to {len(title)} characters "
            f"({len(feature)} raw) in frontmatter, exceeding the "
            f"{TITLE_MAX_LEN}-character cap the generator renders against. "
            f"Shorten it, or remove the quote/backslash characters that "
            f"grow it under escaping -- the narrative belongs in the "
            f"item's body (## Summary, ## Problem), never in the title.",
            file=sys.stderr,
        )
        sys.exit(1)

    priority = args.priority
    abbrev = args.abbrev.strip()
    files_list = [f.strip() for f in args.files.split(";") if f.strip()]
    if not files_list:
        print("Error: --files must name at least one file.", file=sys.stderr)
        sys.exit(1)
    allocate_next = args.id == "next"
    if allocate_next and files_list[0].count("NNN") != 1:
        print(
            "Error: --id next needs the literal NNN in the first --files entry, "
            "for example BB-NNN-01-Domain-Topic.md. Nothing was written.",
            file=sys.stderr,
        )
        sys.exit(1)
    if not allocate_next and "NNN" in files_list[0]:
        print(
            "Error: --files carries the literal NNN, which only --id next "
            "replaces. Pass --id next, or name the file with its id. "
            "Nothing was written.",
            file=sys.stderr,
        )
        sys.exit(1)

    config = load_config(Path(__file__))
    index_path = config["_index_path"]
    backlog_dir = config["_backlog_dir"]

    if not index_path.exists():
        print(f"Error: Backlog index not found at {index_path}", file=sys.stderr)
        sys.exit(1)

    # Read-only: the index is consulted for its predominant stored ID form,
    # never written back to.
    content = read_text_preserving_newlines(index_path)

    # Stored ID form: an explicit id_format config key wins; otherwise infer
    # the index's own predominant existing form (bare on an empty index). A
    # bare config.get() is enough here -- id_format is a plain optional
    # string, and the one check it needs (an unrecognized value) is announced
    # in place below, so a config_loader accessor would add a layer with
    # nothing to do.
    id_format = config.get("id_format")  # "prefixed" | "bare" | None
    prefix = ""
    if id_format is None:
        id_format, prefix = infer_predominant_id_form(content)  # "bare" on an empty index
    elif id_format == "prefixed":
        _, prefix = infer_predominant_id_form(content)
    elif id_format not in VALID_ID_FORMATS:
        # Announce, then continue with the existing permissive fallback --
        # NOT fatal, no non-zero exit. Same stderr convention as
        # score_backlog.py's computed-vs-written shortfall warning, which the
        # backlog handler already requires be surfaced verbatim rather than
        # swallowed.
        print(
            f"WARNING: unrecognized id_format '{id_format}' in config. "
            f"Accepted values: {', '.join(sorted(VALID_ID_FORMATS))}. "
            f"Falling back to 'bare' -- the new row's ID renders in the "
            f"legacy bare form.",
            file=sys.stderr,
        )
        id_format = "bare"

    # The id computation, the duplicate guard and the write run under one
    # creation lock, so two concurrent --create calls can never claim one id.
    # Every check above needs no id and stays outside the lock, so a refused
    # call holds it only briefly. A sys.exit inside the region still runs the
    # lock's cleanup, so a refusal leaves no lock behind.
    try:
        with creation_lock(backlog_dir):
            item_id, bli_path = _create_under_lock(
                args.id, allocate_next, config, files_list, id_format, prefix,
                feature, priority, status, abbrev,
            )
    except CreationLockTimeout as e:
        print(f"Error: {e} Nothing was written.", file=sys.stderr)
        sys.exit(1)

    print(
        f"Created backlog item {item_id}: {feature} [{priority}/{status}/{abbrev}] "
        f"({bli_path.name}). Regenerate the index: generate_backlog_index.py --write"
    )


def _create_under_lock(
    raw_id, allocate_next, config, files_list, id_format, prefix,
    feature, priority, status, abbrev,
) -> tuple[str, Path]:
    """Allocate or render the id, run the duplicate guard, and write the file.

    The caller holds the creation lock. `--id next` takes the next free id
    from the index and the on-disk item files, and substitutes it for the
    literal NNN in the first --files entry. Returns (item_id, bli_path).
    """
    backlog_dir = config["_backlog_dir"]
    archive_dir = config["_archive_dir"]
    index_path = config["_index_path"]
    if allocate_next:
        next_n, all_ids = next_free_id(config)
        warn_if_no_numeric_id(all_ids)
        raw_id = f"{next_n:03d}"
        files_list = [files_list[0].replace("NNN", raw_id), *files_list[1:]]
    item_id = render_id(raw_id, id_format, prefix=prefix)

    # The generator's own frontmatter reader (`_normalize_id_text`, used by
    # `_extract_fields`/`scan_backlog`) requires a pure-digit id and raises
    # `GeneratorError("non-numeric id value ...")` on anything else --
    # proven empirically against the live generator (`--check` on a
    # `--create`d item under `id_format: prefixed` exits non-zero with
    # exactly that error). So regardless of id_format, the file's real,
    # generator-readable identity is always the bare form. Render THAT into
    # frontmatter, the collision key, and every message, rather than a
    # `--create`-only prefixed label the generator can never read back and
    # `--check`/`--write` would then fail on.
    item_id = render_id(item_id, "bare")

    # The duplicate-id guard reads from disk, not the hub alone: an id can
    # be "known" via a generated index file (hub, overflow leaf, Archive
    # shard) or via an on-disk item file's own frontmatter that hasn't been
    # folded into any of those yet.
    # The first --files entry is the new item file. It resolves against the
    # config-derived backlog folder and must land directly inside it; the
    # heading stem and the first Related link then carry the bare file name,
    # never the path the caller typed.
    bli_path = _resolve_bli_path(files_list[0], backlog_dir, config["_project_root"])
    if bli_path is None:
        expected = _folder_from_project_root(backlog_dir, config["_project_root"])
        print(
            f"Error: --files entry '{files_list[0]}' is not a file directly inside "
            f"the backlog folder '{expected}'. Give a bare file name "
            f"(BB-NNN-01-Domain-Topic.md) or a path from the project root such as "
            f"'{expected}/BB-NNN-01-Domain-Topic.md'. Nothing was written.",
            file=sys.stderr,
        )
        sys.exit(1)
    files_list = [bli_path.name, *files_list[1:]]
    key = normalize_id(item_id)
    existing_location = _known_ids_from_disk(backlog_dir, archive_dir, index_path).get(key)
    if existing_location is not None and Path(existing_location) == bli_path:
        # The only known holder of this id IS the --files target itself --
        # a re-run against the same file, not a collision with a DIFFERENT
        # one. The existing-file verification below decides whether that
        # file may actually be reused.
        existing_location = None
    if existing_location is None:
        known_from_index = {normalize_id(i) for i in collect_all_known_ids(config)}
        if key in known_from_index:
            existing_location = (
                "the backlog index -- the hub, a hub overflow leaf, or an "
                "Archive shard"
            )
    if existing_location is None and not allocate_next:
        # A linked worktree's item file has no index row until that worktree
        # regenerates. An allocated id already sits above every such file.
        existing_location = sibling_item_ids(backlog_dir, archive_dir, index_path).get(key)
    if existing_location:
        name_only = {
            str(path)
            for path, _id, from_name in iter_disk_item_ids(backlog_dir, archive_dir, index_path)
            if from_name
        }
        if existing_location in name_only:
            # The user opens that file and finds no readable id there.
            existing_location += "; id taken from its file name, its frontmatter has no readable id"
        print(
            f"Error: Item ID '{item_id}' already exists ({existing_location}).",
            file=sys.stderr,
        )
        sys.exit(1)

    # Write the BLI file from the template — never clobber a richer file the
    # handler may have already created in its Phase 7.3 flow. But an
    # existing file is only "richer", not someone else's: verify its OWN
    # frontmatter id actually matches before claiming it, so a stale or
    # mistyped --files argument can never silently misattribute another
    # item's file to this one.
    if bli_path.exists():
        try:
            existing_fm = _read_frontmatter_map(bli_path)
        except (GeneratorError, OSError, UnicodeDecodeError) as e:
            print(
                f"Error: {bli_path.name} already exists and its frontmatter "
                f"could not be read ({e}) -- refusing to claim it for item "
                f"{item_id}. Nothing was written.",
                file=sys.stderr,
            )
            sys.exit(1)
        existing_id = _frontmatter_id(existing_fm)
        if existing_id != normalize_id(item_id):
            print(
                f"Error: {bli_path.name} already exists and carries id "
                f"{existing_fm.get('id', '?')!r}, not {item_id!r} -- "
                f"refusing to overwrite or misattribute it. Nothing was "
                f"written.",
                file=sys.stderr,
            )
            sys.exit(1)
        print(f"  BLI file already exists, carries id {item_id}: {bli_path.name}")
    else:
        bli_path.parent.mkdir(parents=True, exist_ok=True)
        # Exclusive create: the open fails if any writer made the file since
        # the check above. No newline argument, so the bytes match what
        # write_text produced before (platform newline translation).
        text = _render_bli_file(item_id, feature, priority, status, abbrev, files_list)
        try:
            with open(bli_path, "x", encoding="utf-8") as handle:
                handle.write(text)
        except FileExistsError:
            print(
                f"Error: {bli_path.name} was created by another writer while "
                f"item {item_id} was being filed. Nothing was written.",
                file=sys.stderr,
            )
            sys.exit(1)
        print(f"  Created BLI file: {bli_path.name}")

    return item_id, bli_path


def _locate_single_item(item_id: str) -> tuple[Path, Path, Path, Path]:
    """Load config and return (item path, backlog_dir, archive_dir, index_path).

    Exits 1 when no item file, or more than one, carries the id.
    """
    config = load_config(Path(__file__))
    index_path = config["_index_path"]
    backlog_dir = config["_backlog_dir"]
    archive_dir = config["_archive_dir"]
    matches = _find_items_by_id(backlog_dir, archive_dir, index_path, item_id)
    if len(matches) != 1:
        print(
            f"Error: expected one item file for ID '{item_id}' under {backlog_dir} "
            f"or {archive_dir}, found {len(matches)}.",
            file=sys.stderr,
        )
        sys.exit(1)
    return matches[0][0], backlog_dir, archive_dir, index_path


def mark_needs_plan(item_id: str) -> None:
    """`--mark-needs-plan`: write `needs_plan: true` into the item's frontmatter."""
    path, _backlog_dir, _archive_dir, _index_path = _locate_single_item(item_id)
    result = set_frontmatter_key(path, "needs_plan", "true")
    if result.outcome in ("absent_file", "no_frontmatter"):
        print(
            f"Error: needs_plan NOT written for {path.name} ({result.outcome}): {result.path}",
            file=sys.stderr,
        )
        sys.exit(1)
    print(
        f"Marked item {item_id} needs_plan: true (frontmatter only -- regenerate "
        f"the index with generate_backlog_index.py --write)"
    )


# A placement_approved entry holding one of these gets double quotes, so the
# flow list `[a, b]` stays one token per path for both readers.
_PLACEMENT_QUOTE_CHARS = "#:[]{}"


def _placement_entry(path: str) -> str:
    """One `placement_approved` list entry, double-quoted when it needs it."""
    if any(c in path for c in _PLACEMENT_QUOTE_CHARS):
        return f'"{path}"'
    return path


def approve_placement(item_id: str, raw_paths: list[str]) -> None:
    """`--approve-placement`: union PATH values into the item's `placement_approved`.

    The old and new paths go through `scoped_rules._approved_paths`, the
    reader's own normalizer, so a `./p`, a backslash and an absolute in-root
    spelling of a path agree. The sorted union is written as a flow list.
    Exits 1 and writes nothing for a missing item, an item with no
    frontmatter, a path outside the project root and a path holding a comma
    (both readers split a list on commas).
    """
    path, _backlog_dir, _archive_dir, _index_path = _locate_single_item(item_id)
    project_root = Path(load_config(Path(__file__))["_project_root"])

    wanted: set[str] = set()
    for raw in raw_paths:
        if "," in raw:
            print(
                f"Error: placement_approved NOT written for {path.name}: "
                f"the path holds a comma: {raw!r}",
                file=sys.stderr,
            )
            sys.exit(1)
        normalized = _approved_paths([raw], project_root)
        if not normalized:
            print(
                f"Error: placement_approved NOT written for {path.name}: "
                f"the path is empty or outside the project root: {raw!r}",
                file=sys.stderr,
            )
            sys.exit(1)
        wanted |= normalized

    content = read_text_preserving_newlines(path).lstrip("\ufeff")
    open_match = _OPEN_FENCE_RE.match(content)
    close_match = _CLOSE_FENCE_RE.search(content, open_match.end()) if open_match else None
    if open_match is None or close_match is None:
        print(
            f"Error: placement_approved NOT written for {path.name} (no_frontmatter): {path}",
            file=sys.stderr,
        )
        sys.exit(1)
    frontmatter = content[open_match.end() : close_match.start()].replace("\r\n", "\n")
    existing_value = (parse_frontmatter_map(frontmatter) or {}).get("placement_approved")
    existing = _approved_paths(existing_value, project_root)

    union = existing | wanted
    if union == existing:
        print(
            f"Item {item_id} placement_approved unchanged: "
            f"{', '.join(sorted(existing))}"
        )
        return

    value = "[" + ", ".join(_placement_entry(p) for p in sorted(union)) + "]"
    result = set_frontmatter_key(path, "placement_approved", value)
    if result.outcome in ("absent_file", "no_frontmatter"):
        print(
            f"Error: placement_approved NOT written for {path.name} "
            f"({result.outcome}): {result.path}",
            file=sys.stderr,
        )
        sys.exit(1)
    print(
        f"Approved placement for item {item_id}: {', '.join(sorted(union - existing))} "
        f"(frontmatter only -- regenerate the index with generate_backlog_index.py --write)"
    )


class ResolutionFileError(Exception):
    """A `--resolution-file` that is missing, unreadable or empty."""


def read_resolution_file(path: Path) -> str:
    """The `--resolution-file` text, the one reader both writers share.

    Read as `utf-8-sig`, so a byte-order mark never reaches the item body.
    Raises ResolutionFileError when the file is missing, unreadable or
    empty; each caller turns that into its own exit-1 path.
    """
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        raise ResolutionFileError(f"--resolution-file could not be read: {path} ({e})") from e
    if not text.strip():
        raise ResolutionFileError(f"--resolution-file is empty: {path}")
    return text


def append_resolution_after_close(
    backlog_dir: Path, archive_dir: Path, index_path: Path, item_id: str, text: str
) -> None:
    """Re-locate the item after the archive move and append its resolution.

    A fresh lookup, because the path found before the move is stale once
    the file has moved into Archive/.
    """
    matches = _find_items_by_id(backlog_dir, archive_dir, index_path, item_id)
    if len(matches) != 1:
        print(
            f"Error: Resolution NOT written: expected one item file for ID "
            f"'{item_id}' after the move, found {len(matches)}.",
            file=sys.stderr,
        )
        sys.exit(1)
    result = append_resolution_section(matches[0][0], text)
    if result.outcome == "absent_file":
        print(f"Error: Resolution NOT written: {result.path} is missing.", file=sys.stderr)
        sys.exit(1)
    if result.outcome == "appended":
        print("Resolution: appended")
    elif result.outcome == "closed_block":
        print("Resolution: section present, dated close block appended")
    else:
        print("Resolution: section already present, left unchanged")


NOTES_HEADING = "## Notes"
COMPLETES_SUFFIX = " (completes the fix)"
_SHA_RE = re.compile(r"[0-9a-f]{7,64}")
_FIXED_IN_RE = re.compile(r"Fixed in:[ \t]*([0-9a-fA-F]{7,64})\b")


def _normalize_sha(raw: str) -> str | None:
    """A commit sha as lower-case hex of 7 to 64 characters, or None.

    A short sha under 7 characters is ambiguous in any real repository, and a
    ref name such as `HEAD` is not a commit, so both return None.
    """
    candidate = raw.strip().lower()
    return candidate if _SHA_RE.fullmatch(candidate) else None


def _validate_fixed_in(args) -> list[tuple[str, bool]]:
    """Check the `--fixed-in` and `--completes` arguments before anything is written.

    Returns the ordered `(sha, completes)` entries, one per distinct sha.
    Exits 1 with nothing written on any of these: a sha that is not 7 to 64
    hex characters, a `--completes` value absent from `--fixed-in`, a
    `--completes` without a `--fixed-in`, a `--status` other than COMPLETE,
    and a combination with `--create`.
    """
    refusal = None
    shas: list[str] = []
    for raw in args.fixed_in or []:
        sha = _normalize_sha(raw)
        if sha is None:
            refusal = (
                f"--fixed-in '{raw}' is not a commit sha (7 to 64 hex characters)."
            )
            break
        if sha not in shas:
            shas.append(sha)
    completes: set[str] = set()
    if refusal is None:
        for raw in args.completes or []:
            sha = _normalize_sha(raw)
            if sha is None:
                refusal = (
                    f"--completes '{raw}' is not a commit sha (7 to 64 hex characters)."
                )
                break
            if sha not in shas:
                refusal = f"--completes '{raw}' is not one of the --fixed-in shas."
                break
            completes.add(sha)
    if refusal is None and args.create:
        refusal = "--fixed-in and --completes cannot be combined with --create."
    if refusal is None and args.status and args.status.upper() != "COMPLETE":
        refusal = "--fixed-in and --completes need an item that is COMPLETE."
    if refusal is not None:
        print(f"Error: {refusal} Nothing was written.", file=sys.stderr)
        sys.exit(1)
    return [(sha, sha in completes) for sha in shas]


def append_fixed_in_notes(
    path: Path, entries: list[tuple[str, bool]]
) -> tuple[SyncStatusResult, list[str], list[str]]:
    """Append one dated `Fixed in:` bullet per sha under the item's `## Notes`.

    Returns `(result, recorded, skipped)`. The result outcome is:
      - "appended": at least one new bullet was written.
      - "exists": every sha was already recorded under `## Notes`, so
        nothing was written and a retry never stacks a copy.
      - "absent_file": path does not exist.
    A recorded sha matches a new one when either is a prefix of the other, so
    a short and a full sha of one commit do not both land. A completing sha
    carries the suffix ` (completes the fix)`. A `## Notes` section that is
    absent is created before `## Related`, else before the footer's thematic
    break, else at the end of the file. The writes use the file's own line
    endings.
    """
    if not path.exists():
        return SyncStatusResult("absent_file", path), [], []
    raw = read_text_preserving_newlines(path)
    eol = "\r\n" if "\r\n" in raw else "\n"
    lf_raw = raw.replace("\r\n", "\n")
    lines = lf_raw.split("\n")
    span = _section_span(lf_raw, NOTES_HEADING)
    section_text = "\n".join(lines[span[0]:span[1]]) if span else ""
    seen = [m.group(1).lower() for m in _FIXED_IN_RE.finditer(section_text)]
    date = datetime.now().astimezone().date().isoformat()
    recorded: list[str] = []
    skipped: list[str] = []
    bullets: list[str] = []
    for sha, completes in entries:
        if any(old.startswith(sha) or sha.startswith(old) for old in seen):
            skipped.append(sha)
            continue
        recorded.append(sha)
        bullets.append(
            f"- {date}: Fixed in: {sha}" + (COMPLETES_SUFFIX if completes else "")
        )
    if not recorded:
        return SyncStatusResult("exists", path), recorded, skipped

    if span is not None:
        # After the section's last text line, before the blank lines that
        # separate it from the next heading.
        at = span[1]
        while at > span[0] + 1 and not lines[at - 1].strip():
            at -= 1
        added = ([""] if at == span[0] + 1 else []) + bullets
        new_lines = lines[:at] + added + lines[at:]
    else:
        flags = fence_flags(lf_raw)
        related = next(
            (n for n, (line, fenced) in enumerate(zip(lines, flags))
             if not fenced and line.rstrip() == "## Related"),
            None,
        )
        footer = next(
            (n for n in range(len(lines) - 1, 0, -1)
             if not flags[n] and lines[n].rstrip() == "---"
             and all(not tail.strip() or tail.lstrip().startswith(("*", "_"))
                     for tail in lines[n + 1:])),
            None,
        )
        at = related if related is not None else footer
        block = [NOTES_HEADING, "", *bullets, ""]
        if at is None:
            body = lines[:-1] if lines and lines[-1] == "" else lines
            new_lines = body + ([""] if body and body[-1].strip() else []) + block
        else:
            lead = [""] if at > 0 and lines[at - 1].strip() else []
            new_lines = lines[:at] + lead + block + lines[at:]
    write_text_preserving_newlines(path, "\n".join(new_lines).replace("\n", eol))
    return SyncStatusResult("appended", path), recorded, skipped


def record_fixed_in(
    backlog_dir: Path,
    archive_dir: Path,
    index_path: Path,
    item_id: str,
    entries: list[tuple[str, bool]],
    *,
    require_complete: bool,
) -> None:
    """Locate the item by id and record its fixing commits under `## Notes`.

    With `require_complete`, an item whose status is not COMPLETE is refused
    and nothing is written. A fresh lookup, because a close that ran first
    has moved the file into `Archive/`.
    """
    matches = _find_items_by_id(backlog_dir, archive_dir, index_path, item_id)
    if len(matches) != 1:
        print(
            f"Error: Fixed in NOT written: expected one item file for ID "
            f"'{item_id}' under {backlog_dir} or {archive_dir}, found {len(matches)}.",
            file=sys.stderr,
        )
        sys.exit(1)
    path, status = matches[0]
    if require_complete and status.upper() != "COMPLETE":
        print(
            f"Error: item {item_id} is {status or 'without a status'}, not COMPLETE. "
            f"--fixed-in records a fix on a completed item. Nothing was written.",
            file=sys.stderr,
        )
        sys.exit(1)
    result, recorded, skipped = append_fixed_in_notes(path, entries)
    if result.outcome == "absent_file":
        print(f"Error: Fixed in NOT written: {result.path} is missing.", file=sys.stderr)
        sys.exit(1)
    for sha in recorded:
        print(f"Fixed in: recorded {sha}")
    for sha in skipped:
        print(f"Fixed in: {sha} already recorded, left unchanged")


def main():
    parser = argparse.ArgumentParser(
        description="Update a backlog item's status in the index markdown."
    )
    parser.add_argument(
        "--config",
        type=str,
        default=None,
        help="Path to config.yaml; overrides default config search.",
    )
    parser.add_argument(
        "--id",
        required=True,
        help=(
            "Item ID (e.g., 003). In --create mode, 'next' allocates the next "
            "free id under the creation lock and substitutes it for the "
            "literal NNN in the first --files entry."
        ),
    )
    parser.add_argument(
        "--status",
        required=False,
        help=(
            f"New status. Valid: {', '.join(sorted(VALID_STATUSES))}. "
            "Required for a status update; in --create mode it is optional "
            "and defaults to NOT_STARTED."
        ),
    )
    parser.add_argument(
        "--create",
        action="store_true",
        help="Create a new backlog item (writes the item file only; regenerate the index with generate_backlog_index.py --write) instead of updating an existing item's status.",
    )
    parser.add_argument("--feature", help="Feature / recommendation summary (required when --create).")
    parser.add_argument(
        "--priority",
        choices=["High", "Medium", "Low"],
        help="Priority (required when --create).",
    )
    parser.add_argument("--abbrev", help="Domain abbreviation (required when --create).")
    parser.add_argument(
        "--files",
        help=(
            "Files, semicolon-separated (required when --create). The first is the new BLI file "
            "written from the template. It must sit directly inside the backlog folder: give a "
            "bare file name, or a path from the project root, or an absolute path. A path "
            "elsewhere is refused and nothing is written. Later entries are affected-file "
            "references and are listed under Related as given."
        ),
    )
    parser.add_argument(
        "--mark-needs-plan",
        action="store_true",
        dest="mark_needs_plan",
        help="Write needs_plan: true into the item's frontmatter (needs --id; refuses --status and --create).",
    )
    parser.add_argument(
        "--approve-placement",
        action="append",
        default=None,
        dest="approve_placement",
        metavar="PATH",
        help=(
            "Repeatable. Union PATH into the item's placement_approved frontmatter list, the "
            "destinations the user confirmed at the placement gate (needs --id; stands alone)."
        ),
    )
    parser.add_argument(
        "--resolution-file",
        type=Path,
        default=None,
        dest="resolution_file",
        help=(
            f"With --status=COMPLETE: a file whose text is appended under {RESOLUTION_HEADING} "
            "in the item file after the archive move (a no-op when the section exists)."
        ),
    )

    parser.add_argument(
        "--fixed-in",
        action="append",
        default=None,
        dest="fixed_in",
        metavar="SHA",
        help=(
            f"Repeatable. Append a dated `Fixed in: SHA` line under {NOTES_HEADING} of a "
            "COMPLETE item, archived or not, and skip a sha already recorded. Give it "
            "alone on an item that is already closed, or with --status=COMPLETE. The sha "
            "is 7 to 64 hex characters."
        ),
    )
    parser.add_argument(
        "--completes",
        action="append",
        default=None,
        dest="completes",
        metavar="SHA",
        help=(
            f"Repeatable. Mark a --fixed-in sha with `{COMPLETES_SUFFIX.strip()}`. "
            "Each value must also be given to --fixed-in."
        ),
    )

    args = parser.parse_args()

    if args.approve_placement:
        if (
            args.status
            or args.create
            or args.mark_needs_plan
            or args.resolution_file is not None
            or args.fixed_in
            or args.completes
        ):
            print(
                "Error: --approve-placement stands alone: give no --status, --create, "
                "--mark-needs-plan, --resolution-file, --fixed-in or --completes.",
                file=sys.stderr,
            )
            sys.exit(1)
        approve_placement(args.id, args.approve_placement)
        return

    if args.mark_needs_plan:
        if (
            args.status
            or args.create
            or args.resolution_file is not None
            or args.fixed_in
            or args.completes
        ):
            print(
                "Error: --mark-needs-plan stands alone: give no --status, --create, "
                "--resolution-file, --fixed-in or --completes.",
                file=sys.stderr,
            )
            sys.exit(1)
        mark_needs_plan(args.id)
        return

    fixed_in_entries: list[tuple[str, bool]] = []
    if args.fixed_in or args.completes:
        fixed_in_entries = _validate_fixed_in(args)

    if args.resolution_file is not None and (
        args.create or (args.status or "").upper() != "COMPLETE"
    ):
        print("Error: --resolution-file requires --status=COMPLETE.", file=sys.stderr)
        sys.exit(1)

    # --create takes a fully separate path: build a new item rather than update one.
    if args.create:
        create_backlog_item(args)
        return

    if fixed_in_entries and not args.status:
        # Stand-alone: the squash-merge commit exists only after the close,
        # so this runs on an item that is already COMPLETE (archived or not).
        config = load_config(Path(__file__))
        record_fixed_in(
            config["_backlog_dir"],
            config["_archive_dir"],
            config["_index_path"],
            args.id,
            fixed_in_entries,
            require_complete=True,
        )
        return

    if not args.status:
        print(
            "Error: --status is required (unless --create is used).",
            file=sys.stderr,
        )
        sys.exit(1)

    if args.status.upper() not in VALID_STATUSES:
        print(
            f"Error: Invalid status '{args.status}'. "
            f"Valid values: {', '.join(sorted(VALID_STATUSES))}",
            file=sys.stderr,
        )
        sys.exit(1)

    new_status = args.status.upper()

    # Read the resolution text before any write, so a missing or empty file
    # fails the command with the item untouched.
    resolution_text = None
    if args.resolution_file is not None:
        try:
            resolution_text = read_resolution_file(args.resolution_file)
        except ResolutionFileError as e:
            print(f"Error: {e}", file=sys.stderr)
            sys.exit(1)

    # Load config
    config = load_config(Path(__file__))
    index_path = config["_index_path"]
    backlog_dir = config["_backlog_dir"]
    archive_dir = config["_archive_dir"]

    if not index_path.exists():
        print(f"Error: Backlog index not found at {index_path}", file=sys.stderr)
        sys.exit(1)

    # Disk-based lookup: the index is a build artifact generate_backlog_index.py
    # --write produces from every item file's frontmatter, so it is never read
    # here for the item's status or its file location -- a closed item's row
    # never even exists in the hub (it renders only into an Archive shard),
    # and a hub that hasn't been regenerated since the last edit is stale.
    matches = _find_items_by_id(backlog_dir, archive_dir, index_path, args.id)
    if not matches:
        print(
            f"Error: No item file found on disk for ID '{args.id}' under "
            f"{backlog_dir} or {archive_dir}.",
            file=sys.stderr,
        )
        sys.exit(1)

    if len(matches) > 1:
        # Duplicate ids are an anomaly reconcile_backlog.py also never acts
        # on (`detect_drift`'s "id also carried by ..." case) -- refuse
        # rather than non-atomically rewrite several files for one id. A
        # human decides which file is the real item.
        listed = ", ".join(str(path) for path, _ in matches)
        print(
            f"Error: {len(matches)} item files carry id '{args.id}' -- "
            f"refusing to update any of them: {listed}",
            file=sys.stderr,
        )
        sys.exit(1)

    path, old_status = matches[0]
    paths = [path]

    # Verify the move CAN succeed BEFORE writing anything. Checked ahead of
    # both branches below, so a refused move never leaves an open item
    # stranded in Archive/, a closed item stranded outside it, or synced
    # frontmatter describing a location the file never reached.
    blocked = _blocked_moves(backlog_dir, archive_dir, paths, new_status)
    if blocked:
        for filename in blocked:
            print(
                f"Error: {filename}'s destination already exists -- "
                f"refusing to move it, and refusing to write its "
                f"frontmatter for a move that cannot complete.",
                file=sys.stderr,
            )
        sys.exit(1)

    if old_status == new_status:
        print(f"Item {args.id} already has status {new_status}. No change.")
        # The status write is a true no-op, but archival is state-coupled, not
        # transition-coupled, in EITHER direction: an item whose file ALREADY
        # carries COMPLETE/CLOSED may still be stranded outside Archive/ (e.g.
        # a closeout that hand-edited the frontmatter without going through
        # this script), and an OPEN item's file may be stranded INSIDE
        # Archive/ the same way. Reconcile the location even on a no-op
        # status change so the invariant holds by state -- this is precisely
        # the reconciliation call an operator reaches for, and it used to hit
        # the early-return and no-op. The frontmatter is left untouched; only
        # the file location is healed.
        results = _reconcile_archive_state(backlog_dir, archive_dir, paths, new_status)
        failed_move = [r for r in results if not r[1]]
        if failed_move:
            for filename, _success, message in failed_move:
                print(f"Error: {filename} could not be moved: {message}", file=sys.stderr)
            sys.exit(1)
        # A retry after a partial close lands here: append, or no-op when the
        # section is already present, and report either way.
        if resolution_text is not None:
            append_resolution_after_close(
                backlog_dir, archive_dir, index_path, args.id, resolution_text
            )
        if fixed_in_entries:
            record_fixed_in(
                backlog_dir, archive_dir, index_path, args.id, fixed_in_entries,
                require_complete=True,
            )
        return

    # Sync every matched file's frontmatter BEFORE reporting success or
    # touching the file's location. Frontmatter is now the only record of
    # status, so a failed sync is a failed command -- never archived, and
    # never reported as "Updated" first.
    sync_results = [(path, sync_yaml_status(path, new_status)) for path in paths]
    failed = [(path, result) for path, result in sync_results if result.outcome != "changed"]
    if failed:
        for path, result in failed:
            print(
                f"Error: YAML status NOT synced for {path.name} "
                f"({result.outcome}): {result.path}",
                file=sys.stderr,
            )
        sys.exit(1)

    print(
        f"Updated item {args.id} status: {old_status} → {new_status} "
        f"(frontmatter only -- the index is a generated artifact; "
        f"regenerate it with generate_backlog_index.py --write)"
    )
    for path in paths:
        print(f"  YAML status synced: {path.name}")

    move_results = _reconcile_archive_state(backlog_dir, archive_dir, paths, new_status)
    failed_move = [r for r in move_results if not r[1]]
    if failed_move:
        for filename, _success, message in failed_move:
            print(f"Error: {filename} could not be moved: {message}", file=sys.stderr)
        sys.exit(1)

    if resolution_text is not None:
        append_resolution_after_close(
            backlog_dir, archive_dir, index_path, args.id, resolution_text
        )
    if fixed_in_entries:
        record_fixed_in(
            backlog_dir, archive_dir, index_path, args.id, fixed_in_entries,
            require_complete=True,
        )


if __name__ == "__main__":
    main()
