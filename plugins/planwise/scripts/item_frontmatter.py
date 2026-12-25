#!/usr/bin/env python3
"""Read one backlog item's YAML frontmatter, typed and at the text level.

`read_item_frontmatter` reads an item file once and returns its frontmatter
as a dict, with the item body and the file's line count riding along. The
keys `id`, `created`, `blocks`, `refined`, `needs_plan` and `placement_approved`
are overlaid from a text-level read, because YAML's implicit typing mangles a
zero-padded id and the no-YAML fallback must still see the two route flags
and the approved-placement list.

This is a library with no CLI. The backlog router (`score_backlog`) imports
this module and re-exports its names, so `score_backlog.read_item_frontmatter`
and `score_backlog._strip_inline_comment` still resolve for existing callers.
This module imports nothing from the router.
"""

import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__
from frontmatter_parser import parse_frontmatter_map, split_frontmatter_block

# Try yaml import; fall back to regex extraction if unavailable
try:
    import yaml
    HAS_YAML = True
except ImportError:
    HAS_YAML = False


def _strip_quotes(text: str) -> str:
    """Strip one layer of matching quote characters, if present."""
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        return text[1:-1]
    return text


_LIST_ITEM_RE = re.compile(r"^-\s*(.+)$")

# A trailing ` #...`/`\t#...` YAML inline comment, matched per line. Applied
# only to `id`, `created`, and `blocks` (`_strip_inline_comment`'s callers) --
# these three never legitimately contain a `#`, so stripping it unconditionally
# before any further parsing is safe and needs no quoting-aware lookahead.
_TRAILING_COMMENT_RE = re.compile(r"[ \t]+#.*$")


def _strip_inline_comment(raw: str) -> str:
    """Strip a trailing YAML inline comment from each line of `raw`.

    `parse_frontmatter_map` hands back the key's raw value text verbatim,
    comment included -- unlike `yaml.safe_load`, which strips a YAML comment
    at the tokenizer level regardless of position. Without this, a value
    like ``blocks: [007, 009]  # two`` overlays the octal-safe text-level
    read with ``['007', '009]  # two']`` (the comment swallowed into the
    last list entry), and ``created: 2026-01-15  # filed`` overlays a
    correctly-YAML-parsed date with a string `date.fromisoformat` cannot
    parse, silently zeroing the age factor. Applied line-by-line so a
    block-form multi-line value (each ``- id`` on its own line) strips a
    per-line comment without disturbing sibling lines.
    """
    return "\n".join(_TRAILING_COMMENT_RE.sub("", line) for line in raw.split("\n"))


def _parse_blocks_field(raw: str) -> list:
    """Parse a `blocks:`-shaped value into a list of id strings, as written.

    Handles the flow form (`blocks: [007, 009]`) and the block form spread
    over indented `- ` lines — `parse_frontmatter_map` hands back either
    shape as the key's raw, un-typed value text. Entries are kept exactly as
    authored (no re-padding); scoring and routing already normalize on
    comparison.
    """
    text = raw.strip()
    if not text or text == "[]":
        return []
    if text.startswith("["):
        inner = text.strip("[]\n ")
        if not inner:
            return []
        return [_strip_quotes(part.strip()) for part in inner.split(",") if part.strip()]
    items = []
    for line in text.split("\n"):
        line = line.strip()
        match = _LIST_ITEM_RE.match(line)
        if match:
            items.append(_strip_quotes(match.group(1).strip()))
    return items


# The route flags read at the text level for the no-YAML fallback only.
_FLAG_KEYS: tuple[str, ...] = ("refined", "needs_plan")

# The list keys read at the text level for the no-YAML fallback, parsed like
# `blocks` (flow or block form). `placement_approved` lists the CREATE paths
# the user approved, so the scoped-rule `placement` verdict can clear.
_LIST_KEYS: tuple[str, ...] = ("placement_approved",)


def _text_level_scoring_fields(raw: str) -> dict:
    """Extract `id`, `created`, `blocks`, `refined`, `needs_plan` and
    `placement_approved` from frontmatter text directly, bypassing YAML's
    implicit type resolvers.

    `yaml.safe_load` turns an unquoted zero-padded, all-octal-digit `id:`
    like "061" into the int 49 (YAML 1.1 reads a leading-zero digit string as
    octal), and turns a numeric `blocks:` entry the same way. Reading these
    fields at the text level via the shared `parse_frontmatter_map` —
    the same primitive `generate_backlog_index.py` already uses for exactly
    this reason — keeps them exactly as the author wrote them. `refined` and
    `needs_plan` are read here so the no-YAML fallback still sees them; they
    come back as the authored text (`true`, `yes`), which `compute_item_shape`
    reads as true. When PyYAML is present, its typed value for these two
    keys wins and this text is not overlaid. Returns {}
    when `parse_frontmatter_map` cannot attribute the text to any key at all
    (structurally unparseable); a key simply absent from the frontmatter is
    just absent from the result, not an error.
    """
    fm_map = parse_frontmatter_map(raw)
    if fm_map is None:
        return {}
    fields: dict = {}
    if "id" in fm_map:
        candidate = _strip_quotes(_strip_inline_comment(fm_map["id"]).strip())
        if candidate:
            fields["id"] = candidate
    if "created" in fm_map:
        candidate = _strip_quotes(_strip_inline_comment(fm_map["created"]).strip())
        if candidate:
            fields["created"] = candidate
    if "blocks" in fm_map:
        fields["blocks"] = _parse_blocks_field(_strip_inline_comment(fm_map["blocks"]))
    for key in _FLAG_KEYS:
        if key in fm_map:
            candidate = _strip_quotes(_strip_inline_comment(fm_map[key]).strip())
            if candidate:
                fields[key] = candidate
    for key in _LIST_KEYS:
        if key in fm_map:
            fields[key] = _parse_blocks_field(_strip_inline_comment(fm_map[key]))
    return fields


# A `key: value` line at the left margin, a complete quoted string, and the rest
# of a quoted string up to the quote that closes it.
_KEY_LINE_RE = re.compile(r"[^ \t#\r\n-][^:\r\n]*:(?P<value>[^\r\n]*)")
_QUOTED_RE = re.compile(r"""\"(?:\\.|[^"\\])*\"|'(?:''|[^'])*'(?!')""")
_QUOTE_END_RES = {'"': re.compile(r'(?:\\.|[^"\\])*"'), "'": re.compile(r"(?:''|[^'])*'(?!')")}
# The `|` or `>` line that opens a block value.
_BLOCK_HEADER_RE = re.compile(r"[|>][0-9+-]*[ \t]*(?:#[^\r\n]*)?(?:\r?\n|\Z)")


def strip_comment_lines(raw: str) -> str:
    """`raw` without its whole-line comments, for a text-level read.

    The text-level map appends any line that is not a key to the key above it,
    and cannot start on one, so comment lines go first. An indented `#` line
    under a `|` or `>` value, or a `#` line inside an open quote, is that
    value's text and stays.
    """
    kept = []
    quote = ""  # the quote a value opened and has not closed
    block = False  # the lines belong to a `|` or `>` value
    awaiting = False  # a key line gave no value, so the next line starts it
    for line in raw.split("\n"):
        if quote:
            if _QUOTE_END_RES[quote].match(line):
                quote = ""
        else:
            key = _KEY_LINE_RE.match(line)
            text = key.group("value").strip() if key else line.strip()
            if key:
                block = text.startswith(("|", ">"))
            elif text.startswith("#") and not (block and line.startswith((" ", "\t"))):
                continue
            if (key or awaiting) and text.startswith(("'", '"')) and not _QUOTED_RE.match(text):
                quote = text[0]
            awaiting = bool(key) and not text
        kept.append(line)
    return "\n".join(kept)

# Keys whose value is one word or one date, so ` #` in it starts a comment. A
# title or a line of evidence can hold ` #` as text, so those keep it.
_COMMENT_STRIPPED_KEYS: tuple[str, ...] = (
    "status", "priority", "abbrev", "created", "closed", "route_hint", "route_dated",
)


def text_level_value(key: str, value: str) -> str:
    """One text-level value, as close to what YAML would load as text can be.

    A list or a mapping under its key comes back as written.
    """
    header = _BLOCK_HEADER_RE.match(value)
    if header:
        lines = [line.strip() for line in value[header.end():].split("\n")]
        return ("\n" if value.startswith("|") else " ").join(lines).strip()
    first = value.split("\n", 1)[0].strip()
    if "\n" in value and first and not first.startswith(("[", "{")):
        # The author wrapped one value over several lines.
        value = " ".join(part.strip() for part in value.split("\n") if part.strip())
    quoted = _QUOTED_RE.match(value)
    if quoted and value[quoted.end():].lstrip().startswith("#"):
        value = quoted.group(0)  # a comment follows the closing quote
    elif key in _COMMENT_STRIPPED_KEYS:
        value = _strip_inline_comment(value).strip()
        if value.startswith("#"):
            return ""  # the whole value is a comment, as in `status: # later`
    return _strip_quotes(value)


# Whatever `yaml.safe_load` raises, the block does not load. A date that does
# not exist raises ValueError, and a value that does not fit an explicit tag,
# such as `!!bool maybe`, raises KeyError or AttributeError. No narrower tuple
# keeps one odd item from ending a whole run.
_YAML_LOAD_ERRORS: tuple = (Exception,)

# The advice beside a load error. Quoting alone would keep a date that does not exist.
FRONTMATTER_FIX_ADVICE = 'correct that line, and quote a value that holds ": "'


def _name_failing_line(raw: str, failure: Exception) -> str:
    """Name the top-level line of `raw` that fails on its own the way the whole
    block did, for an error that carries no position."""
    # The loader saw the block without its opening `---`, so its first line is line 2.
    for number, line in enumerate(raw.split("\n"), start=2):
        if line[:1].strip() and ":" in line:
            try:
                yaml.safe_load(line)
            except _YAML_LOAD_ERRORS as exc:
                # The first line of a value that wraps fails too, in its own way.
                if type(exc) is type(failure) and str(exc) == str(failure):
                    return f" in `{line.split(':', 1)[0]}:` at line {number}"
    return ""


def _describe_yaml_error(exc: Exception, raw: str) -> str:
    """One line for a YAML load failure, with the item file's line."""
    problem = getattr(exc, "problem", None)
    mark = getattr(exc, "problem_mark", None)
    if problem and mark is not None:
        # The loader counts lines from 0, without the opening `---`.
        where = f"{problem} at line {mark.line + 2}, column {mark.column + 1}"
        context = getattr(exc, "context", None) or ""
        start = getattr(exc, "context_mark", None)
        # An unclosed quote or bracket is reported where the parser gave up.
        if start is not None and start.line != mark.line and ("quoted" in context or "flow" in context):
            where += f", in the value that opens at line {start.line + 2}"
        return where
    text = " ".join(str(exc).split())
    if not isinstance(exc, (yaml.YAMLError, ValueError)):
        text = f"{type(exc).__name__}: {text}"
    return text + _name_failing_line(raw, exc)


def frontmatter_yaml_error(raw: str) -> "str | None":
    """Name why the frontmatter text `raw` does not load as YAML, in one line.

    None on a clean load, and None without PyYAML, because nothing can check
    the block then.
    """
    if not HAS_YAML:
        return None
    try:
        yaml.safe_load(raw)
    except _YAML_LOAD_ERRORS as exc:
        return _describe_yaml_error(exc, raw)
    return None


def unreadable_reason(filepath: Path) -> str:
    """Why `read_item_frontmatter` returns no body for `filepath`."""
    if not filepath.exists():
        return f"{filepath.name} does not exist"
    try:
        content = filepath.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return f"{filepath.name} is not valid UTF-8"
    parts = split_frontmatter_block(content)
    if parts is None:
        return f"{filepath.name} has no readable frontmatter block"
    error = frontmatter_yaml_error(parts[0])
    if error:
        return (
            f"{filepath.name} has frontmatter that is not valid YAML ({error}) "
            "and that cannot be read at text level"
        )
    return f"{filepath.name} has a frontmatter block that is not a set of `key: value` lines"


def read_item_frontmatter(filepath: Path) -> dict:
    """Read YAML frontmatter from an item file. Returns dict or empty dict.

    The split is the shared `frontmatter_parser` primitive; only the file I/O
    and the typed-value parse are this function's own. A missing file, no
    frontmatter block and an unterminated one are reported as an empty dict,
    and so is a block that is not a mapping. A file that is not UTF-8 raises
    `UnicodeDecodeError`: a caller that decides something from the item must
    not read it as an item with no data.

    A block that YAML cannot load, such as one with an unquoted `title:` that
    holds `: `, is read at the text level instead. Each value is the authored
    text without its quotes, a one-word value also loses its comment, the body
    and the line count ride along, and `_frontmatter_error` names the YAML
    error. When no text-level map can be built either, the result is an empty
    dict.

    `id`, `created`, `blocks`, `refined`, `needs_plan` and `placement_approved`
    are overlaid from `_text_level_scoring_fields` after the YAML load (or read
    directly from it when no YAML is available). `yaml.safe_load` mistypes the
    first three, and the last three must survive the no-YAML fallback — see
    `_text_level_scoring_fields`'s docstring. The overlay costs no second file
    read: `raw` is the same frontmatter text already split out below.

    The item body is retained from this same read and returned under `_body`
    — the whole file is already loaded here and the body was previously
    thrown away. `_line_count` (the whole file's newline count, `wc -l`
    semantics) rides along for the same reason. `--route` consumes both;
    nothing else does.
    """
    if not filepath.exists():
        return {}
    content = filepath.read_text(encoding="utf-8")
    parts = split_frontmatter_block(content)
    if parts is None:
        return {}
    raw, body = parts
    text_level = strip_comment_lines(raw)
    fm: Any

    if HAS_YAML:
        try:
            fm = yaml.safe_load(raw) or {}
        except _YAML_LOAD_ERRORS as exc:
            fm_map = parse_frontmatter_map(text_level)
            if fm_map is None:
                return {}
            fm = {key: text_level_value(key, value) for key, value in fm_map.items()}
            fm["_frontmatter_error"] = _describe_yaml_error(exc, raw)
        if not isinstance(fm, dict):
            # A frontmatter block that is a bare scalar or a list (e.g. a
            # stray "- one\n- two") parses without error but isn't a
            # mapping -- `.update()` on it would raise AttributeError and
            # abort the whole scoring run for one malformed file, against
            # this function's own "reported the same way, as an empty
            # dict" contract.
            return {}
        overlay = _text_level_scoring_fields(text_level)
        if "_frontmatter_error" not in fm:
            for key in _FLAG_KEYS + _LIST_KEYS:
                if key in fm:
                    # PyYAML already typed it (`yes` and `on` are True, a list
                    # is a list); the raw text must not replace that typed
                    # value. After a failed load nothing is typed, so the
                    # overlay replaces the raw text and drops its comment.
                    overlay.pop(key, None)
        fm.update(overlay)
    else:
        # The fallback reads the scoring keys `created`/`blocks` and the route
        # keys `refined`/`needs_plan` — never `id`, which nothing in this
        # no-YAML path has ever read.
        fm = {
            key: value
            for key, value in _text_level_scoring_fields(text_level).items()
            if key != "id"
        }

    fm["_body"] = body
    fm["_line_count"] = content.count("\n")
    return fm
