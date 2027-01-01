#!/usr/bin/env python3
"""Lint Consolidated Context Parts against their template.

A part is the file in which a Discovery plan hands one sprint, or one set of
shared decisions, to a later plan. ``templates/consolidated-context-part.md``
fixes its shape. This script opens files for reading only.

Each finding has one of eight classes:

  header      a header line of the part or of a work item, and the item ids
  section     a missing, empty, repeated or unnamed section, an empty cell, template text left in place,
              and a comment that may hide live text
  item-shape  what a work item needs to run as one task
  sessions    the Sessions table against the work items
  source      a citation, and the task output that it names
  size        a part over the one-read limit
  questions   an open question at stage ``ratified``
  coverage    a section of a task output that no part names, a task output that leaves
              a code fence open, and a task output or a part in the wrong folder, with
              ``--meta-dir`` only

``--stage`` says how far the part is written. ``facts`` skips the Sessions
section, the item header lines other than Source, Resolution, Files Touched and
Verification. ``design`` checks everything, and prints an open question as an
OPEN line. ``ratified``, the default, reports an open question as a finding.

A citation is checked against the task outputs when the part sits in
``Meta-{Abbrev}/Outputs/``. For a part elsewhere a NOTE line says that it was not.

``--meta-dir`` checks every part of one ``Meta-{Abbrev}`` folder. It also proves
that each H2 section of each task output has a home: a work item Source line, a
Decisions row or a Deferred row that names it. The section list comes from the
task outputs on disk, so a part cannot pass by leaving a section out. The
roll-up then names each path that the work items touch, once.

Command line: ``lint_context_part.py [--stage STAGE] [--config FILE] PART...``
or: ``lint_context_part.py [--stage STAGE] [--config FILE] --meta-dir DIR``

  ERROR {file}:{line} {class}: {message}
  OPEN {file}:{line} {text}
  NOTE {text}
  ROLLUP {path} | {roles} | {part and item ids}       with --meta-dir only
  rollup: {n} paths                                   with --meta-dir only
  coverage: {n} of {n} sections have a home; ...      with --meta-dir only
  context parts: checked {n} parts, {n} work items, stage {stage}; ...

It exits 0 with no finding, 1 with one, 2 when an input cannot be read, and 3 on
an internal error. An unreadable input gives 2 also when another part has a finding,
and so does a Meta folder with no part or no task output.
"""

import argparse
import os.path
import posixpath
import re
import sys
import traceback
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from glob import escape as glob_escape
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from config_loader import load_config
from item_shape import compute_item_shape, fence_flags_any_indent, question_blocks
from markdown_parser import split_row_cells_code_aware
from measure_files import measure_file
from plan_copies import double_at
from scoped_rules import (
    _BARE_NAME_SUFFIXES,
    ROLES,
    THEMATIC_BREAK_RE,
    _normalize_path,
    _table_destinations,
    fence_flags,
    fence_left_open,
)
from score_backlog import ROUTE_B_MAX_STEPS

PART_TEMPLATE = Path(__file__).resolve().parent.parent / "templates" / "consolidated-context-part.md"

STAGES = ("facts", "design", "ratified")
MODES = ("DIRECT", "DELEGATED")

# The H2 sections of each kind, and the ones that a stage or a kind may leave out.
SPRINT_SECTIONS = ("What This Enables", "Sessions", "Work Items", "Decisions", "Open Questions", "Deferred and Out of Scope")
REFERENCE_SECTIONS = ("What This Enables", "Decisions", "Conventions", "Open Questions", "Deferred and Out of Scope")
OPTIONAL_SECTION = "Conventions"
SPRINT_ONLY_SECTIONS = ("Sessions", "Work Items")

# What the second pass writes. Stage `facts` skips these sections whole.
PART_DESIGN_SECTIONS = ("Sessions",)
ITEM_DESIGN_SECTIONS = ("Resolution", "Files Touched", "Verification")
ITEM_SECTIONS = ("Summary", "Problem", "Resolution", "Files Touched", "Verification", "Acceptance Criteria")

SESSION_COLUMNS = ("#", "Name", "Objective", "Mode", "Work Items")
DECISION_COLUMNS = ("ID", "Decision", "Rationale", "Source")
DEFERRED_COLUMNS = ("Source", "Finding", "Target", "Reason")
FILES_COLUMNS = ("Path", "Role", "Size")

_HEADING_RE = re.compile(r" {0,3}(#{1,6})(?:[ \t]+([^\r\n]*?))?[ \t]*")
# The underlined form of an H2 heading: a paragraph that starts at column 0, and dashes under it.
_UNDERLINE_RE = re.compile(r" {0,3}-+[ \t]*")
_PARAGRAPH_END_RE = re.compile(r" {0,3}(?:-+[ \t]*$|=+[ \t]*$|#{1,6}(?:\s|$)|`{3}|~{3}|([*_])(?:[ \t]*\1){2,}[ \t]*$)")
_BLOCK_IN_PARAGRAPH_RE = re.compile(r"\s*(?:[-*+]\s|1[.)]\s|[>|]|<[!/A-Za-z])")
_OTHER_BLOCK_RE = re.compile(r"\s|[0-9]+[.)]\s|" + _BLOCK_IN_PARAGRAPH_RE.pattern)
_HEADER_LINE_RE = re.compile(r"\*\*([^*:]+):\*\*[ \t]*([^\r\n]*?)[ \t]*")
_TITLE_RE = re.compile(r"\S+ Consolidated Context Part ([0-9]+[a-z]?):(?: (\S[^\r\n]*))?")
_PART_FILE_RE = re.compile(r".+-Consolidated-Context-Part-([0-9]+[a-z]?)-.+\.md")
_ITEM_ID_RE = re.compile(r"W[0-9]{2}")
_ITEM_TITLE_RE = re.compile(r"(W[0-9]{2}):(?: (\S[^\r\n]*))?")
_QUESTION_TITLE_RE = re.compile(r"Q[0-9]+\.\s+\S")  # the block form of the template, `### Q1. text`
_SEPARATOR_CELL_RE = re.compile(r":?-+:?")
# Wider than the step pattern of the shape predicate, so a `3)` line is seen as a lost step.
_STEP_RE = re.compile(r"([0-9]+)[.)]\s")
_INDENTED_STEP_RE = re.compile(r"[ \t]+([0-9]+)[.)]\s")
_CHECKLIST_RE = re.compile(r"\s*[-*+] \[[ xX]\] +\S")
_CHECKLIST_MARK_RE = re.compile(r"\s*[-*+] \[[ xX]?\](?=\s|$)")
_LIST_MARK_RE = re.compile(r"\s*(?:[-*+]|[0-9]+[.)])\s+(?!\[)")
_PLACEHOLDER_RE = re.compile(r"\{[^{}\n]*\}")
_CODE_SPAN_RE = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")
# What stands before the text of a line: a heading or list mark, a header label, a work item id.
_LINE_MARK_RE = re.compile(
    r"\s*(?:#{2,6}\s+|[-*+]\s+(?:\[[ xX]\]\s+)?|[0-9]+[.)]\s+|\*\*[^*:]+:\*\*\s*)?(?:W[0-9]{2}:\s+)?"
)
# The first line of a comment whose end is mistyped, such as `checked ->`.
_MISTYPED_END_RE = re.compile(r"[^\s-].*(?:--|[-\u2013\u2014]\s*!?\s*>)\s*$")
# A line that a reader of a part would use: a table row, a list line, a heading or a header line.
_LIVE_LINE_RE = re.compile(r"\s*(?![-*\s]+$)(?:\||[-*+]\s|[0-9]+[.)]\s|#{1,6}(?:\s|$)|\*\*[^*:]+:\*\*)")
_FENCE_LINE_RE = re.compile(r"([ \t]*)(`{3,}|~{3,})(.*)")
_CLOSING_FENCE_RE = re.compile(r"\s*(?:`{3,}|~{3,})\s*")
# What a writer leaves in a section or a cell to fill it later.
_UNWRITTEN_RE = re.compile(r"(?:TBD|TODO)[.:]?|\.{3}|\u2026|\?+", re.IGNORECASE)
# Wide on purpose: `dir/name`, `name.ext` or `.name`, so a step that names a file never fails.
_PATH_LIKE_RE = re.compile(r"[\w.-]+[/\\][\w.-]+|[\w-]*\.[A-Za-z]\w*")
# What a Files Touched cell and a step name. A cell is one code span, or one bare word.
_ONE_SPAN_RE = re.compile(r"(`+)([^`]+)\1")
# A link, or bold text. The `**/` of a glob opens no bold text.
_LINK_RE = re.compile(r"!?\[[^\]]*\]\([^)]*\)|\*\*[^*/][^*]*\*\*")
# What makes a Path cell a pattern: `_row_forms` reads each of these marks.
_PATTERN_MARK_RE = re.compile(r"[{[*?]")
_LINE_SUFFIX_RE = re.compile(r":L?[0-9][0-9,:L-]*$|#.*$")
# A file extension, and then a comma or a space: a second path follows.
_SECOND_PATH_RE = re.compile(r"\.[A-Za-z]\w*(?:\s*[,;]|\s)|[,;]\s")
# A code span or a bare word that opens a step, and the text after it.
_STEP_OPENER_RE = re.compile(r"[0-9]+[.)]\s+\**(?:(`+)([^`]+)\1|([^\s`*]+))\**(.*)", re.DOTALL)
_STEP_WORD_RE = re.compile(r"[^\s`*\"'()<>,;]+")
_EXTENSION_RE = re.compile(r"\w\.[A-Za-z][A-Za-z0-9]*$")
# `:12`, `::name` and `#anchor` behind the path of a step. The colon of `C:/` stays.
_STEP_SUFFIX_RE = re.compile(r":(?![/\\]).*|#.*", re.DOTALL)
# The word expect in any form. A flag, a file name and `unexpected` are no such word.
_EXPECT_WORD_RE = re.compile(r"(?<![\w./\\{-])expect[a-z]*(?:\s+(?:output|results?))?(?![\w/\\-]|\.\w)", re.IGNORECASE)
_USER_RUN_RE = re.compile(r"\s*user-run:(.*)", re.IGNORECASE)
# A quoted string of a command, or the mark that opens a comment. `->` stands before a stated result too.
_COMMENT_SCAN_RE = re.compile(
    r"""(?<![^\s=(,\[{:])(['"])(?:\\.|(?!\1).)*\1(?=[\s;|&),\]}:]|$)"""
    r"""|(?<!\S)(?P<mark>#+|//+|/\*+|(?:--|;+|%+|::|REM|<!--|->|=>|\u2192)(?=\s|$))"""
)
_FILE_NAME = r"[^\s/\\`,:]+\.md"
_CITATION_RE = re.compile(rf"`({_FILE_NAME}) :: ([^\s`](?:[^`]*[^\s`])?)`")
_USER_DECISION_RE = re.compile(r"user, ([0-9]{4}-[0-9]{2}-[0-9]{2})")


def _comma_list(entry: str) -> str:
    return rf"{entry}(?:\s*,\s*{entry})*"


# label -> (pattern of a valid value, the words that describe it)
PART_HEADER = {
    "Scope": (re.compile(r"sprint|reference"), "`sprint` or `reference`"),
    "Sprint": (re.compile(r"\S[^\r\n]*"), "a sprint name"),
    "Purpose": (re.compile(r"\S[^\r\n]*"), "some text"),
    "Depends On Parts": (
        re.compile(rf"none|{_comma_list('[0-9]+[a-z]?')}"), "`none`, or part numbers with commas between them",
    ),
    "Sources": (re.compile(_comma_list(f"`{_FILE_NAME}`")), "code spans with commas between them, each one a file name"),
}
_ESTIMATE = (re.compile(r"[0-9]+(?:\.[0-9]+)?K"), "a number and the letter K")
ITEM_HEADER = {
    "Agent": (re.compile(r"Opus|Sonnet|Haiku"), "`Opus`, `Sonnet` or `Haiku`"),
    "Session": (re.compile(r"[0-9]{2}"), "two digits"),
    "Depends On": (
        re.compile(rf"none|{_comma_list(_ITEM_ID_RE.pattern)}"), "`none`, or work item ids with commas between them",
    ),
    "Output Estimate": _ESTIMATE,
    "Working Estimate": _ESTIMATE,
}
SOURCE_LABEL = "Source"


# --- The parsed part ---------------------------------------------------------


class Section(NamedTuple):
    """The text under one heading. `line` is the heading's line, and 0 for the whole file."""

    name: str
    text: str
    line: int


class HeaderLine(NamedTuple):
    label: str
    value: str
    line: int


class Question(NamedTuple):
    text: str
    line: int


class TableRow(dict):
    """Column name to cell. `line` is the row's line and `width` its number of cells."""

    def __init__(self, columns: list[str], cells: list[str], line: int):
        super().__init__(zip(columns, cells + [""] * len(columns)))
        self.line = line
        self.width = len(cells)


@dataclass
class Table:
    """Every table row of one section. `line` is the header row's line, 0 with no table."""

    columns: list[str] = field(default_factory=list)
    rows: list[TableRow] = field(default_factory=list)
    line: int = 0
    has_separator: bool = False
    unopened_rows: list[int] = field(default_factory=list)  # lines of rows with no opening pipe


@dataclass
class WorkItem:
    """One `### W01: title` block. `id` is empty when the heading has another form."""

    id: str
    title: str
    line: int
    text: str
    headers: dict[str, str]
    header_lines: list[HeaderLine]
    stray_lines: list[int]
    sources: list[HeaderLine]
    sections: dict[str, Section]
    all_sections: list[Section]


@dataclass
class ContextPart:
    """A parsed part. `kind` is empty when the Scope value is no valid kind."""

    kind: str
    title: str
    title_line: int
    text: str
    headers: dict[str, str]
    header_lines: list[HeaderLine]
    stray_lines: list[int]
    sections: dict[str, Section]
    all_sections: list[Section]
    tables: dict[str, Table]
    sessions: list[TableRow]
    items: list[WorkItem]
    decisions: list[TableRow]
    questions: list[Question]
    deferred: list[TableRow]
    doubtful_comments: list[int]


def _numbered_lines(section: Section) -> Iterator[tuple[int, str, bool]]:
    """(line number, text, fenced) of each line of a section."""
    flags = fence_flags_any_indent(section.text)
    for offset, line in enumerate(section.text.split("\n")):
        yield section.line + 1 + offset, line, flags[offset]


def _headings(section: Section, level: int) -> list[tuple[int, str]]:
    """(line number, heading text) of each unfenced heading of one level."""
    found = []
    for number, line, fenced in _numbered_lines(section):
        match = None if fenced else _HEADING_RE.fullmatch(line)
        if match and len(match.group(1)) == level:
            found.append((number, match.group(2) or ""))
    return found


def _without_comments(text: str) -> tuple[str, list[int]]:
    """`text` with each HTML comment cut down to its line breaks, and the line of each doubtful comment.

    A mark in a code span or a fence is text, and so is one with no end. A comment that opens
    its line may run over blank lines, and any other one ends in its own paragraph. One of
    several lines is doubtful when it hides a second mark, when its own end looks mistyped and it
    hides a live line, or when its first line ends in a mistyped end and text follows its `-->`.
    """
    fenced, at, doubtful = fence_flags_any_indent(text), 0, []
    while (at := text.find("<!--", at)) >= 0:
        start, end = text.rfind("\n", 0, at) + 1, text.find("-->", at + 2)
        broken = text[start:at].strip() and re.search(r"\n[ \t]*\n", text[at:max(end, at)])
        spans = _CODE_SPAN_RE.finditer(text[start:].split("\n", 1)[0])
        if end < 0 or broken or fenced[text.count("\n", 0, at)] or any(m.start() < at - start < m.end() for m in spans):
            at += 4
        else:
            first, *more = text[at + 4:end].split("\n")
            nested = "<!--" in _CODE_SPAN_RE.sub("", text[at + 4:end])
            # An end inside a sentence may be an arrow of live text, and the comment then has no end of its own.
            after = text[end + 3:].split("\n", 1)[0].strip()
            arrow = more and more[-1].strip() and after
            mistyped = _MISTYPED_END_RE.search(first)
            live = any(_LIVE_LINE_RE.match(line) for line in more)
            in_sentence = mistyped and re.sub(r"<!--.*?(?:-->|$)", "", after).strip()
            if more and (nested or live and (arrow or mistyped) or in_sentence):
                doubtful.append(text.count("\n", 0, at) + 1)
            text = text[:at] + "\n" * len(more) + text[end + 3:]
            fenced = fence_flags_any_indent(text)
    return text, doubtful


def _content(section: Section) -> list[tuple[int, str]]:
    """(line number, stripped text) of each line that is neither blank nor a thematic break."""
    lines = ((number, line.strip()) for number, line, _ in _numbered_lines(section))
    return [(number, line) for number, line in lines if line and not THEMATIC_BREAK_RE.match(line)]


def _subsections(section: Section, level: int) -> tuple[Section, list[Section]]:
    """The text above the first heading of `level`, and one Section for each such heading."""
    lines = section.text.split("\n")
    heads = _headings(section, level)
    # A heading at line n is lines[n - section.line - 1], so its text starts one entry later.
    starts = [number - section.line for number, _ in heads]
    ends = [start - 1 for start in starts[1:]] + [len(lines)]
    above = lines[:starts[0] - 1] if starts else lines
    below = [Section(name, "\n".join(lines[i:j]), number) for (number, name), i, j in zip(heads, starts, ends)]
    return section._replace(text="\n".join(above)), below


def _first_by_name(sections: list[Section]) -> dict[str, Section]:
    return {section.name: section for section in reversed(sections)}


def _read_header(area: Section, title_line: int = 0) -> tuple[list[HeaderLine], list[int]]:
    """The `**Label:** value` lines of a header area, and the line of every other text line."""
    found, stray = [], []
    for number, line in _content(area):
        match = _HEADER_LINE_RE.fullmatch(line)
        if match:
            found.append(HeaderLine(match.group(1), match.group(2), number))
        elif number != title_line:
            stray.append(number)
    return found, stray


def _header_values(lines: list[HeaderLine]) -> dict[str, str]:
    return {line.label: line.value for line in reversed(lines)}


def _read_table(section: Section | None) -> Table:
    """The table rows of a section, read as one table whatever stands between them.

    A second table is read as rows of the first one, so its header row fails the
    checks instead of hiding the rows under it. A line with no opening pipe is a row only
    where no blank line parts it from a row above: any other one may be a sentence.
    """
    table = Table()
    if section is None:
        return table
    pipe_lines, in_table = [], False
    for number, line, fenced in _numbered_lines(section):
        in_table = in_table and not fenced and bool(line.strip())
        if fenced:
            continue
        cells = split_row_cells_code_aware(line)
        if line.strip().startswith("|"):
            pipe_lines.append((number, cells))
            in_table = True
        elif in_table and len(cells) > 1:
            table.unopened_rows.append(number)
    if not pipe_lines:
        return table
    table.line, table.columns = pipe_lines[0]
    rows = pipe_lines[1:]
    # Only the second row can be the separator: a later row of dashes is a row with no text.
    if rows and all(_SEPARATOR_CELL_RE.fullmatch(cell) for cell in rows[0][1]):
        table.has_separator = True
        rows = rows[1:]
    table.rows = [TableRow(table.columns, cells, number) for number, cells in rows]
    return table


def _read_questions(section: Section | None) -> list[Question]:
    """The open questions: each `### Q` block, and one for any other text above the first block.

    The whole section is read. `open_questions_state` of the shape predicate stops at a
    thematic break and at a first line `None.`, so a question below either would be lost.
    """
    if section is None:
        return []
    lines, _, blocks = question_blocks(section.text)
    first_block = blocks[0][0] if blocks else len(lines)
    above = section._replace(text="\n".join(lines[:first_block]))
    other = [Question(text, number) for number, text in _content(above) if text != "None."]
    return other[:1] + [
        Question(lines[start].lstrip("# ").rstrip(), section.line + 1 + start) for start, _ in blocks
    ]


def _parse_item(block: Section) -> WorkItem:
    area, sections = _subsections(block, 4)
    header_lines, stray = _read_header(area)
    named = _first_by_name(sections)
    match = _ITEM_TITLE_RE.fullmatch(block.name)
    return WorkItem(
        id=match.group(1) if match else "",
        title=match.group(2) or "" if match else block.name,
        line=block.line,
        text=block.text,
        headers=_header_values(header_lines),
        header_lines=header_lines,
        stray_lines=stray,
        sources=[line for line in header_lines if line.label == SOURCE_LABEL],
        sections=named,
        all_sections=sections,
    )


def parse_part(text: str) -> ContextPart:
    """Parse a part. It never raises: a missing piece is an empty field, which a check reports.

    `text` of the result has no comment, and every check reads that text.
    """
    text, doubtful = _without_comments(text.replace("\r\n", "\n"))
    whole = Section("", text, 0)
    title_line, title = next(iter(_headings(whole, 1)), (0, ""))
    area, sections = _subsections(whole, 2)
    header_lines, stray = _read_header(area, title_line)
    headers = _header_values(header_lines)
    named = _first_by_name(sections)
    tables = {
        name: _read_table(named.get(name)) for name in ("Sessions", "Decisions", "Deferred and Out of Scope")
    }
    blocks = _subsections(named["Work Items"], 3)[1] if "Work Items" in named else []
    scope = headers.get("Scope", "")
    return ContextPart(
        kind=scope if scope in ("sprint", "reference") else "",
        title=title,
        title_line=title_line,
        text=text,
        headers=headers,
        header_lines=header_lines,
        stray_lines=stray,
        sections=named,
        all_sections=sections,
        tables=tables,
        sessions=tables["Sessions"].rows,
        items=[_parse_item(block) for block in blocks],
        decisions=tables["Decisions"].rows,
        questions=_read_questions(named.get("Open Questions")),
        deferred=tables["Deferred and Out of Scope"].rows,
        doubtful_comments=doubtful,
    )


# --- The task outputs that a part cites --------------------------------------


class OutputSection(NamedTuple):
    """One H2 section of a task output. `heading` is in citation form."""

    path: Path
    line: int
    heading: str


@dataclass
class TaskOutput:
    """The files of one name under the Meta folder, and their H2 sections."""

    paths: list[Path] = field(default_factory=list)
    sections: list[OutputSection] = field(default_factory=list)
    open_fences: list[Path] = field(default_factory=list)  # the files that leave a code fence open

    @property
    def headings(self) -> set[str]:
        return {section.heading for section in self.sections}


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise OSError(f"{path}: not UTF-8 text: {exc}") from exc


def citation_form(heading: str) -> str:
    """A heading as both sides of a citation are compared: no backtick, single spaces, no closing hashes."""
    plain = " ".join(heading.replace("`", "").split())
    return re.sub(r"(?:^| )#+$", "", plain)


def _quoted_lines(lines: list[str], nested: bool) -> set[int]:
    """Indexes of the lines inside a fence of either mark, at any indent, that closes.

    With `nested`, an opener with a name inside a fence opens a level, as in `fenced_lines`
    of the Markdown parser. Without it, that line is content, as in CommonMark. A fence that
    never closes hides nothing. A fence indented 4 or more spaces closes only on such a line,
    so a stray one does not run into the next code block.
    """
    inside: set[int] = set()
    open_runs: list[str] = []
    start, deep = 0, False
    for index, line in enumerate(lines):
        match = _FENCE_LINE_RE.fullmatch(line)
        if not match:
            continue
        indent, run, name = match.groups()
        line_deep = len(indent.expandtabs(4)) >= 4
        if open_runs and line_deep != deep:
            if line_deep:
                continue
            open_runs = []
        opens = not (run[0] == "`" and "`" in name)
        if not open_runs:
            if opens:
                open_runs, start, deep = [run], index, line_deep
        elif run[0] != open_runs[-1][0] or len(run) < len(open_runs[-1]):
            continue
        elif not name.strip():
            open_runs.pop()
            if not open_runs:
                inside.update(range(start, index + 1))
        elif nested and opens:
            open_runs.append(run)
    return inside


def _underlined_headings(lines: list[str], quoted: set[int]) -> Iterator[tuple[int, str]]:
    """(line number, text) of each H2 heading in the form of a paragraph with a line of dashes under it.

    A comment that opens its line ends at the line that holds `-->`, and other HTML at a blank line.
    A heading inside a comment of several lines counts, as in the `#` form, when a blank line stands above it.
    """
    start = 0
    if lines[0].rstrip() == "---":  # frontmatter
        start = next((i + 1 for i, line in enumerate(lines[1:], 1) if line.rstrip() == "---"), 0)
    paragraph: list[int] = []
    in_block = ""  # the first character of a list item, a quote, a table row or HTML, up to the next blank line
    in_comment = False
    for index, line in enumerate(lines[start:], start):
        opens = line.lstrip().startswith("<!--") and in_block != "<" and index not in quoted
        in_comment = in_comment or opens
        if in_comment and "-->" in line:
            paragraph, in_block, in_comment = [], "", False
        elif opens:
            paragraph, in_block = [], "<"
        elif index in quoted or not line.strip() or _PARAGRAPH_END_RE.match(line):
            if paragraph and index not in quoted and _UNDERLINE_RE.fullmatch(line):
                yield paragraph[0] + 1, " ".join(lines[i].strip() for i in paragraph)
            paragraph, in_block = [], ""
        elif in_block or not paragraph and _OTHER_BLOCK_RE.match(line):
            in_block = in_block or line.strip()[0]
        elif paragraph and _BLOCK_IN_PARAGRAPH_RE.match(line):
            paragraph, in_block = [], line.strip()[0]
        else:
            paragraph.append(index)


def read_h2_headings(text: str) -> list[tuple[int, str]]:
    """(line number, citation form) of each H2 heading of a task output that no fence quotes.

    The two readings of a fence inside a fence disagree on some texts, and neither is right on
    all of them. So a heading is left out only when both quote it. A heading too many is a
    finding that one citation settles, and a heading too few is a section lost without a word.
    """
    lines = text.replace("\r\n", "\n").split("\n")
    quoted = _quoted_lines(lines, nested=True) & _quoted_lines(lines, nested=False)
    matches = ((i + 1, _HEADING_RE.fullmatch(line)) for i, line in enumerate(lines) if i not in quoted)
    found = [(number, m.group(2) or "") for number, m in matches if m and len(m.group(1)) == 2]
    return [(number, citation_form(name)) for number, name in sorted([*found, *_underlined_headings(lines, quoted)])]


def read_task_outputs(meta_dir: Path, abbrev: str) -> dict[str, TaskOutput]:
    """The task outputs of a Meta folder, keyed by file name. Raises OSError on an unreadable one."""
    outputs: dict[str, TaskOutput] = {}
    pattern = f"Sprint-*/Session-*/Outputs/**/{glob_escape(abbrev)}-META-*.md"
    for path in sorted(meta_dir.glob(pattern)):
        output = outputs.setdefault(path.name, TaskOutput())
        output.paths.append(path)
        text = _read_text(path)
        output.sections.extend(OutputSection(path, *found) for found in read_h2_headings(text))
        if fence_left_open(text):
            output.open_fences.append(path)
    return outputs


def count_unread_outputs(meta_dir: Path, outputs: dict[str, TaskOutput]) -> int:
    """How many Markdown files of the session Outputs folders `read_task_outputs` left out."""
    read = {path for output in outputs.values() for path in output.paths}
    found = meta_dir.glob("Sprint-*/Session-*/Outputs/**/*.md")
    return len({path for path in found if path.is_file()} - read)


def _plan_file_re(abbrev: str) -> re.Pattern:
    """The plan's own files that carry the prefix of a task output and stand outside `Outputs/`.

    The records of a review are among them: the release review of the closeout, also after a new
    close moved it aside under its date, and the dated reports of a plan review.
    """
    date = r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[-.][0-9]+)?"
    return re.compile(
        rf"{re.escape(abbrev)}-META-(?:Release-Review(?:\.{date})?|(?:Review|GateLint|Discovery)-{date}"
        r"|Master-Plan|S[0-9]+[a-z]?-(?:Sprint-Plan|Sprint-Signoff"
        r"|[0-9]+[a-z]?-(?:Orchestration|Recovery|[0-9]+[a-z]?-(?:Opus|Sonnet|Haiku)-.+)))(?:-Part-[0-9]+-.+)?\.md"
    )


def find_misplaced_outputs(meta_dir: Path, abbrev: str, outputs: dict[str, TaskOutput]) -> list[Path]:
    """Each file with the name of a task output that `read_task_outputs` does not see."""
    read = {path for output in outputs.values() for path in output.paths}
    plan_file = _plan_file_re(abbrev)
    found = (path for path in meta_dir.glob(f"**/{glob_escape(abbrev)}-META-*.md") if path not in read)
    return sorted(path for path in found if path.is_file() and not plan_file.fullmatch(path.name))


def find_meta_dir(path: Path) -> Path | None:
    """The `Meta-{Abbrev}` folder of a part in its `Outputs` folder, or None for a part elsewhere."""
    outputs_dir = path.resolve().parent
    meta_dir = outputs_dir.parent
    if outputs_dir.name == "Outputs" and re.fullmatch(r"Meta-.+", meta_dir.name):
        return meta_dir
    return None


# --- The checks --------------------------------------------------------------


class Finding(NamedTuple):
    line: int
    kind: str
    message: str


@dataclass
class Run:
    """One part, and what its checks need beside it. `outputs` is None when citations are not checked."""

    path: Path
    part: ContextPart
    stage: str
    project_root: Path
    abbrev: str
    outputs: dict[str, TaskOutput] | None

    @property
    def designed(self) -> bool:
        return self.stage != "facts"

    def skips(self, section: str, design: tuple[str, ...]) -> bool:
        """True for a section of `design`, which the second pass writes, while only the facts are checked."""
        return not self.designed and section in design

    @property
    def is_reference(self) -> bool:
        return self.part.kind == "reference"

    @property
    def items(self) -> list[WorkItem]:
        """The items to check. In a reference part the item itself is the finding."""
        return [] if self.is_reference else self.part.items


def _label(item: WorkItem) -> str:
    return item.id or f"the item `{item.title}`"


def _is_unwritten(text: str) -> bool:
    """True where the text is still to come: it is blank or a word such as `TBD`.

    Every check of a field that a writer fills asks this one question. Bold marks, a code
    span and list marks around the word change nothing, and no line may hold anything else.
    """
    lines = [_LIST_MARK_RE.sub("", line, count=1).strip() for line in text.splitlines()]
    return all(not line or _UNWRITTEN_RE.fullmatch(line.strip("`*_ \t")) for line in lines)


def _check_header_values(headers: list[HeaderLine], rules: dict, line: int, owner: str) -> Iterator[Finding]:
    """One finding for each label of `rules` that is missing, repeated or has an invalid value."""
    for label, (pattern, words) in rules.items():
        found = [header for header in headers if header.label == label]
        if not found:
            yield Finding(line, "header", f"{owner} has no **{label}:** line")
        for header in found[1:]:
            yield Finding(header.line, "header", f"{owner} repeats the **{label}:** line")
        for header in found[:1]:
            if not pattern.fullmatch(header.value):
                yield Finding(header.line, "header", f"**{label}:** reads `{header.value}`; it takes {words}")
            elif _is_unwritten(header.value):
                yield Finding(header.line, "header", f"**{label}:** reads `{header.value}`, so it is not written yet")


def _check_header_area(headers: list[HeaderLine], stray: list[int], known: set, owner: str) -> Iterator[Finding]:
    """A label that the template does not name, and text that is no header line, drop out of every other check."""
    for header in headers:
        if header.label not in known:
            yield Finding(header.line, "header", f"the template names no **{header.label}:** line for {owner}")
    for line in stray:
        yield Finding(line, "header", f"this line stands among the header lines of {owner} and is none")


def check_part_header(run: Run) -> Iterator[Finding]:
    part = run.part
    match = _TITLE_RE.fullmatch(part.title)
    if not match:
        fault = f"reads `{part.title}`; it takes `{{Abbrev}} Consolidated Context Part {{N}}: {{Topic}}`"
        yield Finding(part.title_line or 1, "header", f"the title {fault}")
    elif run.outputs is not None and part.title.split()[0] != run.abbrev:
        named = part.title.split()[0]
        yield Finding(part.title_line, "header", f"the title names {named}, and the folder is Meta-{run.abbrev}")
    if match and _is_unwritten(match.group(2) or ""):
        yield Finding(part.title_line, "header", f"the title names no topic: `{part.title}`")
    if part.all_sections and part.title_line > part.all_sections[0].line:
        yield Finding(part.title_line, "header", "the title stands below the first section")
    rules = dict(PART_HEADER)
    if run.is_reference:
        del rules["Sprint"]
        for header in part.header_lines:
            if header.label == "Sprint":
                yield Finding(header.line, "header", "a reference part has a **Sprint:** line")
    yield from _check_header_values(part.header_lines, rules, part.title_line or 1, "the part")
    yield from _check_header_area(part.header_lines, part.stray_lines, set(PART_HEADER), "the part")


def check_item_ids(run: Run) -> Iterator[Finding]:
    seen = set()
    for item in run.items:
        if not item.id:
            yield Finding(item.line, "header", f"`{item.title}` is no work item heading `W01: title`")
        elif item.id in seen:
            yield Finding(item.line, "header", f"the work item id {item.id} is repeated")
        if item.id and _is_unwritten(item.title):
            yield Finding(item.line, "header", f"the title of {item.id} reads `{item.title}`")
        seen.add(item.id)


def check_item_header(run: Run) -> Iterator[Finding]:
    for item in run.items:
        owner = _label(item)
        if not item.sources:
            yield Finding(item.line, "header", f"{owner} has no **{SOURCE_LABEL}:** line")
        known = {*ITEM_HEADER, SOURCE_LABEL}
        yield from _check_header_area(item.header_lines, item.stray_lines, known, owner)
        if run.designed:
            yield from _check_header_values(item.header_lines, ITEM_HEADER, item.line, owner)
        # Only a citation counts: a Problem may label its evidence with the same word.
        for section in item.all_sections:
            for number, line, fenced in _numbered_lines(section):
                match = None if fenced else _HEADER_LINE_RE.fullmatch(line.strip())
                if match and match.group(1) == SOURCE_LABEL and _CITATION_RE.fullmatch(match.group(2)):
                    yield Finding(number, "header", f"this **{SOURCE_LABEL}:** line stands below a section heading of {owner}")


def _on_circle(name: str, graph: dict[str, set[str]]) -> bool:
    """True when the edges of `graph` lead from `name` back to it over at least one other name."""
    reached: set[str] = set()
    waiting = graph.get(name, set()) - {name}
    while waiting:
        reached |= waiting
        waiting = set().union(*(graph.get(found, set()) for found in waiting)) - reached
    return name in reached


def check_item_dependencies(run: Run) -> Iterator[Finding]:
    if not run.designed:
        return
    ids = {item.id for item in run.items}
    graph = {item.id: set(_ITEM_ID_RE.findall(item.headers.get("Depends On", ""))) for item in run.items}
    for item in run.items:
        header = next((line for line in item.header_lines if line.label == "Depends On"), None)
        if header and item.id and _on_circle(item.id, graph):
            yield Finding(header.line, "header", f"the Depends On line of {item.id} leads back to {item.id}")
        for wanted in _ITEM_ID_RE.findall(header.value) if header else ():
            if wanted == item.id:
                yield Finding(header.line, "header", f"{wanted} depends on itself")
            elif wanted not in ids:
                yield Finding(header.line, "header", f"{_label(item)} depends on {wanted}, which the part lacks")


def _check_section_set(sections: list[Section], allowed: tuple, required: tuple, line: int, owner: str):
    """Missing, empty, repeated and unnamed sections of the part or of one item."""
    named = _first_by_name(sections)
    for name in required:
        if name not in named:
            yield Finding(line, "section", f"{owner} has no {name} section")
    seen = set()
    for section in sections:
        if section.name not in allowed:
            yield Finding(section.line, "section", f"the template names no section `{section.name}` for {owner}")
        elif section.name in seen:
            yield Finding(section.line, "section", f"{owner} repeats the {section.name} section")
        else:
            text = "\n".join(line for _, line in _content(section))
            if not text:
                yield Finding(section.line, "section", f"the {section.name} section of {owner} is empty")
            elif _is_unwritten(text):
                yield Finding(section.line, "section", f"the {section.name} section of {owner} holds only `{text}`")
        seen.add(section.name)


def check_part_sections(run: Run) -> Iterator[Finding]:
    part = run.part
    allowed = REFERENCE_SECTIONS if run.is_reference else SPRINT_SECTIONS
    required = tuple(name for name in allowed if name != OPTIONAL_SECTION and not run.skips(name, PART_DESIGN_SECTIONS))
    sections = part.all_sections
    if run.is_reference:
        for section in sections:
            if section.name in SPRINT_ONLY_SECTIONS:
                yield Finding(section.line, "section", f"a reference part has a {section.name} section")
        for item in part.items:
            yield Finding(item.line, "section", f"a reference part holds the work item `{item.title}`")
        sections = [section for section in sections if section.name not in SPRINT_ONLY_SECTIONS]
        for section in sections:
            if section.name == OPTIONAL_SECTION:
                for block in _subsections(section, 3)[1]:
                    text = "\n".join(line for _, line in _content(block))
                    if _is_unwritten(text) or _is_unwritten(block.name):
                        yield Finding(block.line, "section", f"the convention `{block.name}` is not written yet")
    sections = [section for section in sections if not run.skips(section.name, PART_DESIGN_SECTIONS)]
    yield from _check_section_set(sections, allowed, required, part.title_line or 1, "the part")


def check_stray_headings(run: Run) -> Iterator[Finding]:
    """Headings that stand where no reader looks for them, and a fence or a comment that hides text of the part."""
    part = run.part
    for line in part.doubtful_comments:
        yield Finding(line, "section", "this comment runs over more than one line, and its own end looks mistyped")
    for line, title in _headings(Section("", part.text, 0), 1)[1:]:
        yield Finding(line, "section", f"a second title line `{title}`")
    for section in part.all_sections:
        if run.skips(section.name, PART_DESIGN_SECTIONS):
            continue
        if section.name == "Work Items":
            above, blocks = _subsections(section, 3)
            text = _content(above)
            if text and blocks:
                yield Finding(text[0][0], "section", "text stands above the first work item")
            elif text:
                yield Finding(section.line, "section", "the Work Items section holds no work item")
            continue
        # A convention is free text, so only a section of a work item is out of place there.
        blocks = _subsections(section, 3)[1] if run.is_reference and section.name == OPTIONAL_SECTION else []
        free_from = blocks[0].line if blocks else None
        for line, title in _headings(section, 4):
            if free_from and line > free_from and title not in ITEM_SECTIONS:
                continue
            yield Finding(line, "section", f"the H4 `{title}` stands outside a work item")
        for line, title in _headings(section, 3):
            if _ITEM_TITLE_RE.fullmatch(title):
                yield Finding(line, "section", f"the work item `{title}` stands outside Work Items")
            elif _QUESTION_TITLE_RE.match(title) and section.name != "Open Questions":
                yield Finding(line, "section", f"the question `{title}` stands outside Open Questions")
    if fence_left_open(part.text):
        flags = fence_flags_any_indent(part.text)
        start = len(flags) - next((i for i, fenced in enumerate(reversed(flags)) if not fenced), len(flags))
        yield Finding(start + 1, "section", "a code fence opens and never closes, so the text after it is not read")
    for line in _open_indented_fences(part.text):
        yield Finding(line, "section", "an indented code fence opens and never closes, so the text after it is not read")


def _open_indented_fences(text: str) -> list[int]:
    """The first line of each run of lines that only a fence indented 4 or more spaces hides, with no closing line."""
    lines = text.split("\n")
    deep = [wide and not shared for wide, shared in zip(fence_flags_any_indent(text), fence_flags(text))]
    found, start = [], None
    for index, hidden in enumerate([*deep, False]):
        if hidden and start is None:
            start = index
        elif not hidden and start is not None:
            if index - start < 2 or not _CLOSING_FENCE_RE.fullmatch(lines[index - 1]):
                found.append(start + 1)
            start = None
    return found


@lru_cache(maxsize=1)
def template_placeholders() -> frozenset[str]:
    """Each `{placeholder}` of the part template. The template is their only list."""
    return frozenset(_PLACEHOLDER_RE.findall(_read_text(PART_TEMPLATE)))


@lru_cache(maxsize=1)
def template_code_forms() -> list[str]:
    """A pattern for each placeholder in the code of the two part bodies: alone, and in its place in the span or line."""
    forms: set[str] = set()
    for body in re.findall(r"^`{4}markdown\n(.*?)^`{4}$", _read_text(PART_TEMPLATE), re.DOTALL | re.MULTILINE):
        for _, line, fenced in _numbered_lines(Section("", body, 0)):
            for code in [line.strip()] if fenced else _code_spans(line):
                pieces = [re.escape(piece) for piece in re.split(rf"({_PLACEHOLDER_RE.pattern})", code)]
                for at in range(1, len(pieces), 2):
                    others = [".+?" if i % 2 else piece for i, piece in enumerate(pieces)]
                    forms |= {f"({pieces[at]})", "".join([*others[:at], f"({pieces[at]})", *others[at + 1:]])}
    return sorted(forms)


def _code_spans(text: str) -> list[str]:
    return [match.group(2).strip() for match in _CODE_SPAN_RE.finditer(text)]


def _design_lines(run: Run) -> set[int]:
    """The lines that the second pass writes."""
    sections = [section for section in run.part.all_sections if section.name in PART_DESIGN_SECTIONS]
    lines = set()
    for item in run.items:
        lines |= {header.line for header in item.header_lines if header.label in ITEM_HEADER}
        sections += [section for section in item.all_sections if section.name in ITEM_DESIGN_SECTIONS]
    return lines.union(*(range(section.line, section.line + section.text.count("\n") + 2) for section in sections))


def _template_code(run: Run) -> Iterator[tuple[int, str]]:
    """(line, code) of each place where the template writes code. Code in any other place is a quotation."""
    cells = [(cited.line, cited.value) for cited in _citations(run)]
    cells += [(header.line, header.value) for header in run.part.header_lines if header.label == "Sources"]
    yield from ((number, code) for number, cell in cells for code in _code_spans(cell))
    for item in run.items:
        for number, text, place in _executable_text(item):
            if place == "the Verification fence":
                command, comment = _split_comment(text)
                result = _stated_result(text if _EXPECT_WORD_RE.match(text.strip()) else comment) or ""
                # The template writes its result as `# expect: ...`. Another label and comment mark say the same.
                yield from ((number, code.strip()) for code in (command, comment, f"# expect: {result.strip('`*_ ')}"))
            elif place == "a Files Touched row" or place == "a Resolution step" and _STEP_RE.match(text):
                yield from ((number, code) for code in _code_spans(text)[:1])


def _placeholders_in_prose(line: str) -> list[str]:
    """The placeholders of one line outside its code spans.

    A fact can quote a message such as `Done: {N} files`. So a one-word placeholder counts only
    where no other word stands in its cell or line, and anywhere in the title.
    """
    if re.match(r" {0,3}#\s", line):
        return _PLACEHOLDER_RE.findall(_CODE_SPAN_RE.sub(" ", line))
    texts = split_row_cells_code_aware(line) if line.strip().startswith("|") else [_LINE_MARK_RE.sub("", line, count=1)]
    found = []
    for text in texts:
        plain = _CODE_SPAN_RE.sub(" code ", text)
        # `K` and `K tok` are the units of an estimate and of a Size cell.
        words = re.search(r"[^\W\d_]", re.sub(r"K(?: tok)?\b", "", _PLACEHOLDER_RE.sub("", plain)))
        found += [name for name in _PLACEHOLDER_RE.findall(plain) if " " in name or not words]
    return found


def check_placeholders(run: Run) -> Iterator[Finding]:
    """Template text that the writer left in the part.

    A real path or command can hold braces, and a fact can quote a template. So template text
    in code counts only where the template writes code, and in the form that it writes there.
    """
    skipped = set() if run.designed else _design_lines(run)
    found: dict[int, list[str]] = {}
    for number, line, fenced in _numbered_lines(Section("", run.part.text, 0)):
        if not fenced and "{" in line:
            found[number] = _placeholders_in_prose(line)
    for number, code in _template_code(run):
        matches = (re.fullmatch(form, code) for form in template_code_forms())
        found.setdefault(number, []).extend(match.group(1) for match in matches if match)
    for number, names in found.items():
        left = [name for name in dict.fromkeys(names) if name in template_placeholders()]
        if left and number not in skipped:
            yield Finding(number, "section", f"the template text {', '.join(left)} is not filled in")


def check_item_sections(run: Run) -> Iterator[Finding]:
    required = tuple(name for name in ITEM_SECTIONS if not run.skips(name, ITEM_DESIGN_SECTIONS))
    for item in run.items:
        sections = [section for section in item.all_sections if not run.skips(section.name, ITEM_DESIGN_SECTIONS)]
        yield from _check_section_set(sections, ITEM_SECTIONS, required, item.line, _label(item))


def _check_table_form(table: Table, columns: tuple, kind: str, name: str) -> Iterator[Finding]:
    """The faults that shift or drop a row before its cells are checked."""
    if table.line and tuple(table.columns) != columns:
        yield Finding(table.line, kind, f"the {name} table takes the columns {' | '.join(columns)}")
    elif table.line and not table.has_separator:
        yield Finding(table.line, kind, f"the {name} table has no separator row under its header row")
    for line in table.unopened_rows:
        yield Finding(line, kind, f"this row of the {name} table does not start with a pipe")
    for row in table.rows:
        if row.width != len(columns):
            yield Finding(row.line, kind, f"this {name} row has {row.width} cells, not {len(columns)}")


def _check_filled(table: Table, columns: tuple, kind: str, name: str) -> Iterator[Finding]:
    for row in table.rows:
        for column in columns:
            if column in row and _is_unwritten(row[column]):
                fault = f"a {column} cell that reads `{row[column]}`" if row[column] else f"an empty {column} cell"
                yield Finding(row.line, kind, f"this {name} row has {fault}")


def _fenced_rows(section: Section | None) -> list[int]:
    """The lines of the table rows that stand inside a code fence, where no table reader sees them."""
    lines = _numbered_lines(section) if section else ()
    return [number for number, line, fenced in lines if fenced and line.strip().startswith("|")]


def check_record_tables(run: Run) -> Iterator[Finding]:
    """The Decisions and Deferred tables. Their Source cells belong to `check_sources`."""
    for name, columns in (("Decisions", DECISION_COLUMNS), ("Deferred and Out of Scope", DEFERRED_COLUMNS)):
        section, table = run.part.sections.get(name), run.part.tables[name]
        text = _content(section) if section else []
        if text and not table.rows and [line for _, line in text] != ["None."]:
            yield Finding(section.line, "section", f"the {name} section holds neither a table row nor `None.`")
        if table.rows and "None." in [line for _, line in text]:
            yield Finding(section.line, "section", f"the {name} section holds `None.` and a table row")
        for line in _fenced_rows(section):
            yield Finding(line, "section", f"a row of the {name} table stands inside a code fence")
        yield from _check_table_form(table, columns, "section", name)
        filled = tuple(column for column in columns if column != SOURCE_LABEL)
        yield from _check_filled(table, filled, "section", name)
    seen = set()
    for row in run.part.decisions:
        name = row.get("ID", "")
        if name and name in seen:
            yield Finding(row.line, "section", f"the Decisions ID {name} is repeated")
        seen.add(name)


def promoted_text(item: WorkItem) -> str:
    """The item as a backlog item body: each unfenced H4 heading becomes an H2 heading."""
    lines = item.text.split("\n")
    for number, name in _headings(Section("", item.text, 0), 4):
        lines[number - 1] = f"## {name}"
    return "\n".join(lines)


def check_item_shape(run: Run) -> Iterator[Finding]:
    if not run.designed:
        return
    for item in run.items:
        # Without `refined` the predicate reports nothing missing for any item.
        shape = compute_item_shape({"refined": True, "_body": promoted_text(item)})
        for missing in shape["missing"]:
            yield Finding(item.line, "item-shape", f"{_label(item)} lacks {missing}")
        yield from _check_steps(item, shape["resolution_steps"], run.project_root)
        verification = item.sections.get("Verification")
        if shape["has_verification"] and verification:
            faults = ("holds no command", "states no expected result inside its fence")
            for stated, fault in zip(_read_verification(verification), faults):
                if not stated:
                    yield Finding(verification.line, "item-shape", f"the Verification of {_label(item)} {fault}")


def _fence_contents(section: Section) -> list[list[str]]:
    """The non-blank lines inside each code fence of a section, without the two fence lines."""
    fences: list[list[str]] = []
    mark = ""
    for _, line, fenced in _numbered_lines(section):
        match = _FENCE_LINE_RE.fullmatch(line) if fenced else None
        if not fenced:
            mark = ""
        elif not mark and match:
            mark = match.group(2)
            fences.append([])
        elif match and match.group(2).startswith(mark) and not match.group(3).strip():
            mark = ""
        elif fences and line.strip():
            fences[-1].append(line)
    return fences


def _split_comment(line: str) -> tuple[str, str]:
    """The command and the comment of one line. A mark inside a quoted string opens no comment."""
    for match in _COMMENT_SCAN_RE.finditer(line):
        if match.group("mark"):
            return line[:match.start()], line[match.end():]
    return line, ""


def _stated_result(text: str) -> str | None:
    """The result beside the word expect in `text`: empty when it is still to come, None without the word."""
    word = _EXPECT_WORD_RE.search(text)
    if not word:
        return None
    after = text[word.end():].strip(" \t:*/->=")
    return after or re.sub(r"[\s:*/>=-]+$", "", text[:word.start()]).strip()


def _read_verification(section: Section) -> tuple[bool, bool]:
    """Whether the fences of a Verification hold a command, and whether they state a result."""
    has_command = has_result = False
    for lines in _fence_contents(section):
        waiting = ""  # an empty label such as `# expect:`: the result may stand on a later line
        for line in lines:
            command, comment = _split_comment(line)
            user_run = _USER_RUN_RE.match(comment or line)
            if user_run and not _is_unwritten(user_run.group(1)):
                has_command = has_result = True
                continue
            opens = _EXPECT_WORD_RE.match(line.strip())
            result = _stated_result(line if opens else comment)
            # Below a comment label, a plain line is the result only when a command stands above it.
            if result is None and (waiting == "text" or waiting == "comment" and (has_command or not command.strip())):
                text = (line if command.strip() else comment).strip("`*_ \t")
                if text not in ("", "...", "\u2026"):
                    has_result, waiting = has_result or not _is_unwritten(text), ""
                continue
            if not opens and not _is_unwritten(command):
                has_command = True
            has_result = has_result or bool(result) and not _is_unwritten(result)
            waiting = "" if result != "" else "text" if opens else "comment"
    return has_command, has_result


def _check_steps(item: WorkItem, run_length: int, project_root: Path) -> Iterator[Finding]:
    """The approach and the steps of an item. A step runs to the next numbered line at column 0 or to the section end."""
    resolution = item.sections.get("Resolution")
    if resolution is None:
        return
    owner = _label(item)
    listed = {row.path for row in _file_rows(item, project_root) if row.path}
    above: list[str] = []
    steps: list[tuple[int, int, list[str], list[str]]] = []  # line, number, text, text above a closing paragraph
    nested = closed = False
    for number, line, fenced in _numbered_lines(resolution):
        step = None if fenced else _STEP_RE.match(line)
        indented = None if fenced else _INDENTED_STEP_RE.match(line)
        if step:
            steps.append((number, int(step.group(1)), [line], [line]))
            nested = closed = False
        elif steps:
            text, own = steps[-1][2:]
            plain = line.strip() and not fenced and not _OTHER_BLOCK_RE.match(line) and not _PARAGRAPH_END_RE.match(line)
            closed = closed or bool(plain and not text[-1].strip())
            text.append(line)
            own += [] if closed else [line]
            if indented and not nested and int(indented.group(1)) == steps[-1][1] + 1 != 1:
                yield Finding(number, "item-shape", f"step {indented.group(1)} of {owner} is indented, so it is no step")
            nested = nested or bool(indented)
        elif not THEMATIC_BREAK_RE.match(line):
            above.append(line)
    if run_length > ROUTE_B_MAX_STEPS:
        fault = f"the Resolution of {owner} has {run_length} steps, over the limit of {ROUTE_B_MAX_STEPS}"
        yield Finding(resolution.line, "item-shape", fault)
    if len(steps) != run_length:
        fault = f"{len(steps)} numbered lines, and only {run_length} of them form one run of steps"
        yield Finding(resolution.line, "item-shape", f"the Resolution of {owner} has {fault}")
    elif steps and steps[0][1] != 1:
        yield Finding(steps[0][0], "item-shape", f"the steps of {owner} start at {steps[0][1]}, not at 1")
    if steps and _is_unwritten("\n".join(above)):
        shown = " ".join(" ".join(above).split())
        fault = f"the approach of {owner} reads `{shown}`" if shown else f"the Resolution of {owner} states no approach"
        yield Finding(resolution.line, "item-shape", fault)
    for number, count, lines, own in steps:
        text = "\n".join(lines)
        opener, edit, is_file = _step_opener(text)
        if opener and _is_unwritten(edit):
            yield Finding(number, "item-shape", f"step {count} of {owner} states no edit")
        covered = _names_listed_path("\n".join(own), listed, project_root) or _may_be_listed(opener, listed, project_root)
        if is_file and listed and not covered:
            fault = f"opens with {opener}, which its Files Touched table does not list"
            yield Finding(number, "item-shape", f"step {count} of {owner} {fault}")
        if not _PATH_LIKE_RE.search(text) and not _names_listed_path(text, listed, project_root):
            yield Finding(number, "item-shape", f"step {count} of {owner} names no path")


def _names_listed_path(text: str, listed: set[str], project_root: Path) -> bool:
    """True when a step names a path of `listed` in any spelling, a file below a listed folder, or one that a pattern lists."""
    text = text.replace("\\", "/")
    if any(re.search(rf"(?<![\w./-]){re.escape(path)}(?![\w-]|\.\w)", text) for path in listed):
        return True
    words = (_STEP_SUFFIX_RE.sub("", word).rstrip(".") for word in _STEP_WORD_RE.findall(text))
    named = {_plain_path(word, project_root)[0] for word in words} - {None}
    return any(path.startswith(f"{row}/") or _row_lists(row, path) for path in named for row in listed)


def _may_be_listed(name: str, listed: set[str], project_root: Path) -> bool:
    """True for a short name of a listed path, an absolute path that ends in one, or a file that a pattern lists.

    Beside a pattern, a name that exists under the project root is a full path and no short name.
    """
    plain = _plain_path(name, project_root)[0] or ""
    name = name.replace("\\", "/").removeprefix("./")
    absolute = re.match(r"/|~|[A-Za-z]:", name)
    short = not absolute and not os.path.exists(project_root / plain)
    return any(
        absolute and name.endswith(f"/{path}")
        or (_row_lists(path, plain, short) if _PATTERN_MARK_RE.search(path) else path.endswith(f"/{name}"))
        for path in listed
    )


def _row_lists(row: str, path: str, short: bool = False) -> bool:
    """True when `path` fits the whole of a Files Touched row, or with `short` also a tail of it.

    A row may name a folder, so it lists each file below what it fits too.
    A tail that starts with `**` fits any folder, so it counts only with a literal segment after it.
    """
    whole, *tails = _row_forms(row)
    fits = [whole, f"{whole}/.+"]
    if short:
        any_folder = "(?:[^/]+/)*"  # what `_row_forms` writes for `**/`
        for tail in tails:  # the list grows by the tail after each leading `**/`
            tails += [tail.removeprefix(any_folder)] if tail.startswith(any_folder) else []
        literal = [tail for tail in tails if re.match(r"(?:\\.|[^\\.*+?|()[\]/])+(?:/|$)", tail)]
        ends = tuple(f"{mark}{tail}" for tail in literal for mark in ("/", ")*"))
        fits += [tail for tail in tails if not tail.startswith((any_folder, ".*")) or tail.endswith(ends)]
    return bool(path) and any(re.fullmatch(form, path) for form in fits)


@lru_cache(maxsize=256)
def _row_forms(row: str) -> tuple[str, ...]:
    """The regular expression of a row, and then one for each tail of it that starts at a path segment.

    `{a,b}` is a list of alternatives. A brace group with no comma, a bracket group and a star
    fit any text inside one segment, `?` fits one character, and `**` fits any number of segments.
    """
    forms, at = [""], 0
    while at < len(row):
        size = _group_size(row, at)
        stars = len(row[at:]) - len(row[at:].lstrip("*"))
        names = _alternatives(row[at + 1:at + size - 1]) if size and row[at] == "{" else []
        tails: list[str] = []
        if len(names) > 1:
            inner = [_row_forms(name) for name in names]
            piece = f"(?:{'|'.join(whole for whole, *_ in inner)})"
            tails = [tail for _, *rest in inner for tail in rest]
        elif stars > 1 and row[at + stars:at + stars + 1] == "/" and row[at - 1:at] in ("", "/"):
            piece, size = "(?:[^/]+/)*", stars + 1
        elif stars > 1:
            piece, size = ".*", stars
        else:
            piece = "[^/]*" if size or stars else "[^/]" if row[at] == "?" else re.escape(row[at])
            tails = [""] if row[at] == "/" else []
        # Two neighbours that fit any text are one, so a long run of groups costs nothing.
        forms = [form if piece == "[^/]*" and form.endswith(piece) else form + piece for form in forms] + tails
        at += size or 1
    return tuple(forms)


def _group_size(row: str, at: int) -> int:
    """The length of the brace or bracket group that opens at `at`, and 0 where none opens or none closes."""
    pair = {"{": "{}", "[": "[]"}.get(row[at])
    depth = 0
    for index in range(at, len(row) if pair else at):
        depth += (row[index] == pair[0]) - (row[index] == pair[1])
        if not depth:
            return index + 1 - at
    return 0


def _alternatives(text: str) -> list[str]:
    """The names of a brace group, parted at each comma that stands in no inner group."""
    names, depth = [""], 0
    for char in text:
        depth += (char in "{[") - (char in "}]")
        if char == "," and not depth:
            names.append("")
        else:
            names[-1] += char
    return [name.strip() for name in names]


def _plain_path(name: str, project_root: Path) -> tuple[str | None, str]:
    """(project path, "") for the name of one file, or (None, what is wrong with it).

    The file need not exist. The path comes back in its shortest spelling, so two spellings of
    one file compare equal. A backslash counts as a slash on every platform, so one part gives
    one result everywhere.
    """
    path = name.strip().replace("\\", "/")
    if path.startswith("~"):
        return None, "is outside the project"
    path = _normalize_path(path, project_root) if path.strip("./") else path
    if path is None:
        return None, "is outside the project"
    path = posixpath.normpath(path)
    if path == ".." or path.startswith("../"):
        return None, "is outside the project"
    return (path, "") if path.strip("/.") else (None, "names no file")


def _read_path_cell(cell: str, project_root: Path) -> tuple[str | None, str]:
    """(project path, "") for a Path cell that is exactly one plain path, or (None, what is wrong with it)."""
    span = _ONE_SPAN_RE.fullmatch(cell)
    text = span.group(2).strip() if span else cell
    if (
        (not span and re.search(r"[\s`]", cell)) or _LINK_RE.search(text) or _LINE_SUFFIX_RE.search(text)
        or _SECOND_PATH_RE.search(_PLACEHOLDER_RE.sub("", text)) or "://" in text
    ):
        return None, "is not one plain path"
    return _plain_path(text, project_root)


class FileRow(NamedTuple):
    """One Files Touched row. `path` is None when the Path cell names no file of the project."""

    line: int
    cell: str
    role: str
    path: str | None
    fault: str


def _file_rows(item: WorkItem, project_root: Path) -> list[FileRow]:
    """The Files Touched rows outside a fence that hold both columns. Every reader of a path starts here."""
    found = []
    for row in _read_table(item.sections.get("Files Touched")).rows:
        if "Path" in row and "Role" in row:
            cell = row["Path"]
            path, fault = (None, "is not written yet") if _is_unwritten(cell) else _read_path_cell(cell, project_root)
            found.append(FileRow(row.line, cell, row["Role"], path, fault))
    return found


def _item_destinations(item: WorkItem, project_root: Path) -> list:
    """The usable Files Touched rows of an item.

    The shared reader drops a repeated path. It gets only the rows that name one file of the
    project and one role, because it would read any other cell as a path or as its first role.
    """
    usable = (row for row in _file_rows(item, project_root) if row.path and row.role in ROLES)
    rows = "\n".join(f"| `{row.path}` | {row.role} |" for row in usable)
    return _table_destinations(f"## Files Touched\n{rows}", project_root)


def _step_opener(text: str) -> tuple[str, str, bool]:
    """(the name that opens a step, the edit after it, whether that name is clearly a file).

    The name is empty for a call, a command line or a URL. A folder, a Git branch, a media type
    and a slash command have one form, so a name is clearly a file only by its extension.
    """
    match = _STEP_OPENER_RE.match(text)
    if not match:
        return "", "", False
    _, span, word, rest = match.groups()
    name = _STEP_SUFFIX_RE.sub("", span or word).rstrip("" if span else ".,;")
    if not name or re.search(r"[\s()<>|$*?{}]|://", name) or name.startswith("-"):
        return "", "", False
    _, slash, last = name.replace("\\", "/").rpartition("/")
    known = "." in last and last.rpartition(".")[2].lower() in _BARE_NAME_SUFFIXES
    is_file = known and bool(span or slash) or bool(slash and _EXTENSION_RE.search(last) and not last.startswith("vnd."))
    return name, rest.lstrip(" \t\n:,.;>-\u2014\u2013"), is_file


def check_files_touched(run: Run) -> Iterator[Finding]:
    if not run.designed:
        return
    for item in run.items:
        section = item.sections.get("Files Touched")
        if section is None or not _content(section):
            continue  # check_item_sections reports a missing and an empty section
        table = _read_table(section)
        yield from _check_table_form(table, FILES_COLUMNS, "item-shape", "Files Touched")
        yield from _check_filled(table, ("Path", "Size"), "item-shape", "Files Touched")
        if not table.rows:
            yield Finding(section.line, "item-shape", f"the Files Touched table of {_label(item)} has no row")
        for row in table.rows:
            size = row.get("Size", "")
            if not _is_unwritten(size) and any(_is_unwritten(piece) for piece in re.findall(r"[^\s/~]+", size)):
                yield Finding(row.line, "item-shape", f"this Files Touched row has a Size cell that reads `{size}`")
        for number in _fenced_rows(section):
            yield Finding(number, "item-shape", f"a Files Touched row of {_label(item)} stands inside a code fence")
        rows = _file_rows(item, run.project_root)
        for row in rows:
            if row.fault and not _is_unwritten(row.cell):
                yield Finding(row.line, "item-shape", f"the Path cell of {_label(item)} {row.fault}: {row.cell}")
        skipped = sum(1 for row in rows if row.path) - len(_item_destinations(item, run.project_root))
        if skipped > 0:
            fault = f"cannot be used: a role other than {', '.join(ROLES)}, or a repeated path"
            shown = f"{skipped} of {len(table.rows)} Files Touched rows of {_label(item)}"
            yield Finding(section.line, "item-shape", f"{shown} {fault}")


def _own_folder_re(abbrev: str) -> re.Pattern:
    """A path under the Meta folder of `abbrev`: its folder name, or the file name of one of its outputs."""
    name = re.escape(abbrev)
    return re.compile(rf"(?<![\w.-])(?:Meta-{name}(?![\w-])|{name}-(?:META|Consolidated-Context-Part)-)")


def _executable_text(item: WorkItem) -> Iterator[tuple[int, str, str]]:
    """(line, text, place) of what a runner of the item opens or runs: paths, steps and commands."""
    files = item.sections.get("Files Touched")
    for row in _read_table(files).rows:
        yield row.line, row.get("Path", ""), "a Files Touched row"
    if "Resolution" in item.sections:
        in_steps = False
        for number, line, fenced in _numbered_lines(item.sections["Resolution"]):
            in_steps = in_steps or bool(_STEP_RE.match(line))
            if in_steps:
                yield number, line, "a fence of a Resolution step" if fenced else "a Resolution step"
    if "Verification" in item.sections:
        for number, line, fenced in _numbered_lines(item.sections["Verification"]):
            if fenced:
                yield number, line, "the Verification fence"


def check_self_contained(run: Run) -> Iterator[Finding]:
    if not run.designed or not run.abbrev:
        return
    own_folder = _own_folder_re(run.abbrev)
    for item in run.items:
        for line, text, place in _executable_text(item):
            if own_folder.search(text):
                fault = f"names a path under Meta-{run.abbrev}: {text.strip()}"
                yield Finding(line, "item-shape", f"{place} of {_label(item)} {fault}")


def check_acceptance_criteria(run: Run) -> Iterator[Finding]:
    for item in run.items:
        section = item.sections.get("Acceptance Criteria")
        if section is None or not _content(section):
            continue  # check_item_sections reports a missing and an empty section
        if not any(_CHECKLIST_RE.match(line) for _, line, fenced in _numbered_lines(section) if not fenced):
            yield Finding(section.line, "item-shape", f"the Acceptance Criteria of {_label(item)} hold no `- [ ]` line")
        for number, line, fenced in _numbered_lines(section):
            mark = None if fenced else _CHECKLIST_MARK_RE.match(line)
            if mark and _is_unwritten(line[mark.end():]):
                yield Finding(number, "item-shape", f"a checklist line of {_label(item)} holds no text")


def _session_items(row: TableRow) -> list[str]:
    return [name.strip() for name in row.get("Work Items", "").split(",") if name.strip()]


def check_session_rows(run: Run) -> Iterator[Finding]:
    if not run.designed or run.is_reference:
        return
    section, table = run.part.sections.get("Sessions"), run.part.tables["Sessions"]
    if section and _content(section) and not table.rows:
        yield Finding(section.line, "sessions", "the Sessions table has no row")
    for line in _fenced_rows(section):
        yield Finding(line, "sessions", "a row of the Sessions table stands inside a code fence")
    yield from _check_table_form(table, SESSION_COLUMNS, "sessions", "Sessions")
    yield from _check_filled(table, ("Name", "Objective"), "sessions", "Sessions")
    ids = {item.id for item in run.items if item.id}
    seen = set()
    for row in table.rows:
        number, mode = row.get("#", ""), row.get("Mode", "")
        if not re.fullmatch(r"[0-9]{2}", number):
            yield Finding(row.line, "sessions", f"the session number reads `{number}`; it takes two digits")
        elif number in seen:
            yield Finding(row.line, "sessions", f"the session number {number} is repeated")
        seen.add(number)
        if mode not in MODES:
            yield Finding(row.line, "sessions", f"the Mode reads `{mode}`; it takes {' or '.join(MODES)}")
        names = _session_items(row)
        if not names:
            yield Finding(row.line, "sessions", f"session {number} has no work item")
        for name in names:
            if name not in ids:
                yield Finding(row.line, "sessions", f"session {number} names {name}, which the part lacks")


def check_session_membership(run: Run) -> Iterator[Finding]:
    """Each item stands in one row, and its Session line names that row."""
    if not run.designed or run.is_reference:
        return
    rows_of: dict[str, list[str]] = {}
    for row in run.part.sessions:
        for name in _session_items(row):
            rows_of.setdefault(name, []).append(row.get("#", ""))
    for item in run.items:
        rows = rows_of.get(item.id, [])
        header = next((line for line in item.header_lines if line.label == "Session"), None)
        if not item.id:
            continue  # check_item_ids reports the heading
        if not rows:
            yield Finding(item.line, "sessions", f"{item.id} stands in no Sessions row")
        elif len(rows) > 1:
            yield Finding(item.line, "sessions", f"{item.id} stands {len(rows)} times in the Sessions table")
        elif header and header.value != rows[0]:
            fault = f"names session `{header.value}`, and its row is session {rows[0]}"
            yield Finding(header.line, "sessions", f"{item.id} {fault}")


def _output_fault(run: Run, name: str) -> str | None:
    """What is wrong with a cited file name, or None. Nothing is known for a part outside a Meta folder."""
    if run.outputs is None:
        return None
    if name not in run.outputs:
        return f"no task output of Meta-{run.abbrev} is named {name}"
    count = len(run.outputs[name].paths)
    return f"{count} task outputs are named {name}" if count > 1 else None


def _citation_fault(run: Run, value: str, *, whole_file: bool = False) -> str | None:
    """What is wrong with one citation, or None. `whole_file` allows `*` as the heading."""
    match = _CITATION_RE.fullmatch(value)
    if not match:
        return f"`{value}` is not one citation, a code span `file.md :: heading`"
    name, heading = match.groups()
    if heading == "*" and not whole_file:
        return f"{name} is cited with `*`, which only a Deferred row takes"
    if run.outputs is None and _is_unwritten(heading):
        return f"{name} is cited with the heading `{heading}`, which is not written yet"
    fault = _output_fault(run, name)
    if fault or run.outputs is None or heading == "*":
        return fault
    if citation_form(heading) not in run.outputs[name].headings:
        return f"{name} has no H2 heading `{heading}`"
    return None


def _is_user_decision(value: str) -> bool:
    match = _USER_DECISION_RE.fullmatch(value)
    try:
        return bool(match and date.fromisoformat(match.group(1)))
    except ValueError:
        return False


class Citation(NamedTuple):
    """One place that names a task output section. A row is complete when its other cells hold text."""

    line: int
    value: str
    whole_file: bool = False
    complete: bool = True


def _citations(run: Run) -> Iterator[Citation]:
    """Every Source line, Decisions row and Deferred row that should cite a task output."""
    for item in run.items:
        for source in item.sources:
            yield Citation(source.line, source.value)
    for row in run.part.decisions:
        if "Source" in row and not _is_user_decision(row["Source"]):
            yield Citation(row.line, row["Source"])
    for row in run.part.deferred:
        if "Source" in row:
            complete = not any(_is_unwritten(row.get(column, "")) for column in DEFERRED_COLUMNS)
            yield Citation(row.line, row["Source"], whole_file=True, complete=complete)


def check_sources(run: Run) -> Iterator[Finding]:
    for cited in _citations(run):
        fault = _citation_fault(run, cited.value, whole_file=cited.whole_file)
        if fault:
            yield Finding(cited.line, "source", fault)
    for header in run.part.header_lines:
        if header.label == "Sources":
            for name in re.findall(rf"`({_FILE_NAME})`", header.value):
                fault = _output_fault(run, name)
                if fault:
                    yield Finding(header.line, "source", f"the Sources line: {fault}")


def check_size(run: Run) -> Iterator[Finding]:
    size = measure_file(str(run.path))
    if size["level"] != "OK":
        yield Finding(1, "size", f"the part reads {size['level']}: {'; '.join(size['gates'])}")


def check_questions(run: Run) -> Iterator[Finding]:
    if run.stage == "ratified":
        for question in run.part.questions:
            yield Finding(question.line, "questions", f"an open question: {question.text}")


CHECKS = (
    check_part_header,
    check_item_ids,
    check_item_header,
    check_item_dependencies,
    check_part_sections,
    check_stray_headings,
    check_placeholders,
    check_item_sections,
    check_record_tables,
    check_item_shape,
    check_files_touched,
    check_self_contained,
    check_acceptance_criteria,
    check_session_rows,
    check_session_membership,
    check_sources,
    check_size,
    check_questions,
)


@dataclass
class PartReport:
    """The findings of one part in line order, beside the parsed part."""

    part: ContextPart
    findings: list[Finding]
    citations_checked: bool


def lint_part(path, stage: str, project_root) -> PartReport:
    """Check one part at one stage. Raises OSError when the part or a task output cannot be read."""
    if stage not in STAGES:
        raise ValueError(f"unknown stage {stage!r}")
    path = Path(path)
    part = parse_part(_read_text(path))
    meta_dir = find_meta_dir(path)
    if meta_dir:
        abbrev = meta_dir.name.removeprefix("Meta-")
        outputs = read_task_outputs(meta_dir, abbrev)
    else:
        abbrev = next(iter(part.title.split()), "")
        outputs = None
    run = Run(path, part, stage, Path(project_root), abbrev, outputs)
    findings = sorted((found for check in CHECKS for found in check(run)), key=lambda found: found.line)
    return PartReport(part, findings, outputs is not None)


# --- The whole Meta folder ---------------------------------------------------


class RollUpEntry(NamedTuple):
    """One path that the work items touch, with its roles and the items that name it."""

    path: str
    roles: tuple[str, ...]
    items: tuple[str, ...]


@dataclass
class FolderReport:
    """What `lint_meta_dir` found. `faults` holds each reason why the run is no verdict."""

    abbrev: str
    parts: list[tuple[Path, PartReport]] = field(default_factory=list)
    homeless: list[OutputSection] = field(default_factory=list)
    repeated: list[tuple[OutputSection, int]] = field(default_factory=list)  # with the count of each
    open_outputs: list[Path] = field(default_factory=list)
    misplaced_outputs: list[Path] = field(default_factory=list)
    misplaced_parts: list[Path] = field(default_factory=list)
    unread: int = 0
    rollup: list[RollUpEntry] = field(default_factory=list)
    sections: int = 0
    whole_files: int = 0
    faults: list[str] = field(default_factory=list)


def _file_number(path: Path) -> str:
    match = _PART_FILE_RE.fullmatch(path.name)
    return match.group(1) if match else ""


def _title_number(part: ContextPart) -> str:
    match = _TITLE_RE.fullmatch(part.title)
    return match.group(1) if match else ""


def _number_order(path: Path) -> tuple[int, str, str]:
    """Part 2 before Part 2a before Part 10."""
    number = _file_number(path)
    return int(number.rstrip("abcdefghijklmnopqrstuvwxyz") or 0), number, path.name


def _wanted_parts(part: ContextPart) -> set[str]:
    return set(re.findall(r"\b[0-9]+[a-z]?\b", part.headers.get("Depends On Parts", "")))


def _check_part_numbers(path: Path, part: ContextPart, numbers: Counter, graph: dict) -> Iterator[Finding]:
    """The part numbers of the folder. `numbers` counts the files of each one, and `graph` holds what it depends on."""
    own, title = _file_number(path), _title_number(part)
    if title and title != own:
        yield Finding(part.title_line, "header", f"the title names Part {title}, and the file name does not")
    if own and numbers[own] > 1:
        yield Finding(part.title_line or 1, "header", f"{numbers[own]} part files carry the number {own}")
    for header in part.header_lines:
        if header.label != "Depends On Parts":
            continue
        if own and _on_circle(own, graph):
            yield Finding(header.line, "header", f"the Depends On Parts line of Part {own} leads back to Part {own}")
        for wanted in re.findall(r"\b[0-9]+[a-z]?\b", header.value):
            if wanted == own:
                yield Finding(header.line, "header", f"Part {wanted} depends on itself")
            elif wanted not in numbers:
                yield Finding(header.line, "header", f"the part depends on Part {wanted}, and no part file carries it")


def _named_sections(run: Run) -> tuple[set[tuple[str, str]], list[str]]:
    """The (file name, heading) pairs that a part gives a home, and the file of each `*` row.

    A citation with a fault and a Deferred row with an empty cell give none.
    """
    pairs, whole_files = set(), []
    for cited in _citations(run):
        if not cited.complete or _citation_fault(run, cited.value, whole_file=cited.whole_file):
            continue
        name, heading = _CITATION_RE.fullmatch(cited.value).groups()
        if heading == "*":
            whole_files.append(name)
        else:
            pairs.add((name, citation_form(heading)))
    return pairs, whole_files


def _check_coverage(folder: FolderReport, outputs: dict[str, TaskOutput], runs: list[Run]) -> None:
    """Compare the sections on disk with the citations of all the parts."""
    named = [_named_sections(run) for run in runs]
    pairs = set().union(*(found for found, _ in named))
    whole_files = [name for _, files in named for name in files]
    folder.whole_files = len(whole_files)
    for name, output in outputs.items():
        for path in output.paths:
            sections = [section for section in output.sections if section.path == path]
            counts = Counter(section.heading for section in sections)
            first = {section.heading: section for section in reversed(sections)}
            folder.repeated += [(first[heading], n) for heading, n in counts.items() if n > 1]
            # An output with no H2 is one section. No heading citation can name it, so only `*` does.
            sections = sections or [OutputSection(path, 1, name)]
            folder.sections += len(sections)
            if name not in whole_files:
                folder.homeless += [section for section in sections if (name, section.heading) not in pairs]


def roll_up(parts, project_root) -> list[RollUpEntry]:
    """Each distinct path in the Files Touched tables of the parsed parts, sorted by path."""
    touched: dict[str, tuple[set[str], list[str]]] = {}
    for part in parts:
        for item in part.items:
            for found in _item_destinations(item, Path(project_root)):
                roles, items = touched.setdefault(found.path, (set(), []))
                roles.add(found.role)
                items.append(f"Part {_title_number(part) or '?'} {_label(item)}")
    found = sorted(touched.items())
    return [RollUpEntry(path, tuple(sorted(roles)), tuple(dict.fromkeys(items))) for path, (roles, items) in found]


def lint_meta_dir(meta_dir, stage: str, project_root) -> FolderReport:
    """Check every part of one Meta folder, the coverage of its task outputs, and roll up its paths.

    Raises OSError when the folder is none, or when a task output cannot be read.
    """
    folder, root = Path(meta_dir).resolve(), Path(project_root)
    if not folder.is_dir():
        raise OSError(f"no folder {meta_dir}")
    if not re.fullmatch(r"Meta-.+", folder.name):
        raise OSError(f"{meta_dir}: the folder name does not start with `Meta-`")
    abbrev = folder.name.removeprefix("Meta-")
    outputs = read_task_outputs(folder, abbrev)
    report = FolderReport(abbrev, unread=count_unread_outputs(folder, outputs))
    paths = sorted((folder / "Outputs").glob(f"{glob_escape(abbrev)}-Consolidated-Context-Part-*.md"), key=_number_order)
    found = folder.glob("**/*-Consolidated-Context-Part-*.md")
    report.misplaced_parts = sorted(path for path in found if path.is_file() and path not in paths)
    report.open_outputs = [path for output in outputs.values() for path in output.open_fences]
    report.misplaced_outputs = find_misplaced_outputs(folder, abbrev, outputs)
    if not paths:
        report.faults.append(f"{folder / 'Outputs'} holds no part {abbrev}-Consolidated-Context-Part-*.md")
    if not outputs:
        report.faults.append(f"{folder} holds no task output {abbrev}-META-*.md in a session Outputs folder")
    numbers = Counter(_file_number(path) for path in paths)
    runs = []
    for path in paths:
        try:
            checked = lint_part(path, stage, root)
        except OSError as exc:
            report.faults.append(str(exc))
            continue
        report.parts.append((path, checked))
        runs.append(Run(path, checked.part, stage, root, abbrev, outputs))
    graph = {_file_number(path): _wanted_parts(checked.part) for path, checked in report.parts}
    for path, checked in report.parts:
        checked.findings += _check_part_numbers(path, checked.part, numbers, graph)
        checked.findings.sort(key=lambda found: found.line)
    _check_coverage(report, outputs, runs)
    report.rollup = roll_up([checked.part for _, checked in report.parts], root)
    return report


# --- The command line --------------------------------------------------------


def _use_utf8_stdio() -> None:
    """A heading may hold a dash or an arrow that the Windows default encoding cannot print."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


def _shown_path(path: str, root: Path) -> str:
    try:
        return Path(path).resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return Path(path).as_posix()


def _project_root(config: str | None) -> Path:
    if config is None:
        return Path.cwd()
    if not Path(config).is_file():
        raise OSError(f"no config file {config}")
    try:
        return Path(load_config(config_path=Path(config).resolve())["_project_root"])
    except Exception as exc:  # a YAML error class is importable only with PyYAML installed
        raise OSError(f"{config}: {exc}") from exc


def _print_report(report: PartReport, name: str, stage: str) -> None:
    for found in report.findings:
        print(f"ERROR {name}:{found.line} {found.kind}: {found.message}")
    if stage != "ratified":
        for question in report.part.questions:
            print(f"OPEN {name}:{question.line} {question.text}")
    if not report.citations_checked:
        print(f"NOTE {name}: the citations were not checked, because the part is not in Meta-{{Abbrev}}/Outputs/")


def _shown_heading(section: OutputSection) -> str:
    return section.heading or "an H2 heading with no text"


def _print_folder(folder: FolderReport, root: Path) -> None:
    """The lines that only a run over a Meta folder prints."""
    place = f"Meta-{folder.abbrev}/Outputs/{folder.abbrev}-Consolidated-Context-Part-{{N}}-{{Topic}}.md"
    for paths, fault in (
        (folder.open_outputs, "task output leaves a code fence open, so some of its headings may be hidden"),
        (folder.misplaced_outputs,
         "task output stands outside a session Outputs/ folder, so none of its sections was checked"),
        (folder.misplaced_parts, f"part was not checked; it takes the place {place}"),
    ):
        for path in paths:
            print(f"ERROR {_shown_path(path, root)}:1 coverage: this {fault}")
    for section in folder.homeless:
        print(f"ERROR {_shown_path(section.path, root)}:{section.line} coverage: "
              f"{_shown_heading(section)} has no home in a part")
    for section, count in folder.repeated:
        print(f"NOTE {_shown_path(section.path, root)}: {_shown_heading(section)} stands {count} times, "
              "and one citation gives each of them a home")
    print(f"NOTE {folder.unread} Markdown files under Outputs/ carry no {folder.abbrev}-META- prefix and were not read")
    for entry in folder.rollup:
        print(f"ROLLUP {entry.path} | {', '.join(entry.roles)} | {', '.join(entry.items)}")
    print(f"rollup: {len(folder.rollup)} paths")
    print(f"coverage: {folder.sections - len(folder.homeless)} of {folder.sections} sections have a home; "
          f"{folder.whole_files} whole-file deferrals")


def _count(totals: Counter, report: PartReport) -> None:
    totals["parts"] += 1
    totals["items"] += len(report.part.items)
    totals["findings"] += len(report.findings)
    totals["questions"] += len(report.part.questions)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Lint Consolidated Context Parts against their template.")
    parser.add_argument("parts", nargs="*", metavar="PART", help="a Consolidated Context Part")
    parser.add_argument("--meta-dir", metavar="DIR",
                        help="a Meta-{Abbrev} folder: check all its parts and the coverage of its task outputs")
    parser.add_argument("--stage", choices=STAGES, default="ratified",
                        help="how far the part is written (default: ratified)")
    parser.add_argument("--config", metavar="FILE",
                        help="the project's config.yaml, which gives the project root (default: the working directory)")
    args = parser.parse_args(argv)
    if args.parts and args.meta_dir is not None:
        parser.error("--meta-dir replaces the PART paths, so give one or the other")
    if not args.parts and args.meta_dir is None:
        parser.error("give a PART path or --meta-dir DIR")
    _use_utf8_stdio()

    if said := double_at(*args.parts, *([args.meta_dir] if args.meta_dir is not None else [])):
        print(f"cannot read the input: {said}", file=sys.stderr)
        return 2
    totals: Counter = Counter()
    unreadable = False
    try:
        root = _project_root(args.config)
        if args.meta_dir is not None:
            folder = lint_meta_dir(args.meta_dir, args.stage, root)
            for path, report in folder.parts:
                _print_report(report, _shown_path(path, root), args.stage)
                _count(totals, report)
            _print_folder(folder, root)
            for found in (folder.homeless, folder.open_outputs, folder.misplaced_outputs, folder.misplaced_parts):
                totals["findings"] += len(found)
            for fault in folder.faults:
                print(f"cannot read the input: {fault}", file=sys.stderr)
            unreadable = bool(folder.faults)
        for path in args.parts:
            try:
                report = lint_part(path, args.stage, root)
            except OSError as exc:
                print(f"cannot read the input: {exc}", file=sys.stderr)
                unreadable = True
                continue
            _print_report(report, _shown_path(path, root), args.stage)
            _count(totals, report)
    except OSError as exc:
        print(f"cannot read the input: {exc}", file=sys.stderr)
        return 2
    except Exception:  # noqa: BLE001 -- a broken run must exit 3, never read as clean
        traceback.print_exc()
        return 3
    print(
        f"context parts: checked {totals['parts']} parts, {totals['items']} work items, stage {args.stage}; "
        f"{totals['findings']} findings; {totals['questions']} open questions"
    )
    if unreadable:
        return 2
    return 1 if totals["findings"] else 0


if __name__ == "__main__":
    sys.exit(main())
