#!/usr/bin/env python3
"""Dispatch preflight set checks: overlap, prerequisites, siblings, decomposition, Outputs, Depends On,
spawn prompt and blind dispatch.

Eight subcommands, each a set comparison that prints the number of subjects
it saw before its verdict. Every subcommand exits 0 when its sets agree, 1
when it lists a difference, and 2 on unreadable or missing input.

``overlap --candidate <task file> [--running <task file>...]``
    Pass ``--running none``, or omit ``--running``, when no other task is
    running, and the check reports ``disjoint``. ``none`` is the empty-set token.
    It is accepted only as the sole value, and ``none`` beside a path exits 2.
    A candidate task's ``**Output:**`` paths are compared with a running task's.
    Two paths meet when equal or when one ends with the other on a
    path-component boundary. A folder path, one with a trailing slash, also meets
    the files under it, except an ``Outputs/`` folder. Each candidate path that meets a running path is
    listed per running task. ``write_targets`` reads the paths: every
    path-shaped word of each code span, so a conditional split pair written
    inside the span counts, and a bare file name takes the folder of the span's
    first path. Outside code spans it reads a word that holds a slash and names a
    file or a folder, and a file name with no slash only when nothing else was
    found. An empty ``**Output:**`` value, or one that
    ends in a colon, is read with the list under it. A task
    that yields no path exits 2, unless the value opens with ``none`` or ``n/a``,
    the declared empty set. A scaffold-time layer check imports
    ``write_targets``. Cannot see: a file named in words, and two spellings that
    differ other than by a leading prefix.

``prereq --sprint-plan <plan.md> [--sprint-folder <plan folder>]``
    The plan folder is the parent of the plan's nearest ``Sprint-NN-*`` folder.
    Pass ``--sprint-folder`` only to override it. A value that names the plan's
    own sprint folder, the older pinned form, prints a ``note:`` line and reads
    the plan folder. Every run that lists a folder prints a ``scope:`` line.
    Reads only the lines under the plan's ``## Prerequisites`` heading that
    name a prerequisite or depends on. A plan with no such heading prints
    ``not run`` and exits 2. Such a line that names a quantifier (all, every,
    any) and also enumerates sprints is compared with the member set the
    quantifier derives from the folder listing: every ``Sprint-NN-*`` folder
    except the plan's own, restricted to lower numbers when the line says prior,
    earlier, preceding or before. Sets are compared, never counts. A listing
    that is empty, or that lacks the plan's own Sprint-NN folder, is the wrong
    folder: the check prints ``not run`` and exits 2. A valid listing with no
    quantified line prints ``not checked`` and exits 0, never ``equal``. Cannot
    see: a quantifier scoped by other words ("all dispatch sprints") derives the
    whole listing, so its difference is a candidate for a human to read. Also a
    quantified edge outside that section, and a Prerequisites bullet that never
    says prerequisite or depends on.

``siblings --since <YYYY-MM-DD> --recoveries <file>... --edit-set <list file>``
    A sibling Recovery whose latest recorded date is on or after ``--since``
    lists, under ``## Files Modified``, a path that the edit or sweep set also
    names. ``--recoveries none`` is the empty set, for a session with no closed
    sibling yet. The list file holds one path per line. Paths match when equal or
    when one ends with the other on a path-component boundary. A Files Modified
    line yields each code span, and each word outside the spans that holds a
    slash or ends in an extension (words split at spaces, commas, semicolons and
    parentheses). Cannot see: a Recovery that records no date is skipped and
    counted, never read as clean, and a file named in prose with no slash and no
    extension.

``decomposition --matrix <file> --output <file> [--column N] [--heading-level N] [--heading-prefix P]``
    The set of decomposition rows (column ``N`` of each table row in the
    matrix, default 1) differs from the set of output section headings (level
    ``N``, default 2, optionally only those starting with ``P``). Both
    differences are listed. Names compare after case folding, whitespace
    collapsing, backtick removal and dropping a leading section number.

``upstream --candidate <task file> --plan-root <dir>``
    Each Required Context path into an ``Outputs/`` folder (a code span that
    holds an ``Outputs`` segment and ends in a file extension) is resolved
    against the live listing. Prints ``required-context output paths: N``,
    then one line per path. ``resolved`` means the path exists beside the task
    file, or exactly one file of that basename sits in an ``Outputs`` folder
    under the plan root. A path whose first segment is neither ``Outputs`` nor
    ``..`` also resolves when it exists under a folder above the task folder, up
    to the first folder that holds ``.git``, as a project-root-relative or
    plan-root-relative path does. Otherwise the basename's task-id prefix
    (``ABC-S01-02-03-``) is matched against every ``Outputs`` folder: one hit
    prints ``drift: {row} -> {live path}``, no hit prints ``missing: {row}``
    (the producer has not written the file), and two or more print
    ``ambiguous: {row} -> {list}`` and never pick one. Two files that share
    the basename also print ``ambiguous``. A basename with no task-id prefix
    and no file prints ``unresolved: {row}``. Exit 0 when every path resolved
    (also when N is 0), 1 on any other line, 2 on an unreadable candidate, a
    plan root that is not a folder, or a candidate with no Required Context
    section. Cannot see: an Output named in prose or by a glob or a
    placeholder, a path outside Required Context, and changed content under an
    unchanged name.

``depends --candidate <task file> --plan-root <dir>``
    Each producer on the candidate's ``**Depends On:**`` header line is looked up
    in the ``## Step Completion Status`` table of its session's Recovery. A task
    number, or a range such as ``1-5``, names a task of the candidate's own
    session, whose Recovery sits beside it. A full task id names a task whose
    Recovery is found by file name under the plan root. Entries are separated by
    commas, semicolons, ``&`` or the word "and". Text in parentheses is an
    annotation, but a task id or a cross-session target in it still counts. A
    value that runs onto the next line is ``unresolved:``. Prints ``depends-on entries: N``, then one line per
    producer: ``complete:``, ``not-complete:``, ``unresolved:`` (the entry names
    no task id, or no Recovery of that name exists) or ``ambiguous:`` (two or
    more Recovery files share the name). A producer is complete when its Status
    cell starts with the word COMPLETE. The later of two rows for one step
    counts. Exit 0 when every producer is complete (also when N is 0), 1 on any
    other line, 2 on an unreadable input, a candidate with no task id, or a plan
    root that is not a folder. Cannot see: a bare task number or a session id
    inside parentheses, and a COMPLETE row whose output was later deleted.

``prompt --prompt <file or -> [--skeleton <file>]``
    A filled spawn prompt, against the placeholders of its skeleton and the
    numbered HARD CONSTRAINTS of the template beside this script. ``-`` reads the
    prompt from stdin. The skeleton comes from ``--skeleton``, else from the one
    ``*-Orchestration.md`` beside the prompt's ``Task file:`` path, else (no
    Orchestration there, or one with no skeleton) from the template. A filled
    ``Task file:`` path must name a file. A placeholder is a ``{...}`` of the
    skeleton fence outside a one-line code span, so a token written inside
    backticks is literal and never reported. A shell variable such as
    ``${name}`` is not one either. The block text after ``Pinned
    blocks:``, up to the ``Scratch prefix:`` line above the HARD CONSTRAINTS, is
    not scanned; on that line itself only the skeleton line's own placeholders
    count. The placeholders of the dispatch addenda count the same way: the
    blocks that ``handlers/run.md`` adds on top of the skeleton, and the
    ``## ENVIRONMENT DISCIPLINE`` block of the dispatch reference.
    Prints ``skeleton:``, ``skeleton placeholders: N``, ``addendum
    placeholders: A`` and ``canonical constraints: M``, then a ``PLACEHOLDER``
    or ``MISSING`` line per finding. Exit 0 with none, 1 with any, 2 on
    unreadable input, a ``Task file:`` path that names no file, two
    Orchestrations in the task folder, no skeleton fence, or A or M of 0.
    Cannot see: a placeholder that neither the skeleton nor an addendum holds,
    and a constraint reworded after its first sentence.

``blind --candidate <task file> --recovery <Recovery file> [--blind-to <entries>] [--accept <row>]...
[--prompt <filled prompt>] [--env-source <file>] [--config <config.yaml>]``
    A task that must not see the values or findings its ``**Blind To:**`` line
    names: task numbers of its session, ``census:<name>`` and ``consumes:<name>``.
    With no entry it prints ``undeclared: <sentence>`` when the task reads as
    blind, else ``not blind``, and exits 0. PATHS: ``withheld:`` for a Required
    Context row that names a Recovery file, the session Orchestration (when an
    entry is a census or consumes name) or the Output of a listed task, then one
    ``withheld paths:`` line with every path the entries withhold. CONTENT:
    ``holds: <file>:<line>`` where the task file, the environment source or a
    Required Context file holds a recorded value as a whole token, or a line of
    40 or more characters of a listed task's Output (its split parts and the
    files its glob or folder names included). An all-digit value under
    three digits prints ``look:`` and does not fail. ``unresolved:`` names a row
    or entry that cannot be read. PROMPT: every line comes from the skeleton, one
    of the run handler's ENVIRONMENT DISCIPLINE, BLIND DISPATCH or write-by
    fences, the runner's status block, the template's numbered HARD CONSTRAINTS
    or the task file, and every filled placeholder meets its rule, else ``relay:``. ``conflict:`` marks a census the
    task itself names, or a task that runs in the main session. Without
    ``--prompt``, a row under ``Outputs/``, or one a task of the session is to
    write, prints ``pending:`` while its file is not there and does not fail. A line of a listed task's
    Output that its own task file holds is no finding. An ``--accept`` row, or the ``<file>:<line>`` of one
    ``holds:`` line, turns its own line into ``accepted:``. A withheld row accepted opens its whole file, and one
    ``released paths:`` line names each such file. Exit 1 on a ``withheld``,
    ``holds``, ``unresolved``, ``relay`` or ``conflict`` line, 2 on unreadable
    input. Cannot see: a value reworded or derived, a finding shorter than 40
    characters, and free text that uses only words the task file holds where a
    rule asks for task-file text.
"""

from __future__ import annotations

import argparse
import glob
import os
import re
import sys
from datetime import date
from pathlib import Path
from typing import NamedTuple

sys.dont_write_bytecode = True

from file_checks import exists, is_dir, is_file
from markdown_parser import fenced_lines, split_row_cells
from parse_plans import normalize_status

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)")
_SEPARATOR_CELL_RE = re.compile(r"^:?-{3,}:?\Z")
_FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)")
_SPACE_RE = re.compile(r"\s+")
_COMMENT_RE = re.compile(r"<!--.*?-->")
_CODE_SPAN_RE = re.compile(r"`([^`]+)`")
# The separators between two paths written outside code spans.
_TOKEN_SPLIT_RE = re.compile(r"[\s,;()]+")
# Bold, italic-star and quote marks around such a path. Underscores stay: ``__init__.py``.
_TOKEN_WRAPPERS = "*\"'"
_OUTPUT_LINE_RE = re.compile(r"^\s*\*\*Output:\*\*")
_EXTENSION_RE = re.compile(r"\.[A-Za-z0-9]+\Z")
# A later word of a span is a file only when its extension holds a letter: ``2.1`` is not one.
_FILE_WORD_RE = re.compile(r"\.[A-Za-z0-9]*[A-Za-z][A-Za-z0-9]*\Z")
# One entry of a list of allowed reads: a path without a glob, a quote or a blank, and the lines or the heading behind it.
_READ_ENTRY_RE = re.compile(
    r"(?P<path>(?:[A-Za-z]:(?=[\\/])|\{(?:plugin|project|planwise)_root\})?[^\x00-\x20*?\[\]{}<>()|\"'`\u2018-\u201f\u00a7:;#]+)"
    r"(?::\d+(?:-\d+)?|#(?P<heading>[\w.-]+))?")
_READ_MARK_RE = re.compile(r"[ ()\[\]']")
_ABBREVIATIONS = frozenset({"e.g", "i.e"})
# An Output value that declares no write at all: it opens with ``none`` or ``n/a``.
_NO_OUTPUT_RE = re.compile(r"(?:none|n/a)(?=\s*(?:$|[(.,;:–—]|-\s))", re.IGNORECASE)
# A code span that opens with one of these is a command, and it names no write.
_COMMAND_WORDS = frozenset({
    "bash", "claude", "gh", "git", "make", "node", "npm", "npx", "powershell",
    "pwsh", "py", "pytest", "python", "python3", "ruff", "sh", "uv",
})
_LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+")
_DATE_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_PREREQ_LINE_RE = re.compile(r"\b(prerequisites?|depends on)\b", re.IGNORECASE)
_QUANTIFIER_RE = re.compile(r"\b(all|every|any)\b", re.IGNORECASE)
_PRIOR_RE = re.compile(r"\b(prior|earlier|preceding|before)\b", re.IGNORECASE)
# The sign of a sprint range, and one number or range. A number of four digits or more is a year or a count.
_SPRINT_NUMBER = r"\d{1,3}(?!\d)"
_SPRINT_TO = r"\s*(?:[–—-]|\b(?:to|through|thru)\b)\s*"
# The second end may repeat the word Sprint, but not after a spaced dash: that one can be punctuation.
_SPRINT_AGAIN = r"(?:\s*\b(?:to|through|thru)\b\s*|[–-])Sprints?[\s-]*"
_SPRINT_RANGE = rf"({_SPRINT_NUMBER})(?:(?:{_SPRINT_TO}|{_SPRINT_AGAIN})({_SPRINT_NUMBER}))?"
# A comma with "and" or "&" goes on with a list of two numbers or more. After one number a clause follows.
_SERIAL_COMMA = r"\s*,\s*(?:and\b|&)"
_SPRINT_LIST_RE = re.compile(
    rf"\bSprints?[\s-]*({_SPRINT_NUMBER}(?={_SERIAL_COMMA})"
    rf"|(?:{_SPRINT_RANGE}(?:{_SERIAL_COMMA}\s*|\s*(?:,|&|\band\b)\s*)?)+)",
    re.IGNORECASE,
)
# A short form (S01, ES7) stands alone: never the segment of a hyphenated task
# id such as ABC-S04-01. A second short form after a range sign closes a range.
_SHORT_SPRINT_RE = re.compile(
    rf"(?<![\w-])E?S(\d{{1,2}})(?!\w|-\d)(?:{_SPRINT_TO}E?S(\d{{1,2}})(?!\w|-\d))?"
)
_RANGE_RE = re.compile(_SPRINT_RANGE, re.IGNORECASE)
_FOLDER_RE = re.compile(r"^Sprint-(\d+)")
_SECTION_NUMBER_RE = re.compile(r"^\d+(?:\.\d+)*\.?\s+")
# A task id: letters and digits, -S, sprint, session, task number, an optional letter, then a hyphen.
_TASK_ID_RE = re.compile(r"^([A-Za-z0-9]+-S\d+-\d+-\d+[A-Za-z]?)-")
_PLACEHOLDER_CHARS = frozenset("*?{}[]<>")
# A Depends On value: the spellings that name no producer, and the shapes that name one.
_NO_PRODUCER = frozenset({"", "-", "–", "—", "∅", "none", "n/a"})
_PARENTHETICAL_RE = re.compile(r"\([^()]*\)")
_ENTRY_SPLIT_RE = re.compile(r"[,;&]|\s+and\s+", re.IGNORECASE)
_REMOTE_PREFIX_RE = re.compile(r"^cross-(?:session|sprint)\s*:\s*", re.IGNORECASE)
# A session id such as ABC-S01-02, or ABC-META-S01-02 in a Meta-plan.
_SESSION_ID = r"[A-Za-z0-9]+(?:-META)?-S\d+-\d+"
_FULL_ID_RE = re.compile(rf"^({_SESSION_ID})-(\d+[A-Za-z]?)\Z")
_LEADING_ID_RE = re.compile(rf"^({_SESSION_ID})-\d+[A-Za-z]?\b")
_LOCAL_ENTRY_RE = re.compile(r"^(?:tasks?\s+)?(\d+[A-Za-z]?)\Z", re.IGNORECASE)
_RANGE_ENTRY_RE = re.compile(r"^(?:tasks?\s+)?(\d{1,2})\s*(?:[–—-]|\bto\b)\s*(\d{1,2})\Z", re.IGNORECASE)
_STEP_RE = re.compile(r"^(\d+)([A-Za-z]?)\Z")
# What an annotation in parentheses can still name: a task id, or a cross-session target.
_NOTED_ID_RE = re.compile(rf"(?<![\w-]){_SESSION_ID}-\d+[A-Za-z]?(?!\w)")
_NOTED_TARGET_RE = re.compile(
    r"cross-(?:session|sprint)\s*:\s*(?:Sprint-\d+|[A-Za-z0-9]+(?:-META)?-S\d+(?:-\d+)*[A-Za-z]?)", re.IGNORECASE
)
# The skeleton the ``prompt`` check reads, and the shapes it reads there.
_ORCHESTRATION_TEMPLATE = Path(__file__).resolve().parent.parent / "templates" / "orchestration.md"
# The dispatch addenda: the blocks the run handler adds on top of a filled skeleton,
# and the environment block of the dispatch reference. Their placeholders count too.
_RUN_HANDLER = Path(__file__).resolve().parent.parent / "handlers" / "run.md"
_ENVIRONMENT_REFERENCE = (
    Path(__file__).resolve().parent.parent
    / "references"
    / "agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md"
)
_ADDENDA_OPENER_RE = re.compile(r"addenda go on top of the filled skeleton")
_ENVIRONMENT_HEADING = "## ENVIRONMENT DISCIPLINE"
# A one-line addendum written in a code span, such as ``Recovery file: {path}``.
_LABEL_SPAN_RE = re.compile(r"`([A-Z][A-Za-z ]*: \{[^`{}]+\})`")
# A shell variable in a pasted command, such as ``${name}``, is never a placeholder.
_SHELL_VARIABLE_RE = re.compile(r"\$\{[^{}]*\}")
_SKELETON_HEADING_RE = re.compile(r"^##\s+Spawn-Prompt Skeleton\b")
_TOP_HEADING_RE = re.compile(r"^#{1,2}\s")
# A code span that opens and closes on one line: the way to write a token literally.
_CODE_RUN_RE = re.compile(r"(?<!`)(`+)(?!`)[\s\S]*?(?<!`)\1(?!`)")
# A line that ends the paragraph before it, so no code span reaches past it.
_BLOCK_BREAK_RE = re.compile(r"^\s*(?:$|```|~~~|#|[-*+]\s|\d+\.\s)")
_TASK_FILE_RE = re.compile(r"^Task file:[ \t]*(\S[^\r\n]*?)[ \t]*$", re.MULTILINE)
_NUMBERED_ITEM_RE = re.compile(r"^(\d+)\.\s+(.*)")
# The openings of a line that starts something new after a header value.
_NOT_A_CONTINUATION = ("**", "#", "---", "<!--", "|", ">")


# --- shared parsing ---------------------------------------------------------


def normalise(text: str) -> str:
    """Fold case, drop backticks and collapse whitespace."""
    return _SPACE_RE.sub(" ", text.replace("`", "")).strip().casefold()


def normalise_path(path: str) -> str:
    """Forward slashes, no leading ``./``, no surrounding space."""
    path = path.strip().replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    return path


def looks_like_path(token: str) -> bool:
    """A code span is a path when it holds a slash or ends in an extension."""
    token = token.strip()
    if not token or " " in token:
        return False
    return "/" in token or "\\" in token or bool(_EXTENSION_RE.search(token))


def span_path(span: str) -> str | None:
    """The path a code span names, or ``None``. A span names a path when its first word looks
    like one, so the text the plan writer puts after a path inside the span does not hide it."""
    words = span.split(None, 1)
    return words[0] if words and looks_like_path(words[0]) else None


def unfenced(lines: list[str]) -> list[str]:
    """Drop fenced code blocks, fence lines included.

    CommonMark rule: a fence opens on three or more backticks or tildes, indented
    at most three spaces. Only a run of the same character, at least as long and
    followed by nothing but spaces, closes it. A backtick opener whose info string
    holds a backtick is not a fence. An unclosed fence runs to the end of input.
    """
    out: list[str] = []
    fence: str | None = None
    for line in lines:
        m = _FENCE_OPEN_RE.match(line)
        if fence is None:
            if m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
                fence = m.group(1)
                continue
            out.append(line)
        elif m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not m.group(2).strip():
            fence = None
    return out


def section_lines(text: str, heading: str, level: int | None = None) -> list[str] | None:
    """Lines under the first heading whose text contains ``heading``; ``None`` if absent.

    With ``level``, the heading has that depth and reads exactly ``heading``, its
    section number and HTML comments aside. A title or a longer heading that holds
    the same word then claims nothing.
    """
    lines = unfenced(text.splitlines())
    want = normalise(heading)
    for i, line in enumerate(lines):
        m = _HEADING_RE.match(line)
        if not m:
            continue
        depth = len(m.group(1))
        if level is None:
            found = want in normalise(m.group(2))
        else:
            found = depth == level and section_name(_COMMENT_RE.sub("", m.group(2))) == want
        if found:
            out = []
            for rest in lines[i + 1:]:
                n = _HEADING_RE.match(rest)
                if n and len(n.group(1)) <= depth:
                    break
                out.append(rest)
            return out
    return None


def table_rows(lines: list[str]) -> list[list[str]]:
    """Body rows of every table in ``lines``: header and separator rows dropped."""
    rows: list[list[str]] = []
    block: list[str] = []
    for line in lines + [""]:
        if line.lstrip().startswith("|"):
            block.append(line)
            continue
        if len(block) >= 2:
            for row in block[1:]:
                cells = split_row_cells(row)
                if cells and not all(_SEPARATOR_CELL_RE.match(c) for c in cells if c):
                    rows.append(cells)
        block = []
    return rows


# --- overlap ----------------------------------------------------------------


def output_paths(text: str) -> set[str] | None:
    """Paths in a task file's ``**Output:**`` line; ``None`` when no such line exists."""
    for line in text.splitlines():
        if _OUTPUT_LINE_RE.match(line):
            return {normalise_path(p) for t in _CODE_SPAN_RE.findall(line) if (p := span_path(t)) is not None}
    return None


def _file_words(text: str) -> list[str]:
    """The words of ``text`` that name a file or a folder: an extension, or a closing slash."""
    words = (
        normalise_path(w.lstrip(_TOKEN_WRAPPERS).rstrip(_TOKEN_WRAPPERS + ".:"))
        for w in _TOKEN_SPLIT_RE.split(text)
    )
    return [w for w in words
            if w.strip("/") and w.casefold() not in _ABBREVIATIONS
            and (w.endswith("/") or _FILE_WORD_RE.search(w))]


def _span_targets(span: str) -> list[str]:
    """Every path one code span of an ``**Output:**`` value can name.

    The first word counts as ``output_paths`` reads it. A later word counts when
    it names a file or a folder, so ``and/or`` in prose is not a path. A later
    word with no slash takes the folder of the span's first path.
    """
    found: list[str] = []
    folder = ""
    head = span.split(None, 1)
    if head and head[0].casefold() in _COMMAND_WORDS:
        return found
    first = span_path(span)
    if first is not None:
        found.append(normalise_path(first))
        span = span.split(None, 1)[1] if len(span.split(None, 1)) > 1 else ""
    for word in _file_words(span):
        if found and not folder and "/" in found[0]:
            folder = found[0].rsplit("/", 1)[0]
        found.append(f"{folder}/{word}" if folder and "/" not in word else word)
    return found


def _output_value(text: str) -> list[str] | None:
    """The ``**Output:**`` value, with the list under an empty one or one that ends in a colon.

    ``None`` with no Output line.
    """
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = _OUTPUT_LINE_RE.match(line)
        if not m:
            continue
        value = line[m.end():].strip()
        if value and not value.endswith(":"):
            return [value]
        items: list[str] = []
        for rest in lines[i + 1:]:
            if _LIST_ITEM_RE.match(rest):
                items.append(_LIST_ITEM_RE.sub("", rest))
            elif items and rest[:1].isspace():
                items.append(rest.strip())
            elif rest.strip():
                break
        return [value, *items] if value else items
    return None


def write_targets(text: str, keep_locators: bool = False) -> set[str] | None:
    """Every path a task's ``**Output:**`` value can write, for a disjointness check.

    Wider than ``output_paths``, which names the declared set: a conditional
    split pair written inside a span counts here, and so does a path written
    with no code span. ``None`` when no Output line exists. ``keep_locators``
    keeps a folder that only says where the named files go.
    """
    values = _output_value(text)
    if values is None:
        return None
    found = {path for value in values for span in _CODE_SPAN_RE.findall(value) for path in _span_targets(span)}
    outside = [_CODE_SPAN_RE.sub(" ", value) for value in values]
    if declares_no_output(text):  # a parenthetical there explains; it names no write
        outside = [_PARENTHETICAL_RE.sub(" ", value) for value in outside]
    words = [word for value in outside for word in _file_words(value)]
    found |= {word for word in words if "/" in word}
    if not found:
        found = set(words)
    found = {path for path in found if path.casefold() != "n/a"}
    return found if keep_locators else found - _locator_folders(found)


def _locator_folders(targets: set[str]) -> set[str]:
    """Folders that only say where the named files go, so they cover no write of their own.

    A folder is one when the set also holds a bare file name, or a file under it.
    An ``Outputs/`` folder is kept: it covers nothing (``folder_covers``).
    """
    files = [path for path in targets if not path.endswith("/")]
    bare = any("/" not in path for path in files)
    return {
        folder for folder in targets
        if folder.endswith("/") and not _is_outputs_folder(folder)
        and (bare or any(f"/{folder}" in f"/{path}" for path in files))
    }


def _is_outputs_folder(folder: str) -> bool:
    return folder.rstrip("/").rsplit("/", 1)[-1] == "Outputs"


def folder_covers(folder: str, path: str) -> bool:
    """Whether a write target with a trailing slash holds ``path``.

    ``Outputs/`` never does: every task writes its own report there.
    """
    return folder.endswith("/") and not _is_outputs_folder(folder) and f"/{folder}" in f"/{path}"


def shared_writes(first: set[str], second: set[str]) -> set[str]:
    """Paths of ``first`` that meet a path of ``second``, or that hold or sit in one of its folders."""
    return {
        a for a in first
        if any(paths_meet(a, b) or folder_covers(a, b) or folder_covers(b, a) for b in second)
    }


def declares_no_output(text: str) -> bool:
    """Whether the ``**Output:**`` value opens with ``none`` or ``n/a``."""
    values = _output_value(text)
    if not values:
        return False
    value = values[0].replace("`", "").replace("*", "").strip()
    return bool(_NO_OUTPUT_RE.match(value))


def overlap(candidate: set[str], running: dict[str, set[str]]) -> dict[str, set[str]]:
    """Candidate paths that meet a running task's path, only for tasks with at least one."""
    shared = {name: shared_writes(candidate, paths) for name, paths in running.items()}
    return {name: paths for name, paths in shared.items() if paths}


def empty_set_token(paths: list[Path], flag: str) -> tuple[list[Path], str | None]:
    """Map a sole ``none`` (any case) to the empty list.

    Returns the paths and ``None``, or the paths and an error line when ``none``
    sits beside other paths, because the caller cannot tell which was meant.
    """
    if not any(str(p).lower() == "none" for p in paths):
        return paths, None
    if len(paths) == 1:
        return [], None
    return paths, f"error: {flag} none is the empty set and cannot be combined with other paths"


def _cmd_overlap(args: argparse.Namespace) -> int:
    running, problem = empty_set_token(args.running, "--running")
    if problem:
        print(problem)
        return 2
    texts = {}
    for path in [args.candidate, *running]:
        try:
            texts[str(path)] = path.read_text(encoding="utf-8")
        except OSError as exc:
            print(f"error: {exc}")
            return 2
    parsed = {name: write_targets(text) for name, text in texts.items()}
    missing = [name for name, paths in parsed.items() if paths is None]
    if missing:
        for name in missing:
            print(f"error: no **Output:** line in {name}")
        return 2
    unread = [name for name, paths in parsed.items() if not paths and not declares_no_output(texts[name])]
    if unread:
        for name in unread:
            print(f"error: no output path parsed in {name}")
        return 2
    candidate = parsed.pop(str(args.candidate))
    print(f"candidate output paths: {len(candidate)}")
    print(f"running tasks: {len(parsed)}, output paths: {sum(len(p) for p in parsed.values())}")
    shared = overlap(candidate, parsed)
    if not shared:
        print("disjoint: no running task shares an output path")
        return 0
    for name, paths in shared.items():
        print(f"shared with {name}: {len(paths)}")
        for path in sorted(paths):
            print(f"  {path}")
    return 1


# --- prereq -----------------------------------------------------------------


def enumerated_sprints(line: str) -> set[int]:
    """Sprint numbers a line enumerates, ranges expanded.

    A short count after a list or a range sign ("Sprints 01, 02, and 3 signoffs") reads as a sprint. The
    text gives no sign to tell the two apart. One sprint too many is reported, one too few is not.
    """
    found: set[int] = set()
    for m in _SPRINT_LIST_RE.finditer(line):
        for r in _RANGE_RE.finditer(m.group(1)):
            lo = int(r.group(1))
            hi = int(r.group(2)) if r.group(2) else lo
            found.update(range(min(lo, hi), max(lo, hi) + 1))
    for m in _SHORT_SPRINT_RE.finditer(line):
        lo = int(m.group(1))
        hi = int(m.group(2)) if m.group(2) else lo
        found.update(range(min(lo, hi), max(lo, hi) + 1))
    return found


def folder_sprints(folder: Path) -> set[int]:
    """Sprint numbers of the ``Sprint-NN-*`` directories directly under ``folder``."""
    out = set()
    for child in folder.iterdir():
        m = _FOLDER_RE.match(child.name)
        if child.is_dir() and m:
            out.add(int(m.group(1)))
    return out


def own_sprint_folder(plan: Path) -> Path | None:
    """The plan's nearest ``Sprint-NN-*`` folder."""
    for parent in plan.resolve().parents:
        if _FOLDER_RE.match(parent.name):
            return parent
    return None


def own_sprint(plan: Path) -> int | None:
    """The plan's own sprint number, read from its nearest ``Sprint-NN-*`` folder."""
    folder = own_sprint_folder(plan)
    return int(_FOLDER_RE.match(folder.name).group(1)) if folder else None


def derived_members(line: str, listing: set[int], own: int | None) -> set[int]:
    """The member set a quantified edge derives from the folder listing."""
    members = {n for n in listing if n != own}
    if own is not None and _PRIOR_RE.search(line):
        members = {n for n in members if n < own}
    return members


def _cmd_prereq(args: argparse.Namespace) -> int:
    folder = args.sprint_folder
    try:
        text = args.sprint_plan.read_text(encoding="utf-8")
        own_folder = own_sprint_folder(args.sprint_plan)
        if folder is None:
            if own_folder is None:
                print("not run: the Sprint Plan is in no Sprint-NN folder, so pass --sprint-folder with the plan folder")
                return 2
            folder = own_folder.parent
        elif own_folder is not None and folder.resolve() == own_folder:
            # Orchestrations scaffolded earlier pin the sprint's own folder.
            folder = own_folder.parent
            print(
                "note: --sprint-folder names this plan's own Sprint-NN folder (the older pinned form); "
                f"reading the plan folder {folder}"
            )
        listing = folder_sprints(folder)
    except OSError as exc:
        print(f"error: {exc}")
        return 2
    own = own_sprint(args.sprint_plan)
    section = section_lines(text, "Prerequisites", level=2)
    print(f"sprint folders listed: {len(listing)}")
    print("scope: sprint-level prerequisite lines under the Sprint Plan's ## Prerequisites heading, no line elsewhere in the plan")
    if section is None:
        print(f"not run: no Prerequisites section in {args.sprint_plan}")
        return 2
    lines = [ln for ln in section if _PREREQ_LINE_RE.search(ln)]
    print(f"prerequisite lines: {len(lines)}")
    if not listing or (own is not None and own not in listing):
        print("not run: --sprint-folder must be the plan folder that holds this plan's Sprint-NN folder")
        return 2
    checked = 0
    failed = False
    for line in lines:
        enumerated = enumerated_sprints(line)
        if not _QUANTIFIER_RE.search(line) or not enumerated:
            continue
        checked += 1
        derived = derived_members(line, listing, own)
        extra, absent = enumerated - derived, derived - enumerated
        if extra or absent:
            failed = True
            print(f"difference on: {line.strip()}")
            print(f"  enumerated, not derived: {sorted(extra)}")
            print(f"  derived, not enumerated: {sorted(absent)}")
    print(f"quantified lines with an enumeration: {checked}")
    if failed:
        return 1
    if checked == 0:
        print("not checked: no quantified prerequisite line enumerates sprints")
        return 0
    print("equal: every quantified enumeration matches its derived set")
    return 0


# --- siblings ---------------------------------------------------------------


def latest_date(text: str) -> date | None:
    """The latest ISO date written anywhere in ``text``."""
    dates = []
    for m in _DATE_RE.finditer(text):
        try:
            dates.append(date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
        except ValueError:
            continue
    return max(dates) if dates else None


def bare_path_tokens(text: str) -> set[str]:
    """Paths written outside a code span on one line of ``text``."""
    paths = set()
    outside = _CODE_SPAN_RE.sub(" ", text).strip().lstrip("-*")
    for token in _TOKEN_SPLIT_RE.split(outside):
        token = token.rstrip(".:").strip(_TOKEN_WRAPPERS).rstrip(".:")
        if token.startswith("[") and token.endswith("]"):
            token = token[1:-1]  # a pair only: ``[id]/page.tsx`` keeps its bracket
        if looks_like_path(token):
            paths.add(normalise_path(token))
    return paths


def files_modified(text: str) -> set[str]:
    """Paths under a Recovery's ``## Files Modified`` heading."""
    lines = section_lines(text, "Files Modified") or []
    paths = set()
    for line in lines:
        paths.update(normalise_path(s) for s in _CODE_SPAN_RE.findall(line) if looks_like_path(s))
        paths.update(bare_path_tokens(line))
    return paths


def read_list(path: Path) -> set[str]:
    """One path per line; blank lines and ``#`` comments skipped."""
    out = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            out.add(normalise_path(line))
    return out


def paths_meet(a: str, b: str) -> bool:
    """Equal, or one ends with the other on a path-component boundary."""
    if a == b:
        return True
    longer, shorter = (a, b) if len(a) > len(b) else (b, a)
    return longer.endswith("/" + shorter)


def intersect(modified: set[str], edit_set: set[str]) -> set[str]:
    """Modified paths that meet some edit-set path."""
    return {m for m in modified if any(paths_meet(m, e) for e in edit_set)}


def _cmd_siblings(args: argparse.Namespace) -> int:
    try:
        since = date.fromisoformat(args.since)
    except ValueError:
        print(f"error: --since is not YYYY-MM-DD: {args.since}")
        return 2
    recoveries, problem = empty_set_token(args.recoveries, "--recoveries")
    if problem:
        print(problem)
        return 2
    try:
        edit_set = read_list(args.edit_set)
        texts = {str(p): p.read_text(encoding="utf-8") for p in recoveries}
    except OSError as exc:
        print(f"error: {exc}")
        return 2
    print(f"edit-set paths: {len(edit_set)}")
    print(f"recoveries given: {len(texts)}")
    in_window = undated = 0
    hits: dict[str, set[str]] = {}
    for name, text in texts.items():
        latest = latest_date(text)
        if latest is None:
            undated += 1
            print(f"skipped, no date recorded: {name}")
            continue
        if latest < since:
            continue
        in_window += 1
        found = intersect(files_modified(text), edit_set)
        if found:
            hits[name] = found
    print(f"recoveries on or after {since.isoformat()}: {in_window}, undated: {undated}")
    if not hits:
        print("none: no sibling Files Modified path meets the edit set")
        return 0
    for name, found in hits.items():
        print(f"intersecting files in {name}: {len(found)}")
        for path in sorted(found):
            print(f"  {path}")
    return 1


# --- decomposition ----------------------------------------------------------


def section_name(text: str) -> str:
    """Normalised name with any leading section number dropped."""
    return normalise(_SECTION_NUMBER_RE.sub("", text.strip()))


def matrix_rows(text: str, column: int) -> set[str]:
    """Normalised cell ``column`` (1-based) of every table body row."""
    rows = table_rows(unfenced(text.splitlines()))
    return {section_name(r[column - 1]) for r in rows if len(r) >= column and r[column - 1].strip()}


def output_sections(text: str, level: int, prefix: str) -> set[str]:
    """Normalised headings of exactly ``level`` that start with ``prefix``."""
    out = set()
    for line in unfenced(text.splitlines()):
        m = _HEADING_RE.match(line)
        if m and len(m.group(1)) == level and m.group(2).replace("`", "").strip().startswith(prefix):
            out.add(section_name(m.group(2)))
    return out


def _cmd_decomposition(args: argparse.Namespace) -> int:
    try:
        rows = matrix_rows(args.matrix.read_text(encoding="utf-8"), args.column)
        sections = output_sections(args.output.read_text(encoding="utf-8"), args.heading_level, args.heading_prefix)
    except OSError as exc:
        print(f"error: {exc}")
        return 2
    print(f"decomposition rows: {len(rows)}")
    print(f"output sections: {len(sections)}")
    rows_only, sections_only = rows - sections, sections - rows
    if not rows_only and not sections_only:
        print("both differences empty")
        return 0
    print(f"rows with no section: {len(rows_only)}")
    for name in sorted(rows_only):
        print(f"  {name}")
    print(f"sections with no row: {len(sections_only)}")
    for name in sorted(sections_only):
        print(f"  {name}")
    return 1


# --- upstream ---------------------------------------------------------------


def required_context_outputs(text: str) -> list[str] | None:
    """``Outputs/`` file paths in the Required Context section, in order, once each.

    ``None`` when the text has no Required Context heading. A code span that holds a
    glob or a placeholder character is skipped, because it names no one file.
    """
    lines = section_lines(text, "required context")
    if lines is None:
        return None
    found: list[str] = []
    for line in lines:
        for token in _CODE_SPAN_RE.findall(line):
            path = normalise_path(token)
            if "Outputs" not in path.split("/") or not _EXTENSION_RE.search(path):
                continue
            if _PLACEHOLDER_CHARS & set(path) or path in found:
                continue
            found.append(path)
    return found


def outputs_index(plan_root: Path) -> dict[str, list[str]]:
    """Basename to the plan-root-relative paths of every file under an ``Outputs`` folder."""
    index: dict[str, list[str]] = {}
    for dirpath, dirs, files in os.walk(plan_root):
        dirs.sort()  # walk folders in name order, so every list built here is stable on every OS
        rel_dir = Path(dirpath).relative_to(plan_root).as_posix()
        if "Outputs" not in rel_dir.split("/"):
            continue
        for name in sorted(files):
            if not name.endswith(BLIND_PROMPT_SUFFIX):
                index.setdefault(name, []).append(f"{rel_dir}/{name}")
    return index


def _project_folders(task_dir: Path):
    """The folders above ``task_dir``, ending at the first that holds ``.git``.

    A linked worktree sits under the main checkout, whose files are not its own.
    """
    for base in task_dir.resolve().parents:
        yield base
        if (base / ".git").exists():
            return


def classify_output(row: str, task_dir: Path, index: dict[str, list[str]]) -> tuple[str, str]:
    """Verdict and detail for one Required Context Output path.

    The verdict is ``resolved``, ``drift``, ``missing``, ``ambiguous`` or ``unresolved``.
    The detail is the live path (drift) or the comma-joined candidates (ambiguous).
    """
    if is_file(task_dir / row):
        return "resolved", ""
    if row.split("/", 1)[0] not in ("Outputs", "..") and any(is_file(base / row) for base in _project_folders(task_dir)):
        return "resolved", ""
    name = row.rsplit("/", 1)[-1]
    same = index.get(name, [])
    if len(same) == 1:
        return "resolved", ""
    if len(same) > 1:
        return "ambiguous", ", ".join(sorted(same))
    match = _TASK_ID_RE.match(name)
    if not match:
        return "unresolved", ""
    prefix = match.group(1) + "-"
    hits = sorted(path for live, paths in index.items() if live.startswith(prefix) for path in paths)
    if not hits:
        return "missing", ""
    if len(hits) == 1:
        return "drift", hits[0]
    return "ambiguous", ", ".join(hits)


def _cmd_upstream(args: argparse.Namespace) -> int:
    try:
        text = args.candidate.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"error: {exc}")
        return 2
    if not args.plan_root.is_dir():
        print(f"error: --plan-root is not a folder: {args.plan_root}")
        return 2
    rows = required_context_outputs(text)
    if rows is None:
        print(f"error: no Required Context section in {args.candidate}")
        return 2
    print(f"required-context output paths: {len(rows)}")
    index = outputs_index(args.plan_root)
    failed = False
    for row in rows:
        verdict, detail = classify_output(row, args.candidate.parent, index)
        if verdict == "resolved":
            print(f"resolved: {row}")
            continue
        failed = True
        print(f"{verdict}: {row} -> {detail}" if detail else f"{verdict}: {row}")
    return 1 if failed else 0


# --- depends ----------------------------------------------------------------


def header_field(text: str, name: str) -> tuple[str, str]:
    """A ``**Name:**`` header value and the line after it; both empty when absent.

    Reads above the first ``## `` heading. The field starts a line or follows a
    ``|``. For an empty value, the line returned is the next non-blank one.
    """
    pattern = re.compile(rf"(?:^|\|)\s*\*\*{re.escape(name)}(?::\*\*|\*\*:)", re.IGNORECASE)
    lines = unfenced(text.splitlines())
    for i, line in enumerate(lines):
        if line.startswith("## "):
            break
        m = pattern.search(line)
        if not m:
            continue
        value = _COMMENT_RE.sub("", line[m.end() :]).split("| **")[0].strip()
        rest = lines[i + 1 :]
        after = rest[:1] if value else [ln for ln in rest if ln.strip()][:1]
        return value, after[0] if after else ""
    return "", ""


def runs_on(following: str) -> bool:
    """True when the line after a header value continues it: a list item or loose text."""
    following = following.strip()
    return bool(following) and not following.startswith(_NOT_A_CONTINUATION)


def depends_entries(cell: str) -> list[str]:
    """The entries of one Depends On value, empty spellings dropped.

    Text in parentheses is an annotation. A task id or a ``cross-session:`` or
    ``cross-sprint:`` target inside it still counts as an entry.
    """
    text = cell.replace("`", "").replace("**", "")
    annotations: list[str] = []
    found = 1
    while found:  # inner brackets first, so a nested annotation goes too
        annotations += _PARENTHETICAL_RE.findall(text)
        text, found = _PARENTHETICAL_RE.subn("", text)
    parts = [part.strip() for part in _ENTRY_SPLIT_RE.split(text)]
    for note in annotations:
        parts += _NOTED_ID_RE.findall(note)
        parts += [hit for hit in _NOTED_TARGET_RE.findall(note) if not _NOTED_ID_RE.search(hit)]
    return [part for part in parts if part.casefold() not in _NO_PRODUCER]


def step_key(cell: str) -> tuple[int, str] | None:
    """``(number, letter)`` of a task number or a Step cell, ``None`` when it holds neither."""
    text = _PARENTHETICAL_RE.sub("", cell.replace("*", "").replace("`", "")).strip()
    m = _STEP_RE.match(text)
    return (int(m.group(1)), m.group(2).lower()) if m else None


def named_producers(entry: str, own_steps=()) -> list[tuple[str, str | None, tuple[int, str]]]:
    """``(label, session id or None, step key)`` per task the entry names; empty when it names none.

    ``None`` as the session id means the candidate's own session. ``own_steps``
    holds that session's step keys, so a range also covers its lettered steps.
    """
    bare = _REMOTE_PREFIX_RE.sub("", entry)
    m = _FULL_ID_RE.match(bare)
    if m:
        return [(bare, m.group(1), step_key(m.group(2)))]
    m = _LOCAL_ENTRY_RE.match(entry)
    if m:
        number, letter = step_key(m.group(1))
        return [(f"{number:02d}{letter}", None, (number, letter))]
    m = _RANGE_ENTRY_RE.match(entry)
    if m:
        low, high = int(m.group(1)), int(m.group(2))
        keys = {key for key in own_steps if low <= key[0] <= high}
        numbered = {number for number, _letter in keys}
        keys |= {(n, "") for n in range(low, high + 1) if n not in numbered}
        return [(f"{n:02d}{letter}", None, (n, letter)) for n, letter in sorted(keys)]
    return []


def step_statuses(text: str) -> dict[tuple[int, str], str]:
    """Step key to Status cell from a Recovery's first Step Completion Status table.

    A later row for one step replaces an earlier one, as a second attempt does.
    """
    block: list[str] = []
    for line in section_lines(text, "Step Completion Status") or []:
        if line.lstrip().startswith("|"):
            block.append(line)
        elif block:
            break
    if not block:
        return {}
    header = [normalise(cell.replace("*", "")) for cell in split_row_cells(block[0])]
    step = next((header.index(name) for name in ("step", "#") if name in header), None)
    if step is None or "status" not in header:
        return {}
    status = header.index("status")
    out = {}
    for row in table_rows(block):
        if len(row) > max(step, status) and (key := step_key(row[step])):
            out[key] = row[status].strip()
    return out


def recovery_index(plan_root: Path) -> dict[str, list[Path]]:
    """Recovery file name to every file of that name under the plan root."""
    index: dict[str, list[Path]] = {}
    for dirpath, _dirs, files in os.walk(plan_root):
        for name in files:
            if name.endswith("-Recovery.md"):
                index.setdefault(name, []).append(Path(dirpath) / name)
    return index


def producer_verdict(label: str, recovery: Path, key: tuple[int, str]) -> str:
    """The report line for one producer whose Recovery path is known."""
    if not recovery.is_file():
        return f"not-complete: {label} (no Recovery)"
    status = step_statuses(recovery.read_text(encoding="utf-8")).get(key)
    if status is None:
        return f"not-complete: {label} (no step row)"
    if normalize_status(status.upper()) == "COMPLETE":
        return f"complete: {label}"
    return f"not-complete: {label} ({status})"


def depends_report(cell: str, own_session: str, task_dir: Path, plan_root: Path) -> list[str]:
    """One line per producer the Depends On value names, each producer once."""
    index = recovery_index(plan_root)
    own = task_dir / f"{own_session}-Recovery.md"
    own_steps = step_statuses(own.read_text(encoding="utf-8")) if own.is_file() else {}
    lines: list[str] = []
    for entry in depends_entries(cell):
        producers = named_producers(entry, own_steps)
        if not producers:
            lines.append(f"unresolved: {entry}")
        for label, session, key in producers:
            if session is None:
                lines.append(producer_verdict(label, own, key))
                continue
            hits = index.get(f"{session}-Recovery.md", [])
            if not hits:
                lines.append(f"unresolved: {label} (no Recovery under the plan root)")
            elif len(hits) > 1:
                found = ", ".join(sorted(p.relative_to(plan_root).as_posix() for p in hits))
                lines.append(f"ambiguous: {label} -> {found}")
            else:
                lines.append(producer_verdict(label, hits[0], key))
    return list(dict.fromkeys(lines))


def _cmd_depends(args: argparse.Namespace) -> int:
    try:
        text = args.candidate.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"error: {exc}")
        return 2
    if not args.plan_root.is_dir():
        print(f"error: --plan-root is not a folder: {args.plan_root}")
        return 2
    own = _LEADING_ID_RE.match(header_field(text, "Task ID")[0].lstrip("`* "))
    if not own:
        print(f"error: no **Task ID:** line with a task id in {args.candidate}")
        return 2
    cell, following = header_field(text, "Depends On")
    try:
        lines = depends_report(cell, own.group(1), args.candidate.parent, args.plan_root)
    except (OSError, UnicodeDecodeError) as exc:
        print(f"error: {exc}")
        return 2
    if runs_on(following):
        lines.append("unresolved: the Depends On value runs onto the next line")
    print(f"depends-on entries: {len(lines)}")
    for line in lines:
        print(line)
    return 1 if any(not line.startswith("complete: ") for line in lines) else 0


# --- prompt -----------------------------------------------------------------


def skeleton_fence(text: str) -> list[str] | None:
    """Lines of the first fenced block under ``## Spawn-Prompt Skeleton``; ``None`` when there is none.

    No fence state is kept before the heading, because the template holds the whole
    Orchestration, this heading too, inside its own wrapping fence. A run at least as
    long as the opening one nests with an info string and closes without one.
    """
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if _SKELETON_HEADING_RE.match(line)), None)
    if start is None:
        return None
    run, depth, body = "", 0, []
    for line in lines[start + 1:]:
        m = _FENCE_OPEN_RE.match(line)
        if not depth:
            if m:
                run, depth = m.group(1), 1
            elif _TOP_HEADING_RE.match(line):
                return None
            continue
        if m and m.group(1)[0] == run[0] and len(m.group(1)) >= len(run):
            depth += 1 if m.group(2).strip() else -1
            if not depth:
                return body
        body.append(line)
    return None


def brace_tokens(text: str) -> list[str]:
    """Every balanced ``{...}`` of ``text``, nested ones too, whitespace collapsed, once each in order."""
    opened: list[int] = []
    spans: list[tuple[int, int]] = []
    for i, char in enumerate(text):
        if char == "{":
            opened.append(i)
        elif char == "}" and opened:
            spans.append((opened.pop(), i + 1))
    return list(dict.fromkeys(_SPACE_RE.sub(" ", text[a:b]) for a, b in sorted(spans)))


def drop_inline_code(lines: list[str]) -> str:
    """``lines`` joined, with each one-line code span replaced by a space.

    Backticks pair across a paragraph, as markdown pairs them, so a wrapped span
    cannot shift the pairing and hide the text after it. A wrapped span stays.
    """
    blocks: list[list[str]] = [[]]
    for line in lines:
        if _BLOCK_BREAK_RE.match(line):
            blocks.append([])
        blocks[-1].append(line)
    return "\n".join(
        _CODE_RUN_RE.sub(lambda m: m.group(0) if "\n" in m.group(0) else " ", "\n".join(block))
        for block in blocks
        if block
    )


def split_pinned(lines: list[str]) -> tuple[str, list[str]]:
    """The ``Pinned blocks:`` line, and the lines outside the block text that line opens.

    The block text runs to the line before ``Scratch prefix:``. A block can quote that line,
    so the one whose next text is the HARD CONSTRAINTS heading wins, the last such first.
    With no ``Scratch prefix:`` line after it, nothing is cut.
    """
    start = next((i for i, line in enumerate(lines) if line.startswith("Pinned blocks:")), None)
    if start is None:
        return "", lines
    ends = [i for i in range(start + 1, len(lines)) if lines[i].startswith("Scratch prefix:")]
    heads = [
        i for i in ends
        if next((line for line in lines[i + 1:] if line.strip()), "").startswith("## HARD CONSTRAINTS")
    ]
    if not ends:
        return "", lines
    end = heads[-1] if heads else ends[0]
    return lines[start], lines[:start] + lines[end:]


def canonical_items(fence: list[str]) -> list[tuple[str, str]]:
    """``(number, text)`` per numbered HARD CONSTRAINT, cut at its first ``{`` or ``. ``."""
    items: list[list[str]] = []
    current: list[str] | None = None
    inside = False
    for line in fence:
        if line.startswith("## "):
            inside, current = line.startswith("## HARD CONSTRAINTS"), None
            continue
        if not inside:
            continue
        m = _NUMBERED_ITEM_RE.match(line)
        if m:
            current = [m.group(1), m.group(2)]
            items.append(current)
        elif current and line[:1].isspace() and line.strip():
            current.append(line)
        else:
            current = None
    cut = []
    for number, *parts in items:
        text = _SPACE_RE.sub(" ", " ".join(parts)).split("{", 1)[0].split(". ", 1)[0].strip()
        if text:
            cut.append((number, text))
    return cut


def fenced_blocks(lines: list[str]) -> tuple[list[str], list[list[str]]]:
    """The lines outside every code fence, and the lines inside each fence."""
    outside: list[str] = []
    blocks: list[list[str]] = []
    run = ""
    for line in lines:
        m = _FENCE_OPEN_RE.match(line)
        if not run:
            if m:
                run = m.group(1)
                blocks.append([])
            else:
                outside.append(line)
        elif m and m.group(1)[0] == run[0] and len(m.group(1)) >= len(run) and not m.group(2).strip():
            run = ""
        else:
            blocks[-1].append(line)
    return outside, blocks


def addendum_tokens(handler: str, reference: str) -> list[str]:
    """The placeholders a dispatch adds beside its skeleton, once each.

    From the run handler: the fences and the labelled code spans that follow its
    addenda opener, up to the next bold paragraph. From the reference: each fence
    that opens with the environment heading.
    """
    lines = handler.splitlines()
    start = next((i for i, line in enumerate(lines) if _ADDENDA_OPENER_RE.search(line)), None)
    region: list[str] = []
    inside = False
    for line in lines[start + 1:] if start is not None else []:
        if _FENCE_OPEN_RE.match(line):
            inside = not inside
        elif not inside and line.startswith("**"):
            break
        region.append(line)
    outside, blocks = fenced_blocks(region)
    blocks += [
        block for block in fenced_blocks(reference.splitlines())[1]
        if _ENVIRONMENT_HEADING in block[:1]
    ]
    texts = [drop_inline_code(block) for block in blocks]
    texts += _LABEL_SPAN_RE.findall("\n".join(outside))
    return list(dict.fromkeys(token for text in texts for token in brace_tokens(text)))


def prompt_skeleton(prompt: str, explicit: Path | None) -> tuple[Path, list[str] | None]:
    """The file the skeleton is read from and its fence lines, as ``prompt`` resolves them."""
    if explicit is not None:
        return explicit, skeleton_fence(explicit.read_text(encoding="utf-8-sig"))
    m = _TASK_FILE_RE.search(prompt)
    task = m.group(1).strip("`") if m else ""
    if task and "{" not in task:  # an unfilled path names no folder
        if not Path(task).is_file():
            raise ValueError(f"the Task file: path names no file, so its skeleton cannot be found: {task}")
        found = sorted(Path(task).parent.glob("*-Orchestration.md"))
        if len(found) > 1:
            names = ", ".join(path.name for path in found)
            raise ValueError(f"more than one Orchestration beside the task file, pass --skeleton: {names}")
        if found and (fence := skeleton_fence(found[0].read_text(encoding="utf-8-sig"))) is not None:
            return found[0], fence
    return _ORCHESTRATION_TEMPLATE, skeleton_fence(_ORCHESTRATION_TEMPLATE.read_text(encoding="utf-8-sig"))


def _cmd_prompt(args: argparse.Namespace) -> int:
    try:
        if args.prompt == "-":
            prompt = sys.stdin.buffer.read().decode("utf-8-sig")
        else:
            prompt = Path(args.prompt).read_text(encoding="utf-8-sig")
        source, fence = prompt_skeleton(prompt, args.skeleton)
        template = skeleton_fence(_ORCHESTRATION_TEMPLATE.read_text(encoding="utf-8-sig"))
        added = addendum_tokens(_RUN_HANDLER.read_text(encoding="utf-8-sig"),
                                _ENVIRONMENT_REFERENCE.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        print(f"error: {exc}")
        return 2
    if fence is None:
        print(f"error: no Spawn-Prompt Skeleton fence in {source.as_posix()}")
        return 2
    items = canonical_items(template or [])
    if not items:
        print(f"error: no numbered HARD CONSTRAINTS in {_ORCHESTRATION_TEMPLATE.as_posix()}")
        return 2
    if not added:
        print(f"error: no dispatch addenda in {_RUN_HANDLER.as_posix()}")
        return 2
    tokens = brace_tokens(drop_inline_code(fence))
    pinned_line, rest = split_pinned(prompt.splitlines())
    scanned = _SPACE_RE.sub(" ", _SHELL_VARIABLE_RE.sub(" ", drop_inline_code(rest)))
    opening = _SPACE_RE.sub(" ", _SHELL_VARIABLE_RE.sub(" ", drop_inline_code([pinned_line])))
    pinned_tokens = set(brace_tokens(drop_inline_code([split_pinned(fence)[0]])))
    survivors = [t for t in tokens if t in scanned or (t in pinned_tokens and t in opening)]
    # The template's numbered items may stand over an older skeleton's.
    slots = [t for t in brace_tokens(drop_inline_code(template or [])) if t.startswith("{prompt:")]
    survivors += [t for t in [*added, *slots] if t not in tokens and t in scanned]
    flat = _SPACE_RE.sub(" ", "\n".join(rest))
    missing = [(number, text) for number, text in items if text not in flat]
    print(f"skeleton: {source.as_posix()}")
    print(f"skeleton placeholders: {len(tokens)}")
    print(f"addendum placeholders: {len(added)}")
    print(f"canonical constraints: {len(items)}")
    for token in survivors:
        print(f"PLACEHOLDER {token}")
    for number, text in missing:
        print(f"MISSING {number}. {text}")
    return 1 if survivors or missing else 0


# --- blind ------------------------------------------------------------------
# A blind task must not see a named value or an earlier task's findings. Three
# parts check it: the Required Context paths, the text the runner will read, and
# the provenance of every line of the filled spawn prompt.

# The end of the prompt file a blind dispatch writes into the session Outputs/. It is no task's Output.
BLIND_PROMPT_SUFFIX = "-blind-prompt.md"
_DIGIT_GROUP_RE = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
# The Orchestration sections whose lines a pinned block never comes from.
_UNPINNED_SECTIONS = ("session start census", "pre-known cross-task coordination flags", "scaffold findings")
# The report openings that stop a dispatch.
_BLIND_FAILURES = ("withheld: ", "holds: ", "unresolved: ", "relay: ", "conflict: ")
_NAMED_ENTRY_RE = re.compile(r"^\{?(census|consumes)\s*:\s*<?([^<>{}\s]+)>?\}?\Z", re.IGNORECASE)
_CUE_BLIND_RE = re.compile(r"\bblind(?:ly)?\b", re.IGNORECASE)
_CUE_VERB_RE = re.compile(
    r"\b(?:re-?)?(?:judg(?:e|es|ed|ing)|label(?:s|led|ed|ling|ing)?|classif(?:y|ies|ied|ying)|spot-check(?:s|ed|ing)?)\b",
    re.IGNORECASE,
)
_SENTENCE_END_RE = re.compile(r"(?<=[.!?])\s+")
_BLIND_LINE_RE = re.compile(r"^\s*\*\*Blind To(?::\*\*|\*\*:)", re.IGNORECASE)
_QUOTE_RE = re.compile(r"^ {0,3}(?:> ?)+")
# The opening of the block the run handler puts in a blind spawn prompt.
_BLIND_BLOCK = "## BLIND DISPATCH"
# A prompt is blind when a line of it opens that block.
_BLIND_OPENS_RE = re.compile(rf"^{_BLIND_BLOCK}\b", re.MULTILINE)
# A declaration or accept line of the Recovery file, its backticks already removed. Bold marks may stand
# around the keyword and the task, and the value keeps its own asterisks.
_DECLARATION_RE = re.compile(
    r"^\s*(?:>\s*)*(?:(?:[-*+]|\d+\.)\s+)?(?:\*\*)?"
    r"(?:(BLIND)(?:\*\*)?\s+(?:[Tt]ask\s+)?(?:\*\*)?([A-Za-z0-9-]+)(?:\*\*)?\s*="
    r"|(BLIND-ACCEPT)(?:\*\*)?\s+(?:[Tt]ask\s+)?(?:\*\*)?([A-Za-z0-9-]+)(?:\*\*)?\s)"
    r"\s*([^\r\n]+)$")
_CENSUS_LINE_RE = re.compile(r"^\s*(?:(?:[-*+]|\d+\.)\s+)?(?:\*\*)?`?(CENSUS|CONSUMES)\s+`?\{?([^\s=`{}]+)\}?`?\s*=([^\r\n]*)")
_CENSUS_NOTE_RE = re.compile(r"\s*\((?:scaffold|pinned|producer)\b[^\r\n]*")
_CENSUS_REF_RE = re.compile(r"\{census:<?([^{}<>\s]+)>?\}")
_RULE_CALLOUT_RE = re.compile(r"^\s*>\s*\[!(?:constraint|practice)\]", re.IGNORECASE)
_MD_LINK_RE = re.compile(r"\[[^\]\r\n]*\]\(([^)#\s]+)[^)\r\n]*\)")
_TASK_NUMBER_RE = re.compile(r"^([A-Za-z0-9]+(?:-META)?)-S(\d+)-(\d+)-(\d+)([A-Za-z]?)\Z")
_NOTE_TAIL_RE = re.compile(r"\s{2,}\([^()\r\n]*\)\s*$")
_URL_RE = re.compile(r"https?://[^\s,;`)]+")
_WORD_RE = re.compile(r"[A-Za-z]{4,}")
_SHA_RE = re.compile(r"[0-9a-fA-F]{7,40}")
_SCOPE_LABEL_RE = re.compile(r"^-\s+\*\*(?:In scope|Out of scope|Decision branches):\*\*")
_DOT_SLASH_RE = re.compile(r"(?<![\w./])(?:\./)+")
_STEP_ITEM_RE = re.compile(r"^\s*(\d+)[A-Za-z]?[.:)]")
_STEP_HEADING_RE = re.compile(r"^\s*#{2,6}\s+Step\s+(\d+)")
_CONSTRAINT_SIX = "6. Permitted per Execution Step (no constraint above forbids these):"
_PERMITTED_RE = re.compile(r"Step\s+(\d+)[A-Za-z]?:\s*launches\s+(.+?),\s*writes\s+(.+?),\s*fetches\s+(.+)")
# The words a permitted-step slot may hold although the task file does not.
_SLOT_WORDS = frozenset({"none", "nothing", "only", "file", "files", "command", "commands"})
# The words a SCOPE BOUNDARY fill may hold although the task file does not.
_SCOPE_WORDS = frozenset({
    "adjacent", "branch", "branches", "condition", "decision", "entry", "escalate", "files", "modifies", "modules",
    "must", "operates", "permitted", "rule", "scope", "stop", "task", "this", "touch", "within", "write"})
_IMPORT_LINE_RE = re.compile(
    r"(?:from\s+[\w.]+\s+import\s|import\s+[\w.]+(?:\s+as\s+\w+)?(?:\s*,\s*[\w.]+)*$|import\s*[{*'\"]"
    r"|#include\s*[<\"]|using\s+[\w.]+\s*;)")
_TEMPLATES = Path(__file__).resolve().parent.parent / "templates"
_RUNNER_AGENT = Path(__file__).resolve().parent.parent / "agents" / "task-runner.md"
_WITHHELD_TOKEN = "{the withheld paths the blind check prints, or none}"
_ENV_SOURCE_TOKEN = "{the file the ENVIRONMENT DISCIPLINE paths came from, or none}"
_SCHEMA_TOKEN = "{status-block schema — see the Status Block Return Contract section below}"
_OUTPUT_LIST_TOKEN = "{explicit list from the task file's Output}"
# The slots of the skeleton, each beside the placeholder of an older skeleton whose rule it takes.
_SLOT_RULES = {
    "{prompt:task_id}": "{task-id}", "{prompt:next_task}": "{n+1}", "{prompt:task_file}": "{task-file-absolute-path}",
    "{prompt:output_dir}": "{output-dir-absolute-path}", "{prompt:plugin_root}": "{value of config.yaml plugin_root}",
    "{prompt:project_root}": "{project root}", "{prompt:write_list}": _OUTPUT_LIST_TOKEN,
    "{prompt:base}": "{resolved SHA literal}", "{prompt:write_by}": "{W}",
}
# One line of the slot `ceiling`.
_CEILING_RE = re.compile(
    r"- \*\*(?:Edit ceiling:\*\* ~\d+ file edits expected \(ceiling: 25 per dispatch\)"
    r"|Context ceiling:\*\* ~\d+K expected context load"
    r"|Turn ceiling:\*\* ~\d+ tool calls expected \(\d+ per dispatch\); harness limit (\d+) turns)")
_ENV_PATH_TOKENS = frozenset({"{env-interpreter-path}", "{env-linter-path}", "{env-runner-path}"})


def _live_lines(text: str) -> list[str]:
    """The lines outside every fence that closes. A rendered task file nests a ``sql`` fence in a bare
    one, which a CommonMark reader leaves open to the end of the file."""
    lines = text.splitlines()
    hidden = fenced_lines(lines)
    return [line for i, line in enumerate(lines) if i not in hidden]


def _step_numbers(task: str) -> set[str]:
    """The numbers of the task's Execution Steps."""
    numbers, inside = set(), False
    for line in _live_lines(task):
        if line.startswith("## "):
            inside = section_name(_COMMENT_RE.sub("", line[3:])) == "execution steps"
        elif inside and (m := _STEP_ITEM_RE.match(line) or _STEP_HEADING_RE.match(line)):
            numbers.add(m.group(1))
    return numbers


def blind_cue(text: str) -> str | None:
    """The first sentence that reads as a blind judging task, else ``None``.

    Outside a code fence, one sentence holds "blind" and a judging verb, or holds
    "before you read". A fence inside a blockquote counts as a fence. HTML
    comments and the ``**Blind To:**`` line are not read.
    """
    raw = re.sub(r"<!--[\s\S]*?-->", " ", text).splitlines()
    lines = [_QUOTE_RE.sub("", line) for line in raw]
    hidden = fenced_lines(lines)
    blocks: list[list[str]] = [[]]
    quoted = False
    for i, line in enumerate(lines):
        if i in hidden or _BLIND_LINE_RE.match(line):
            continue
        entered, quoted = quoted, line != raw[i]
        if entered != quoted or _BLOCK_BREAK_RE.match(line) or line.lstrip().startswith("|"):
            blocks.append([])
        blocks[-1].append(line.strip())
    for block in blocks:
        for sentence in _SENTENCE_END_RE.split(" ".join(block).strip()):
            if "before you read" in sentence.casefold() or (
                    _CUE_BLIND_RE.search(sentence) and _CUE_VERB_RE.search(sentence)):
                return sentence
    return None


class _Entry(NamedTuple):
    text: str  # as the report prints it
    kind: str  # "task", "named" (census or consumes) or "unknown"
    name: str  # the census or consumes name
    step: tuple[int, str]  # the task number and letter


def _task_steps(task_dir: Path, session: str) -> set[tuple[int, str]]:
    """The task numbers, with their letters, of the task files of this session."""
    pattern = re.compile(rf"^{re.escape(session)}-(\d+)([A-Za-z]?)-")
    return {(int(m.group(1)), m.group(2).lower())
            for path in task_dir.glob(f"{session}-*.md") if (m := pattern.match(path.name))}


def blind_entries(cell: str, session: str, own_steps=()) -> list[_Entry]:
    """The entries of a ``**Blind To:**`` value: task numbers, ``census:`` and ``consumes:`` names."""
    entries: list[_Entry] = []
    for part in depends_entries(cell):
        named = _NAMED_ENTRY_RE.match(part)
        if named:
            entries.append(_Entry(part, "named", named.group(2), (0, "")))
            continue
        producers = [p for p in named_producers(part, own_steps) if p[1] in (None, session)]
        if not producers:
            entries.append(_Entry(part, "unknown", "", (0, "")))
        entries += [_Entry(label, "task", "", key) for label, _session, key in producers]
    return list(dict.fromkeys(entries))


def _recovery_values(recovery: str) -> dict[str, list[str]]:
    """Every value each ``CENSUS`` or ``CONSUMES`` Key Findings line records, by name."""
    values: dict[str, list[str]] = {}
    for line in section_lines(recovery, "Key Findings", level=2) or []:
        m = _CENSUS_LINE_RE.match(line)
        if not m:
            continue
        value = _SPACE_RE.sub(" ", _CENSUS_NOTE_RE.sub("", m.group(3)).replace("`", "").replace("**", "")).strip()
        if value and value not in values.setdefault(m.group(2), []):
            values[m.group(2)].append(value)
    return values


def _recovery_declarations(recovery: str, ids: re.Match) -> tuple[list[str], list[str]]:
    """The ``BLIND {task} = {entries}`` values and ``BLIND-ACCEPT {task} {value}`` values of one task.

    A declaration adds a check, so it counts on any line or table cell. An
    accept releases one, so it counts only under Scope-Expansion Decisions.
    ``{task}`` is the task id or the task's number in the session.
    """
    own = {ids.group(0).casefold(), f"{int(ids.group(4))}{ids.group(5)}".casefold()}

    def values(lines: list[str], kind: str) -> list[str]:
        found = []
        for line in lines:
            for cell in split_row_cells(line) if line.lstrip().startswith("|") else [line]:
                text = cell.replace("`", "").strip()
                m = _DECLARATION_RE.match(text)
                if not m or (m.group(1) or m.group(3)) != kind:
                    continue
                task, value = (m.group(2) or m.group(4)).lstrip("0").casefold(), m.group(5).strip()
                # A line bold as a whole leaves its closing mark at the end of the value.
                if text[: m.start(5)].count("**") % 2:
                    value = value.removesuffix("**").rstrip()
                if task in own and value:
                    found.append(value)
        return found

    granted = section_lines(recovery, "Scope-Expansion Decisions", level=2) or []
    return values(recovery.splitlines(), "BLIND"), values(granted, "BLIND-ACCEPT")


def _finding_lines(recovery: str) -> list[str]:
    """The long lines of the Recovery sections that hold an earlier task's findings."""
    found = []
    for heading in ("Key Findings", "Cross-Task Coordination Flags", "Issues Identified"):
        for line in section_lines(recovery, heading, level=2) or []:
            text = _SPACE_RE.sub(" ", _LIST_ITEM_RE.sub("", line)).strip()
            if len(text) >= 40 and set(text) - set("|-: "):
                found.append(text)
    return found


def _whole_token(value: str, text: str) -> bool:
    """Whether ``value`` stands in ``text`` as a token of its own: 12 is not in 120 or 3.12.

    ``4,127`` reads as 4127 too.
    """
    pattern = rf"(?<!\w)(?<!\d[.,]){re.escape(_DIGIT_GROUP_RE.sub('', value))}(?!\w)(?![.,]\d)"
    return any(re.search(pattern, held) for held in (text, _DIGIT_GROUP_RE.sub("", text)))


def _short_number(value: str) -> bool:
    """An all-digit value under three digits meets step and task numbers, so it only asks for a look."""
    return value.isdigit() and len(value) < 3


def _context_cells(text: str) -> list[str]:
    """The File cell of every Required Context row. Only a table with a File column counts."""
    cells: list[str] = []
    block: list[str] = []
    for line in (section_lines(text, "required context") or []) + [""]:
        if line.lstrip().startswith("|"):
            block.append(line)
            continue
        if len(block) >= 2:
            header = [normalise(cell.replace("*", "")) for cell in split_row_cells(block[0])]
            at = next((i for i, name in enumerate(header) if name.startswith("file")), None)
            if at is not None:
                for row in block[1:]:
                    parts = split_row_cells(row)
                    if len(parts) > at and parts[at].strip() and not all(
                            _SEPARATOR_CELL_RE.match(c) for c in parts if c):
                        cells.append(parts[at].strip())
        block = []
    return cells


def _census_names(task: str) -> list[str]:
    """The census names the task's own steps and gates name, once each.

    A ``[!constraint]`` or ``[!practice]`` callout quotes examples from the
    template, so its names are not the task's. The ``**Blind To:**`` line is not read.
    """
    kept, quoted, rule = [], False, False
    for line in task.splitlines():
        if line.lstrip().startswith(">"):
            if not quoted:
                rule = bool(_RULE_CALLOUT_RE.match(line))
            quoted = True
        else:
            quoted = rule = False
        if not rule and not _BLIND_LINE_RE.match(line):
            kept.append(line)
    return list(dict.fromkeys(_CENSUS_REF_RE.findall("\n".join(kept))))


def _row_paths(cell: str) -> list[str]:
    """The paths a File cell names; empty for a command-corpus row or a cell that names no path."""
    from token_saver_derived import _QUALIFIER_RE, plain_path
    from token_saver_scan import _clean_file_cell, is_command_corpus

    if is_command_corpus(cell) or "bytes returned" in cell:
        return []
    found = _MD_LINK_RE.findall(cell)
    found += [path for span in _CODE_SPAN_RE.findall(_MD_LINK_RE.sub(" ", cell))
              if (path := span_path(span)) is not None and not path.startswith("§")]
    if not found:
        text = plain_path(_clean_file_cell(cell))
        while m := _QUALIFIER_RE.search(text):
            text = text[: m.start()]
        # The slash of a one-level folder is all that makes it a path, so `Outputs/` keeps it.
        words = (text.rstrip("/"), text, text.split(" ", 1)[0])
        found = [word for word in words if looks_like_path(word)][:1]
    return list(dict.fromkeys(normalise_path(path) for path in found))


class _Tree(NamedTuple):
    task_dir: Path
    root: Path  # the project root

    def locate(self, path: str) -> Path:
        """Where ``path`` points: beside the task, under the project root, or in a folder between them."""
        from token_saver_scan import substitute_roots

        path = os.path.expanduser(substitute_roots(path, self.root))
        if Path(path).is_absolute():
            return Path(path)
        for base in (self.task_dir, self.root, *_project_folders(self.task_dir)):
            if exists(base / path):
                return base / path
        return (self.task_dir if path.startswith(("Outputs/", "../")) else self.root) / path

    def show(self, path: Path) -> str:
        """``path`` from the project root with forward slashes, or in full when it is outside."""
        try:
            return path.resolve().relative_to(self.root.resolve()).as_posix()
        except (ValueError, OSError):
            return path.as_posix()


def _same_path(first: Path, second: Path) -> bool:
    return os.path.normcase(str(first.resolve())) == os.path.normcase(str(second.resolve()))


def _sibling_outputs(tree: _Tree, session: str, step: tuple[int, str]) -> tuple[list[str], set[str]] | None:
    """What the ``**Output:**`` line of one task of this session names, and the lines of its task file.

    ``None`` when no file is that task or its Output line names nothing that can be read.
    A line the task was given is no finding of that task.
    """
    pattern = re.compile(rf"^{re.escape(session)}-(\d+)([A-Za-z]?)-")
    for path in sorted(tree.task_dir.glob(f"{session}-*.md")):
        m = pattern.match(path.name)
        if m and (int(m.group(1)), m.group(2).lower()) == step:
            text = path.read_text(encoding="utf-8-sig")
            targets = write_targets(text)
            if targets is None or not (targets or declares_no_output(text)):
                return None
            return sorted(targets), {_needle(line).replace("`", "") for line in text.splitlines()}
    return None


def _expand_outputs(tree: _Tree, targets: list[str]) -> tuple[list[Path], bool, bool]:
    """The files and folders a listed task's Output names, its split parts included.

    A glob or a ``{placeholder}`` is matched against the live tree. The first flag
    says the line gives nothing that can be checked: the shared ``Outputs/``
    folder alone. The second says a pattern matched no file yet.
    """
    from token_saver_scan import substitute_roots

    paths: list[Path] = []
    shared = unmatched = False
    for target in targets:
        if target.endswith("/") and _is_outputs_folder(target):
            shared = True
            continue
        text = substitute_roots(target, tree.root)
        if set(text) & set("*?{"):
            pattern = re.sub(r"\{[^{}]*\}", "*", text)
            bases = [tree.task_dir, tree.root] if not Path(pattern).is_absolute() else [Path(Path(pattern).anchor)]
            pattern = pattern if not Path(pattern).is_absolute() else str(Path(pattern).relative_to(Path(pattern).anchor))
            found = next((hits for base in bases if (hits := sorted(base.glob(pattern)))), [])
            unmatched = unmatched or not found
            paths += found or [tree.locate(target)]
            continue
        path = tree.locate(target)
        paths.append(path)
        if path.suffix and is_dir(path.parent):
            paths += sorted(path.parent.glob(f"{glob.escape(path.stem)}-Part-*{path.suffix}"))
    beside = tree.task_dir / "Outputs"
    return paths, shared and not any(path.is_relative_to(beside) for path in paths), unmatched


def _needle(line: str) -> str:
    """One line as the content check compares it: no list marker, single spaces."""
    return _SPACE_RE.sub(" ", _LIST_ITEM_RE.sub("", line)).strip()


def _output_lines(paths: list[Path]) -> list[str]:
    """The lines of the Output files that would carry a task's findings elsewhere.

    A folder is read whole. A short line, a banner, an import and a line that a
    plugin template also holds say nothing about one task, so none of them counts.
    A table row of figures counts, although it holds few words.
    """
    boilerplate = {_SPACE_RE.sub(" ", line).strip()
                   for template in _TEMPLATES.glob("*.md")
                   for line in template.read_text(encoding="utf-8-sig").splitlines()}
    found = []
    files = [f for path in paths for f in (sorted(path.rglob("*")) if is_dir(path) else [path])]
    for path in files:
        if not is_file(path):
            continue
        for raw in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            flat = _needle(raw)
            said = len(re.findall(r"[A-Za-z]{2,}", flat)) >= 4 or len(re.findall(r"\d+", flat)) >= 4
            if len(flat) >= 40 and said and not _IMPORT_LINE_RE.match(flat) and flat not in boilerplate:
                found.append(flat)
    return found


def _withheld_reason(path: Path, tree: _Tree, session: str, named: bool,
                     outputs: dict[str, list[Path]]) -> str | None:
    """Why a blind runner may not read ``path``."""
    if path.name.casefold().endswith("-recovery.md"):  # a file system may ignore the case
        return "Recovery file"
    if named and path.name.endswith("-Orchestration.md") and (
            path.name == f"{session}-Orchestration.md" or _same_path(path.parent, tree.task_dir)):
        return "session Orchestration, which holds the census table"
    shown = tree.show(path)
    for label, targets in outputs.items():
        for target in targets:
            if _same_path(path, target) or folder_covers(tree.show(target) + "/", shown) and is_dir(target):
                return f"Output of task {label}"
    return None


def _orchestration(task_dir: Path, session: str) -> Path | None:
    """The session Orchestration beside the task file."""
    own = task_dir / f"{session}-Orchestration.md"
    if own.is_file():
        return own
    found = sorted(task_dir.glob("*-Orchestration.md"))
    return found[0] if len(found) == 1 else None


def prompt_sources(orchestration: Path | None) -> dict[str, list[str]]:
    """The five sources a blind spawn prompt is built from, each as its fence lines.

    ``skeleton`` is the Orchestration's Spawn-Prompt Skeleton, or the template's when
    it has none. ``environment``, ``blind`` and ``write-by`` are fences of the run
    handler, and ``status`` is the status block of the runner's §5.B.
    """
    skeleton = None
    if orchestration is not None:
        skeleton = skeleton_fence(orchestration.read_text(encoding="utf-8-sig"))
    if skeleton is None:
        skeleton = skeleton_fence(_ORCHESTRATION_TEMPLATE.read_text(encoding="utf-8-sig")) or []
    handler = fenced_blocks(_RUN_HANDLER.read_text(encoding="utf-8-sig").splitlines())[1]
    runner = fenced_blocks(_RUNNER_AGENT.read_text(encoding="utf-8-sig").splitlines())[1]

    def first(blocks: list[list[str]], opening: str) -> list[str]:
        return next((b for b in blocks if b and b[0].lstrip().startswith(opening)), [])

    return {
        "skeleton": skeleton,
        "environment": first(handler, _ENVIRONMENT_HEADING),
        "blind": first(handler, _BLIND_BLOCK),
        "write-by": first(handler, "Write by tool call"),
        "status": first(runner, "TASK_STATUS:"),
    }


def _mask_code(text: str) -> str:
    """``text`` with the braces of one-line code spans blanked, so they open no placeholder.

    ``{repo-path}`` stays a fill even inside a code span.
    """
    def blank(m: re.Match) -> str:
        span = m.group(0)
        return span if "\n" in span else span.replace("{", " ").replace("}", " ")

    masked = _CODE_RUN_RE.sub(blank, text)
    token = "{repo-path}"
    at = text.find(token)
    while at >= 0:
        masked = masked[:at] + token + masked[at + len(token):]
        at = text.find(token, at + 1)
    return masked


def _units(lines: list[str]) -> list[tuple[str, int]]:
    """``(text, line count)``: each source line, joined with the next ones while a placeholder stays open."""
    units, held, depth = [], [], 0
    for line in lines:
        held.append(line)
        masked = _mask_code(line)
        depth = max(0, depth + masked.count("{") - masked.count("}"))
        if not depth:
            units.append(("\n".join(held).strip(), len(held)))
            held = []
    if held:
        units.append(("\n".join(held).strip(), len(held)))
    return units


def _unit_pattern(unit: str) -> tuple[re.Pattern, list[str]] | None:
    """A regex for one filled unit and its placeholders in order; ``None`` for a unit with none.

    A note in parentheses two spaces after the value may be left out.
    """
    note = _NOTE_TAIL_RE.search(unit)
    body, tail = (unit[: note.start()], unit[note.start():].strip()) if note else (unit, "")
    masked = _mask_code(body)
    tokens: list[str] = []
    parts: list[str] = []
    depth = start = done = 0

    def literal(text: str) -> str:
        return r"\s+".join(re.escape(piece) for piece in _SPACE_RE.split(text))

    for i, char in enumerate(masked):
        if char == "{":
            if not depth:
                start = i
            depth += 1
        elif char == "}" and depth:
            depth -= 1
            if not depth:
                parts.append(literal(body[done:start]) + r"([\s\S]*?)")
                tokens.append(_SPACE_RE.sub(" ", body[start: i + 1]))
                done = i + 1
    if not tokens:
        return None
    pattern = "".join(parts) + literal(body[done:])
    if tail:
        pattern += r"(?:\s+" + literal(tail) + r")?"
    return re.compile(pattern), tokens


def _pinnable(orchestration: Path | None) -> set[str]:
    """The whole lines of the Orchestration a pinned block may copy, its findings and census left out."""
    if orchestration is None:
        return set()
    lines, skipped = set(), False
    for line in orchestration.read_text(encoding="utf-8-sig").splitlines():
        if line.startswith("## "):
            skipped = section_name(_COMMENT_RE.sub("", line[3:])) in _UNPINNED_SECTIONS
        if not skipped and line.strip():
            lines.add(_SPACE_RE.sub(" ", line).strip())
    return lines


class _PromptCheck:
    """One filled blind spawn prompt against its five sources and the placeholder rules."""

    def __init__(self, *, candidate: Path, task: str, tree: _Tree, task_id: str, entries: list[_Entry],
                 withheld: list[str], values: dict[str, list[str]], listed: list[str], recovery: str,
                 context: list[Path], env_source: Path | None, plugin_root: str, prompt: str):
        # Imported here, because turn_estimate imports this module.
        from turn_estimate import turn_limit

        self.candidate, self.task, self.tree, self.task_id = candidate, task, tree, task_id
        self.entries, self.withheld, self.values, self.listed = entries, withheld, values, listed
        self.env_source, self.plugin_root, self.context = env_source, plugin_root, context
        self.ids = _TASK_NUMBER_RE.match(task_id)
        self.lines = prompt.lstrip("\ufeff").splitlines()
        self.limit = turn_limit(Path(__file__).resolve().parent.parent) or 0
        self.findings = _finding_lines(recovery)
        self.env_text = env_source.read_text(encoding="utf-8-sig") if env_source else ""
        self.task_fold = task.casefold()
        texts = [task]
        for path in context:
            try:
                texts.append(path.read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeDecodeError):
                continue
        self.block_texts = [_SPACE_RE.sub(" ", text) for text in texts]
        self.block_lines = {_SPACE_RE.sub(" ", line).strip() for text in texts for line in text.splitlines()}
        self.task_flat = _SPACE_RE.sub(" ", task).casefold()
        self.references = set(_census_names(task))
        orchestration = _orchestration(tree.task_dir, task_id.rsplit("-", 1)[0])
        sources = prompt_sources(orchestration)
        self.block_lines |= _pinnable(orchestration)
        skeleton = sources.pop("skeleton")
        template = skeleton_fence(_ORCHESTRATION_TEMPLATE.read_text(encoding="utf-8-sig")) or []
        # The run handler writes the template's header lines and numbered items over an older Orchestration's.
        opens = next((i for i, line in enumerate(template) if line.startswith("## HARD CONSTRAINTS")), len(template))
        closes = next((i for i in range(opens + 1, len(template)) if template[i].startswith("## ")), len(template))
        constraints = template[:closes]
        # The words of the skeleton's scope section may stand in a SCOPE BOUNDARY fill, beside the fixed ones.
        start = next((i for i, line in enumerate(skeleton) if line.startswith("## SCOPE BOUNDARY")), len(skeleton))
        stop = next((i for i in range(start + 1, len(skeleton)) if skeleton[i].startswith("## ")), len(skeleton))
        self.scope_words = _SCOPE_WORDS | {w.casefold() for line in skeleton[start:stop] for w in _WORD_RE.findall(line)}
        self.notes = {m.group(0).strip() for line in (*skeleton, *template) if (m := _NOTE_TAIL_RE.search(line))}
        self.steps = _task_steps(tree.task_dir, task_id.rsplit("-", 1)[0])
        cut = next((i for i, line in enumerate(skeleton) if line.startswith("Resume clause")), len(skeleton))
        self.resume = {line.strip() for line in skeleton[cut:] if line.strip()}
        self.status = {line.strip() for line in sources["status"]}
        self.exact = {line.strip() for block in (skeleton[:cut], constraints, *sources.values()) for line in block}
        self.exact |= {line.strip() for line in task.splitlines()}
        self.patterns = []
        # The status block is kept verbatim, its placeholders unfilled, so it gives no pattern.
        for block in (skeleton[:cut], constraints, sources["environment"], sources["blind"], sources["write-by"]):
            for unit, count in _units(block):
                if (compiled := _unit_pattern(unit)) is not None:
                    self.patterns.append((*compiled, count))
        self.environment = any(line.strip() == _ENVIRONMENT_HEADING for line in self.lines)
        self.write_by: set[str] = set()
        self.relays: list[str] = []
        self.looks: list[str] = []

    # -- the walk

    def run(self) -> list[str]:
        """The ``look:`` and ``relay:`` lines of the prompt."""
        i = 0
        while i < len(self.lines):
            line = self.lines[i].strip()
            flat = _SPACE_RE.sub(" ", line)
            if not line:
                i += 1
            elif self._found(flat) or line in self.resume:
                self.relays.append(line)
                i += 1
            elif line == "## SCOPE BOUNDARY":
                i = self._scope(i + 1)
            elif line in self.exact:
                if self._relayed(line, line):
                    self.relays.append(line)
                i += 1
            elif line.startswith("Census:"):
                self._census(line)
                i += 1
            elif line.startswith("Pinned blocks:"):
                i = self._pinned(i)
            elif line.startswith("6. Permitted per Execution Step"):
                i = self._permitted(i)
            else:
                i = self._filled(i)
        return [f"look: {line}" for line in self.looks] + [f"relay: {line}" for line in self.relays]

    def _found(self, text: str) -> bool:
        """Whether ``text`` holds a line of an earlier task's Recovery findings."""
        flat = _SPACE_RE.sub(" ", text)
        return any(found in flat for found in self.findings)

    def _without_note(self, line: str) -> str:
        """``line`` without a note of the skeleton. Any other trailing text stays and is checked."""
        m = _NOTE_TAIL_RE.search(line)
        return line[: m.start()] if m and m.group(0).strip() in self.notes else line

    def _relayed(self, line: str, fill: str, token: str = "") -> bool:
        """Whether a fill holds a withheld value. A short number only asks for a look."""
        for value in self.listed:
            if not _whole_token(value, _SPACE_RE.sub(" ", fill)):
                continue
            if token in ("{W}", "{prompt:write_by}") and fill == str(4 * self.limit // 5):
                continue
            if not _short_number(value):
                return True
            if line not in self.looks:
                self.looks.append(line)
        return False

    def _filled(self, i: int) -> int:
        """Match the lines from ``i`` to one source unit whose every fill meets its rule."""
        for pattern, tokens, count in self.patterns:
            for length in range(1, count + 5):
                if i + length > len(self.lines):
                    break
                span = "\n".join(self.lines[i: i + length]).strip()
                m = pattern.fullmatch(span)
                if not m:
                    continue
                if self._found(span) or any(line.strip() in self.resume for line in span.splitlines()):
                    break
                fills = [(token, (fill or "").strip()) for token, fill in zip(tokens, m.groups())]
                before = set(self.write_by)
                if all(self._rule(token, fill) for token, fill in fills):
                    line = self.lines[i].strip()
                    if not any(self._relayed(line, fill, token) for token, fill in fills):
                        return i + length
                self.write_by = before
                break
        self.relays.append(self.lines[i].strip())
        return i + 1

    def _rule(self, token: str, fill: str) -> bool:
        """Whether ``fill`` may stand where ``token`` stood, by the source of the fill."""
        ids = self.ids
        token = _SLOT_RULES.get(token, token)
        if token == "{task-id}":
            return fill == self.task_id
        if token == "{Abbrev}":
            return fill.casefold() == ids.group(1).casefold()
        if token in ("{XX}", "{NN}"):
            return fill == ids.group(2)
        if token == "{YY}":
            return fill == ids.group(3)
        if token == "{n+1}":
            return fill == str(int(ids.group(4)) + 1)
        if token == "{task-file-absolute-path}":
            return Path(fill).is_absolute() and _same_path(Path(fill), self.candidate)
        if token == "{output-dir-absolute-path}":
            return Path(fill).is_absolute() and _same_path(Path(fill), self.tree.task_dir / "Outputs")
        if token.startswith("{value of config.yaml plugin_root"):
            return _same_path(Path(os.path.expanduser(fill)), Path(os.path.expanduser(self.plugin_root)))
        if token.startswith("{project root"):
            return Path(fill).is_absolute() and _same_path(Path(fill), self.tree.root)
        if token == _OUTPUT_LIST_TOKEN:
            flat = _SPACE_RE.sub(" ", fill)
            if write_targets(f"**Output:** {flat}") != write_targets(self.task):
                return False
            declared = " ".join(_output_value(self.task) or []).casefold()
            rest = flat.replace("`", " ")
            for path in _file_words(rest):
                rest = rest.replace(path, " ")
            return all(w.casefold() == "and" or w.casefold() in declared for w in re.findall(r"[A-Za-z]{2,}", rest))
        if token == "{resolved SHA literal}":
            return bool(_SHA_RE.fullmatch(fill))
        if token == "{repo-path}":
            folder = self.tree.locate(fill)
            return fill == token or ((folder / ".git").exists() and folder.resolve().is_relative_to(
                self.tree.root.resolve()))
        if token == "{maxTurns}":
            return fill == str(self.limit)
        if token in ("{N}", "{X}", "{T}"):
            return fill.isdigit()
        if token == "{W}":
            self.write_by.add(fill)
            return fill.isdigit() and 1 <= int(fill) <= self.limit and len(self.write_by) == 1
        if token == _SCHEMA_TOKEN:
            return all(line.strip() in self.status for line in fill.splitlines())
        if token in _ENV_PATH_TOKENS:
            return self._environment_path(fill)
        if token == "{project-precheck}":
            flat = _SPACE_RE.sub(" ", fill)
            return bool(flat) and any(flat in _SPACE_RE.sub(" ", t) for t in (self.env_text, self.task))
        if token == _ENV_SOURCE_TOKEN:
            if not self.environment:
                return fill == "none"
            return self.env_source is not None and _same_path(self.tree.locate(fill), self.env_source)
        if token == "{entries}":
            parts = [p.strip(" `") for p in re.split(r"[,;&]|\band\b", fill.rstrip(".")) if p.strip(" `")]
            shapes = (_NAMED_ENTRY_RE, _LOCAL_ENTRY_RE, _RANGE_ENTRY_RE, _FULL_ID_RE)
            if fill != header_field(self.task, "Blind To")[0] and not all(
                    any(shape.match(part) for shape in shapes) for part in parts):
                return False
            got = blind_entries(fill, self.task_id.rsplit("-", 1)[0], self.steps)
            return {(e.kind, e.name, e.step) for e in got} == {(e.kind, e.name, e.step) for e in self.entries}
        if token == _WITHHELD_TOKEN:
            got = [normalise_path(p.strip().strip("`")) for p in fill.split(",") if p.strip()]
            return fill == "none" if not self.withheld else sorted(got) == sorted(self.withheld)
        if token == "{prompt:ceiling}":
            m = _CEILING_RE.fullmatch(fill)
            return m is not None and m.group(1) in (None, str(self.limit))
        if token == "{prompt:dispatched_with}":
            return fill == "none" or all(_FULL_ID_RE.match(part.strip()) for part in fill.split(","))
        if token == "{prompt:read_list}":
            return all(self._open_read(entry.strip()) for entry in fill.split(","))
        if token.startswith("{prompt:") and token not in ("{prompt:out_of_scope}", "{prompt:branches}"):
            return False  # a whole block: each of its lines is matched to its own source
        return self._task_text(fill)

    def _open_read(self, entry: str) -> bool:
        """Whether one entry of the list of allowed reads is a plain path of the task file that opens no closed file."""
        span = _CODE_SPAN_RE.fullmatch(entry)
        text = span.group(1) if span else entry
        # A blank, a bracket or an apostrophe belongs to a path only inside a code span, and only when the project holds the file.
        m = _READ_ENTRY_RE.fullmatch(_READ_MARK_RE.sub("_", text) if span else text)
        if not m:
            return False
        name = text[:m.end("path")]
        parts = [part for part in re.split(r"[\\/]", name) if part not in (".", "..")]
        if any(part != part.rstrip(" .") for part in parts):  # Windows opens the file without these characters
            return False
        path = self.tree.locate(name)
        inside = exists(path) and path.resolve().is_relative_to(self.tree.root.resolve())
        if not inside and (_READ_MARK_RE.search(name) or not looks_like_path(name)):
            return False
        if m["heading"]:
            heading, told = (f"-{re.sub(r'[^0-9a-z]+', '-', words).strip('-')}-" for words in (m["heading"].casefold(), self.task_fold))
            if heading not in told:
                return False
        return self._task_text(f"`{name}`") and not self._opens_closed(path)

    def _opens_closed(self, path: Path) -> bool:
        """Whether ``path`` is a closed file in any spelling, stands in a withheld folder, or is a folder that holds a closed file."""
        real = path.resolve()
        shown = self.tree.show(path).casefold()
        above = "" if shown == "." else shown.rstrip("/") + "/"
        for name in map(str.casefold, self.withheld):
            if shown == name or name.startswith(above) or folder_covers(f"{name.rstrip('/')}/", shown):
                return True
            if (self.tree.root / name).resolve().as_posix().casefold().startswith(f"{real.as_posix().casefold().rstrip('/')}/"):
                return True
        if self._closed(path) or self._closed(real):
            return True
        # The loop above covers the withheld paths, so only a Recovery file is left to find.
        return is_dir(path) and any(
            self._closed(Path(folder, file)) for folder, _folders, files in os.walk(path) for file in files
            if file.casefold().endswith("-recovery.md"))

    def _closed(self, path: Path) -> bool:
        """Whether the runner may not read ``path``: a withheld path, or a Recovery file that no accepted row opens."""
        if self.tree.show(path) in self.withheld:
            return True
        return (_withheld_reason(path, self.tree, "", False, {}) is not None
                and not any(_same_path(path, opened) for opened in self.context))

    def _environment_path(self, fill: str) -> bool:
        """One path that names a file under the project root, or that the environment source declares."""
        path = normalise_path(fill.strip("`"))
        if not path or " " in path:
            return False
        under = (self.tree.root / path).resolve()
        if under.is_file() and Path(os.path.abspath(self.tree.root / path)).is_relative_to(
                os.path.abspath(self.tree.root)):
            return True
        declared = _DOT_SLASH_RE.sub("", self.env_text.replace("\\", "/"))
        return looks_like_path(path) and _whole_token(path, declared)

    def _task_text(self, text: str, also: frozenset = frozenset()) -> bool:
        """Every code span, path and word of four or more letters appears in the task file."""
        spans = _CODE_SPAN_RE.findall(text)
        rest = _CODE_SPAN_RE.sub(" ", text)
        paths = [p for p in _file_words(rest) if "/" in p]
        if any(item.casefold() not in self.task_fold for item in [*spans, *paths]):
            return False
        return all(word.casefold() in also or word.casefold() in self.task_fold for word in _WORD_RE.findall(rest))

    # -- the regions a single line pattern cannot read

    def _census(self, line: str) -> None:
        """Each pair is a recorded census or consumed value that the task names and may see."""
        body = self._without_note(line)[len("Census:"):].strip()
        hidden = {e.name for e in self.entries if e.kind == "named"}
        for pair in re.split(r",\s*(?=[^\s,=]+=)", body):
            name, equals, value = pair.strip().rstrip(",").partition("=")
            value = _SPACE_RE.sub(" ", value.replace("`", "")).strip()
            if not (equals and name in self.references and name not in hidden
                    and value in self.values.get(name, ())):
                self.relays.append(line)
                return
            if self._relayed(line, value):
                self.relays.append(line)
                return

    def _pinned(self, i: int) -> int:
        """Every line of a pinned block is verbatim text of the task file or of a Required Context file."""
        end = next((j for j in range(len(self.lines) - 1, i, -1)
                    if self.lines[j].startswith("Scratch prefix:")), i + 1)
        for j in range(i, end):
            line = self.lines[j].strip()
            text = _SPACE_RE.sub(" ", self._without_note(line).removeprefix("Pinned blocks:")).strip().rstrip(",")
            if not text:
                continue
            if not self._block_line(text) or line in self.resume or self._found(line) or self._relayed(line, text):
                self.relays.append(line)
        return end

    def _block_line(self, text: str) -> bool:
        """A whole line of a file the runner reads, or ``name: text`` with a name the task file writes.

        The text after a name is a whole line or at least 10 characters of one of those files.
        """
        if text in self.block_lines:
            return True
        name, colon, block = text.partition(":")
        block = block.strip()
        if not colon or name.casefold() not in self.task_flat:
            return False
        return not block or block in self.block_lines or (
            len(block) >= 10 and any(block in t for t in self.block_texts))

    def _permitted(self, i: int) -> int:
        """HARD CONSTRAINT 6: one ``Step N: launches, writes, fetches`` entry per step, in task-file text."""
        end = next((j for j in range(i + 1, len(self.lines))
                    if self.lines[j].startswith(("7. ", "## "))), len(self.lines))
        region = [line.strip() for line in self.lines[i:end]]
        text = _SPACE_RE.sub(" ", " ".join(region)).strip()
        if (not text.startswith(_CONSTRAINT_SIX) or self._found(text)
                or any(line in self.resume for line in region if line)):
            self.relays.append(region[0])
            return end
        body = text[len(_CONSTRAINT_SIX):].strip().removesuffix("one entry per step").strip(" ;.")
        steps = _step_numbers(self.task)
        entries = [e.strip(" ;.") for e in re.split(r"(?=\bStep\s+\d+[A-Za-z]?:)", body) if e.strip(" ;.")]
        matches = [_PERMITTED_RE.fullmatch(entry) for entry in entries]
        held = bool(matches) and all(
            m is not None and m.group(1) in steps and all(self._task_text(s, _SLOT_WORDS) for s in m.groups()[1:])
            for m in matches)
        if not held or self._relayed(region[0], re.sub(r"\bStep\s+\d+[A-Za-z]?:", " ", body)):
            self.relays.append(region[0])
        return end

    def _scope(self, i: int) -> int:
        """SCOPE BOUNDARY: each line is a source or task line, or task-file text after its label."""
        while i < len(self.lines) and not self.lines[i].startswith("## "):
            line = self.lines[i].strip()
            i += 1
            if not line:
                continue
            flat = _SPACE_RE.sub(" ", line)
            if self._found(flat) or line in self.resume:
                self.relays.append(line)
            else:
                fill = line if line in self.exact else _SCOPE_LABEL_RE.sub("", line).strip()
                said = line in self.exact or self._task_text(fill, self.scope_words)
                if not said or self._relayed(line, fill):
                    self.relays.append(line)
        return i


def _blind_config(candidate: Path, config: Path | None) -> Path | None:
    """The config.yaml the run handler resolves from the task file's folder."""
    from config_loader import find_config_upward

    return config if config is not None else find_config_upward(candidate.resolve().parent)


def blind_findings(candidate: Path, recovery: Path | None, *, blind_to: str | None = None, accept=(),
                   prompt: str | None = None, env_source: Path | None = None,
                   config: Path | None = None) -> list[str]:
    """The report lines of the ``blind`` check. Raises ``OSError`` or ``ValueError`` on unreadable input.

    ``recovery`` is ``None`` for a session with no Recovery file yet, as the plan lint reads a plan before its run.
    """
    from config_loader import read_config_mapping

    task = candidate.read_text(encoding="utf-8-sig")
    recovered = recovery.read_text(encoding="utf-8-sig") if recovery is not None else ""
    task_id = header_field(task, "Task ID")[0].strip("`* ")
    session = task_id.rsplit("-", 1)[0]
    declared, following = header_field(task, "Blind To")
    wrapped = blind_to is None and runs_on(following)
    cell = blind_to if blind_to is not None else declared
    task_dir = candidate.resolve().parent
    ids = _TASK_NUMBER_RE.match(task_id)
    more_entries, more_accepts = _recovery_declarations(recovered, ids) if ids else ([], [])
    steps = _task_steps(task_dir, session)
    entries = list(dict.fromkeys(
        entry for value in (cell, *more_entries) for entry in blind_entries(value, session, steps)))
    report = [f"blind entries: {len(entries)}"]
    if wrapped:
        report.append("unresolved: the **Blind To:** value runs onto the next line, so write it on one line")
        if not entries:
            return report
    if not entries:
        if prompt is not None and _BLIND_OPENS_RE.search(prompt):
            return report + ["unresolved: a BLIND DISPATCH prompt, and no entry in the task file or Recovery"]
        sentence = blind_cue(task)
        return report + [f"undeclared: {sentence}" if sentence else "not blind"]

    if not ids:
        raise ValueError(f"no **Task ID:** line with a task id in {candidate}")
    config = _blind_config(candidate, config)
    if config is not None:
        root = config.resolve().parent.parent
    else:
        root = next((base for base in _project_folders(task_dir) if (base / ".git").exists()), task_dir)
    tree = _Tree(task_dir, root)
    if env_source is None and (root / "CLAUDE.md").is_file():
        env_source = root / "CLAUDE.md"

    accepted = [normalise_path(row.replace("`", "")) for row in (*accept, *more_accepts)]

    def refuse(line: str, *keys: str) -> bool:
        """Add ``line``, as ``accepted:`` when an ``--accept`` row names one of ``keys``."""
        ok = any(a == normalise_path(k.replace("`", "")) or a == k for a in accepted for k in keys)
        text = f"accepted: {line.split(': ', 1)[1]}" if ok else line
        if text not in report:
            report.append(text)
        return ok

    # conflicts
    named = {e.name for e in entries if e.kind == "named"}
    for name in _census_names(task):
        if name in named:
            report.append(f"conflict: census:{name}")
    if header_field(task, "Runs In")[0].lstrip("`* ").casefold().startswith("main session"):
        report.append("conflict: runs-in main session")

    # the needles, and the paths the rules withhold
    values = _recovery_values(recovered)
    listed: list[tuple[str, str]] = []
    outputs: dict[str, list[Path]] = {}
    long_lines: list[tuple[str, str]] = []
    for entry in entries:
        if entry.kind == "named":
            found = values.get(entry.name, [])
            listed += [(value, entry.text) for value in found]
            if not found:
                refuse(f"unresolved: {entry.text}", entry.text)
            continue
        sibling = None if entry.kind == "unknown" else _sibling_outputs(tree, session, entry.step)
        if sibling is None:
            refuse(f"unresolved: {entry.text}", entry.text)
            continue
        targets, given = sibling
        outputs[entry.text], unnamed, unmatched = _expand_outputs(tree, targets)
        if unnamed or (unmatched and prompt is not None):
            refuse(f"unresolved: {entry.text}", entry.text)
        elif unmatched:
            report.append(f"pending: {entry.text}")
        long_lines += [(flat, entry.text) for flat in _output_lines(outputs[entry.text])
                       if flat.replace("`", "") not in given]

    # PATHS
    cells = _context_cells(task)
    report.insert(1, f"required-context rows: {len(cells)}")
    if not cells:
        refuse("unresolved: no Required Context table row was read", "Required Context")
    withheld = [tree.show(path) for targets in outputs.values() for path in targets]
    orchestration = _orchestration(task_dir, session)
    if named and orchestration is not None:
        withheld.append(tree.show(orchestration))
    planned: set[str] = set()
    if prompt is None:
        for path in task_dir.glob(f"{session}-*.md"):
            if re.match(rf"{re.escape(session)}-\d+[A-Za-z]?-", path.name):
                planned |= write_targets(path.read_text(encoding="utf-8-sig")) or set()
    reads: dict[str, tuple[Path, list[str]]] = {}
    released: set[str] = set()
    for row in cells:
        shown_row = _SPACE_RE.sub(" ", row.replace("`", "")).strip()
        paths = _row_paths(row)
        if not paths or any("://" in p or set("*?{}") & set(p.replace("{plugin_root}", "").replace(
                "{project_root}", "").replace("{planwise_root}", "")) for p in paths):
            refuse(f"unresolved: {shown_row}", shown_row, *paths)
            continue
        for name in paths:
            path = tree.locate(name)
            keys = [shown_row, name, tree.show(path)]
            reason = _withheld_reason(path, tree, session, bool(named), outputs)
            if reason is not None:
                if refuse(f"withheld: {shown_row} ({reason})", *keys):
                    released.add(tree.show(path))
                else:
                    withheld.append(tree.show(path))
                    continue
            if not is_file(path):
                made = "Outputs" in name.split("/") or any(
                    paths_meet(name, target) or folder_covers(target, name) for target in planned)
                if prompt is None and made and not exists(path):
                    report.append(f"pending: {shown_row}")
                else:
                    refuse(f"unresolved: {shown_row}", *keys)
                continue
            reads.setdefault(os.path.normcase(str(path.resolve())), (path, []))[1].extend(keys)
    withheld = sorted(set(withheld) - released)

    # CONTENT
    read_rows = [path for path, _keys in reads.values()]
    for path in [candidate, *([env_source] if env_source else [])]:
        reads.setdefault(os.path.normcase(str(path.resolve())), (path, []))[1].append(tree.show(path))
    own = os.path.normcase(str(candidate.resolve()))
    for key, (path, keys) in reads.items():
        try:
            lines = path.read_text(encoding="utf-8-sig").splitlines()
        except (OSError, UnicodeDecodeError):
            if key == own:
                raise
            refuse(f"unresolved: {tree.show(path)}", *keys)
            continue
        opened = tree.show(path) in released
        for number, raw in enumerate(lines, start=1):
            if key == own and _BLIND_LINE_RE.match(raw):
                continue
            flat = _SPACE_RE.sub(" ", raw.replace("`", ""))
            ok = opened or any(f"{normalise_path(k.replace('`', ''))}:{number}" in accepted for k in keys)
            where = tree.show(path) if opened else f"{tree.show(path)}:{number}"
            hits = [(entry, not _short_number(value)) for value, entry in listed if _whole_token(value, flat)]
            hits += [(entry, True) for text, entry in long_lines if text.replace("`", "") in flat]
            for entry, fails in hits:
                if ok:
                    line = f"accepted: {where} ({entry})"
                else:
                    line = f"{'holds' if fails else 'look'}: {where} ({entry})"
                if line not in report:
                    report.append(line)
    report.append(f"withheld paths: {', '.join(withheld) or 'none'}")
    if released:
        report.append(f"released paths: {', '.join(sorted(released))}")

    # PROMPT
    if prompt is not None:
        if config is None:
            raise ValueError("no config.yaml above the task file, pass --config")
        check = _PromptCheck(
            candidate=candidate, task=task, tree=tree, task_id=task_id, entries=entries, withheld=withheld,
            values=values, listed=list(dict.fromkeys(value for value, _entry in listed)), recovery=recovered,
            context=list(read_rows), env_source=env_source,
            plugin_root=str(read_config_mapping(config).get("plugin_root") or ""), prompt=prompt,
        )
        report.append(f"prompt lines: {len(check.lines)}")
        report += check.run()
    return report


def _cmd_blind(args: argparse.Namespace) -> int:
    try:
        if args.env_source is not None and not args.env_source.is_file():
            raise ValueError(f"--env-source names no file: {args.env_source}")
        if args.config is not None and not args.config.is_file():
            raise ValueError(f"--config names no file: {args.config}")
        prompt = None if args.prompt is None else args.prompt.read_text(encoding="utf-8-sig")
        report = blind_findings(args.candidate, args.recovery, blind_to=args.blind_to, accept=args.accept,
                                prompt=prompt, env_source=args.env_source, config=args.config)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}")
        return 2
    for line in report:
        print(line)
    return 1 if any(line.startswith(_BLIND_FAILURES) for line in report) else 0


# --- CLI --------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("overlap", help="candidate Output paths against running tasks")
    p.add_argument("--candidate", required=True, type=Path)
    p.add_argument("--running", nargs="*", default=[], type=Path)
    p.set_defaults(func=_cmd_overlap)

    p = sub.add_parser("prereq", help="quantified prerequisite against the sprint folder list")
    p.add_argument("--sprint-plan", required=True, type=Path)
    p.add_argument("--sprint-folder", type=Path, help="the plan folder; derived from --sprint-plan when omitted")
    p.set_defaults(func=_cmd_prereq)

    p = sub.add_parser("siblings", help="sibling Recovery Files Modified against the edit set")
    p.add_argument("--since", required=True)
    p.add_argument("--recoveries", required=True, nargs="+", type=Path)
    p.add_argument("--edit-set", required=True, type=Path)
    p.set_defaults(func=_cmd_siblings)

    p = sub.add_parser("decomposition", help="matrix rows against output sections, both ways")
    p.add_argument("--matrix", required=True, type=Path)
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--column", type=int, default=1)
    p.add_argument("--heading-level", type=int, default=2)
    p.add_argument("--heading-prefix", default="")
    p.set_defaults(func=_cmd_decomposition)

    p = sub.add_parser("upstream", help="Required Context Output paths against the live Outputs listing")
    p.add_argument("--candidate", required=True, type=Path)
    p.add_argument("--plan-root", required=True, type=Path)
    p.set_defaults(func=_cmd_upstream)

    p = sub.add_parser("depends", help="Depends On producers against their Recovery step rows")
    p.add_argument("--candidate", required=True, type=Path)
    p.add_argument("--plan-root", required=True, type=Path)
    p.set_defaults(func=_cmd_depends)

    p = sub.add_parser("prompt", help="spawn prompt against its skeleton placeholders and the canonical constraints")
    p.add_argument("--prompt", required=True, help="the filled prompt file, or - for stdin")
    p.add_argument("--skeleton", type=Path, help="the file holding the skeleton; derived from Task file: when omitted")
    p.set_defaults(func=_cmd_prompt)

    p = sub.add_parser("blind", help="a blind task's paths, read content and spawn prompt against its Blind To entries")
    p.add_argument("--candidate", required=True, type=Path, help="the task file")
    p.add_argument("--recovery", required=True, type=Path, help="the session Recovery file")
    p.add_argument("--blind-to", help="the entries, in place of the task file's **Blind To:** line")
    p.add_argument("--accept", action="append", default=[], metavar="ROW", help="a Required Context row the user accepted")
    p.add_argument("--prompt", type=Path, help="the filled spawn prompt file")
    p.add_argument("--env-source", type=Path, help="the environment declaration; {project root}/CLAUDE.md when omitted")
    p.add_argument("--config", type=Path, help="config.yaml; found above the task file when omitted")
    p.set_defaults(func=_cmd_blind)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # a console code page cannot crash the verdict
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
