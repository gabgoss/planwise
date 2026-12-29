"""The record of the session scripts that a lesson was captured from.

The record is the `captured-scripts:` list in the frontmatter of the lesson:

    captured-scripts:
      - 0123456789abcdef fedcba9876543210 probe.py

Each entry holds three parts: the digest of the script's content, the digest of the path
that it came from, and its file name. The path is stored as a digest only, so a lesson
never holds a personal path. An entry holds no lesson id, so a lesson that gets a new id
keeps a true record.

`lesson_scripts.py --attach` is the one writer, and nobody edits the record by hand. The
record stays when `--detach` deletes the stored script.

This module imports the standard library and `frontmatter_parser` only.
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import NamedTuple

from frontmatter_parser import BOM_CHAR, FM_KEY_LINE_RE

KEY = "captured-scripts:"

# The name is quoted where a plain one would not read back as the same text.
_ITEM_RE = re.compile(r'( *)- +("?)([0-9a-f]{16}) ([0-9a-f]{16}) ([^"\\]*[^"\\ ])\2 *')
# A key line that YAML may still read as the key, or that lost its place: indented, quoted, or
# with a space before the colon. A list, a text block or a comment may start behind it. Other
# text there is a sentence that names the key.
_KEY_FORM_RE = re.compile(r"""\s*(["']?)captured-scripts\1\s*:\s*([\[|>#].*)?""")
# The key line of a text block: `notes: |`. The lines below it that stand deeper are its text.
_BLOCK_RE = re.compile(r"""( *)(["']?)[A-Za-z_][A-Za-z0-9_-]*\2\s*:\s+([!&]\S*\s+)*[|>][-+0-9]*\s*(#.*)?""")
# A line of prose. A bracket, a quote and a line with a digest can be a piece of a damaged record.
_SENTENCE_RE = re.compile(r"\s*(- +)?(?!.*[0-9a-f]{8})\w")
# The two digests and a name, in any quotes and in any kind of list.
_PAIR_RE = re.compile(r"(?<![0-9a-f])[0-9a-f]{16} +[0-9a-f]{16} +\S")


class Record(NamedTuple):
    """One captured script. `" ".join(record)` is its entry in the list."""

    content: str  # `digest` of the bytes that were captured
    source: str  # `source_key` of the file that they came from
    name: str


def digest(data: bytes) -> str:
    """One value for a script and for the copy whose line endings git converted."""
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()[:16]


def source_key(path: Path) -> str:
    """One value per directory entry, so a link and its target stay two sources."""
    folder = os.path.normcase(os.path.realpath(path.parent))
    place = os.path.join(folder, os.path.normcase(path.name))
    return hashlib.sha256(os.fsencode(place)).hexdigest()[:16]


def entry(path: Path) -> Record:
    """The record of the script `path` as it is on disk now."""
    return Record(digest(path.read_bytes()), source_key(path), path.name)


def _rows(lines: list, fence: int):
    """`(index, line)` for the key of the record and for each line of its value, without the
    comments. `fence` is the line of the closing fence."""
    inside = False
    for index in range(1, fence):
        line = lines[index].rstrip("\r")
        if FM_KEY_LINE_RE.match(line):
            inside = line.startswith(KEY)
        if inside and line.strip() and not line.lstrip().startswith("#"):
            yield index, line


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _quoted(lines: list, fence: int) -> set:
    """The indexes of the lines in the text blocks of other keys that only quote a record.

    A record whose key line is lost or indented becomes text of the block above it, so a line of a
    block is a quote in two cases only. It belongs to a complete copy of a record, whose entries
    stand two columns deeper than the key line, as `--attach` writes them, or it is a key line with
    nothing behind it. Or a sentence follows it in the block. So a record that was indented as a
    whole behind a text block reads as a quote, as it does for YAML."""
    quoted, index = set(), 1
    while index < fence:
        header = _BLOCK_RE.fullmatch(lines[index].rstrip("\r"))
        index += 1
        if not header or _KEY_FORM_RE.fullmatch(header[0]):
            continue
        block = []  # `(index, line)` without the blank lines and the comments
        while index < fence and (not lines[index].strip() or _indent(lines[index]) > len(header[1])):
            line = lines[index].rstrip("\r")
            block += [(index, line)] if line.strip() and not line.lstrip().startswith("#") else []
            index += 1
        last = max((at for at, line in block if _SENTENCE_RE.match(line) and not _is_part(line)), default=0)
        quoted |= {at for at, _line in block if at < last}
        for number, (at, line) in enumerate(block):
            if at > last and line.strip() == KEY:
                below = block[number + 1:]
                if all(_ITEM_RE.fullmatch(item) and _indent(item) >= _indent(line) + 2 for _at, item in below):
                    quoted |= {at, *(place for place, _item in below)}
                break
    return quoted


def _is_part(line: str) -> bool:
    """True for a key line of the record in any form, and for a line that holds an entry in any
    form. A comment is neither."""
    if line.lstrip().startswith("#"):
        return False
    return line.startswith(KEY) or bool(_KEY_FORM_RE.fullmatch(line) or _PAIR_RE.search(line))


def read(text: str) -> tuple[list, list]:
    """`(records, malformed)` of the lesson file `text`: each `Record` in file order, and each
    line of the record that `--attach` does not write. Both are empty without a record.

    A damaged record does not look like no record. A key line in another form, and an entry that
    stands under no key line, are malformed. A text block of another key may quote a record. When the fences of the frontmatter are damaged, so
    is every key line and entry of the file. Text below the closing fence is never read."""
    lines = text.removeprefix(BOM_CHAR).split("\n")
    fences = [index for index, line in enumerate(lines) if line.rstrip("\r") == "---"][:2]
    records: list = []
    malformed: list = []
    if len(fences) < 2 or fences[0] != 0:
        return records, [line for line in text.splitlines() if _is_part(line)]
    keys, indents = 0, set()
    rows = dict(_rows(lines, fences[1]))
    skipped = rows.keys() | _quoted(lines, fences[1])
    outside = [lines[index].rstrip("\r") for index in range(1, fences[1]) if index not in skipped]
    malformed += [line for line in outside if _is_part(line)]
    for line in rows.values():
        if line.startswith(KEY):
            keys += 1
            if keys > 1 or line.rstrip(" ") != KEY:
                malformed.append(line)
            continue
        match = _ITEM_RE.fullmatch(line)
        name = match[5] if match else ""
        plain = match is not None and not match[2]
        if not match or not name.isprintable() or (plain and (" #" in name or ": " in f"{name} ")):
            malformed.append(line)
            continue
        indents.add(match[1])
        if len(indents) > 1:
            malformed.append(line)
        else:
            records.append(Record(match[3], match[4], name))
    return records, malformed


def add(lines: list, fence: int, items: list) -> list:
    """`lines` with each of `items`, the text of one list item, behind the last entry of the
    record. A lesson without a record gets one before its closing fence. A new line takes the
    line ending of the line above it."""
    at, indent, block = fence, "  ", [KEY]
    for index, line in _rows(lines, fence):
        at, block = index + 1, []
        if not line.startswith(KEY):
            indent = line[: len(line) - len(line.lstrip(" "))]
    eol = "\r" if lines[at - 1].endswith("\r") else ""
    block += [f"{indent}- {item}" for item in items]
    return [*lines[:at], *(line + eol for line in block), *lines[at:]]
