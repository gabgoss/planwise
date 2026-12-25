#!/usr/bin/env python3
"""Lint check for a Change-Surface Census that hides a broken search or records a zero with no
control, registered into the linter.

``lint_verification_gates`` imports ``CHECKS`` from this module and extends its
``CHECK_REGISTRY`` with it. This module imports nothing from the linter, for the reason
``lint_gate_checks_commands`` states. The finding builder and the file reader come from
``lint_gate_checks_plan`` and the fence walk from ``lint_gate_checks_verify``, so neither has a
second copy. Nothing here runs a command.
"""

import re

from lint_gate_checks_commands import _is_task_file
from lint_gate_checks_plan import SEVERITY_WARNING, _finding, _lines, _rel
from lint_gate_checks_verify import _fence_marked
from lint_gate_tool_calls import GLOB_TOOL_CALL_RE, GREP_TOOL_CALL_RE
from markdown_parser import retried_cells, split_row_raw

_HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(.+)$")
_CENSUS_TITLE = "change-surface census"
# A list line that defines one search (``S``) or one control (``C``) id, bare, bold or in backticks.
_LIST_LINE_RE = re.compile(r"^[ \t]*(?:[-*+]|\d+[.)])[ \t]+[*`]*([SC]\d+)[*`]*[ \t]*:(.*)$")
_SEPARATOR_CELL_RE = re.compile(r"^:?-+:?$")
# A Search cell that names searches by id and holds nothing else but a bracketed note, so a sprint
# named in prose (``S02 adds the caller``) is no id.
_SEARCH_ID_CELL_RE = re.compile(r"^[\s*`_]*S\d+(?:(?:[\s,;/&+*`_]|and\b)+S\d+)*[\s*`_]*(?:\(.*\))?$")
_SEARCH_ID_RE = re.compile(r"S\d+")
_CONTROL_ID_RE = re.compile(r"\bC\d+\b")
# A cell that records nothing found, in an author's words or in a tool's. ``0.5`` is a figure, not a zero.
_ZERO_HITS_RE = re.compile(r"^(?:0\b(?!\.\d)|none\b|no (?:hits?|files?|matches)\b)", re.IGNORECASE)
# A row that writes its control in words, such as ``control: ... -> 3``.
_CONTROL_WORD_RE = re.compile(r"\bcontrol\b", re.IGNORECASE)
# A control proves nothing when its own count is zero, so the arrow needs a nonzero number.
_ARROW_COUNT_RE = re.compile(r"(?:→|->|=>)[\s*`]*[1-9]")
_EMPHASIS = "*_` "


def _cells(line: str, width: int) -> list:
    """The cells of one table row with ``\\|`` kept as written."""
    parts = split_row_raw(line.strip())
    if parts and not parts[0]:
        parts = parts[1:]
    if parts and not parts[-1].strip():
        parts = parts[:-1]
    return retried_cells(line, [part.strip() for part in parts], width)


def _is_placeholder(cell: str) -> bool:
    text = cell.strip("`* ")
    return text.startswith("{") and text.endswith("}")


def _holds_call(text: str) -> bool:
    return bool(GREP_TOOL_CALL_RE.search(text) or GLOB_TOOL_CALL_RE.search(text))


def _proves(control: str, defined: set) -> bool:
    """A Control cell proves a zero when it names a defined C id and records no zero of its own."""
    if not any(found in defined for found in _CONTROL_ID_RE.findall(control)):
        return False
    recorded = _CONTROL_ID_RE.sub("", control).strip(" ,;:=()*_`—→>-")
    return not _ZERO_HITS_RE.match(recorded)


def _sections(lines):
    """Yield the unfenced ``(number, line)`` rows of each Change-Surface Census section. A
    section ends at the next heading of its own level or a higher one."""
    level, held = 0, []
    for number, line, fenced in _fence_marked(lines):
        if fenced:
            continue
        heading = _HEADING_RE.match(line)
        if heading and level and len(heading.group(1)) <= level:
            yield held
            level, held = 0, []
        if heading and not level and _CENSUS_TITLE in heading.group(2).casefold():
            level = len(heading.group(1))
        elif level:
            held.append((number, line))
    if level:
        yield held


def _first_table(section) -> list:
    """``(number, line)`` of the first table of a section: the header, then the data rows."""
    table = []
    for number, line in section:
        if line.lstrip().startswith("|"):
            if table and number != table[-1][0] + 1:
                break
            table.append((number, line))
        elif table:
            break
    return [
        (number, line) for number, line in table
        if not all(_SEPARATOR_CELL_RE.match(cell) for cell in _cells(line, 0))
    ]


def _column(header: list, prefix: str):
    """The index of the first header cell that starts with ``prefix``, else None."""
    return next((i for i, cell in enumerate(header) if cell.strip(_EMPHASIS).casefold().startswith(prefix)), None)


def _row_messages(cells: list, columns: tuple, defined: set) -> list:
    """The messages one data row of a census table earns, one for each shape it has."""
    search, hits, control = (
        cells[at] if at is not None and at < len(cells) else "" for at in columns
    )
    # Where a worded control can stand: the result cells, or without a Control column every
    # cell past the Surface and Search ones.
    results = f"{hits} {control}" if columns[2] is not None else " ".join(
        cell for at, cell in enumerate(cells) if at not in (0, columns[0])
    )
    if _is_placeholder(search):
        return []
    messages = []
    if "\\|" in search:
        messages.append(
            "This Change-Surface Census row writes its search in a table cell with a backslash-pipe. Grep "
            "reads that as a literal pipe, so an alternation matches nothing and the zero reads as an "
            "absence. Write the search as a list line below the table, with a bare pipe "
            "(references/verify-caller-before-complete.md §6)"
        )
    holds_call = _holds_call(search)
    search_ids = _SEARCH_ID_RE.findall(search) if not holds_call and _SEARCH_ID_CELL_RE.match(search) else []
    worded = _CONTROL_WORD_RE.search(results) and _ARROW_COUNT_RE.search(results)
    proven = _proves(control, defined) or worded
    if (holds_call or search_ids) and _ZERO_HITS_RE.match(hits.strip(_EMPHASIS)) and not proven:
        messages.append(
            "This Change-Surface Census row records zero hits and names no control. A zero counts as an "
            "absence only after the same pattern returns a hit on a file known to match. Add a C list line "
            "with that Grep call and name it in the Control cell"
        )
    unknown = [found for found in dict.fromkeys(search_ids) if found not in defined]
    if unknown:
        messages.append(
            f"This Change-Surface Census row names {', '.join(unknown)}, and no list line of the section "
            "defines it with a Grep or Glob call"
        )
    return messages


def _section_findings(section, rel: str) -> list:
    table = _first_table(section)
    if not table:
        return []
    header = _cells(table[0][1], 0)
    columns = tuple(_column(header, prefix) for prefix in ("search", "hits", "control"))
    defined = set()
    for _, line in section:
        match = _LIST_LINE_RE.match(line)
        if match and _holds_call(match.group(2)):
            defined.add(match.group(1))
    found = []
    if columns[0] is None or columns[1] is None:
        found.append((table[0], (
            "This Change-Surface Census table has no Search or Hits column, so no reader can tell what was "
            "searched or what it returned. Use the table of templates/task-file.md"
        )))
    for number, line in table[1:]:
        if "WRONG" in line:
            continue
        for message in _row_messages(_cells(line, len(header)), columns, defined):
            found.append(((number, line), message))
    return [
        _finding(check=93, severity=SEVERITY_WARNING, file=rel, line=number, command=line.strip(), message=message)
        for (number, line), message in found
    ]


def _check93_census_row_hides_or_cannot_prove_a_zero(context) -> list:
    """Check 93 -- a Change-Surface Census whose table hides a broken search or records a zero
    that no control proves (verify-caller-before-complete.md §6). Four shapes, each one WARNING:

    1. A Search cell holding a backslash-pipe. A table cell forces that escape for a pipe, and
       the native Grep tool reads it as a literal pipe.
    2. A searched row (its Search cell holds a Grep or Glob call, or S ids and nothing else)
       whose Hits cell starts with 0, none, no hits, no files or no matches, and whose Control
       cell names no C id that a list line defines, or records a zero for it. A row whose
       result cells hold the word control and an arrow to a nonzero number is silent.
    3. An S id that no list line of the section defines.
    4. A census table whose header lacks a Search or a Hits column.

    Input: each task file of the plan tree, because the census is a task-file section. A run
    report that keeps its own census table is not read. A census section is a heading that names
    Change-Surface Census, its first table, and its ``- S{n}:`` and ``- C{n}:`` list lines that
    hold a Grep or Glob call. A fenced line is not read. A brace-placeholder cell and a row that
    holds WRONG are skipped. A row that Check 8 also reports is still reported.

    It cannot see a second table of a census section, a search written as a shell command, or a
    control that names a file the pattern does not match.
    """
    root = context.plan_root
    findings = []
    for path in filter(_is_task_file, context.markdown_files()):
        for section in _sections(_lines(path)):
            findings.extend(_section_findings(section, _rel(path, root)))
    return findings


CHECKS = [_check93_census_row_hides_or_cannot_prove_a_zero]
