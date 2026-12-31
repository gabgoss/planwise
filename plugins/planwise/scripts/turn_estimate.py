#!/usr/bin/env python3
"""Count the countable terms of a task's turn estimate and compare it with the runner's limit.

Usage: ``turn_estimate.py <task file>...``

The formula exists here only. When a fields copy stands beside the task file and holds the
task, the count comes from its fields, and the typed numbers of the header line do not count:

* reads -- the files or parts of files that the steps read, each one once.
* edits -- one for each file in `home` of a change, and one for each output that no change
  names and no command makes.
* runs -- the commands of the steps, each one as often as its `times` says.
* checks -- the checks of the runner in the blocks before and after the work, each one as
  often as its `repeats` says. A check of a paid, live or run-once step runs in that step only.
  The commands that the build adds are no fields. They count when the lines of the rendered
  task file are given: each command of the two blocks whose comment names the runner and no typed
  check, and each check of the list before step 1.

One dispatch ends after each step that `stops` names before the last step.

Without such a copy the derived count is (Output paths x 2) + Required Context rows +
verification commands, each counted from the task file:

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

There the author adds what the file cannot show on one header line::

    **Turn estimate:** derived count + about <extra> tool calls, in <D> dispatch(es)

The total is the derived count plus the extra calls. A line without "derived
count +" states a total instead, and the larger of the two counts is used. With
no line, the total is the derived count. The dispatch count defaults to 1. A
``**Turn estimate:**`` header line that does not read as either form is an
error, because its extra calls would be lost.

The limit is the ``maxTurns`` of the dispatched agent. A task is over when its
total per dispatch is above 80 percent of it.

Exit 0 when every file is OK, 1 when any is over, and 2 when a file, its fields copy, its
estimate line or the limit is unreadable. The error for an unreadable estimate
line prints the limit and its 80 percent figure too.

Cannot see: batched commands and scripted writes, which make the derived count
run high; a dispatch split worded another way; an estimate written in free prose
away from a line that starts ``Turn estimate:``. In a fields copy: a check that a step
runs beside the two blocks, a line in words that the build adds, such as a file to open or to
measure, and, without the lines of the task file, each command that the build adds.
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
# The comment line that the build writes below a command: its name, its owner and its kind.
_ROW_RE = re.compile(r"^# (?P<name>[^\u00b7]+?) \u00b7 (?P<owner>[\w-]+) \u00b7 (?:work\b|invariant:)")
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


def _times(row: dict, key: str) -> int:
    """How often a run or a check is expected to run. A missing or wrong number counts as 1."""
    count = row.get(key)
    return count if isinstance(count, int) and not isinstance(count, bool) and count > 0 else 1


def _field_terms(task: dict) -> tuple[int, int, int, int]:
    """(reads, edits, runs, checks) from the fields of a task."""
    from scaffold_plan import _home_outputs, _once, _outputs_named, _rows, _split_paths

    def files(out: dict, change: dict) -> int:
        """The files of an output that a change edits: each part of a split that `home` names, else the one file."""
        names = change["home"] if isinstance(change.get("home"), list) else []
        parts = [{"path": part} for part in _split_paths(out)]
        return max(len(_outputs_named(names, {"outputs": parts})), 1)

    steps, changes = _rows(task, "steps"), _rows(task, "changes")
    reads = {(str(read.get("path")), str(read.get("part"))) for step in steps for read in _rows(step, "reads")}
    homes = [_home_outputs(change, task) for change in changes]
    edits = sum(sum(files(out, change) for out in home) or 1 for change, home in zip(changes, homes, strict=True))
    named = {id(out) for home in homes for out in home}
    written = [out for out in _rows(task, "outputs") if id(out) not in named and not out.get("made_by")]
    runs = sum(_times(run, "times") for step in steps for run in _rows(step, "runs"))
    checks = 0
    for criterion in _rows(task, "criteria"):
        for check in _rows(criterion, "checks"):
            if check.get("owner") != "orchestrator":
                blocks = 1 if _once(check, {"task": task, "criterion": criterion}) else 2
                checks += blocks * _times(check, "repeats")
    return len(reads), edits + len(written), runs, checks


def _generated_count(lines: list[str], task: dict) -> int:
    """The commands that the build added to a rendered task file for the runner. A typed check is not among them."""
    from scaffold_plan import _rows
    typed = {str(check.get("id")) for criterion in _rows(task, "criteria") for check in _rows(criterion, "checks")}
    rows = (_ROW_RE.match(_QUOTE_MARK_RE.sub("", line)) for line in _section_lines(lines, "Verification Commands"))
    count = sum(row["owner"] == "runner" and row["name"] not in typed for row in rows if row)
    before = False
    for line in _section_lines(lines, "Execution Steps"):
        if line.startswith("Before step 1, run each check"):
            before = True
        elif re.match(r"[0-9]+\. ", line):
            break
        count += before and line.startswith("- ") and " \u2192 expect " in line
    return count


def fields_of(path: Path) -> dict | None:
    """The fields of a task file from the fields copy of its session, or ``None``. A copy that is no JSON raises ValueError."""
    from plan_fields import read_copy
    from scaffold_plan import NUMBERED_TASK_RE
    form = NUMBERED_TASK_RE.match(path.name)
    return task_in(read_copy(path.parent), int(form.group(1))) if form else None


def task_in(copy: object, number: int) -> dict | None:
    """The fields of the task with this number in a parsed fields copy, or ``None``.

    Each text that cites a fact of the plan holds the value of the fact, so two spellings of one path count once.
    """
    from scaffold_plan import _plain_text, _rows
    session = copy.get("session") if isinstance(copy, dict) else None
    if not isinstance(session, dict):
        return None

    def plain(value):
        if isinstance(value, dict):
            return {key: plain(row) for key, row in value.items()}
        return [plain(row) for row in value] if isinstance(value, list) else _plain_text(value, copy) if isinstance(value, str) else value

    return next((plain(task) for task in _rows(session, "tasks") if task.get("number") == number), None)


def derived_terms(lines: list[str], task: dict | None = None) -> tuple[int, ...]:
    """(Output paths, Required Context rows, verification commands) of a task file.

    With ``task``, the fields of the task, it is (reads, edits, runs, checks). The checks hold the commands
    that the build added to ``lines``, when these are the lines of the rendered task file.
    """
    if task is not None:
        *terms, checks = _field_terms(task)
        return *terms, checks + _generated_count(lines, task)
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


def estimate(lines: list[str], task: dict | None = None) -> Estimate:
    """The turn estimate of a task file's lines, or of the fields of its task when they are given."""
    if task is not None:
        from scaffold_plan import _rows
        total, last = sum(derived_terms(lines, task)), len(_rows(task, "steps"))
        ends = [stop.get("after_step") for stop in _rows(task, "stops")]
        dispatches = 1 + sum(step in ends for step in range(1, last))
        return Estimate(total, dispatches, -(-total // dispatches), total, "fields copy")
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


def report_line(path: Path, lines: list[str], limit: int, task: dict | None = None) -> tuple[str, bool]:
    """The one output line of a task file, and whether it is over the limit. ``task`` holds its fields, when a copy does."""
    terms, result = derived_terms(lines, task), estimate(lines, task)
    if task is None:
        shown = f"{2 * terms[0]} + {terms[1]} + {terms[2]} derived"
    else:
        shown = " + ".join(f"{count} {name}" for count, name in zip(terms, ("reads", "edits", "runs", "checks"), strict=True))
    over = over_limit(result, limit)
    text = (
        f"{path}: about {result.total} tool calls ({shown}, "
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
        try:
            task = fields_of(path)
        except (OSError, ValueError) as exc:
            print(f"ERROR: cannot read the fields copy beside {path}: {exc}", file=sys.stderr)
            status = 2
            continue
        stated = read_line(lines) if task is None else None
        if stated is not None and stated.kind == "unreadable":
            print(f"ERROR: {path}:{stated.number}: the Turn estimate line is not readable. Write "
                  f"'derived count + about <number> tool calls, in <number> dispatch(es)'; {_limit_text(limit)}",
                  file=sys.stderr)
            status = 2
            continue
        text, over = report_line(path, lines, limit, task)
        print(text)
        if over and status == 0:
            status = 1
    return status


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
