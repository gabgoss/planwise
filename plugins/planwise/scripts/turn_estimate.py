#!/usr/bin/env python3
"""Count the countable terms of a task's turn estimate and compare it with the runner's limit.

Usage: ``turn_estimate.py <task file>...``

The formula exists here only. The derived count is (Output paths x 2) + Required
Context rows + verification commands, each counted from the task file:

* E -- the distinct paths named in code spans on the first unfenced
  ``**Output:**`` line, as the dispatch preflight reads them. HTML comments are
  cut. A code span that names a symbol or a flag is not a path.
* R -- the data rows of the first table under ``## Required Context``. The
  header and separator rows are skipped.
* V -- the command lines inside the fences under ``## Verification Commands``.
  A fence inside a callout other than ``[!verify]`` is an example, and a fence
  under a ``paste-ready`` marker is file content. Neither is counted. Blank,
  ``#``, ``<!--`` and unfilled ``{placeholder}`` lines are skipped. A command
  that keeps a quote open, ends in a backslash, a pipe or ``&&``, or opens a
  heredoc takes the lines that belong to it.

The author adds what the file cannot show on one header line::

    **Turn estimate:** derived count + about <extra> tool calls, in <D> dispatch(es)

The total is the derived count plus the extra calls. A line without "derived
count +" states a total instead, and the larger of the two counts is used. With
no line, the total is the derived count. The dispatch count defaults to 1. A
``**Turn estimate:**`` header line that does not read as either form is an
error, because its extra calls would be lost.

The limit is the ``maxTurns`` of the dispatched agent. A task is over when its
total per dispatch is above 80 percent of it.

Exit 0 when every file is OK, 1 when any is over, and 2 when a file, its
estimate line or the limit is unreadable. The error for an unreadable estimate
line prints the limit and its 80 percent figure too.

Cannot see: batched commands and scripted writes, which make the derived count
run high; a dispatch split worded another way; an estimate written in free prose
away from a line that starts ``Turn estimate:``.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import NamedTuple

sys.dont_write_bytecode = True

from dispatch_preflight import output_paths
from frontmatter_parser import parse_frontmatter_map, split_frontmatter_block
from lint_plan_strategy import section_span, unfenced_numbered

# The agent whose turn limit a task's estimate is compared with.
DISPATCHED_AGENT = "task-runner"

_PREFIX = r"(?:^\s*(?:[-*>]\s+)*|[.!?]\s+)(?:\*\*)?Turn estimate:(?:\*\*)?\s+"
NEW_RE = re.compile(_PREFIX + r"derived count \+ about\s+([0-9]+)\s+tool calls\b")
LEGACY_RE = re.compile(_PREFIX + r"about\s+([0-9]+)\s+tool calls\b")
_DISPATCH_RE = re.compile(
    r"\b(?:in|across)\s+(?:the\s+)?([0-9]+|one|two|three|four)\s+dispatch(?:es|\(es\))?(?![A-Za-z])"
)
_WORD_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4}
# The template's header line, readable or not.
_HEADER_RE = re.compile(r"^\*\*Turn estimate:\*\*")
_COMMENT_RE = re.compile(r"<!--.*?-->")
_QUOTE_MARK_RE = re.compile(r"^\s*(?:>\s?)+")
_CALLOUT_RE = re.compile(r"\[!([A-Za-z-]+)\]")
_PASTE_MARK_RE = re.compile(r"^\s*<!--\s*paste-ready:")
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_HEREDOC_RE = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_]\w*)\1")
_PLACEHOLDER_RE = re.compile(r"^\{[^{}]*\}\s*(?:#.*)?$")
_SEPARATOR_RE = re.compile(r"^\s*\|(?:\s*:?-{3,}:?\s*\|)+\s*$")


class EstimateLine(NamedTuple):
    number: int  # 1-based line number
    kind: str  # "new": extra calls; "legacy": a total; "unreadable": a header line that is neither
    value: int
    dispatches: int


class Estimate(NamedTuple):
    total: int
    dispatches: int
    per_dispatch: int
    derived: int
    source: str


def turn_limit(plugin_root: Path) -> int | None:
    """The ``maxTurns`` of the dispatched agent, or ``None`` when it cannot be read."""
    agent = Path(plugin_root) / "agents" / f"{DISPATCHED_AGENT}.md"
    try:
        text = agent.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    parts = split_frontmatter_block(text)
    if parts is None:
        return None
    values = parse_frontmatter_map(parts[0]) or {}
    try:
        limit = int(values.get("maxTurns", ""))
    except ValueError:
        return None
    return limit if limit > 0 else None


def _section_lines(lines: list[str], title: str) -> list[str]:
    """The raw lines under the first ``##`` heading that holds ``title``, fences included."""
    span = section_span("\n".join(lines), title, level=2)
    return [] if span is None else lines[span[0] - 1:span[1]]


def _output_count(lines: list[str]) -> int:
    text = "\n".join(_COMMENT_RE.sub("", line) for _, line in unfenced_numbered("\n".join(lines)))
    return len(output_paths(text) or ())


def _required_context_count(lines: list[str]) -> int:
    span = section_span("\n".join(lines), "Required Context", level=2)
    if span is None:
        return 0
    block: list[str] = []
    for number, line in unfenced_numbered("\n".join(lines)):
        if number < span[0] or number > span[1]:
            continue
        if line.lstrip().startswith("|"):
            block.append(line)
        elif block:
            break
    return sum(1 for row in block[1:] if not _SEPARATOR_RE.match(row))


def _scan_shell(text: str, quote: str) -> tuple[str, str, str]:
    """Read one shell line that starts with ``quote`` open.

    Return (the quote still open after it, the line without its trailing comment,
    the terminator of a heredoc it opens, or ``""``).
    """
    heredoc = ""
    i = 0
    while i < len(text):
        char = text[i]
        if quote:
            if char == "\\" and quote == '"':
                i += 1
            elif char == quote:
                quote = ""
        elif char == "\\":
            i += 1
        elif char in "\"'":
            quote = char
        elif char == "#" and (i == 0 or text[i - 1].isspace()):
            return quote, text[:i].rstrip(), heredoc  # an apostrophe in a comment opens nothing
        elif text.startswith("<<", i) and not text.startswith("<<<", i) and text[i - 1:i] != "<":
            found = _HEREDOC_RE.match(text, i)
            if found:
                heredoc = found.group(2)
                i = found.end()
                continue
        i += 1
    return quote, text.rstrip(), heredoc


def _command_count(lines: list[str]) -> int:
    count = 0
    fence = ""  # the run of the open fence
    counted = False  # whether the open fence holds commands
    callout = ""  # the type of the callout around the line, "" outside one
    previous = ""  # the last non-blank line outside a fence
    quote = heredoc = ""
    joined = False
    for raw in _section_lines(lines, "Verification Commands"):
        quoted = bool(_QUOTE_MARK_RE.match(raw))
        line = _QUOTE_MARK_RE.sub("", raw).strip()
        marker = _FENCE_RE.match(line)
        if not fence:
            if not quoted:
                callout = ""
            elif found := _CALLOUT_RE.match(line):
                callout = found.group(1).lower()
            if marker:
                fence = marker.group(1)
                counted = callout in ("", "verify") and not _PASTE_MARK_RE.match(previous)
            if line:
                previous = line
            continue
        if marker and marker.group(1)[0] == fence[0] and len(marker.group(1)) >= len(fence):
            fence, quote, heredoc, joined = "", "", "", False
            continue
        if not counted:
            continue
        if heredoc:
            if line == heredoc:
                heredoc = ""
            continue
        if not quote and not joined:
            if not line or line.startswith(("#", "<!--")) or _PLACEHOLDER_RE.match(line):
                continue
            count += 1
        quote, code, opened = _scan_shell(line, quote)
        heredoc = opened or heredoc
        joined = not quote and not heredoc and code.endswith(("\\", "|", "&&"))
    return count


def derived_terms(lines: list[str]) -> tuple[int, int, int]:
    """(Output paths, Required Context rows, verification commands) of a task file."""
    return _output_count(lines), _required_context_count(lines), _command_count(lines)


def read_line(lines: list[str]) -> EstimateLine | None:
    """The first unfenced turn-estimate line, or ``None``."""
    for number, line in unfenced_numbered("\n".join(lines)):
        new = NEW_RE.search(line)
        match = new or LEGACY_RE.search(line)
        if not match:
            if _HEADER_RE.match(line):
                return EstimateLine(number, "unreadable", 0, 1)
            continue
        found = _DISPATCH_RE.search(line, match.end())
        dispatches = 1
        if found:
            word = found.group(1)
            dispatches = _WORD_NUMBERS.get(word) or int(word) or 1
        return EstimateLine(number, "new" if new else "legacy", int(match.group(1)), dispatches)
    return None


def estimate(lines: list[str]) -> Estimate:
    """The turn estimate of a task file's lines."""
    outputs, rows, commands = derived_terms(lines)
    derived = outputs * 2 + rows + commands
    stated = read_line(lines)
    if stated is None:
        total, dispatches, source = derived, 1, "no estimate line"
    elif stated.kind == "unreadable":
        total, dispatches, source = derived, 1, "unreadable estimate line"
    elif stated.kind == "new":
        total, dispatches, source = derived + stated.value, stated.dispatches, "extra calls line"
    else:
        total, dispatches, source = max(stated.value, derived), stated.dispatches, "legacy total line"
    return Estimate(total, dispatches, -(-total // dispatches), derived, source)


def over_limit(result: Estimate, limit: int) -> bool:
    """True when the total per dispatch is above 80 percent of ``limit``."""
    return 5 * result.total > 4 * limit * result.dispatches


def _limit_text(limit: int) -> str:
    """The turn limit and its 80 percent figure, as each report of a task prints them."""
    return f"{DISPATCHED_AGENT} limit {limit}, 80 percent {4 * limit // 5}"


def report_line(path: Path, lines: list[str], limit: int) -> tuple[str, bool]:
    """The one output line of a task file, and whether it is over the limit."""
    outputs, rows, commands = derived_terms(lines)
    result = estimate(lines)
    over = over_limit(result, limit)
    text = (
        f"{path}: about {result.total} tool calls ({2 * outputs} + {rows} + {commands} derived, "
        f"{result.source}), {result.dispatches} dispatch(es), {result.per_dispatch} per dispatch; "
        f"{_limit_text(limit)}: {'OVER' if over else 'OK'}"
    )
    return text, over


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Count a task's turn estimate and compare it with the turn limit.")
    parser.add_argument("tasks", nargs="+", type=Path, help="task files")
    args = parser.parse_args(argv)
    limit = turn_limit(Path(__file__).resolve().parent.parent)
    if limit is None:
        print(f"ERROR: cannot read maxTurns of agents/{DISPATCHED_AGENT}.md", file=sys.stderr)
        return 2
    status = 0
    for path in args.tasks:
        try:
            lines = path.read_text(encoding="utf-8-sig").splitlines()
        except (OSError, UnicodeDecodeError) as exc:
            print(f"ERROR: cannot read {path}: {exc}", file=sys.stderr)
            status = 2
            continue
        stated = read_line(lines)
        if stated is not None and stated.kind == "unreadable":
            print(f"ERROR: {path}:{stated.number}: the Turn estimate line is not readable. Write "
                  f"'derived count + about <number> tool calls, in <number> dispatch(es)'; {_limit_text(limit)}",
                  file=sys.stderr)
            status = 2
            continue
        text, over = report_line(path, lines, limit)
        print(text)
        if over and status == 0:
            status = 1
    return status


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
