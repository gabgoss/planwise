#!/usr/bin/env python3
"""Keep the session scripts a lesson carries in `{lessons_dir}/Scripts/LL-{NNN}/`,
keep the lesson's `scripts:` list equal to that folder, and prove that the two agree.

Usage:
    lesson_scripts.py --config CONFIG --lesson LL-NNN --attach SRC [SRC ...] [--dry-run]
    lesson_scripts.py --config CONFIG --lesson LL-NNN --detach [--discard] [--dry-run]
    lesson_scripts.py --config CONFIG --check [--lesson LL-NNN]

--attach copies each source byte-for-byte, keeps its modification time, and then
adds one entry per file to the lesson's `scripts:` list. The same write adds the source to
the `captured-scripts:` record of the lesson, which `capture_record.py` defines. Every
refusal runs before the first write, and one refused source refuses the whole call:

  * the lesson is missing, has two files, cannot be read, or has a final status
    (`rule`, `applied`, `superseded` or `discarded`);
  * `Archive/` exists and cannot be listed;
  * the `captured-scripts:` record holds a line that --attach does not write;
  * the lesson's folder is a link, resolves outside `Scripts/`, or holds anything
    but plain files;
  * a source is missing or is not a plain file;
  * a source's name starts with `LL-` and a digit, ends in `.md`, a dot or a space,
    holds a colon, is already in the folder, or is shared with another source.

A copy or a list edit that fails or is interrupted is undone. The undo removes only
the files and folders that this call created.

--detach deletes the lesson's files one at a time, then the empty folder, then the
entries whose file is gone from the lesson's list. It never deletes a tree, and it leaves
the `captured-scripts:` record as it is, so the capture stays known. Every refusal runs
before the first delete, and `--dry-run` runs the same refusals:

  * `--lesson` is not `LL-` followed by digits (exit 2);
  * `Archive/` exists and cannot be listed, so nobody knows what its lessons list;
  * two lesson files match the id;
  * the folder resolves outside `{lessons_dir}/Scripts/` (a link or a junction);
  * the lesson lists a path of its folder in another form than `Scripts/LL-{NNN}/{name}`;
  * the folder is absent, and the lesson lists no file of it;
  * the folder holds a subfolder, a link, or anything else but plain files;
  * another lesson lists a file of the folder, in any spelling that `_points_into` knows;
  * the folder exists, and another lesson file cannot be read, for whatever reason;
  * the lesson's list needs an edit and cannot be written;
  * no lesson file matches the id, unless `--discard` is given;
  * the lesson cannot be read, unless `--discard` is given;
  * its `status:` is not `rule`, `applied`, `superseded` or `discarded`, unless
    `--discard` is given;
  * the folder holds a file that the lesson does not list, unless `--discard` is given.

`--discard` is the user's explicit choice to drop a script that never landed.
It overrides those last four refusals and no other. When the folder is absent and
the lesson still lists its files, --detach only removes the entries. A delete that
fails part-way prints one `REFUSED:` line that names the files still on disk, and
never prints `DETACHED:`. The list is edited then too, so it matches the disk.

--check writes nothing. It prints one line per disagreement, then a summary:

    DRIFT missing-file           the lesson lists a file that is not on disk
    DRIFT unlisted-file          the folder holds a file the lesson does not list
    DRIFT orphan-folder          no lesson matches the folder's id
    DRIFT landed-folder-present  the lesson landed, was superseded or was discarded;
                                 detach it
    DRIFT bad-entry              the lesson lists a path outside its own folder
    DRIFT bad-folder             `Scripts/` or a lesson folder is a link, has the wrong
                                 name, or holds a subfolder or a link
    DRIFT duplicate-lesson       two lesson files share one id
    DRIFT bad-record             the `captured-scripts:` record holds a line that --attach
                                 does not write
    DRIFT unrecorded-file        the record has no entry with the name of a listed file
    DRIFT record-mismatch        a listed file differs from each entry with its name

A folder that cannot be listed, `Archive/` too, prints an `UNREADABLE` line and counts as
drift. So does a listed file that cannot be read, and a lesson that cannot be read, when it
has a folder, a line that starts with `scripts:` or `captured-scripts:`, or a damaged record.
`session_scripts.py` prints BAD RECORD for the same damaged records.
One cause gives one line: a linked or misnamed folder is not read any further, and
neither is the list or the record of a lesson that cannot be read. No stored file is
compared with a record that has a bad line, or with the record of a landed lesson, whose
folder has to go. Letter case is ignored when a folder is matched to its lesson.

Exit codes: 0 = done, or a clean check; 1 = refused, a write that did not finish, or
drift found; 2 = wrong arguments. `REFUSED:` lines go to stderr. A closed output pipe
never changes the exit code of a finished write.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import posixpath
import re
import shutil
import stat
import sys
from dataclasses import dataclass
from functools import partial
from itertools import pairwise
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import capture_record
from atomic_replace import discard_temp, remove_retrying
from config_loader import CONFIG_READ_ERRORS, load_config
from flip_lesson_status import _frontmatter_bounds_by_line
from frontmatter_parser import FM_KEY_LINE_RE, parse_frontmatter_map
from lessons_index_scan import (
    _find_closing_quote,
    _flow_events,
    _parse_list_field,
    _strip_inline_comment,
    _strip_quotes,
)
from parse_lessons import (
    LESSON_FILE_RE,
    format_id,
    lesson_files,
    unreadable_lesson_files,
)
from reconcile_common import (
    AnchoredEdit,
    AnchoredWriteError,
    apply_anchored_edits,
    read_text_preserving_newlines,
    run_then,
    write_text_preserving_newlines,
)

SCRIPTS_DIR = "Scripts"
LIST_KEY = "scripts:"
# The only statuses whose folder --detach deletes without --discard, and the
# statuses that --attach refuses.
DETACHABLE = ("rule", "applied", "superseded", "discarded")

_LESSON_ARG_RE = re.compile(r"LL-([0-9]+)")
_LESSON_NAME_RE = re.compile(r"LL-\d", re.IGNORECASE)
_ID_VALUE_RE = re.compile(r"(?:LL-)?([0-9]+)")
_ITEM_LINE_RE = re.compile(r"( *)- +([^ ].*)")
# A value and its comment on one line. An escape other than `\"` and `\\` is left to
# `_string`, which gives no answer for it.
_LINE_VALUE_RE = re.compile(r"""( *)('(?:[^']|'')*'|"(?:[^"\\]|\\.)*"|[^ '"#].*?)?( +#.*)?[ ]*""")
_QUOTED_RE = re.compile(r"""'(?:[^'\n]|'')*'|"(?:[^"\\\n]|\\["\\])*\"""")
# A plain value that YAML reads as null, a boolean, a number or a date. This may take in
# a string too, and never leaves one of those out.
_TYPED_RE = re.compile(
    r"~|=|<<|null|true|false|yes|no|on|off|y|n|[-+]?\.(?:inf|nan)|[-+.0-9][-+.0-9a-f_:xotz ]*", re.IGNORECASE
)
_ANCHOR_OR_TAG_RE = re.compile(r"(?:[&!][^ ]*(?: +|$))+")
# What YAML reads as a line end, or refuses, although no text editor shows it.
_HIDDEN_RE = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029\ufffe\uffff]")
_TEMPLATE_COMMENT_RE = re.compile(r"#\s*scripts:")
# What a failed read or write raises. Anything else is an interrupt or a defect:
# it is reported, and then raised again.
_WRITE_ERRORS = (OSError, ValueError, AnchoredWriteError)
# Set on a reparse tag that stands for another path: a symlink or a junction.
# A cloud-storage placeholder is a reparse point without this bit.
_NAME_SURROGATE = 0x20000000


# --------------------------------------------------------------------------
# Shared readers
# --------------------------------------------------------------------------


def _say(text: str, stream=None) -> bool:
    """Print and flush `text`. Return False when the stream takes no output, such as a
    closed pipe: a print must never decide what a finished write reports.

    The dead stream is then pointed at the null device. Python flushes it again at
    exit, and a second failure there would turn the exit code into 120.
    """
    stream = sys.stdout if stream is None else stream
    try:
        print(text, file=stream, flush=True)
        return True
    except (OSError, ValueError):
        with contextlib.suppress(OSError, ValueError):
            null = os.open(os.devnull, os.O_WRONLY)
            try:
                os.dup2(null, stream.fileno())
            finally:
                os.close(null)
        return False


def _refuse(message: str, code: int = 1) -> int:
    """Print one `REFUSED:` line and return the exit code."""
    _say("REFUSED: " + " ".join(message.splitlines()), sys.stderr)
    return code


def _parse_lesson_arg(value: str) -> int | None:
    """The number of an `LL-` id, or None when `value` is not one."""
    match = _LESSON_ARG_RE.fullmatch(value)
    if match is None:
        return None
    try:
        return int(match.group(1))
    except ValueError:  # more digits than Python converts
        return None


def _claimants(lessons_dir: Path) -> dict:
    """`{id: [path, ...]}` for every lesson file in the lessons folder and its
    `Archive/`. A file that is listed but cannot be opened still claims its id. Raises an
    `OSError` when `Archive/` exists and is no folder that can be listed, such as a link whose
    target is missing: `lesson_files` would read that as no lessons."""
    archive_dir = lessons_dir / "Archive"
    if _on_disk(archive_dir) and not archive_dir.is_dir():
        raise NotADirectoryError(f"{archive_dir} exists and is no folder that can be listed, "
                                 "so its lessons are unknown; repair it first")
    by_id: dict = {}
    pairs = lesson_files(lessons_dir, archive_dir)
    for number, path in pairs + unreadable_lesson_files(lessons_dir, archive_dir):
        by_id.setdefault(number, []).append(path)
    return by_id


@dataclass(frozen=True)
class ScriptsList:
    """Where the live `scripts:` list of a lesson stands, in line numbers from 0."""

    key: int  # the line of the key
    end: int  # one past the last line of the value
    items: tuple  # (line, column, item text as written, entry)
    block: bool  # one item per line; False for an inline list and for an empty value
    comments: tuple = ()  # (line, column) of each comment, when `block` is False


@dataclass(frozen=True)
class Lesson:
    """One lesson file as `read_lesson` found it.

    `problem` is the reason why the lesson cannot be read, or None. With a problem the
    status is None, and `entries` holds what could still be read of the list, for a
    report only.
    """

    path: Path
    text: str = ""
    status: str | None = None
    entries: tuple = ()
    problem: str | None = None
    fence: int = 0  # the line of the closing fence
    listing: ScriptsList | None = None


def _is_comment(line: str) -> bool:
    return line.lstrip(" \t").startswith("#")


def _string(raw: str, flow: bool = False) -> str | None:
    """The string that YAML reads in `raw`, one value as written, or None when it may read
    anything else: another type, a collection, an alias, an escape that is not undone here,
    or an error. `flow` is True for an item of an inline list."""
    if _QUOTED_RE.fullmatch(raw):
        return _strip_quotes(raw)
    if not raw or raw[0] in "-?:,[]{}#&*!|>'\"%@`" or _TYPED_RE.fullmatch(raw):
        return None
    if "\t" in raw or "\n" in raw or " #" in raw or ": " in raw or raw[-1] in ": ":
        return None
    return None if flow and set(raw) & set("[]{},?") else raw


def _line_value(text: str) -> tuple[int, str, int | None] | None:
    """`(column, value as written, column of the comment or None)` for the text behind a key
    or a dash. None when more than one value stands there."""
    match = _LINE_VALUE_RE.fullmatch(text)
    if match is None:
        return None
    comment = match.start(3) + len(match[3]) - len(match[3].lstrip(" ")) if match[3] else None
    return match.end(1), match[2] or "", comment


def _inline_list(key: int, rows: list) -> ScriptsList | None:
    """The inline list in `rows`: the text behind the key on line `key`, then each line of
    the value and the comment lines between them."""
    text = "\n".join(rows)

    def place(offset: int) -> tuple[int, int]:
        """Line and column of one character, in the file."""
        row = text.count("\n", 0, offset)
        column = offset - (text.rfind("\n", 0, offset) + 1)
        return key + row, column + (0 if row else len(LIST_KEY))

    first = len(text) - len(text.lstrip(" "))
    bare, comments, starts, end = text, [], [first + 1], None
    for kind, start, stop, depth in _flow_events(text[first:]):
        start, stop = first + start, first + stop
        if kind == "#":
            if text[start - 1] not in " \n":
                return None
            comments.append(place(start))
            bare = bare[:start] + " " * (stop - start) + bare[stop:]
        elif kind == "," and depth == 1:
            starts.append(stop)
        elif kind == "]" and depth == 0:
            end = start
            break
    if end is None:
        return None
    tail = _line_value(text[end + 1 :])
    if tail is None or tail[1]:
        return None
    if tail[2] is not None:
        comments.append(place(end + 1 + tail[2]))
    items = []
    for start, stop in zip(starts, [*(at - 1 for at in starts[1:]), end]):
        raw = bare[start:stop].strip(" \n")
        if not raw and stop == end:
            break  # an empty list, or a comma behind the last item
        entry = _string(raw, flow=True)
        if entry is None:
            return None
        at = start + len(bare[start:stop]) - len(bare[start:stop].lstrip(" \n"))
        items.append((*place(at), raw, entry))
    return ScriptsList(key, key + len(rows), tuple(items), False, tuple(comments))


def _scripts_list(lines: list, key: int, stop: int) -> ScriptsList | None:
    """The list whose key is on line `key`, or None when its value is not a list of strings
    that YAML reads in the same way. `lines` carry no carriage return, and `stop` is the
    line of the closing fence."""
    body = []
    for index in range(key + 1, stop):
        if FM_KEY_LINE_RE.match(lines[index]):
            break
        if not _is_comment(lines[index]):
            body.append(index)
    end = body[-1] + 1 if body else key + 1
    behind = lines[key][len(LIST_KEY):]
    if behind.lstrip(" ").startswith("["):
        return _inline_list(key, [behind, *lines[key + 1 : end]])
    value = _line_value(behind)
    if value is None or value[1] not in ("", "null", "Null", "NULL", "~") or (value[1] and body):
        return None
    items, indents = [], set()
    for index in body:
        match = _ITEM_LINE_RE.fullmatch(lines[index])
        found = _line_value(match[2]) if match else None
        entry = _string(found[1]) if found else None
        if entry is None:
            return None
        indents.add(match[1])
        items.append((index, match.start(2), found[1], entry))
    if len(indents) > 1:
        return None
    comments = () if value[2] is None else ((key, len(LIST_KEY) + value[2]),)
    return ScriptsList(key, end, tuple(items), bool(items), comments)


def _fields(lines: list) -> list:
    """`(key, rows)` for each top-level key of the frontmatter `lines`, in file order. The
    first row is the text behind the key, and the comment lines are rows too."""
    found: list = []
    for line in lines:
        match = FM_KEY_LINE_RE.match(line)
        if match:
            found.append((match[1], [match[2]]))
        elif found:
            found[-1][1].append(line)
    return found


def _opens(text: str) -> bool:
    """True when `text` starts a quoted string or an inline collection and does not end it."""
    if text[:1] in ("'", '"'):
        return _find_closing_quote(text, text[0]) is None
    if text[:1] in ("[", "{"):
        return not any(kind == "]" and depth == 0 for kind, _start, _end, depth in _flow_events(text))
    return False


def _nested_opens(row: str) -> bool:
    """`_opens` for each place of one nested line where a value can start."""
    text = re.sub(r"^(?:[-?:] +)+", "", row.strip(" "))
    while True:
        text = _ANCHOR_OR_TAG_RE.sub("", text, count=1) if text[:1] in ("&", "!") else text
        if _opens(text):
            return True
        if text[:1] in ("'", '"'):
            text = text[_find_closing_quote(text, text[0]) + 1 :]
        key = re.match(r"(?:(?! #).)*?: +", text)
        if key is None:
            return False
        text = text[key.end():]


def _value_problem(rows: list) -> str | None:
    """Why the lines behind these `rows` of one field may still belong to its value, or None.
    YAML ends a quoted string or an inline collection only at its closing character, so a
    `status:` line inside one is text."""
    head = rows[0].strip(" ")
    if head[:1] in ("&", "!"):
        head = _ANCHOR_OR_TAG_RE.sub("", head, count=1)
    if head and head[0] != "#":
        if any(row[:1] == "-" for row in rows[1:]):
            return "has a value and a list"
        return "opens a quote or a bracket and does not close it" if _opens("\n".join([head, *rows[1:]])) else None
    if any(_nested_opens(row) for row in rows[1:] if not _is_comment(row)):
        return "opens a quote or a bracket and does not close it on the same line"
    return None


def _one_value(rows: list) -> str | None:
    """The only value in `rows` as written, "" when there is none, or None when there may be
    more than one."""
    found = [_line_value(row) for row in rows if not _is_comment(row) or row is rows[0]]
    if None in found:
        return None
    values = [value for _column, value, _comment in found if value]
    return None if len(values) > 1 else "".join(values)


def _line_problem(lines: list) -> str | None:
    """Why these lines are no frontmatter that YAML reads line by line, or None. An unclosed
    frontmatter runs into the body, up to the next rule, so a line that only a body holds is
    the sign of one."""
    for line in lines:
        if not line.strip():
            return "its frontmatter holds a blank line, so its closing fence may be missing"
        key = FM_KEY_LINE_RE.match(line)
        if not (line[0] == " " or _is_comment(line) or line == "-" or line.startswith("- ")
                or (key and key[2][:1] in ("", " "))):
            return f"its frontmatter holds the line {line[:60]!r}, so its closing fence may be missing"
        if _HIDDEN_RE.search(line):
            return f"its frontmatter holds a control character or a hidden line end in {line[:60]!r}"
    for key, rows in _fields(lines):
        reason = _value_problem(rows)
        if reason:
            return f"the value of its {key}: {reason}"
    return None


def parse_lesson(path: Path, text: str) -> Lesson:
    """Read the frontmatter in `text`, the content of the lesson file `path`."""
    if text.startswith("\ufeff"):
        return Lesson(path, text, problem="it starts with a byte order mark")
    lines = [line.rstrip("\r") for line in text.split("\n")]
    bounds = _frontmatter_bounds_by_line(lines)
    if bounds is None:
        reason = "its frontmatter has no closing fence" if lines[0] == "---" else "it has no frontmatter"
        return Lesson(path, text, problem=reason)
    start, stop = bounds
    # The lesson template ends its frontmatter on commented-out keys, and the
    # parser would append those lines to the value of the key above them.
    kept = [line for line in lines[start + 1 : stop] if not _is_comment(line)]
    fields = parse_frontmatter_map("\n".join(kept))
    if fields is None:
        return Lesson(path, text, problem="its frontmatter does not start with a key")
    entries = tuple(_parse_list_field(_strip_inline_comment(fields.get("scripts", ""))))

    # Only one carriage return belongs to the line end.
    problem = _line_problem([line.removesuffix("\r") for line in text.split("\n")[start + 1 : stop]])
    found = _fields(lines[start + 1 : stop])
    number = LESSON_FILE_RE.match(path.name)
    for key, rows in found:
        if problem is None and number is not None and key == "id":
            value = _strip_quotes(_one_value(rows) or "")
            match = _ID_VALUE_RE.fullmatch(value)
            if match is None or match.group(1).lstrip("0") != number.group(1).lstrip("0"):
                problem = f"its id: is {value!r}, not the id of its file name"
    statuses = [_one_value(rows) for key, rows in found if key == "status"]
    status = _string(statuses[0] or "") if len(statuses) == 1 else None
    if problem is None and not status:
        if len(statuses) > 1:
            problem = "it has more than one status:"
        elif statuses and statuses[0] not in ("", "null", "Null", "NULL", "~", "''", '""'):
            problem = "its status: is not one string"
        else:
            problem = "its status: is absent or empty"
    keys = [index for index in range(start + 1, stop) if lines[index].startswith(LIST_KEY)]
    listing = _scripts_list(lines, keys[0], stop) if len(keys) == 1 else None
    if problem is None and keys and listing is None:
        problem = f"it has more than one {LIST_KEY}" if len(keys) > 1 else f"the value of its {LIST_KEY} is not a list"
    if problem is not None:
        return Lesson(path, text, None, entries, problem, stop)
    entries = tuple(entry for *_place, _raw, entry in listing.items) if listing else ()
    return Lesson(path, text, status, entries, None, stop, listing)


def read_lesson(path: Path) -> Lesson:
    """Read one lesson file. The one reader of all three actions: `problem` on the
    result says why the lesson cannot be read, and this never raises for it."""
    try:
        text = read_text_preserving_newlines(path)
    except UnicodeDecodeError:
        return Lesson(path, problem="it is not UTF-8")
    except (OSError, ValueError) as exc:
        return Lesson(path, problem=f"it does not open ({exc})")
    return parse_lesson(path, text)


def _is_link(info: os.stat_result) -> bool:
    """True for a symlink or a Windows junction, from an `lstat` result.
    `Path.is_junction` needs Python 3.12."""
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_reparse_tag", 0) & _NAME_SURROGATE)


def _folder(lessons_dir: Path, lesson_id: int) -> Path:
    """The scripts folder of one lesson, built from the parsed number only."""
    return lessons_dir / SCRIPTS_DIR / format_id(lesson_id)


def _entry(folder_name: str, name: str) -> str:
    """A `scripts:` entry: the path relative to the lessons folder."""
    return f"{SCRIPTS_DIR}/{folder_name}/{name}"


def _own_name(entry: str, lid: str) -> str | None:
    """The file name in `entry` when it is a `Scripts/{lid}/{name}` path, else None."""
    prefix = _entry(lid, "")
    name = entry[len(prefix):]
    if os.path.normcase(entry[: len(prefix)]) != os.path.normcase(prefix):
        return None
    return None if name in ("", ".", "..") or not name.isprintable() or "/" in name or "\\" in name else name


def _on_disk(path: Path) -> bool:
    """False only when `path` is known to be absent. A path that cannot be looked up
    counts as present, so nothing is reported as gone on a guess."""
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True
    return True


def location_problem(lessons_dir: Path, folder: Path) -> str | None:
    """Why `folder` is not a real folder at its own place, or None.

    `Scripts/` is tested too, because a link there moves every folder in it.
    A path that does not exist is no problem here.
    """
    for path in (folder.parent, folder):
        if not os.path.lexists(path):
            return None
        info = os.lstat(path)
        if _is_link(info):
            return f"{path} is a link or a junction, not a real folder in {lessons_dir / SCRIPTS_DIR}"
        if not stat.S_ISDIR(info.st_mode):
            return f"{path} is not a folder"
    expected = lessons_dir.resolve() / SCRIPTS_DIR / folder.name
    actual = folder.resolve()
    if os.path.normcase(actual) != os.path.normcase(expected):
        return f"{folder} resolves to {actual}, outside {lessons_dir / SCRIPTS_DIR}"
    return None


def _plain_files(folder: Path) -> tuple[list, str | None]:
    """`(names, None)` for a folder of plain files only, else `([], problem)`."""
    names = []
    with os.scandir(folder) as listing:
        for item in listing:
            info = os.lstat(item.path)
            if _is_link(info) or not stat.S_ISREG(info.st_mode):
                kind = "a link" if _is_link(info) else "a subfolder" if stat.S_ISDIR(info.st_mode) else "not a plain file"
                return [], f"{item.path} is {kind}; --attach writes plain files only, so remove it by hand"
            names.append(item.name)
    return sorted(names), None


# --------------------------------------------------------------------------
# The edit of the `scripts:` list and of the capture record
# --------------------------------------------------------------------------


class ListEditError(ValueError):
    """The `scripts:` list of a lesson cannot be edited. Nothing was written."""


@dataclass(frozen=True)
class ListPlan:
    """A planned edit of one lesson's list. `edit` is None when nothing changes."""

    lesson: Lesson
    text: str  # the lesson after the edit
    edit: AnchoredEdit | None
    added: tuple = ()
    removed: int = 0  # items, so an entry that is listed twice counts twice


def _item_text(entry: str) -> str:
    """`entry` as a list item, quoted only where a plain one would be read back as
    something else."""
    return entry if _string(entry) == entry else f'"{entry}"'


def _insert_line(lines: list, fence: int) -> int:
    """The line before which a new `scripts:` block goes: after the template's comment
    line, else at the closing fence."""
    for index in range(1, fence):
        if _TEMPLATE_COMMENT_RE.match(lines[index]):
            after = next((line for line in lines[index + 1 : fence] if not _is_comment(line)), None)
            # An item below the comment belongs to the key above it. A new key
            # between the two would take the item over.
            if after is None or FM_KEY_LINE_RE.match(after):
                return index + 1
    return fence


def _rebuilt_block(lines: list, found: ScriptsList, items: list, eol: str) -> list:
    """An inline list or an empty value as a block list. Each comment is kept."""
    key_line, comments = LIST_KEY, []
    for index, column in found.comments:
        line = lines[index].rstrip("\r")
        if index == found.key:
            key_line += line[len(line[:column].rstrip(" ")):]
        else:
            comments.append(lines[index] if _is_comment(line) else f"  {line[column:]}{eol}")
    if not items:
        return comments
    return [key_line + eol, *comments, *(f"  - {item}{eol}" for item in items)]


def _other_fields(text: str, fence: int, skip: tuple = (LIST_KEY,)) -> list:
    """Every field but the ones in `skip`, as `(key, rows)`. A comment line that YAML can only
    read as a comment is left out: one that starts in column 0, and each one below it."""
    fields = []
    for key, rows in _fields([line.rstrip("\r") for line in text.split("\n")[1:fence]]):
        kept, comment = [], False
        for row in rows:
            comment = row.startswith("#") or (comment and _is_comment(row))
            if not comment:
                kept.append(row)
        if f"{key}:" not in skip:
            fields.append((key, kept))
    return fields


def _edited_lines(lines: list, lesson: Lesson, kept: list, new: list, remove) -> list:
    """`lines` with the items `kept` and then the entries `new` in the `scripts:` list."""
    found = lesson.listing
    start = found.key if found else _insert_line(lines, lesson.fence)
    end = found.end if found else start
    goes = found is not None and not kept and not new
    if goes:
        while _is_comment(lines[end]):
            end += 1
    neighbour = lines[end - 1] if found and found.block else lines[start if found else start - 1]
    eol = "\r" if neighbour.endswith("\r") else ""
    texts = [_item_text(entry) for entry in new]
    if found is None:
        block = [LIST_KEY + eol, *(f"  - {text}{eol}" for text in texts)]
    elif found.block:
        dropped = {line for line, *_place, entry in found.items if entry in remove}
        if goes:
            dropped.add(found.key)
        indent = _ITEM_LINE_RE.match(lines[found.items[0][0]]).group(1)
        block = [lines[index] for index in range(start, end) if index not in dropped]
        block += [f"{indent}- {text}{eol}" for text in texts]
    else:
        block = _rebuilt_block(lines, found, [raw for *_place, raw, _entry_ in kept] + texts, eol)
        block += lines[found.end : end]
    if goes and not lines[start - 1].startswith("#"):
        block = [line.lstrip(" \t") for line in block]
    return [*lines[:start], *block, *lines[end:]]


def plan_list_edit(lesson: Lesson, *, add=(), remove=(), record=()) -> ListPlan:
    """Plan the removal of every `remove` entry and the addition of each `add` entry that
    is not listed yet, and of each `record` that the capture record lacks. Writes nothing.
    Raises `ListEditError` when the list or the record cannot be edited.

    Only the lines of the list and of the record change, and a new line takes the line ending
    of its neighbour. The planned text is read back, and it must give the same lesson with the
    new list, the new record and the text of every other field. A comment that stays when the
    key goes moves to column 0, because an indented one can become text of the field above it.
    """
    if lesson.problem is not None:
        raise ListEditError(lesson.problem)
    items = lesson.listing.items if lesson.listing else ()
    kept = [item for item in items if item[3] not in remove]
    listed = [entry for *_place, entry in kept]
    new = [entry for entry in dict.fromkeys(add) if entry not in listed]
    removed = len(items) - len(kept)
    recorded, malformed = capture_record.read(lesson.text)
    if record and malformed:
        raise ListEditError(f"its {capture_record.KEY} record holds the line {malformed[0][:80]!r}, which --attach "
                            "does not write; restore the record first")
    late = [captured for captured in dict.fromkeys(record) if captured not in recorded]
    if not new and not removed and not late:
        return ListPlan(lesson, lesson.text, None)

    before = lesson.text.split("\n")  # a CRLF line keeps its carriage return here
    lines = _edited_lines(before, lesson, kept, new, remove) if new or removed else before
    if late:
        fence = lesson.fence + len(lines) - len(before)
        lines = capture_record.add(lines, fence, [_item_text(" ".join(captured)) for captured in late])
    text = "\n".join(lines)

    after = parse_lesson(lesson.path, text)
    skip = (LIST_KEY, capture_record.KEY) if late else (LIST_KEY,)
    if after.problem or after.status != lesson.status or list(after.entries) != listed + new or (
            capture_record.read(text) != (recorded + late, malformed)) or (
            _other_fields(text, after.fence, skip) != _other_fields(lesson.text, lesson.fence, skip)):
        raise ListEditError(f"the edited {LIST_KEY} list of {lesson.path.name} does not read back")
    # A replace would turn a linked lesson file into a plain one, so edit its target.
    target = Path(os.path.realpath(lesson.path)) if os.path.islink(lesson.path) else lesson.path
    for path in (target, target.parent):
        if not os.access(path, os.W_OK):
            raise ListEditError(f"{path} is read-only")
    edit = AnchoredEdit(target, lesson.text, text, at=0, expect_pre=lambda now: now == lesson.text)
    return ListPlan(lesson, text, edit, tuple(new), removed)


def apply_list_edit(plan: ListPlan) -> None:
    """Write a planned edit. It is refused when the file changed after it was read."""
    if plan.edit is not None:
        apply_anchored_edits([plan.edit])


def _edit_landed(plan: ListPlan) -> bool:
    """True when the lesson on disk holds the planned text. An interrupt can arrive
    after the write and before its report."""
    try:
        return plan.edit is not None and read_text_preserving_newlines(plan.edit.path) == plan.text
    except (OSError, ValueError):
        return False


def _do(action, steps: list, errors: list) -> None:
    """Run `action`, then each of `steps` as `run_then` does, and then raise the last interrupt
    that came meanwhile. A step can read in `errors` why `action` ended."""
    run_then(action, lambda: steps, errors)
    for error in reversed(errors):
        if not isinstance(error, _WRITE_ERRORS):
            raise error


# --------------------------------------------------------------------------
# --attach
# --------------------------------------------------------------------------


def _source_problem(source: Path, folder: Path, seen: set, listed: set) -> str | None:
    """Why this source cannot be attached, or None."""
    name = source.name
    if name.endswith((".", " ")) or ":" in name:
        return f"source {source} has a name that Windows opens as another file (a last dot or space, or a colon)"
    if not os.path.lexists(source):
        return f"source {source} does not exist"
    if not source.is_file():
        return f"source {source} is not a file"
    if _LESSON_NAME_RE.match(name):
        return f"source {source} has a lesson-shaped name; rename it so it does not start with LL- and a digit"
    if name.lower().endswith(".md"):
        return f"source {source} is a markdown file; --attach takes scripts only"
    if not name.isprintable() or '"' in name or "\\" in name:
        return f"source {source} has a character in its name that a frontmatter line cannot hold"
    if _on_disk(folder / name):
        stopped = "" if os.path.normcase(name) in listed else (
            "; the lesson does not list it, and an --attach that was stopped can leave such a file")
        return f"{_entry(folder.name, name)} already exists{stopped}"
    if name.casefold() in seen:
        return f"source {source} shares its name with another source of this call"
    return None


class _Attach:
    """The writes of one --attach, the undo of exactly those writes, and its report."""

    def __init__(self, folder: Path, plan: ListPlan, records: list):
        self.folder, self.plan, self.records = folder, plan, records
        self.folders: list = []
        self.files: list = []
        self.pending: Path | None = None  # a path this call may have created without a record
        self.errors: list = []
        self.finished = False

    def run(self, lessons_dir: Path, sources: list) -> None:
        for path in (self.folder.parent, self.folder):
            self.pending = path
            try:
                os.mkdir(path)
            except FileExistsError:
                self.pending = None
                continue
            self.folders.append(path)
        problem = location_problem(lessons_dir, self.folder)
        if problem:
            raise OSError(problem)
        for source, record in zip(sources, self.records):
            target = self.folder / source.name
            self._copy(source, target)
            if capture_record.digest(target.read_bytes()) != record.content:
                raise OSError(f"{source} changed while it was copied")
        self.pending = None
        apply_list_edit(self.plan)
        self.finished = True  # from here on nothing is undone

    def _copy(self, source: Path, target: Path) -> None:
        with open(source, "rb") as reader:
            self.pending = target
            try:
                with open(target, "xb") as writer:  # "x" fails on a file of another process
                    self.files.append(target)
                    shutil.copyfileobj(reader, writer)
            except OSError:
                if target not in self.files:
                    self.pending = None  # not created here, so not named as left behind
                raise
            info = os.fstat(reader.fileno())
        # Keep the execute bits and the time. Never keep a read-only mode: Windows
        # cannot delete a read-only file.
        os.chmod(target, stat.S_IMODE(info.st_mode) & 0o777 | stat.S_IREAD | stat.S_IWRITE)
        os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))

    def undo(self) -> list:
        """The steps that take each write of an unfinished attach back, the last one first."""
        if self.finished:
            return []
        return [self._unlist, *(partial(discard_temp, path) for path in reversed(self.files)),
                *(partial(self._remove_folder, path) for path in reversed(self.folders))]

    def report(self, done: str) -> None:
        """Print `done`, or one `REFUSED:` line with the first error and what is left."""
        if self.finished:
            _say(done)
        else:
            _refuse(f"the attach failed ({str(self.errors[0]) or type(self.errors[0]).__name__}); {self._left()}")

    def _unlist(self) -> None:
        if _edit_landed(self.plan):
            with contextlib.suppress(OSError):
                write_text_preserving_newlines(self.plan.edit.path, self.plan.lesson.text)

    @staticmethod
    def _remove_folder(path: Path) -> None:
        with contextlib.suppress(OSError):
            path.rmdir()  # removes an empty folder only

    def _left(self) -> str:
        """What is left of this call's writes, read from the disk."""
        made = [*self.folders, *self.files]
        if self.pending is not None and self.pending not in made:
            made.append(self.pending)
        left = [str(path) for path in made if _on_disk(path)]
        if _edit_landed(self.plan):
            left.append(f"the new entries in {self.plan.edit.path}")
        return f"still on disk: {', '.join(left)}" if left else "no copy was kept"


def _attach(lessons_dir: Path, lesson_id: int, sources: list, dry_run: bool) -> int:
    lid = format_id(lesson_id)
    paths = _claimants(lessons_dir).get(lesson_id, [])
    if not paths:
        return _refuse(f"lesson {lid} not found in {lessons_dir} or Archive/")
    if len(paths) > 1:
        return _refuse(f"{len(paths)} lesson files match {lid}; resolve the duplicate by hand")
    lesson = read_lesson(paths[0])
    if lesson.problem:
        return _refuse(f"{paths[0]} cannot be read, so its {LIST_KEY} list cannot be edited: {lesson.problem}")
    if lesson.status in DETACHABLE:
        return _refuse(f"{lid} is {lesson.status!r}, and the next --detach would delete the new file; "
                       "attach it to a lesson with no final status")
    folder = _folder(lessons_dir, lesson_id)
    problem = location_problem(lessons_dir, folder)
    if problem is None and _on_disk(folder):
        _names, problem = _plain_files(folder)
    if problem:
        return _refuse(problem)

    problems = []
    seen: set = set()
    listed = {os.path.normcase(name) for name in (_own_name(entry, lid) for entry in lesson.entries) if name}
    for source in sources:
        problem = _source_problem(source, folder, seen, listed)
        if problem:
            problems.append(problem)
        seen.add(source.name.casefold())
    if problems:
        for problem in problems:
            _refuse(problem)
        return 1
    entries = [_entry(lid, source.name) for source in sources]
    records = [capture_record.entry(source) for source in sources]
    try:
        plan = plan_list_edit(lesson, add=entries, record=records)
    except ListEditError as exc:
        return _refuse(f"the {LIST_KEY} list of {lid} cannot be edited: {exc}")

    lines = [f"{'would copy' if dry_run else 'copied'}: {source} -> {entry}" for source, entry in zip(sources, entries)]
    if dry_run:
        lines += [f"would list: {entry}" for entry in plan.added]
        _say("\n".join([*lines, f"dry run: {len(plan.added)} entries for {paths[0].name}, nothing written"]))
        return 0
    lines.append(f"LISTED: {len(plan.added)} entries added to {paths[0].name}")
    writes = _Attach(folder, plan, records)
    # Two calls, so the report also comes when the undo is stopped again and again.
    copy = partial(run_then, partial(writes.run, lessons_dir, sources), writes.undo, writes.errors)
    _do(copy, [partial(writes.report, "\n".join(lines))], writes.errors)
    return 0 if writes.finished else 1


# --------------------------------------------------------------------------
# --detach
# --------------------------------------------------------------------------


def _add_part(parts: list, part: str) -> None:
    """Add the next part of a path to the folder names `parts`. An empty part and `.` add
    nothing, and `..` takes the last name away. Any other name loses a stream suffix, such as
    `::$INDEX_ALLOCATION`, and then the dots and spaces at its end, as Windows drops them."""
    if part == ".." and parts and parts[-1] != "..":
        parts.pop()
    elif part not in ("", "."):
        parts.append(part if part == ".." else part.partition(":")[0].rstrip(" .") or part)


def _id_re(lid: str) -> re.Pattern:
    """The id `lid` in lower case, with any zero padding."""
    return re.compile(rf"ll-0*{int(lid.partition('-')[2])}")


def _points_into(entry: str, lid: str) -> bool:
    """True when `entry` names the folder of `lid` or a path in it. These spellings count, alone
    and combined, in any part of the path: letter case, backslashes, runs of slashes, `./` and
    `../` parts, zero padding of the id, what `_add_part` drops, a drive in front, and a longer
    or absolute path. Only the text is compared. An entry in another form counts for
    no folder."""
    parts: list = []
    for part in re.sub(r"\A[a-z]:", "", entry.replace("\\", "/").casefold()).split("/"):
        _add_part(parts, part)
    return any(up == SCRIPTS_DIR.casefold() and _id_re(lid).fullmatch(name) for up, name in pairwise(parts))


def _other_lessons(claimants: dict, picked: Path | None) -> list:
    """`(id, lesson)` for every lesson file but `picked`."""
    return [(number, read_lesson(path)) for number in sorted(claimants) for path in claimants[number] if path != picked]


def _others_problem(others: list, lesson_id: int, advice: str) -> str | None:
    """Why `others` keep the folder of `lesson_id` in its place, or None. A lesson with another id
    does when it lists a file of the folder, and `advice` says what to do about it. A lesson that
    cannot be read always does: nobody knows what it lists, and its bytes are no answer."""
    lid = format_id(lesson_id)
    listing, unread = [], []
    for number, lesson in others:
        entries = [entry for entry in lesson.entries if _points_into(entry, lid)]
        if lesson.problem:
            unread.append(f"{lesson.path} cannot be read ({lesson.problem})")
        elif entries and number != lesson_id:
            listing.append(f"{format_id(number)} lists {', '.join(entries)}")
    parts = [f"{'; '.join(listing)}; {advice}"] if listing else []
    if unread:
        parts.append(f"{'; '.join(unread)}; repair that first, because it may list a file of {SCRIPTS_DIR}/{lid}")
    return "; ".join(parts) or None


def _release_problems(lid: str, lesson: Lesson | None, names: list, own: dict) -> list:
    """Why the lesson does not release its folder. `--discard` overrides every reason
    this function gives, and no other."""
    if lesson is None:
        return [f"no lesson file matches {lid}"]
    if lesson.problem:
        return [f"{lid} cannot be read in {lesson.path}: {lesson.problem}"]
    problems = []
    if lesson.status not in DETACHABLE:
        problems.append(f"{lid} is {lesson.status!r}, not {', '.join(DETACHABLE)}")
    listed = {os.path.normcase(name) for name in own.values()}
    unlisted = [name for name in names if os.path.normcase(name) not in listed]
    if unlisted:
        problems.append(f"{lid} does not list {', '.join(_entry(lid, name) for name in unlisted)}")
    return problems


def _delete_file(path: Path) -> bool:
    """Delete one plain file. False when another process deleted it first."""
    try:
        info = os.lstat(path)
        if _is_link(info) or not stat.S_ISREG(info.st_mode):
            raise OSError(f"{path} is no longer a plain file")
        if not info.st_mode & stat.S_IWRITE:  # Windows cannot delete a read-only file
            with contextlib.suppress(OSError):
                os.chmod(path, stat.S_IMODE(info.st_mode) | stat.S_IWRITE)
        remove_retrying(path)
    except FileNotFoundError:
        return False
    return True


def _failed_delete(folder: Path, reason: str) -> int:
    """Report a delete that did not finish, from a new listing of the folder."""
    if not _on_disk(folder):
        return _refuse(f"the delete of {folder} reported an error ({reason}); no file is still on disk")
    try:
        left = sorted(os.listdir(folder))
    except OSError as exc:
        return _refuse(f"the delete of {folder} failed ({reason}), and its files cannot be listed ({exc})")
    names = ", ".join(left) if left else "none, only the empty folder"
    return _refuse(f"the delete of {folder} failed ({reason}); still on disk: {names}")


class _Once:
    """A step for `_do` that starts `action` once, also when an interrupt stops it. A write
    error ends the step, and any other one is raised."""

    def __init__(self, action):
        self.action = action
        self.started = self.finished = False
        self.error: BaseException = KeyboardInterrupt()  # what an unnamed stop counts as

    def __call__(self) -> None:
        if self.started:
            return
        self.started = True
        try:
            self.action()
            self.finished = True
        except BaseException as exc:
            self.error = exc
            if not isinstance(exc, _WRITE_ERRORS):
                raise


def _unlist_steps(path: Path, folder: Path, own: dict) -> tuple:
    """Two steps: remove from the lesson `path` each entry of `folder` whose file is not on
    disk, and then print what became of the list."""
    plans: list = []

    def gone() -> set:
        return {entry for entry, name in own.items() if not _on_disk(folder / name)}

    def edit() -> None:
        plans.append(plan_list_edit(read_lesson(path), remove=gone()))
        apply_list_edit(plans[0])

    step = _Once(edit)

    def message() -> None:
        if step.finished or (plans and _edit_landed(plans[0])):
            _say(f"UNLISTED: {plans[0].removed} entries removed from {path.name}")
            return
        reason = " ".join((str(step.error) or type(step.error).__name__).splitlines())
        _say(f"LIST NOT EDITED: {path.name}: {reason}; "
             f"remove these entries by hand: {', '.join(sorted(gone()))}", sys.stderr)

    return step, message


def _detach(lessons_dir: Path, lesson_id: int, discard: bool, dry_run: bool) -> int:
    lid = format_id(lesson_id)
    folder = _folder(lessons_dir, lesson_id)

    # Every refusal, before the first delete. Each reads the disk or a lesson.
    claimants = _claimants(lessons_dir)
    paths = claimants.get(lesson_id, [])
    if len(paths) > 1:
        return _refuse(f"{len(paths)} lesson files match {lid}; resolve the duplicate by hand")
    problem = location_problem(lessons_dir, folder)
    if problem:
        return _refuse(problem)
    lesson = read_lesson(paths[0]) if paths else None
    own: dict = {}  # entry -> file name, for the entries of this folder
    if lesson is not None and lesson.problem is None:
        own = {entry: name for entry in lesson.entries if (name := _own_name(entry, lid))}
        odd = [entry for entry in lesson.entries if entry not in own and _points_into(entry, lid)]
        if odd:  # its file would go, and the entry would stay
            return _refuse(f"{lid} lists {', '.join(odd)}, which is not a {_entry(lid, '{name}')} path; "
                           "correct the entry first")
    present = _on_disk(folder)
    if not present and not own:
        unread = f", and {lid} cannot be read: {lesson.problem}" if lesson and lesson.problem else ""
        return _refuse(f"{folder} does not exist{unread}")
    names: list = []
    if present:
        names, problem = _plain_files(folder)
        if problem:
            return _refuse(problem)
        others = _other_lessons(claimants, paths[0] if paths else None)
        problem = _others_problem(others, lesson_id, "remove the entry from that lesson first")
        if problem:
            return _refuse(problem)
    problems = _release_problems(lid, lesson, names, own)
    if problems and not discard:
        return _refuse(f"{'; '.join(problems)}; --discard drops a script that never landed")
    if own:
        try:
            plan_list_edit(lesson, remove=set(own))
        except ListEditError as exc:
            return _refuse(f"the {LIST_KEY} list of {lid} cannot be edited: {exc}")

    shown = [f"{'would delete' if dry_run else 'delete'}: {_entry(lid, name)}" for name in names]
    shown += [f"already gone: {entry}" for entry, name in own.items() if not _on_disk(folder / name)]
    if dry_run:
        shown += [f"would unlist: {entry}" for entry in own]
        shown.append(f"dry run: {SCRIPTS_DIR}/{lid} ({len(names)} files), nothing deleted")
    if not _say("\n".join(shown)) and names and not dry_run:
        return _refuse("the names of the files to delete cannot be printed; nothing was deleted")
    if dry_run:
        return 0

    deleted: list = []
    errors: list = []

    def delete() -> None:
        deleted.extend(name for name in names if _delete_file(folder / name))
        if present:
            os.rmdir(folder)  # only an empty folder: a file that arrived late is kept

    def report() -> None:
        error = errors[0] if errors else None
        failed = isinstance(error, _WRITE_ERRORS)
        # An interrupt can come behind the last delete, so the disk decides then.
        if error is None or not (failed or _on_disk(folder)):
            _say(f"DETACHED: {SCRIPTS_DIR}/{lid} ({len(deleted)} files)")
        else:
            _failed_delete(folder, str(error) if failed else f"interrupted by {type(error).__name__}")

    if lesson is None or lesson.problem:
        reason = lesson.problem if lesson else f"no lesson file matches {lid}"
        listing = [lambda: _say(f"No list was edited: {reason}")]
    else:
        listing = [*_unlist_steps(paths[0], folder, own)]
    _do(delete, [report, *listing], errors)
    return 1 if errors or not getattr(listing[0], "finished", True) else 0


# --------------------------------------------------------------------------
# --check
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class _Found:
    """One lesson folder as `--check` found it in `Scripts/`."""

    number: int | None  # None for a name that has more than a lesson id after `LL-`
    path: Path
    problem: str | None = None  # why the folder is not read any further
    error: str | None = None  # why it cannot be listed
    names: tuple = ()  # its plain files
    others: tuple = ()  # what else it holds, as text for the report

    @property
    def is_read(self) -> bool:
        return self.problem is None and self.error is None


def _script_folders(lessons_dir: Path) -> list:
    """`(id or None, path)` for every `Scripts/LL-*` folder, sorted by name, with letter
    case ignored. A path with a lesson id is given whatever it is, because a file or a
    dead link in the place of a lesson folder stops the other two actions."""
    try:
        paths = [lessons_dir / SCRIPTS_DIR / name for name in sorted(os.listdir(lessons_dir / SCRIPTS_DIR))]
    except FileNotFoundError:
        return []
    found = [(_parse_lesson_arg(path.name.upper()), path) for path in paths if path.name.upper().startswith("LL-")]
    return [(number, path) for number, path in found if number is not None or path.is_dir()]


def _find_folder(lessons_dir: Path, number: int | None, path: Path, siblings: set) -> _Found:
    """Look at one folder. `siblings` holds every name in `Scripts/` that has a lesson id.
    The names are compared here and not through the file system, which may ignore case."""
    try:
        problem = location_problem(lessons_dir, path)
        if problem:
            return _Found(number, path, f"{problem}; --attach and --detach refuse it, so remove it by hand")
        right = path.name if number is None else format_id(number)
        if path.name != right:
            remedy = (f"{right} exists too, so move the files there by hand" if right in siblings
                      else "rename the folder")
            return _Found(number, path, f"the folder of {right} must be {SCRIPTS_DIR}/{right}; {remedy}")
        names, others = [], []
        with os.scandir(path) as listing:
            for item in sorted(listing, key=lambda entry: entry.name):
                info = os.lstat(item.path)
                if _is_link(info):
                    others.append(f"the link {item.name}")
                elif stat.S_ISREG(info.st_mode):
                    names.append(item.name)
                else:
                    others.append(f"{'the subfolder' if stat.S_ISDIR(info.st_mode) else 'the special file'} {item.name}")
        return _Found(number, path, names=tuple(names), others=tuple(others))
    except OSError as exc:
        return _Found(number, path, error=str(exc))


def _may_list_scripts(path: Path, keys: tuple = (LIST_KEY,)) -> bool:
    """True when the bytes of an unreadable lesson file hold a line that starts with one of
    `keys`, or when they cannot be read at all."""
    try:
        data = path.read_bytes()
    except OSError:
        return True
    return any(data.startswith(key.encode()) or any(
        f"{end}{key}".encode(encoding) in data
        for end in "\n\r" for encoding in ("utf-8", "utf-16-le", "utf-16-be")
    ) for key in keys)


def _has_damaged_record(lesson: Lesson) -> bool:
    """True when an unreadable lesson holds a line of a damaged capture record. A file that is not
    UTF-8 has no `text`, so its bytes are read here. A file that cannot be read counts too."""
    text = lesson.text
    if not text:
        try:
            data = lesson.path.read_bytes()
        except OSError:
            return True
        text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8", "replace")
    return bool(capture_record.read(text)[1])


def _lesson_lines(lessons_dir: Path, number: int, group: list, has_folder: bool, on_disk: set | None) -> list:
    """The lines about the lesson files `group` of one id. `on_disk` holds the files of
    the folder, or is None when they are not known."""
    lid = format_id(number)
    lines = []
    carries = has_folder
    for lesson in group:
        if lesson.problem is None:
            carries = carries or lesson.listing is not None
        elif (has_folder or _may_list_scripts(lesson.path, (LIST_KEY, capture_record.KEY))
              or _has_damaged_record(lesson)):
            carries = True
            lines.append(f"UNREADABLE: {lesson.path.name}: {lesson.problem}")
    if len(group) > 1 and carries:
        archive = str(lessons_dir / "Archive")
        names = [("Archive/" if str(lesson.path.parent).endswith(archive) else "") + lesson.path.name for lesson in group]
        lines.append(f"DRIFT duplicate-lesson: {lid} has {len(group)} files: {', '.join(names)}; "
                     "resolve the duplicate by hand")
    # The entries of an unreadable lesson are a guess, so no line is built on them.
    for entry in dict.fromkeys(entry for lesson in group if lesson.problem is None for entry in lesson.entries):
        name = None if "\\" in entry else _own_name(entry, lid)
        if name is None:
            lines.append(f"DRIFT bad-entry: {lid} lists {entry}; not a {_entry(lid, '{name}')} path; "
                         "fix the entry in the lesson")
        elif on_disk is not None and os.path.normcase(name) not in on_disk:
            lines.append(f"DRIFT missing-file: {lid} lists {entry}; not on disk")
    bad = [line for lesson in group if lesson.problem is None for line in capture_record.read(lesson.text)[1]]
    lines += [f"DRIFT bad-record: the {capture_record.KEY} record of {lid} holds the line {line[:80]!r}, which --attach "
              "does not write; restore the record" for line in dict.fromkeys(bad)]
    return lines


def _record_lines(folder: Path, names: list, group: list) -> list:
    """The lines about the files `names` of `folder` that differ from the capture record of the
    lessons `group`. A record with a bad line has its own line, and --attach refuses it."""
    lid = folder.name
    known: dict = {}
    for lesson in group:
        records, malformed = capture_record.read(lesson.text)
        if malformed:
            return []
        for record in records:
            known.setdefault(os.path.normcase(record.name), set()).add(record.content)
    # A detach deletes the whole folder, so the remedy saves every file of it.
    remedy = (f"copy every file of {SCRIPTS_DIR}/{lid} to a scratch folder, run --detach --discard, and attach the "
              "copies again")
    lines = []
    for name in names:
        shown = f"{SCRIPTS_DIR}/{lid}/{name}"
        contents = known.get(os.path.normcase(name))
        if contents is None:
            lines.append(f"DRIFT unrecorded-file: {shown} has no entry in the {capture_record.KEY} record of {lid}; "
                         f"{remedy}")
            continue
        try:
            content = capture_record.digest((folder / name).read_bytes())
        except OSError as exc:
            lines.append(f"UNREADABLE: {shown} cannot be read ({exc})")
            continue
        if content not in contents:
            lines.append(f"DRIFT record-mismatch: {shown} differs from the {capture_record.KEY} record of {lid}; "
                         f"{remedy}")
    return lines


def _folder_lines(found: _Found, group: list | None) -> list:
    """The lines about one folder. `group` holds the lessons of its id, or is None."""
    shown = f"{SCRIPTS_DIR}/{found.path.name}"
    if found.problem:
        return [f"DRIFT bad-folder: {shown}: {found.problem}"]
    lines = []
    if found.error:
        lines.append(f"UNREADABLE: {shown} cannot be listed ({found.error})")
    if found.others:
        lines.append(f"DRIFT bad-folder: {shown}: it holds {', '.join(found.others)}, which blocks --attach and "
                     "--detach; remove it by hand")
    lid = found.path.name  # a folder with another name than its id has a problem
    if group is None:
        return [*lines, f"DRIFT orphan-folder: {shown} has no lesson {lid}"]
    landed = len(group) == 1 and group[0].status in DETACHABLE
    if all(lesson.problem is None for lesson in group):
        # An entry that names a file here in a wrong spelling has its own line already.
        listed = {os.path.normcase(posixpath.basename(entry.replace("\\", "/")))
                  for lesson in group for entry in lesson.entries if _points_into(entry, lid)}
        lines += [f"DRIFT unlisted-file: {shown}/{name} not listed by {lid}"
                  for name in found.names if os.path.normcase(name) not in listed]
        if not landed:
            stored = [name for name in found.names if os.path.normcase(name) in listed]
            lines += _record_lines(found.path, stored, group)
    if landed:
        lines.append(f"DRIFT landed-folder-present: {lid} is {group[0].status}; run --detach")
    return lines


def _compare(lessons_dir: Path, lesson_id: int | None) -> tuple:
    """`(lines, folder count, file count)` for the whole tree, or for one lesson."""
    try:
        claimants = _claimants(lessons_dir)
    except OSError as exc:
        return [f"UNREADABLE: {lessons_dir} cannot be listed ({exc})"], 0, 0
    lines, folders = [], []
    try:
        # No path can hold a null character, so this tests `Scripts/` itself.
        problem = location_problem(lessons_dir, lessons_dir / SCRIPTS_DIR / "\0")
        if problem:
            lines.append(f"DRIFT bad-folder: {SCRIPTS_DIR}: {problem}; --attach and --detach refuse it, "
                         "so remove it by hand")
        else:
            folders = _script_folders(lessons_dir)
    except OSError as exc:
        lines.append(f"UNREADABLE: {SCRIPTS_DIR} cannot be listed ({exc})")
    scripts_read = not lines
    if lesson_id is not None:
        claimants = {number: paths for number, paths in claimants.items() if number == lesson_id}
        folders = [(number, path) for number, path in folders if number == lesson_id]

    siblings = {path.name for number, path in folders if number is not None}
    looked = [_find_folder(lessons_dir, number, path, siblings) for number, path in folders]
    # The files of each lesson folder, or None when a line about the folder says why they
    # are not known.
    files: dict = {}
    for found in looked:
        if found.is_read:
            files[found.number] = {os.path.normcase(name) for name in found.names}
        else:
            files.setdefault(found.number, None)

    lessons = {number: [read_lesson(path) for path in paths] for number, paths in claimants.items()}
    for number in sorted(lessons):
        on_disk = files.get(number, set()) if scripts_read else None
        lines += _lesson_lines(lessons_dir, number, lessons[number], number in files, on_disk)
    for found in looked:
        lines += _folder_lines(found, lessons.get(found.number))
    return lines, sum(found.path.is_dir() for found in looked), sum(len(found.names) for found in looked)


def check_lesson_scripts(config, lesson_id=None):
    """Compare each lesson's `scripts:` list and its capture record with its folder.

    Returns `(lines, drift_count)`: every drift line, then the summary line.
    `lesson_id` (a number or an `LL-` id) narrows both sides to one lesson. A problem of
    `Scripts/` itself concerns every lesson, so its line is always there.
    Prints nothing and never exits the process.
    """
    if isinstance(lesson_id, str):
        number = _parse_lesson_arg(lesson_id)
        if number is None:
            raise ValueError(f"lesson id {lesson_id!r} is not LL- followed by digits")
        lesson_id = number

    lines, folder_count, file_count = [], 0, 0
    lessons_dir = config.get("_lessons_dir")
    if lessons_dir is not None:
        lines, folder_count, file_count = _compare(Path(lessons_dir), lesson_id)
    # A file name can hold a line break, and each finding stays one line.
    lines = [" ".join(line.splitlines()) for line in lines]
    drift = len(lines)
    verdict = f"{drift} drift line(s)." if drift else "clean."
    lines.append(f"Lesson scripts: {folder_count} folders, {file_count} files, {verdict}")
    return lines, drift


def _check(config: dict, lessons_dir: Path, lesson_id: int | None) -> int:
    lines, drift = check_lesson_scripts(config, lesson_id)
    if lesson_id is not None and not drift and lesson_id not in _claimants(lessons_dir):
        return _refuse(f"lesson {format_id(lesson_id)} not found in {lessons_dir} or Archive/")
    _say("\n".join(lines))
    return 1 if drift else 0


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    # No abbreviations: `--dis` must never stand for `--discard`.
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False
    )
    p.add_argument("--config", type=Path, required=True)
    p.add_argument("--lesson", default=None, help="LL-NNN; required with --attach and --detach")
    action = p.add_mutually_exclusive_group(required=True)
    action.add_argument("--attach", type=Path, nargs="+", action="extend", metavar="SRC",
                        help="copy these scripts into the lesson's folder and list them in the lesson")
    action.add_argument("--detach", action="store_true", help="delete the lesson's files and folder, and unlist them")
    action.add_argument("--check", action="store_true", help="compare lessons and folders; writes nothing")
    p.add_argument("--discard", action="store_true",
                   help="with --detach: also drop the folder of a lesson that never landed")
    p.add_argument("--dry-run", action="store_true",
                   help="with --attach or --detach: run every refusal, write nothing")
    return p


def main(argv: list | None = None) -> int:
    # A file name the console encoding cannot show must not stop a run.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")

    p = _build_parser()
    args = p.parse_args(argv)
    if args.lesson is None and not args.check:
        p.error("--attach and --detach need --lesson LL-NNN")
    if args.discard and not args.detach:
        p.error("--discard is valid only with --detach")
    if args.dry_run and args.check:
        p.error("--dry-run is valid only with --attach or --detach")
    lesson_id = None
    if args.lesson is not None:
        lesson_id = _parse_lesson_arg(args.lesson)
        if lesson_id is None:
            return _refuse(f"--lesson {args.lesson!r} is not LL- followed by digits", 2)

    try:
        config = load_config(config_path=args.config)
    except CONFIG_READ_ERRORS as exc:
        return _refuse(f"the config cannot be read: {exc}")
    lessons_dir = config.get("_lessons_dir")
    if lessons_dir is None:
        return _refuse("config.yaml declares no project.lessons_dir")
    lessons_dir = Path(lessons_dir)
    if not lessons_dir.is_dir():
        return _refuse(f"the lessons folder {lessons_dir} does not exist")

    try:
        if args.attach:
            return _attach(lessons_dir, lesson_id, args.attach, args.dry_run)
        if args.detach:
            return _detach(lessons_dir, lesson_id, args.discard, args.dry_run)
        return _check(config, lessons_dir, lesson_id)
    except OSError as exc:
        # Only a read before the first write reaches this point: each write
        # reports its own failure.
        return _refuse(f"a path cannot be read: {exc}")


if __name__ == "__main__":
    sys.exit(main())
