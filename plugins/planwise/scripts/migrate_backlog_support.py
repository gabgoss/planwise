#!/usr/bin/env python3
"""Helpers for `migrate_backlog_index.py`: recognise the hand-authored index,
compare rows with frontmatter, extract the changelog footer, classify prose
against an item body, and stage writes. Only `replace_all` changes a target."""
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from atomic_replace import discard_temp, replace_retrying
from backlog_index_budget import _measure
from backlog_index_schema import _changelog_filename, _index_naming
from markdown_parser import split_row_raw
from read_limits import (
    READ_BYTE_WARN,
    READ_FILE_BYTE_CAP,
    READ_PAGE_CAP_TOKENS,
    READ_TOKEN_WARN,
)
from reconcile_common import read_text_preserving_newlines as read_text


class Refusal(Exception):
    """A recognise-or-refuse stop. ``reason`` says what was found; ``fix``
    names the edit that closes it. A reason written as ``"<reason> -- <fix>"``
    is split on the last ``" -- "``, the split the consumers used before.
    A refusal with no fix is a defect at construction time, so it raises
    TypeError here rather than printing a banner whose fix line repeats
    its reason."""

    def __init__(self, reason: str, fix: str | None = None, *, question: dict | None = None):
        if fix is None and " -- " in reason:
            reason, fix = reason.rsplit(" -- ", 1)
        if not fix:
            raise TypeError(f"Refusal without a fix: {reason!r}")
        self.reason, self.fix, self.question = reason, fix, question
        super().__init__(f"{reason} -- {fix}")


SHINGLE_N = 5
DEFAULT_HIGH = 0.75
DEFAULT_LOW = 0.35
LEGACY_HEADING = "## Backlog Items"
NOTES_HEADING = "## Migration Notes"
NOTES_HEADING_DEPS = "## Dependency Notes (migrated from the backlog index)"
MIGRATED_HEADER = ["ID", "Title", "Priority", "Status", "Domain", "Created", "Blocks", "Score", "File"]
COLUMN_ROLES = {"id": "id", "feature": "feature", "title": "feature", "priority": "priority", "status": "status",
                "abbrev": "abbrev", "domain": "abbrev", "created": "created", "blocks": "blocks",
                "score": "score", "files": "file", "file": "file"}  # legacy column name -> role
REQUIRED_ROLES = ("id", "feature", "file")
COMPARED_ROLES = ("priority", "status", "abbrev", "created", "blocks")  # rendered from frontmatter
FOOTER_RE = re.compile(rb"(?m)^\*Last Updated:[^\r\n]*")
FOOTER_TEXT_RE = re.compile(r"(?m)^\*Last Updated:[^\r\n]*")
POINTER_RE = re.compile(r"^\*Last Updated: \d{4}-\d{2}-\d{2} — moved to \[([^\]]+)\]\(([^)]+)\)\*$")
PREFIX = b"*Last Updated:"
MARKER = b"Prior entry:"
SEP_RE = re.compile(r"^\|[-\s|:]+\|$")
_LINK_RE = re.compile(r"\[([^\]]*)\]\(([^)]+)\)")
_BOLD_RE = re.compile(r"\*\*(.*?)\*\*")
_CODE_RE = re.compile(r"`([^`]*)`")
_PUNCT_RE = re.compile(r"[^\w\s]")
_WS_RE = re.compile(r"\s+")
_DIGITS_RE = re.compile(r"\d+")
# A Blocks cell may hold only ids and separators, a dash, or "none". Other
# text in it is prose the regeneration would drop. An id may carry a prefix.
_CELL_ID = r"(?:[A-Za-z]+-)?\d+"
_BLOCKS_TEXT_RE = re.compile(rf"({_CELL_ID}([\s,;]+{_CELL_ID})*)?|[-–—]|none", re.IGNORECASE)
# A '## Dependencies' Blocks cell may also end in one parenthetical note. The items table
# never accepts one, so its note could not be moved.
_DEP_CELL_RE = re.compile(rf"(?P<ids>{_CELL_ID}(?:[\s,;]+{_CELL_ID})*|[-–—]|none)?\s*(?:\((?P<note>[^()]*)\))?",
                          re.IGNORECASE)
_CELL_ID_RE = re.compile(r"(?:([A-Za-z]+)-)?(\d+)")
_FILES_GLUE_RE = re.compile(r"[\s,;]+|<br\s*/?>", re.IGNORECASE)
_ABBREV_RE = re.compile(r"[A-Z][A-Z0-9]*")  # the shape an item file name's abbrev segment takes
_ABBREV_CELL_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*")  # an Abbrev cell that carries a value, in any case
_ROW_ID_RE = re.compile(r"(?:([A-Za-z]+)-)?(\d{3,})(?:-(\d{2}))?")  # an ID cell: "012", "012-03", "ITEM-012-03"
_EXACT_DROP = str.maketrans("", "", "*_`")
_SENT_SPLIT_RE = re.compile(r"(?:(?<=[.!?])|(?<=[.!?]\*\*)|(?<=[.!?]`))\s+(?=[A-Z0-9`\"'(\[*_-])")

# Module-level aliases so a test can inject a failure into one phase.
_mkstemp = tempfile.mkstemp
_replace = replace_retrying


# --- table recognition ---

def row_cells(line: str) -> list:
    segs = split_row_raw(line.strip())
    if segs and segs[0] == "":
        segs = segs[1:]
    if segs and segs[-1] == "":
        segs = segs[:-1]
    return [s.strip() for s in segs]


def find_table(lines: list, after_heading: str | None = None):
    """Return (header_cells, header_index) of the first table after `after_heading`, else (None, None)."""
    start = 0
    if after_heading is not None:
        hits = [i for i, raw in enumerate(lines) if raw.strip() == after_heading]
        if not hits:
            return None, None
        start = hits[0] + 1
    for i in range(start, len(lines)):
        s = lines[i].strip()
        if after_heading is not None and s.startswith("## "):
            return None, None
        if s.startswith("|"):
            if i + 1 < len(lines) and SEP_RE.match(lines[i + 1].strip()):
                return row_cells(lines[i]), i
            return None, None
    return None, None


def iter_rows(lines: list, header_idx: int) -> list:
    """Every line of the table body, with its cells. Nothing is skipped."""
    end = header_idx + 2
    while end < len(lines) and lines[end].strip().startswith("|"):
        end += 1
    return [(i, row_cells(lines[i])) for i in range(header_idx + 2, end)]


def column_map(header: list):
    """Map each role to its column index. Returns (roles, None) or (None, reason)."""
    roles = {}
    for i, name in enumerate(header):
        role = COLUMN_ROLES.get(name.strip().lower())
        if role is None:
            return None, f"unrecognised column {name!r} in the '{LEGACY_HEADING}' table"
        if role in roles:
            return None, f"column {name!r} repeats the role of another column"
        roles[role] = i
    missing = [r for r in REQUIRED_ROLES if r not in roles]
    if missing:
        return None, f"'{LEGACY_HEADING}' table lacks required column role(s): {', '.join(missing)}"
    return roles, None


def classify_shape(text: str):
    """Return (shape, detail). `shape` is "legacy", "migrated" or
    "unrecognized". `detail` is (header_idx, roles) for "legacy", else a reason."""
    lines = text.split("\n")
    if not any(raw.strip() == LEGACY_HEADING for raw in lines):
        header, _ = find_table(lines)
        if header == MIGRATED_HEADER:
            return "migrated", None
        if header is None:
            return "unrecognized", "no markdown table found in the index"
        return "unrecognized", f"table header {header!r} matches neither the legacy nor the generated shape"
    header, header_idx = find_table(lines, LEGACY_HEADING)
    if header is None:
        return "unrecognized", f"'{LEGACY_HEADING}' heading present but no table follows it"
    roles, err = column_map(header)
    if err:
        return "unrecognized", err
    footers = FOOTER_TEXT_RE.findall(text)
    if len(footers) != 1:
        return "unrecognized", f"found {len(footers)} '*Last Updated:' footer line(s); expected exactly 1"
    return "legacy", (header_idx, roles)


def header_only_changelog(changelog_text: str, index_path: Path) -> bool:
    """True when a changelog holds nothing but its backlink line (the seed and the generator's bootstrap)."""
    return (changelog_text.lstrip(chr(0xFEFF)).replace("\r\n", "\n").strip()
            == f"[← {index_path.name}]({index_path.name})")


def changelog_state(text: str, shape: str, index_path: Path, changelog: Path) -> str:
    """missing | header-only | populated | foreign: what the changelog at `changelog` holds for the
    index text `text` of shape `shape`. A legacy footer that is not yet a pointer is `populated`
    only when the changelog equals the part 1 this footer would produce."""
    if not changelog.exists():
        return "missing"
    existing = read_text(changelog)
    if header_only_changelog(existing, index_path):
        return "header-only"
    if shape != "legacy" or POINTER_RE.match(FOOTER_TEXT_RE.search(text).group(0)):
        return "populated"
    segments = extract_changelog(index_path.read_bytes())["segments"]
    try:
        planned = split_changelog(segments, _index_naming(index_path), index_path.name, "\n")[0][1]
    except Refusal:
        return "foreign"
    return "populated" if existing.replace("\r\n", "\n") == planned else "foreign"


PENDING_PROSE = "pending-prose"


def refuse_unless_generated(index_path: Path, read_text, pending_prose=None) -> tuple[str, str] | None:
    """Classify the on-disk index at `index_path` via `classify_shape`.
    Returns `None` when the file is absent, classifies `migrated`, or is a
    `legacy`-shaped table whose single footer is already a migration
    pointer to THIS index's own changelog, and that changelog is
    `populated` per `changelog_state` (`migrate_backlog_index.py` has
    already extracted it, so only the table itself is left in the old
    shape). A pointer naming any other file, or a missing or header-only
    changelog, is refused. A pointer that passes is still refused as
    `PENDING_PROSE` when `pending_prose(text, header_idx)` returns any
    line, because the generator would drop that prose. Otherwise
    `(shape, detail)`, naming the shape a caller
    should refuse writing over or reading drift from. `read_text` and
    `pending_prose` are the caller's own functions, kept injectable rather
    than imported here, so this stays pure and prints nothing.
    `pending_prose` stays injected because its scan lives in
    `migrate_backlog_checks`, which imports this module."""
    if not index_path.exists():
        return None
    text = read_text(index_path)
    shape, detail = classify_shape(text)
    if shape == "migrated":
        return None
    if shape == "legacy":
        footer = FOOTER_TEXT_RE.search(text)
        pointer = POINTER_RE.match(footer.group(0)) if footer else None
        own = index_path.with_name(_changelog_filename(_index_naming(index_path)))
        if (pointer and own.name in (pointer.group(1), pointer.group(2))
                and changelog_state(text, shape, index_path, own) == "populated"):
            pending = pending_prose(text, detail[0]) if pending_prose else []
            if not pending:
                return None
            more = f" (and {len(pending) - 3} more)" if len(pending) > 3 else ""
            return PENDING_PROSE, "; ".join(pending[:3]) + more
    return shape, detail


def refusal_message(index_path: Path, shape: str, detail, config: dict, mode: str) -> str:
    """The generator's refusal text for an index `refuse_unless_generated`
    rejected; `mode` is "write" or "check". A hand-authored index points at
    `/planwise upgrade`. An unrecognized one names the classifier's reason
    and the migrator's read-only report instead, because the upgrade leaves
    that shape untouched too. A `PENDING_PROSE` index points at its changelog
    but still holds prose the generator would drop. `--replace-legacy`
    overwrites with no backup."""
    replace = " or pass --replace-legacy to overwrite it WITHOUT a backup."
    if shape == PENDING_PROSE:
        what = "--write would drop it" if mode == "write" else "the generator cannot read it as migrated"
        tail = f"; to discard it instead,{replace}" if mode == "write" else ""
        return (f"Error: {index_path} points at its changelog but still carries un-migrated prose ({detail}); "
                f"{what}. Run /planwise upgrade to move it into its item files first{tail}")
    if shape == "unrecognized":
        cfg = Path((config or {}).get("_planwise_root") or "{planwise_root}") / "config.yaml"
        tail = f"; to discard it instead,{replace}" if mode == "write" else ""
        return (f"Error: {index_path} has an unrecognized index shape ({detail}); /planwise upgrade will not "
                f"migrate it. Inspect it with: python {Path(__file__).with_name('migrate_backlog_index.py')} "
                f"--config {cfg} --report{tail}")
    if mode == "check":
        return f"Error: {index_path} is a hand-authored index ({shape}) — run /planwise upgrade to migrate it " \
               "before triage"
    return (f"Error: {index_path} is a hand-authored index ({shape}); --write would overwrite it. Run /planwise "
            "upgrade to migrate it (changelog footer, feature-cell prose and dependency notes are moved into their "
            f"homes first, with backups),{replace}")


# --- row versus frontmatter ---

def _strip_markdown(text: str) -> str:
    text = _LINK_RE.sub(r"\1", text)
    text = _BOLD_RE.sub(r"\1", text)
    return _CODE_RE.sub(r"\1", text)


def plain(cell: str) -> str:
    return _WS_RE.sub(" ", _strip_markdown(cell)).strip()


def ids_in(cell: str) -> list:
    return sorted({d.zfill(3) for d in _DIGITS_RE.findall(plain(cell))})


def row_id_parts(cell: str):
    """(prefix or None, NNN, NN or None) for an ID cell of the form "[{PREFIX}-]{NNN}[-{NN}]",
    else (None, the one id `ids_in` finds, None), else None when the cell names no single id."""
    m = _ROW_ID_RE.fullmatch(plain(cell))
    if m:
        return m.group(1), m.group(2), m.group(3)
    ids = ids_in(cell)
    return (None, ids[0], None) if len(ids) == 1 else None


def row_ids(cell: str) -> list:
    """The id an ID cell names, as a one-item list, else every id `ids_in` finds."""
    parts = row_id_parts(cell)
    return [parts[1]] if parts else ids_in(cell)


def blocks_text_ok(cell: str) -> bool:
    return bool(_BLOCKS_TEXT_RE.fullmatch(plain(cell)))


def dependency_cell_parts(cell: str):
    """(ids as (prefix or None, NNN) pairs, note text or "") for a '## Dependencies' Blocks cell
    of ids and at most one trailing parenthetical, else None. The note is the cell's own text
    inside that parenthetical, markup kept, when its plain form matches the parsed note."""
    m = _DEP_CELL_RE.fullmatch(plain(cell))
    if m is None:
        return None
    ids = [(prefix or None, digits.zfill(3)) for prefix, digits in _CELL_ID_RE.findall(m.group("ids") or "")]
    note, raw, depth = (m.group("note") or "").strip(), cell.strip(), 0
    if note and raw.endswith(")"):
        for i in range(len(raw) - 1, -1, -1):  # find the "(" that opens the trailing parenthetical
            depth += {")": 1, "(": -1}.get(raw[i], 0)
            if depth == 0:
                if plain(raw[i + 1:-1]) == note:
                    note = raw[i + 1:-1].strip()
                break
    return ids, note


def files_links(cell: str):
    """Return (links as (text, href) pairs, any text outside the links)."""
    return _LINK_RE.findall(cell), _FILES_GLUE_RE.sub("", _LINK_RE.sub("", cell))


def resolve_item_file(href: str, backlog_dir: Path, archive_dir: Path, index_dir: Path):
    name = Path(href.strip()).name
    for candidate in (index_dir / href.strip(), backlog_dir / href.strip(), backlog_dir / name, archive_dir / name):
        if candidate.is_file():
            return candidate.resolve()
    return None


def link_unit(text: str, href: str, index_dir: Path, item_dir: Path):
    """Return (the link rewritten relative to the item file, the target's file name)."""
    rel = Path(os.path.relpath(index_dir / href.strip(), item_dir)).as_posix()
    return f"[{text}]({rel})", Path(href.strip()).name


def link_listed(name: str, haystack: str) -> bool:
    return f"({name})" in haystack or f"/{name})" in haystack


def configured_abbrevs(config: dict):
    """The configured `abbreviations:` keys as a set, or None when none are configured."""
    configured = config.get("abbreviations")
    if isinstance(configured, (dict, list, tuple, set)) and configured:
        return {str(k) for k in configured}
    return None


def abbrev_usable(value: str, valid) -> bool:
    """True when `value` can stand as an abbrev: a configured one when `valid`
    is a set, else any value shaped like a file name's abbrev segment."""
    return bool(value) and (value in valid if valid is not None else bool(_ABBREV_RE.fullmatch(value)))


def case_match_abbrev(value: str, valid) -> str | None:
    """The configured key that equals `value` ignoring case, when `value` itself is not configured
    and exactly one key matches; else None."""
    if not valid or value in valid:
        return None
    hits = sorted(k for k in valid if k.lower() == value.lower())
    return hits[0] if len(hits) == 1 else None


ABBREV_SOURCES = ("file-name", "frontmatter", "index")  # an item's abbrev values, in precedence order
YAML_WORDS = frozenset({"YES", "NO", "ON", "OFF", "TRUE", "FALSE", "NULL"})  # PyYAML reads these bare as bool/null


def abbrev_token(value) -> str:
    """`value` stripped of quotes when it carries an abbrev in any case, else "" (empty, or not a token)."""
    value = str(value or "").strip().strip("\"'")
    return value if _ABBREV_CELL_RE.fullmatch(value) else ""


def decide_abbrev(seg, frontmatter, cell, configured) -> dict | None:
    """Settle one item's abbrev from its file name's segment, its frontmatter `abbrev:` and its index
    Abbrev cell, in that order. The first value in `configured` wins; a value that equals one configured
    key ignoring case counts as that key (source "config-match"). When none is configured, the file
    name's segment wins if shaped like one, else the frontmatter value, then the cell, uppercased.
    Returns {"value", "source", "from", "appended"}, `appended` when the winner is not configured, or
    None when no value can stand."""
    values = [(source, abbrev_token(v)) for source, v in zip(ABBREV_SOURCES, (seg, frontmatter, cell))]
    values = [(source, v) for source, v in values if v]
    for source, value in values:
        if configured and value in configured:
            return {"value": value, "source": source, "from": value, "appended": False}
        hit = case_match_abbrev(value, configured)
        if hit:
            return {"value": hit, "source": "config-match", "from": value, "appended": False}
    for source, value in values:
        candidate = value if source == "file-name" else value.upper()
        if _ABBREV_RE.fullmatch(candidate):
            return {"value": candidate, "source": source, "from": value, "appended": True}
    return None


_ABBREVIATIONS_LINE_RE = re.compile(r"abbreviations:\s*(#.*)?$")


def splice_abbreviations(data: bytes, added: list) -> bytes:
    """config.yaml's bytes with one `NAME: "description"` line per (name, description) in `added`,
    spliced after the last entry of the top-level `abbreviations:` block mapping. Each new line takes
    that entry's own line ending, and a file that ends without a newline still does. Every other byte
    is kept. Raises `Refusal` for a block this cannot extend: a byte-order mark on its line, flow style,
    two blocks, no indented entry, or a name YAML would not read back as text."""
    text = data.decode("utf-8")
    lines = text.split("\n")
    names = ", ".join(name for name, _d in added)
    by_hand = f"add {names} under abbreviations: in config.yaml by hand"
    words = [name for name, _d in added if name in YAML_WORDS]
    if words:
        raise Refusal(f"YAML reads a bare {', '.join(words)} as a boolean or null, not as an abbreviation",
                      f"rename that abbreviation, or add {', '.join(words)} under abbreviations: in config.yaml "
                      "by hand as a quoted key")
    if text.startswith("﻿") and lines[0].lstrip("﻿").startswith("abbreviations:"):
        raise Refusal("config.yaml starts with a byte-order mark on its abbreviations: line",
                      f"remove the byte-order mark from the start of config.yaml, or {by_hand}")
    starts = [i for i, line in enumerate(lines) if _ABBREVIATIONS_LINE_RE.match(line.rstrip("\r"))]
    if not starts:
        flow = any(re.match(r"abbreviations:\s*[{\[]", line) for line in lines)
        raise Refusal("config.yaml writes abbreviations: in flow style on one line" if flow
                      else "config.yaml has no top-level abbreviations: block mapping",
                      f"rewrite abbreviations: as a block mapping with one indented NAME: description line "
                      f"per key, or {by_hand}")
    if len(starts) > 1:
        raise Refusal("config.yaml has more than one top-level abbreviations: line",
                      f"merge them into one block, or {by_hand}")
    last = indent = None
    for j in range(starts[0] + 1, len(lines)):
        body = lines[j].rstrip("\r")
        if not body.strip() or body.lstrip().startswith("#"):
            continue
        if not body[0].isspace():
            break
        last, indent = j, indent or body[:len(body) - len(body.lstrip())]
    if last is None:
        raise Refusal("config.yaml's abbreviations: block has no indented entry to extend", by_hand)
    new = [f'{indent}{name}: "{description}"' for name, description in added]
    if last == len(lines) - 1:  # the block's last entry ends the file, with no newline after it
        eol = "\r" if "\r\n" in text else ""
        lines[last] += eol
        new = [line + eol for line in new[:-1]] + new[-1:]
    else:
        eol = "\r" if lines[last].endswith("\r") else ""
        new = [line + eol for line in new]
    return "\n".join([*lines[:last + 1], *new, *lines[last + 1:]]).encode("utf-8")


def row_diffs(cells: list, roles: dict, fields: dict, valid_abbrevs=None) -> list:
    """Return one dict per cell that disagrees with frontmatter: `key`, the
    `row` value (None when no frontmatter value could carry it), the
    `frontmatter` value, `prose` (the cell holds text other than ids), and
    the `message`. A cell that supplies no value is not a disagreement: an
    empty Created cell, and an Abbrev cell that is empty or not a token at
    all (a misparsed `0`). An Abbrev cell that is a token but not in
    `valid_abbrevs` raises `Refusal` naming config.yaml -- a data error, never
    skipped, because the regeneration would erase it."""
    out = []
    id_cell = cells[roles["id"]]
    if row_ids(id_cell) != [fields["id"]]:
        out.append({"key": "id", "row": None, "frontmatter": fields["id"], "prose": False,
                    "message": f"id cell {id_cell!r} but {fields['_path'].name} has frontmatter id {fields['id']!r}"})
    for role in COMPARED_ROLES:
        if role not in roles:
            continue
        cell = cells[roles[role]]
        if role == "blocks":
            if not blocks_text_ok(cell):
                out.append({"key": role, "row": None, "frontmatter": sorted(fields["blocks"]), "prose": True,
                            "message": f"id {fields['id']}: Blocks cell {cell!r} carries text other than ids"})
                continue
            row_value, fm_value = ids_in(cell), sorted(fields["blocks"])
        else:
            row_value, fm_value = plain(cell), fields[role]
            if (role == "created" and not row_value) or (role == "abbrev"
                                                         and not _ABBREV_CELL_RE.fullmatch(row_value)):
                continue
            if role == "abbrev" and valid_abbrevs is not None and row_value not in valid_abbrevs:
                raise Refusal(f"id {fields['id']}: its Abbrev cell {row_value} is not in config.yaml abbreviations: "
                              f"-- add {row_value} to abbreviations: in config.yaml, or correct the cell, then re-run")
        if row_value != fm_value:
            out.append({"key": role, "row": row_value, "frontmatter": fm_value, "prose": False, "message":
                        f"id {fields['id']}: {role.capitalize()} cell {row_value!r} but frontmatter {fm_value!r}"})
    return out


def compare_row(cells: list, roles: dict, fields: dict) -> list:
    """Return one message per cell that disagrees with frontmatter."""
    return [diff["message"] for diff in row_diffs(cells, roles, fields)]


# --- changelog footer (byte-exact) ---

def extract_changelog(data: bytes) -> dict:
    m = FOOTER_RE.search(data)
    footer = data[m.start():m.end()]
    segments = footer.split(MARKER)
    segments[0] = segments[0][len(PREFIX):]
    return {
        "segments": segments, "source_bytes": len(footer),
        "entry_content_bytes": sum(len(s) for s in segments),
        "marker_bytes_discarded": footer.count(MARKER) * len(MARKER), "pointer_bytes_retained": len(PREFIX),
    }


def unaccounted(segments: list, changelog: str) -> int:
    """Extracted entry bytes minus the bytes found present in `changelog`."""
    return sum(len(s) for s in segments if s.decode("utf-8") not in changelog)


def changelog_text(segments: list, index_name: str, nl: str) -> str:
    parts = [f"[← {index_name}]({index_name}){nl}{nl}"]
    for i, seg in enumerate(segments, start=1):
        parts += [f"## Entry {i}{nl}{nl}", seg.decode("utf-8"), nl + nl]
    return "".join(parts)


def newline_of(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


# --- dedup: is a unit of row prose already in the item file? ---

def normalize(text: str) -> str:
    """Loose form for similarity scoring only: no case, no punctuation."""
    text = _PUNCT_RE.sub(" ", _strip_markdown(text).lower())
    return _WS_RE.sub(" ", text).strip()


def exact_key(text: str) -> str:
    """Strict form for the ALREADY-PRESENT test: link text kept, emphasis
    and code markers removed, case folded, whitespace collapsed. Punctuation,
    words and numbers stay."""
    return _WS_RE.sub(" ", _LINK_RE.sub(r"\1", text).translate(_EXACT_DROP).casefold()).strip()


def contains_exact(needle: str, haystack: str) -> bool:
    """True when `needle` occurs in `haystack` with no word character touching either end."""
    start = haystack.find(needle)
    while start != -1:
        end = start + len(needle)
        if (start == 0 or not haystack[start - 1].isalnum()) and (end == len(haystack) or not haystack[end].isalnum()):
            return True
        start = haystack.find(needle, start + 1)
    return False


def split_units(text: str) -> list:
    text = text.strip()
    return [p.strip() for p in _SENT_SPLIT_RE.split(text) if p.strip()] if text else []


def row_units(cell: str, title: str) -> list:
    """Every sentence of the Feature cell except one that is the frontmatter title."""
    def key(text):
        return exact_key(text).rstrip(" .!?")
    return [u.replace("\\|", "|") for u in split_units(cell) if key(u) != key(title)]


def shingles(text: str, n: int = SHINGLE_N) -> set:
    return {text[i:i + n] for i in range(len(text) - n + 1)} if len(text) >= n else ({text} if text else set())


def body_index(text: str) -> dict:
    """Loose lines with their shingles, plus strict paragraphs: runs of
    non-blank lines joined, so a hard-wrapped sentence is one string."""
    raw = text.replace("\r\n", "\n").split("\n")
    paras, current = [], []
    for line in raw:
        key = exact_key(line)
        if key:
            current.append(key)
        elif current:
            paras.append(" ".join(current))
            current = []
    if current:
        paras.append(" ".join(current))
    return {"lines": [(n, shingles(n)) for n in (normalize(ln) for ln in raw)], "paras": paras}


def extend_index(index: dict, unit: str) -> None:
    """Add a planned append, so later units dedup against it too."""
    norm = normalize(unit)
    index["lines"].append((norm, shingles(norm)))
    index["paras"].append(exact_key(unit))


def score_unit(unit: str, index: dict, n: int = SHINGLE_N):
    """Return (exact, best single-line similarity, best two-line-window similarity).
    `exact` is True only when the whole unit's strict form occurs in one paragraph."""
    key = exact_key(unit)
    if key and any(contains_exact(key, para) for para in index["paras"]):
        return True, 1.0, 1.0
    unit_sh = shingles(normalize(unit), n)
    if not unit_sh:
        return False, 0.0, 0.0
    best, window, prev = 0.0, 0.0, set()
    for _norm_line, line_sh in index["lines"]:
        best = max(best, len(unit_sh & line_sh) / len(unit_sh))
        window = max(window, len(unit_sh & (line_sh | prev)) / len(unit_sh))
        prev = line_sh
    return False, best, window


def classify_unit(exact: bool, score: float, window: float, high: float, low: float) -> str:
    """Only an exact match is ALREADY-PRESENT. Similarity alone never is:
    at or below `low` it is MISSING, above it AMBIGUOUS. `high` only labels
    an AMBIGUOUS unit as a near-duplicate in the refusal message."""
    if exact:
        return "ALREADY-PRESENT"
    return "MISSING" if max(score, window) <= low else "AMBIGUOUS"


def append_notes(body: str, units: list, nl: str, heading_text: str = NOTES_HEADING) -> str:
    """Append `units` under `heading_text`, adding the heading unless it is already the last `## ` section."""
    h2 = [ln.strip() for ln in body.splitlines() if ln.startswith("## ")]
    heading = "" if h2 and h2[-1] == heading_text else f"{heading_text}{nl}{nl}"
    return body.rstrip("\r\n") + nl + nl + heading + (nl + nl).join(units) + nl


def prior_notes(body: str) -> str:
    """The text of the last `## Migration Notes` section this tool wrote, or ""."""
    lines = body.replace("\r\n", "\n").split("\n")
    starts = [i for i, ln in enumerate(lines) if ln.strip() == NOTES_HEADING]
    if not starts:
        return ""
    tail = lines[starts[-1] + 1:]
    end = next((i for i, ln in enumerate(tail) if ln.startswith("## ")), len(tail))
    return "\n".join(tail[:end])


# --- staging and replacement ---

class ReplaceError(Exception):
    """A replace failed part-way. `done` lists the paths already replaced."""
    def __init__(self, path: Path, done: list, cause: Exception):
        super().__init__(f"{path}: {cause}")
        self.path, self.done, self.cause = path, done, cause


def discard(staged: list) -> None:
    for tmp, _target in staged:
        discard_temp(tmp)


def default_mode() -> int:
    mask = os.umask(0)
    os.umask(mask)
    return 0o666 & ~mask


def stage_all(outputs: list) -> list:
    """Write each (path, text) to a temp file beside the path, carrying the target's
    permission mode (a new file gets the umask default, never mkstemp's 0600).
    A missing parent folder is created first. On any failure, remove every temp
    and re-raise. No target file changes, but a folder created here stays."""
    staged = []
    try:
        for path, text in outputs:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = _mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".staged")
            staged.append((Path(tmp), path))
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
                fh.write(text)
            if path.exists():
                shutil.copymode(path, tmp)
            else:
                os.chmod(tmp, default_mode())
    except BaseException:
        discard(staged)
        raise
    return staged


def replace_all(staged: list) -> list:
    done = []
    for i, (tmp, path) in enumerate(staged):
        try:
            _replace(tmp, path)
        except OSError as exc:
            discard(staged[i:])
            raise ReplaceError(path, done, exc) from exc
        done.append(path)
    return done


# --- changelog budget: numbered parts, each under the read-gate warn ---

CONTINUED = " (continued)"
BACKLINK_RE = re.compile(r"^\[← [^\]]*\]\([^)]*\)$")
PARTS_LINE_RE = re.compile(r"^Parts: .*$")
ENTRY_HEADING_RE = re.compile(r"^## Entry (\d+)( \(continued\))?$", re.MULTILINE)


def changelog_part_filename(naming, k: int) -> str:
    """`{stem}-Part-{kk}{suffix}`, derived from `_changelog_filename`'s own
    result -- never from the hub name directly."""
    stem_path = Path(_changelog_filename(naming))
    return f"{stem_path.stem}-Part-{k:02d}{stem_path.suffix}"


def changelog_part_pattern(naming) -> re.Pattern:
    stem_path = Path(_changelog_filename(naming))
    return re.compile(rf"^{re.escape(stem_path.stem)}-Part-(\d{{2,}}){re.escape(stem_path.suffix)}$")


def changelog_tokens(text: str) -> int:
    """Token estimate for changelog text, via the generator's own budget
    basis. `_measure` expects `\\n`-only text, so CRLF is normalised first."""
    return _measure(text.replace("\r\n", "\n"))[1]


def _changelog_level(num_bytes: int, tokens: int) -> str:
    """OK|WARN|OVER against the same gates `measure_files.py` reports."""
    if tokens >= READ_PAGE_CAP_TOKENS or num_bytes >= READ_FILE_BYTE_CAP:
        return "OVER"
    if tokens >= READ_TOKEN_WARN or num_bytes >= READ_BYTE_WARN:
        return "WARN"
    return "OK"


def _entry_section(label: str, body: str, nl: str) -> str:
    return f"## Entry {label}{nl}{nl}{body}{nl}{nl}"


def oversized_single_entries(parts: list) -> list:
    """One `{path, tokens}` record for each part that holds a single entry and measures at or
    over the per-file warn budget, for the ledger. `parts` is `[(path, text), ...]`."""
    found = []
    for path, text in parts:
        tokens = changelog_tokens(text)
        if tokens >= READ_TOKEN_WARN and len(ENTRY_HEADING_RE.findall(text.replace("\r\n", "\n"))) <= 1:
            found.append({"path": str(path), "tokens": tokens})
    return found


def _entry_chunks(segments: list, nl: str, budget: int, target: int | None = None) -> list:
    """Split each footer entry into one or more (label, body) chunks. An
    entry whose own section reaches `target` (default `budget`) is split at
    blank-line boundaries into 'N' and 'N (continued)' pieces. A single
    paragraph whose own section alone still exceeds `budget` stays whole
    as its own chunk, at any size: the migration never splits an entry
    mid-line, so the packer gives that chunk a part to itself and the
    ledger's `oversized_single_entries` records it. A reader opens a part
    over the Read tool's page cap in pages, or whole with `allow_large`.
    Each body takes `nl` line endings."""
    target = budget if target is None else target
    chunks = []
    for i, seg in enumerate(segments, start=1):
        body = seg.decode("utf-8").replace("\r\n", "\n").replace("\n", nl)
        if changelog_tokens(_entry_section(str(i), body, nl)) < target:
            chunks.append((str(i), body))
            continue
        paras = body.split(nl + nl)
        pieces, buf = [], []
        for para in paras:
            candidate = buf + [para]
            if buf and changelog_tokens(_entry_section(str(i), (nl + nl).join(candidate), nl)) >= target:
                pieces.append((nl + nl).join(buf))
                buf = [para]
            else:
                buf = candidate
        if buf:
            pieces.append((nl + nl).join(buf))
        for j, piece in enumerate(pieces):
            # A piece over `budget` is one paragraph with no boundary to split at: it stays whole.
            chunks.append((str(i) if j == 0 else f"{i}{CONTINUED}", piece))
    return chunks


def _pack_changelog(rendered: list, budget: int, header1_tokens: int, other_tokens: int) -> list:
    """Greedily pack rendered (label, body, section_text) chunks into parts,
    each part's running total (header + sections) kept under `budget`."""
    parts, current, current_tokens = [], [], header1_tokens
    for _label, _body, text in rendered:
        tok = changelog_tokens(text)
        if current and current_tokens + tok >= budget:
            parts.append(current)
            current, current_tokens = [], other_tokens
        current.append(text)
        current_tokens += tok
    parts.append(current)
    return parts


def split_changelog(segments: list, naming, index_name: str, nl: str, budget: int = READ_TOKEN_WARN) -> list:
    """Pure. Pack `## Entry N` sections greedily, in entry
    order, into numbered parts each under `budget`. Part 1 carries the
    backlink to the index and, when N > 1, a `Parts:` line to parts 2..N;
    every later part backlinks to part 1. When N = 1 the result is
    byte-identical to `changelog_text`. Every chunk is sized against
    `budget` less the larger header, so a part's first chunk fits beside
    its header. A chunk that still measures over (one paragraph that
    cannot be split) takes a part to itself, which the ledger's
    `oversized_single_entries` records. `check_parts_budget`, which each
    caller runs, refuses only a part over budget that holds more than one
    entry. Returns [(filename, text), ...]."""
    part1_name = _changelog_filename(naming)
    part1_bare_header = f"[← {index_name}]({index_name}){nl}{nl}"
    other_header = f"[← {part1_name}]({part1_name}){nl}{nl}"
    other_tokens = changelog_tokens(other_header)
    header1, parts_bodies = part1_bare_header, None
    for _attempt in range(100):
        reserved = changelog_tokens(header1)
        chunks = _entry_chunks(segments, nl, budget, budget - max(reserved, other_tokens))
        rendered = [(label, body, _entry_section(label, body, nl)) for label, body in chunks]
        parts_bodies = _pack_changelog(rendered, budget, reserved, other_tokens)
        n = len(parts_bodies)
        part_names = [changelog_part_filename(naming, k) for k in range(2, n + 1)]
        parts_line = "Parts: " + ", ".join(f"[{nm}]({nm})" for nm in part_names) + nl
        header1 = part1_bare_header if n <= 1 else f"[← {index_name}]({index_name}){nl}{nl}{parts_line}{nl}"
        if changelog_tokens(header1) <= reserved:
            break
    out = []
    for k, body_list in enumerate(parts_bodies, start=1):
        header = header1 if k == 1 else other_header
        name = part1_name if k == 1 else changelog_part_filename(naming, k)
        out.append((name, header + "".join(body_list)))
    return out


def check_parts_budget(split: list, budget: int = READ_TOKEN_WARN) -> list:
    """Return `split` unchanged, or raise `Refusal` naming the first part
    that holds more than one entry and measures at or over `budget` -- a
    packer anomaly, since the packer gives an over-budget chunk a part to
    itself. A part holding one entry stays whole at any size, and the
    ledger's `oversized_single_entries` records it."""
    for name, text in split:
        tokens = changelog_tokens(text)
        single = len(ENTRY_HEADING_RE.findall(text.replace("\r\n", "\n"))) <= 1
        if tokens >= budget and not single:
            raise Refusal(f"changelog part {name} would measure ~{tokens} tokens, over the {budget}-token "
                          "per-file budget, and holds more than one entry: the packer should have given the "
                          "over-budget entry a part to itself",
                          "report this as a migration defect; the changelog was not written")
    return split


JOURNAL_MODE = "write-in-progress"


def journal_paths(ledger_path: Path) -> set:
    """The resolved paths an interrupted `--write` was replacing, read from
    the in-progress journal it left at the ledger path; empty otherwise."""
    try:
        data = json.loads(read_text(ledger_path))
    except (OSError, ValueError):
        return set()
    if not isinstance(data, dict) or data.get("mode") != JOURNAL_MODE:
        return set()
    return {Path(p).resolve() for p in data.get("targets", ())}


def joined_entries(texts: list) -> str:
    """Every entry's text, in order, one newline apart -- the basis `verify_written` and
    `unaccounted` check segments against. `parse_changelog` re-joins an entry split into
    'N (continued)' sections, so a split entry reads back byte for byte. Text it refuses falls
    back to each part with the backlink/Parts lines and `## Entry` headers removed."""
    try:
        return "\n".join(segment.decode("utf-8") for segment in parse_changelog(texts))
    except Refusal:
        pass
    chunks = []
    for text in texts:
        norm = text.replace("\r\n", "\n")
        kept = [ln for ln in norm.split("\n")
                if not (BACKLINK_RE.match(ln.strip()) or PARTS_LINE_RE.match(ln) or ENTRY_HEADING_RE.match(ln.strip()))]
        chunks.append("\n".join(kept))
    return "\n".join(chunks)


def parse_changelog(texts: list) -> list:
    """Inverse of `split_changelog`. `texts` are the changelog part files in
    part order, part 1 first. Strips a leading byte-order mark, the backlink
    and `Parts:` lines, and re-joins continuation sections. Any other text
    outside an `## Entry` section raises `Refusal`, naming the part and the
    line. Returns the
    segment bytes in entry order."""
    assembled = []
    for pi, text in enumerate(texts):
        lines = text.removeprefix("\ufeff").replace("\r\n", "\n").split("\n")
        i, n = 0, len(lines)
        if i >= n or not BACKLINK_RE.match(lines[i].strip()):
            found = lines[i] if i < n else ""
            raise Refusal(f"part {pi + 1} line {i + 1}: expected the backlink line, found {found!r}",
                          "restore the backlink line the migration writes as the first line of that part, "
                          "then re-run")
        i += 1
        if i < n and lines[i] == "":
            i += 1
        if i < n and PARTS_LINE_RE.match(lines[i]):
            i += 1
            if i < n and lines[i] == "":
                i += 1
        remainder = lines[i:]
        headings = []
        for j, line in enumerate(remainder):
            stripped = line.strip()
            match = ENTRY_HEADING_RE.match(stripped)
            if stripped.startswith("## ") and not match:
                raise Refusal(f"part {pi + 1} line {i + j + 1}: unrecognised section heading {line!r}",
                              "rename the heading to an entry heading the migration wrote, or delete it, "
                              "then re-run")
            if match:
                headings.append((j, int(match.group(1)), bool(match.group(2))))
        if not headings or headings[0][0] != 0:
            bad = remainder[0] if remainder else ""
            raise Refusal(f"part {pi + 1} line {i + 1}: text outside any '## Entry' section: {bad!r}",
                          "move that text under an entry heading or delete it, then re-run")
        for h, (start, num, is_cont) in enumerate(headings):
            body_start = start + 1
            if body_start < len(remainder) and remainder[body_start] == "":
                body_start += 1
            end = headings[h + 1][0] if h + 1 < len(headings) else len(remainder)
            body_lines = remainder[body_start:end]
            while body_lines and body_lines[-1] == "":
                body_lines.pop()
            assembled.append((num, is_cont, "\n".join(body_lines)))
    result, current = [], None
    for num, is_cont, body in assembled:
        if not is_cont:
            if current is not None:
                result.append("\n\n".join(current["parts"]))
            current = {"num": num, "parts": [body]}
        else:
            if current is None or current["num"] != num:
                raise Refusal(f"entry {num} (continued) has no matching entry heading before it",
                              "restore the entry heading above that continued section, or merge the section "
                              "into its entry, then re-run")
            current["parts"].append(body)
    if current is not None:
        result.append("\n\n".join(current["parts"]))
    return [body.encode("utf-8") for body in result]


def kept_whole_entry(text: str) -> bool:
    """True when a changelog part holds exactly one entry section whose body
    has no blank-line paragraph boundary. The packer cannot split such a part,
    so it reproduces it unchanged at any size."""
    lines = text.removeprefix("﻿").replace("\r\n", "\n").split("\n")
    heads = [i for i, line in enumerate(lines) if ENTRY_HEADING_RE.match(line.strip())]
    if len(heads) != 1:
        return False
    body = lines[heads[0] + 1:]
    while body and body[0] == "":
        body.pop(0)
    while body and body[-1] == "":
        body.pop()
    return "" not in body


def part_needs_resplit(text: str, budget: int = READ_TOKEN_WARN) -> bool:
    """True when the packer would lay this part out differently: it measures at
    or over `budget` tokens (the packer's own measure) and is not one entry
    kept whole. A byte count alone never triggers a re-split, because the
    packer splits on tokens only."""
    return changelog_tokens(text) >= budget and not kept_whole_entry(text)


def changelog_budget_status(config: dict, index_path: Path) -> list:
    """{path, tokens, level, oversized_entry, needs_resplit} for part 1 plus
    every existing `Part-NN` file. `level` is the Read-gate level;
    `oversized_entry` marks a part at or over the token budget that holds one
    entry kept whole; `needs_resplit` marks a part a re-split would change.
    Empty when no changelog exists yet."""
    naming = _index_naming(index_path)
    part1_path = index_path.with_name(_changelog_filename(naming))
    if not part1_path.exists():
        return []
    pattern = changelog_part_pattern(naming)
    files = [part1_path] + sorted(p for p in index_path.parent.iterdir() if pattern.match(p.name))
    out = []
    for path in files:
        text = read_text(path)
        num_bytes, tokens = _measure(text.replace("\r\n", "\n"))
        over = tokens >= READ_TOKEN_WARN
        whole = over and kept_whole_entry(text)
        out.append({"path": str(path), "tokens": tokens, "level": _changelog_level(num_bytes, tokens),
                    "oversized_entry": whole, "needs_resplit": over and not whole})
    return out


def plan_changelog_resplit(config: dict, index_path: Path):
    """Re-split an already-migrated changelog that has grown over budget.
    Returns None, without parsing or packing, when no part needs a re-split
    (`part_needs_resplit`: every part is under the token budget or holds one
    entry kept whole), or when the files on disk already equal the packer's
    layout; otherwise {"outputs": [(path, text)], "targets": [...], "parts":
    [...], "remove": [...]}. `remove` lists each existing `Part-NN` file
    the new layout no longer uses; its entries now sit in `outputs`. The
    parts keep part 1's line endings. No other plan step runs."""
    naming = _index_naming(index_path)
    part1_path = index_path.with_name(_changelog_filename(naming))
    if not part1_path.exists():
        return None
    pattern = changelog_part_pattern(naming)
    numbered = [(1, part1_path)]
    numbered += [(int(pattern.match(p.name).group(1)), p)
                 for p in index_path.parent.iterdir() if pattern.match(p.name)]
    numbered.sort(key=lambda kp: kp[0])
    targets = [p for _k, p in numbered]
    texts_on_disk = [read_text(p) for p in targets]
    if not any(part_needs_resplit(t) for t in texts_on_disk):
        return None
    segments = parse_changelog(texts_on_disk)
    nl = newline_of(texts_on_disk[0])
    split = check_parts_budget(split_changelog(segments, naming, index_path.name, nl))
    bom = "\ufeff" if texts_on_disk[0].startswith("\ufeff") else ""  # part 1 keeps its byte-order mark
    outputs = [(index_path.with_name(name), (bom if k == 0 else "") + text) for k, (name, text) in enumerate(split)]
    if outputs == list(zip(targets, texts_on_disk)):
        return None  # already the packer's layout: a part over budget holds one entry kept whole
    parts_meta = [{"path": str(path), "tokens": changelog_tokens(text),
                   "entries": len(ENTRY_HEADING_RE.findall(text.replace("\r\n", "\n")))}
                  for path, text in outputs]
    written = {path for path, _text in outputs}
    return {"outputs": outputs, "targets": targets, "parts": parts_meta,
            "remove": [path for path in targets if path not in written]}
