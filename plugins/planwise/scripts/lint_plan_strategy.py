#!/usr/bin/env python3
"""Lint a session Orchestration's Execution Strategy against its task files.

Usage: ``lint_plan_strategy.py <orchestration.md>...``

Two rules, each reported under its own name:

``[§1.1 strategy]`` -- the rule of ``agent-orchestration-delegated.md`` §1.1
(Mandatory Triggers). The predicate: when the session's task files hold two
or more ``**Agent:** Opus`` lines, or any ``**Estimated Tokens:**`` value above
50K, the Orchestration declares ``**Mode:** DELEGATED`` (or ``Execution
Strategy: DELEGATED``). A DELEGATED Orchestration also names its trigger: a
``**Reason:**`` or ``**Trigger:**`` line that names one (Opus tasks, a token
figure, META Discovery, output chaining), or a checked ``- [x]`` item in its
Execution Strategy section. "For consistency" names no trigger.

A task with a valid main-session marker is left out of both counts. The marker
is the task file's ``**Runs In:** main session, because step {n} {cause}``
line, with a cause of ``starts agents``, ``runs a skill`` or ``asks the
user``. It is valid when step ``{n}`` of the task's Execution Steps names what
the cause needs: an Agent, subagent or dispatch; a backticked slash command or
Skill; the user. A file path or a file name in the step is not evidence. Any
other ``Runs In`` label line, and a second one, is a finding and exempts
nothing. Each honoured marker is printed. A claim anywhere else, such as the
Orchestration's Reason line, exempts nothing.

``[§1.3 context-boundary]`` -- the rule of ``agent-orchestration-delegated.md``
§1.3 (Orchestration Context Boundary). The predicate: a DELEGATED
Orchestration's Required Context table names only plan files, that is the
Orchestration, Recovery, Sprint Plan and Master Plan files and the session's
own task files. Each row's File cell is read for code-span paths and link
targets. A row with no path passes only when its text names a task file, the
Orchestration, the Recovery file or a Sprint Plan.

Input: one or more Orchestration files. The task files are the link targets
of the Orchestration's ``Task Files`` table, resolved from the Orchestration's
folder. With no such table, the sibling ``*-NN-<Agent>-*.md`` files that carry
a ``**Task ID:**`` line are read instead.

Exit 0 when every file is clean, 1 when any rule fires (each finding printed
as ``file:line: [rule] message``), 2 on a usage error, an unreadable file, a
task file the Task Files table names but the disk does not hold, or an
Orchestration for which no task file is found at all. An Orchestration with
no Execution Strategy or Required Context section is read, not refused: no
mode means no DELEGATED checks.

Cannot see: the META Discovery and output-chaining triggers, which no header
field states, so a DELEGATED session that fires only those passes the count
test and still needs its named trigger. A DELEGATED session whose counts fire
no trigger is not reported, because one of those two may hold. Whether a cited
step truly needs the main session: a step can name the user or an agent and
still be work a dispatched task-runner can do, which Check 010 judges. A Required
Context row that names a plan file by a path whose name hides its kind (a
renamed Recovery file) reads as heavy context. Token figures in units other
than K, M or a bare count are skipped.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True

from dispatch_preflight import looks_like_path, normalise, normalise_path
from markdown_parser import extract_headings, split_row_cells
from plan_copies import double_at

_MODE_RE = re.compile(r"^\s*(?:\*\*Mode:\*\*|Execution Strategy:)\s*(DIRECT|DELEGATED)\b")
_AGENT_RE = re.compile(r"^\s*\*\*Agent:\*\*\s*([A-Za-z]+)")
_TOKENS_RE = re.compile(r"^\s*\*\*Estimated Tokens:\*\*\s*~?\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*([KkMm])?")
_REASON_RE = re.compile(r"^\s*(?:\*\*)?(?:Reason|Trigger)s?:(?:\*\*)?\s*(\S[^\r\n]*)")
_TRIGGER_WORD_RE = re.compile(
    r"opus|\b[0-9]+(?:\.[0-9]+)?\s*K\b|token|\bmeta\b|discovery|chain|feeds?\b|output",
    re.IGNORECASE,
)
_CHECKED_RE = re.compile(r"^\s*>?\s*[-*]\s*\[[xX]\]")
_FENCE_RE = re.compile(r"^\s*```")
_CODE_SPAN_RE = re.compile(r"`([^`]+)`")
_LINK_RE = re.compile(r"\]\(([^)\s]+)\)")
_TASK_NAME_RE = re.compile(r"-([0-9]{2,})-[A-Za-z]+-[^/\\]*\.md\Z")
_TASK_ID_RE = re.compile(r"^\s*\*\*Task ID:\*\*", re.MULTILINE)
_PLAN_FILE_RE = re.compile(r"orchestration|recovery|sprint-plan|master-plan", re.IGNORECASE)
_PLAN_PROSE_RE = re.compile(
    r"\btask files?\b|\borchestration\b|\brecovery\b|\bsprint plan\b", re.IGNORECASE
)
_OPUS_LIMIT = 2
_TOKEN_LIMIT = 50_000
# cause -> (what the cited step must name, the words a finding uses for it)
RUNS_IN_CAUSES = {
    "starts agents": (
        re.compile(r"\b(?:sub-?)?agents?\b|\bdispatch", re.IGNORECASE),
        "Agent, subagent or dispatch",
    ),
    "runs a skill": (
        re.compile(
            r"(?:`|^[ \t]*)/(?!(?:tmp|usr|etc|var|home|opt|dev|bin|mnt|proc|srv|root)\b)"
            r"[a-z][a-z0-9-]*(?::[a-z0-9-]+)?(?=[\s`]|$)|\bskills?\b",
            re.IGNORECASE | re.MULTILINE,
        ),
        "slash command or Skill",
    ),
    "asks the user": (re.compile(r"\busers?\b|AskUserQuestion", re.IGNORECASE), "user"),
}
_RUNS_IN_FORM = r"\Amain session, because step (?P<step>[0-9]+[a-z]?) (?P<cause>{})\.?\Z"
# The one valid value of a **Runs In:** line.
RUNS_IN_RE = re.compile(_RUNS_IN_FORM.format("|".join(RUNS_IN_CAUSES)))
_RUNS_IN_ANY_CAUSE_RE = re.compile(_RUNS_IN_FORM.format(".+?"))
_RUNS_IN_LINE_RE = re.compile(r"^\s*\*\*Runs In:\*\*(?P<value>[^\r\n]*)")
# Every way a line can try to be the marker, so a near miss is reported.
_RUNS_IN_LABEL_RE = re.compile(r"^\s*(?:[>*+-]\s+)*\*\*runs in:?\*\*", re.IGNORECASE)
# A run of characters that can spell a path or a file name.
_WORD_RE = re.compile(r"[^\s`()\[\]<>\"',;]+")
_FILE_NAME_RE = re.compile(r"[^.]\.[A-Za-z][A-Za-z0-9]{0,4}\Z")
_COMMENT_RE = re.compile(r"<!--.*?-->")
_STEP_HEADING_RE = re.compile(r"^#{3,6}\s+(?:Step\s+)?([0-9]+[a-z]?)(?!\.?[0-9a-z])")
_STEP_ITEM_RE = re.compile(r"^([0-9]+[a-z]?)[.)]\s")
_HEADING_RE = re.compile(r"^(#{1,6})\s")


class InputError(Exception):
    """An input file is missing or unreadable."""


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise InputError(f"cannot read {path}: {exc}") from exc


def unfenced_numbered(text: str) -> list[tuple[int, str]]:
    """``(line number, line)`` for every line outside a backtick fence, 1-based."""
    out: list[tuple[int, str]] = []
    in_fence = False
    for number, line in enumerate(text.splitlines(), start=1):
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if not in_fence:
            out.append((number, line))
    return out


def section_span(text: str, title: str, level: int | None = None) -> tuple[int, int] | None:
    """1-based ``(first, last)`` body lines of the first heading whose text holds ``title``.

    With ``level``, only a heading of that level matches, so a title line that holds the
    words is not read as the section."""
    want = normalise(title)
    headings = extract_headings(text)
    last_line = len(text.splitlines())
    for i, heading in enumerate(headings):
        if level in (None, heading.level) and want in normalise(heading.raw.lstrip("#")):
            end = last_line
            for later in headings[i + 1:]:
                if later.level <= heading.level:
                    end = later.line - 1
                    break
            return heading.line + 1, end
    return None


def section_numbered(text: str, title: str) -> list[tuple[int, str]] | None:
    span = section_span(text, title)
    if span is None:
        return None
    return [(n, line) for n, line in unfenced_numbered(text) if span[0] <= n <= span[1]]


def table_rows(numbered: list[tuple[int, str]]) -> list[tuple[int, list[str], list[str]]]:
    """``(line, header cells, row cells)`` for every body row of every table."""
    rows: list[tuple[int, list[str], list[str]]] = []
    block: list[tuple[int, str]] = []
    for number, line in numbered + [(0, "")]:
        if line.lstrip().startswith("|"):
            block.append((number, line))
            continue
        if len(block) >= 3:
            header = split_row_cells(block[0][1])
            for row_number, row in block[2:]:
                rows.append((row_number, header, split_row_cells(row)))
        block = []
    return rows


def column(header: list[str], name: str, default: int) -> int:
    for i, cell in enumerate(header):
        if name in normalise(cell):
            return i
    return default


def task_files(orchestration: Path, text: str) -> dict[int, Path]:
    """Task number to task file, from the Task Files table or the sibling files."""
    found: dict[int, Path] = {}
    rows = section_numbered(text, "Task Files")
    if rows is not None:
        for _, header, cells in table_rows(rows):
            joined = " ".join(cells)
            link = _LINK_RE.search(joined)
            number = re.match(r"\s*([0-9]+)", cells[0]) if cells else None
            if link and number:
                found[int(number.group(1))] = orchestration.parent / link.group(1)
        missing = [p for p in found.values() if not p.is_file()]
        if missing:
            raise InputError(f"{orchestration}: Task Files names a missing file: {missing[0]}")
        if found:
            return found
    for path in sorted(orchestration.parent.glob("*.md")):
        m = _TASK_NAME_RE.search(path.name)
        if m and _TASK_ID_RE.search(read_text(path)):
            found[int(m.group(1))] = path
    if not found:
        raise InputError(f"{orchestration}: no task files found (no Task Files links, no sibling task file)")
    return found


def header_value(text: str, pattern: re.Pattern[str]) -> re.Match[str] | None:
    for line in text.splitlines():
        m = pattern.match(line)
        if m:
            return m
    return None


def token_estimate(text: str) -> float | None:
    m = header_value(text, _TOKENS_RE)
    if m is None:
        return None
    value = float(m.group(1).replace(",", ""))
    unit = (m.group(2) or "").upper()
    return value * {"K": 1_000, "M": 1_000_000}.get(unit, 1)


def mode_of(text: str) -> tuple[str | None, int]:
    for number, line in unfenced_numbered(text):
        m = _MODE_RE.match(line)
        if m:
            return m.group(1), number
    span = section_span(text, "Execution Strategy")
    return None, (span[0] - 1 if span else 1)


def names_a_trigger(text: str) -> bool:
    rows = section_numbered(text, "Execution Strategy") or unfenced_numbered(text)
    for _, line in rows:
        reason = _REASON_RE.match(line)
        if reason and _TRIGGER_WORD_RE.search(reason.group(1)):
            return True
        if _CHECKED_RE.match(line) and _TRIGGER_WORD_RE.search(line):
            return True
    return False


def step_blocks(text: str, step: str) -> list[str]:
    """The text of each Execution Steps block numbered ``step``.

    ``### Step N`` headings are the steps when the section holds any, and the
    unindented numbered lines are otherwise. A block runs to the next step or
    heading and keeps its fenced lines. A numbered step also ends where an
    unindented paragraph follows a blank line, since that text left the list.
    """
    span = section_span(text, "Execution Steps")
    if span is None:
        return []
    lines = text.splitlines()
    unfenced = [(n, line) for n, line in unfenced_numbered(text) if span[0] <= n <= span[1]]
    by_heading = any(_STEP_HEADING_RE.match(line) for _, line in unfenced)
    pattern = _STEP_HEADING_RE if by_heading else _STEP_ITEM_RE
    blocks: list[str] = []
    start: int | None = None
    level = 6
    for number, line in unfenced + [(span[1] + 1, "# end")]:
        found = pattern.match(line)
        heading = _HEADING_RE.match(line)
        left_the_list = (
            not by_heading and line[:1].strip() != "" and number > 1 and not lines[number - 2].strip()
        )
        if start is not None and (
            found or left_the_list or (heading and len(heading.group(1)) <= level)
        ):
            blocks.append("\n".join(lines[start - 1:number - 1]))
            start = None
        if found and found.group(1) == step:
            start = number
            level = len(heading.group(1)) if heading else 6
    return blocks


def runs_in_lines(text: str) -> list[tuple[int, str | None]]:
    """``(line number, value)`` of every unfenced line labelled as the marker.

    The value is ``None`` when the label is not exactly ``**Runs In:**``.
    """
    found: list[tuple[int, str | None]] = []
    for number, line in unfenced_numbered(text):
        if not _RUNS_IN_LABEL_RE.match(line):
            continue
        m = _RUNS_IN_LINE_RE.match(line)
        found.append((number, _COMMENT_RE.sub("", m.group("value")).strip() if m else None))
    return found


def is_path(word: str) -> bool:
    """Whether a word of a step names a file or a folder. A slash command does not."""
    word = word.rstrip(".:!?")
    return "\\" in word or "/" in word[1:] or "_" in word or bool(_FILE_NAME_RE.search(word))


def marker_fault(value: str | None, text: str) -> str:
    """Why a marker line's value does not exempt its task, or ``""``."""
    m = _RUNS_IN_ANY_CAUSE_RE.match(value) if value is not None else None
    if m is None:
        return 'does not read "**Runs In:** main session, because step {n} {cause}"'
    cause, step = m.group("cause"), m.group("step")
    if cause not in RUNS_IN_CAUSES:
        return f'cause "{cause}" is not one of {", ".join(RUNS_IN_CAUSES)}'
    blocks = step_blocks(text, step)
    if not blocks:
        return f"cites step {step}, which its Execution Steps do not hold"
    evidence, words = RUNS_IN_CAUSES[cause]
    prose = (_WORD_RE.sub(lambda w: "" if is_path(w.group()) else w.group(), b) for b in blocks)
    if not any(evidence.search(block) for block in prose):
        return f"cites step {step}, which names no {words}"
    return ""


def task_marker(body: str) -> tuple[int, str | None, str] | None:
    """``(line, value, fault)`` of a task file's main-session marker, or ``None`` without one.

    An empty fault means the marker exempts the task.
    """
    markers = runs_in_lines(body)
    if not markers:
        return None
    line, value = markers[-1]
    if len(markers) > 1:
        return line, value, f"appears {len(markers)} times (declare it once)"
    return line, value, marker_fault(value, body)


def check_strategy(
    orch: Path, text: str, tasks: dict[int, Path]
) -> tuple[list[str], list[str]]:
    """The §1.1 findings and honoured main-session lines for one Orchestration."""
    opus: list[int] = []
    heavy: list[tuple[int, float]] = []
    findings: list[str] = []
    honoured: list[str] = []
    for number, path in sorted(tasks.items()):
        body = read_text(path)
        marker = task_marker(body)
        if marker:
            line, value, fault = marker
            if not fault:
                m = RUNS_IN_RE.match(value)
                honoured.append(
                    f"{orch}: main-session task {number} ({m.group('cause')}, step {m.group('step')})"
                )
                continue
            findings.append(f"{path}:{line}: [§1.1 strategy] task {number}: **Runs In:** {fault}")
        agent = header_value(body, _AGENT_RE)
        if agent and agent.group(1).casefold() == "opus":
            opus.append(number)
        tokens = token_estimate(body)
        if tokens is not None and tokens > _TOKEN_LIMIT:
            heavy.append((number, tokens))
    mode, line = mode_of(text)
    fired = []
    if len(opus) >= _OPUS_LIMIT:
        fired.append(f"{len(opus)} Opus tasks ({', '.join(map(str, opus))})")
    if heavy:
        fired.append("tasks over 50K (" + ", ".join(f"{n}: {t / 1000:g}K" for n, t in heavy) + ")")
    if fired and mode != "DELEGATED":
        findings.append(
            f"{orch}:{line}: [§1.1 strategy] {' and '.join(fired)} require DELEGATED, "
            f"but the mode is {mode or 'not declared'}"
        )
    if mode == "DELEGATED" and not names_a_trigger(text):
        findings.append(
            f"{orch}:{line}: [§1.1 strategy] DELEGATED names no trigger "
            "(add a Reason or Trigger line naming one of the four triggers)"
        )
    return findings, honoured


def plan_file_cell(cell: str, task_names: set[str]) -> tuple[bool, str]:
    """Whether a Required Context File cell names only plan files, and the first offender."""
    paths = [t for t in _CODE_SPAN_RE.findall(cell) if looks_like_path(t)]
    paths += _LINK_RE.findall(cell)
    if not paths:
        return bool(_PLAN_PROSE_RE.search(cell)), cell
    for raw in paths:
        name = normalise_path(raw).rsplit("/", 1)[-1]
        if name not in task_names and not _PLAN_FILE_RE.search(name):
            return False, raw
    return True, ""


def check_boundary(orch: Path, text: str, tasks: dict[int, Path]) -> list[str]:
    """The §1.3 findings for one DELEGATED Orchestration."""
    rows = section_numbered(text, "Required Context")
    if rows is None:
        return []
    names = {p.name for p in tasks.values()}
    findings = []
    for line, header, cells in table_rows(rows):
        index = column(header, "file", 1)
        cell = cells[index] if index < len(cells) else " ".join(cells)
        ok, offender = plan_file_cell(cell, names)
        if not ok:
            findings.append(
                f"{orch}:{line}: [§1.3 context-boundary] DELEGATED Required Context "
                f"names a non-plan file: {offender}"
            )
    return findings


def lint(orch: Path) -> tuple[list[str], int, list[str]]:
    """The findings, the task count and the honoured markers of one Orchestration."""
    text = read_text(orch)
    tasks = task_files(orch, text)
    findings, honoured = check_strategy(orch, text, tasks)
    if mode_of(text)[0] == "DELEGATED":
        findings += check_boundary(orch, text, tasks)
    return findings, len(tasks), honoured


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Lint an Orchestration's Execution Strategy (§1.1, §1.3).")
    p.add_argument("orchestrations", nargs="+", type=Path, help="session Orchestration files")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    findings: list[str] = []
    honoured: list[str] = []
    task_count = 0
    if said := double_at(*args.orchestrations):
        print(f"error: {said}")
        return 2
    try:
        for orch in args.orchestrations:
            found, count, marked = lint(orch)
            findings += found
            honoured += marked
            task_count += count
    except InputError as exc:
        print(f"error: {exc}")
        return 2
    print(
        f"orchestrations: {len(args.orchestrations)}, task files read: {task_count}, "
        f"main-session tasks: {len(honoured)}"
    )
    for line in honoured:
        print(line)
    for finding in findings:
        print(finding)
    if findings:
        print(f"findings: {len(findings)}")
        return 1
    print("clean: every strategy declaration and context boundary holds")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
