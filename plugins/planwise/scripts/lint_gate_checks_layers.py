#!/usr/bin/env python3
"""Lint checks that compare one layer of a task file with another, registered into the linter.

``lint_verification_gates`` imports ``CHECKS`` from this module and extends its
``CHECK_REGISTRY`` with it. This module imports nothing from the linter: the
linter runs as ``__main__`` when invoked as a script, so importing it here would
load a second copy that imports this module half-initialised. Each check takes
the lint context duck-typed -- it reads only ``plan_root`` and
``markdown_files()`` -- and builds its finding with the same six keys the
linter's ``make_finding`` writes. The sibling modules ``lint_gate_checks_verify``,
``lint_gate_checks_dispatch`` and ``dispatch_preflight`` supply the task-file
reader, the section and table readers and the path helpers, and ``scaffold_depends``
supplies the one reading of a ``Depends On`` cell and of the register pairs.

Every check here is advisory and reports at WARNING, except Check 57, which reports at
ERROR because three layers that state one dependency set and disagree cannot all be
right, the two missing-path branches of Check 59, which report at ERROR because the overlap
check cannot see a write the Output line leaves out, and the first branch of Check 60,
which reports at ERROR because Reviewer Checks 037 and 038 are BLOCKER, and Check 81, which
reports at ERROR because a count equality over a directory beside a Write-Set fails correct
work whenever a peer writes under that directory. Checks 72 to 74 read
one task file for the three turn-cap counts: unpriced proof runs, many write deliverables with
a suite gate, and a per-item native gate with no call budget. Check 90 compares one task file's
turn estimate per dispatch with the task-runner's turn limit. Check 91 compares one task file's
wording and Required Context with its ``**Blind To:**`` line. Each docstring states the
predicate, the input and what the check cannot see.
"""

import contextlib
import functools
import os
import posixpath
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True

import lint_execution_input_plan
import turn_estimate
from dispatch_preflight import (
    _BLIND_LINE_RE,
    _COMMENT_RE,
    _QUOTE_RE,
    _context_cells,
    _locator_folders,
    _output_value,
    bare_path_tokens,
    blind_entries,
    blind_findings,
    header_field,
    looks_like_path,
    normalise_path,
    output_paths,
    paths_meet,
    span_path,
)
from lint_gate_checks_commands import _norm
from lint_gate_checks_dispatch import (
    _orchestration_files,
    _required_context_rows,
    _section_lines,
    _walk_section,
)
from lint_gate_checks_plan import (
    _EXCLUDE_PATHSPEC_RE,
    _INEQUALITY_RE,
    _SPRINT_DIR_RE,
    _anchored_forms,
    _count_sources,
    _stated_count,
)
from lint_gate_checks_verify import (
    SEVERITY_ERROR,
    SEVERITY_WARNING,
    _fence_marked,
    _finding,
    _lint_config,
    _lint_project_root,
    _task_files,
)
from lint_plan_strategy import mode_of, task_marker
from scaffold_depends import (
    ENTRY_NUMBER_RE,
    MASTER_FILE_RE,
    _names_number,
    document_abbrev,
    register_gaps,
    register_pairs,
)
from scaffold_depends import dependency_set as _dependency_set
from scaffold_depends import describe as _describe
from scaffold_depends import stated_entries as _stated_entries
from token_saver_derived import _section_bounds, _token_tables
from token_saver_scan import resolve_context_path
from token_saver_writeback import (
    _cells,
    _col,
    _split_eol,
    _table_header_at,
    _table_rows,
)

# --- Check 54: an Execution Step or a Notes for Agent line reads a path with no Required Context row
# (task-content-fidelity.md §9.A.17), or names a pinned block the dispatch cannot reach ---
_CODE_SPAN_RE = re.compile(r"`([^`]+)`")
_PATH_ARG_RE = re.compile(r"\bpath\s*=\s*(['\"])(.*?)\1")
_PATH_SUFFIX_RE = re.compile(r"(?:#.*|:\d[\d,\-–]*)\Z")
_FILE_EXTENSION_RE = re.compile(
    r"\.(?:md|py|json|ya?ml|toml|txt|csv|ini|cfg|sh|ps1|js|ts|template|html)\Z", re.IGNORECASE
)
# A path with a placeholder, a glob, a regex operator or a URL scheme names no one file.
_UNRESOLVED_RE = re.compile(r"[{}<>$*?\[\]()|^\\]|://")
_NEGATION_RE = re.compile(r"\b(?:WRONG|never|do\s+not|does\s+not|must\s+not)\b", re.IGNORECASE)
# A last path component made only of extensions names a file type and no file: ``.md``, ``.d.ts``,
# ``handlers/.md``, and an escaped ``SKILL\.md``, which normalising reads as ``SKILL/.md``. A dot
# file such as ``.mcp.json`` starts with a name that is no extension, so it stays a path.
_SUFFIX_ONLY_RE = re.compile(
    r"(?:\.(?:d|min|test|spec|md|py|json|ya?ml|toml|txt|csv|ini|cfg|sh|ps1|js|ts|template|html))+",
    re.IGNORECASE,
)
_ROOT_PLACEHOLDER_RE = re.compile(r"\{(?:plugin|project|planwise)_root\}")
_SCRIPT_RE = re.compile(r"\.(?:py|sh|ps1|js|ts)\Z", re.IGNORECASE)
# The text before a code span that names its script as the thing to run. The run verb counts only
# where it is clearly a verb: at the start of a clause, or in its ``-s`` form after a subject that
# can run a script.
# Anywhere else ``run`` may be a noun, and the script stays a read. After the verb come at most
# one article (``both`` and ``each`` count as one) and one word.
_CLAUSE_START = (
    r"(?:\A[\s>]*(?:(?:[-+]|\d+[.)])\s+)?(?:\[[ xX]\]\s*)?|[.,;:!?]\s+|[(|—–]\s*|\s--\s+"
    r"|\b(?:then|and|or|to|will|must|should|can|may|please)\s+)"
    r"(?:(?:then|next|first|finally|now|also|again)\s+)*"
)
_RUN_BEFORE_RE = re.compile(
    rf"(?:{_CLAUSE_START}(?:re-?)?(?:run|execute|invoke|call|launch)"
    r"|\b(?P<subject>[\w-]+)\s+(?:re-?)?(?:runs|executes|invokes|calls|launches))"
    r"\s+(?:(?:a|an|the|both|each)\s+)?(?:(?P<word>[\w-]+)\s+)?\Z",
    re.IGNORECASE,
)
# The subjects an ``-s`` form counts after. After any other word it may be a plural noun, as in
# ``git calls`` or ``earlier runs``.
_RUNNERS = frozenset({
    "it", "which", "that", "harness", "script", "step", "hook", "runner", "task", "agent", "module", "driver",
    "workflow", "handler", "job", "gate", "suite", "skill", "command", "loop", "ci",
})
# A word between the verb and the span that makes the script something other than the thing run:
# a preposition, a joining word or a verb that reads or writes it.
_NOT_THE_SCRIPT = frozenset({
    "on", "over", "against", "in", "into", "at", "through", "from", "to", "with", "for", "of", "after", "before",
    "and", "or", "then", "read", "open", "check", "inspect", "see", "review", "view", "compare", "diff", "grep",
    "edit", "write", "update", "fix", "site", "sites", "output", "results",
})
# A step that reads a sprint base marker takes it from the spawn prompt's ``Base commit:`` line.
_BASE_NAME_RE = re.compile(r"_BASE\b")
# A section qualifier such as ``§ 2`` or ``§ 3.1``, counted as one word.
_SECTION_MARK = r"§\s*\w+(?:[.-]\w+)*"
# A Notes for Agent line that tells the runner to read a file, with the path in a code span at
# most a few words after the verb.
_NOTES_READ_RE = re.compile(
    r"\b(?P<verb>read|re-read|force-read|consult|load|grep|glob)\b\s+(?:(?:the|a|its|this|that)\s+)?"
    rf"(?P<between>(?:(?:{_SECTION_MARK}|[\w-]+(?:[.'’][\w-]+)*)\s+){{0,3}}?(?:(?:at|in|from|of)\s+)?)"
    r"`(?P<span>[^`]+)`",
    re.IGNORECASE,
)
# Words between the verb and the span that make it something other than a file to read: its
# producer after ``by``, or a second verb that runs it.
_NOT_THE_READ_RE = re.compile(r"\bby\b|\b(?:and|then|or|to)\s+(?:run|execute|invoke|launch)\b", re.IGNORECASE)
_SEARCH_FOR_RE = re.compile(r"\bfor\b", re.IGNORECASE)
_SEARCH_PLACE_RE = re.compile(r"\b(?:at|in|from)\s*$", re.IGNORECASE)
# A further code span joined to that one takes the same verb or the same ``pinned blocks``.
_JOINED_SPAN_RE = re.compile(
    rf"(?:\s*{_SECTION_MARK})?\s*(?:,\s*(?:(?:and|or)\s+)?|(?:and|or)\s+)`([^`]+)`", re.IGNORECASE
)
_NOTES_SKIP_RE = re.compile(
    r"\b(?:don['’]t|shouldn['’]t|should\s+not|can['’]t|cannot|need\s+not|no\s+need\s+to)\b", re.IGNORECASE
)
# Where one clause ends, so that a negation in it says nothing about what follows.
_CLAUSE_BREAK_RE = re.compile(r"[.;,:]\s|\s(?:—|–|--)\s|\bbut\b", re.IGNORECASE)
# The capitalised label of a wrong example covers the rest of its line.
_WRONG_LABEL_RE = re.compile(r"\bWRONG\b")
# A pinned block is named after the words, between them, or before them unless a bare name
# follows them.
_BLOCK_AFTER_RE = re.compile(
    r"pinned block(?P<plural>s)?(?P<colon>:)?\s+(?:(?:named|called)\s+)?(?P<paren>\()?`(?P<name>[^`]+)`",
    re.IGNORECASE,
)
_BLOCK_INSIDE_RE = re.compile(r"\bpinned\s+`(?P<name>[^`]+)`\s+block\b", re.IGNORECASE)
_BLOCK_BEFORE_RE = re.compile(
    r"(?P<spans>(?:`[^`]+`\s*(?:,\s*(?:(?:and|or)\s+)?|(?:and|or)\s+))*`[^`]+`)\s+"
    r"(?P<words>pinned block(?P<plural>s)?)\b(?!\s+(?:(?:named|called)\s+)?`)",
    re.IGNORECASE,
)


def _clean_path(token: str) -> str:
    """Normalise a cited path and drop a trailing ``#heading`` or ``:line`` qualifier."""
    return _PATH_SUFFIX_RE.sub("", normalise_path(token))


def _is_file_path(token: str) -> bool:
    """A code span is a file path when it ends in a known file extension. A bare
    folder name such as ``Archive/`` is not read as a file."""
    if not token or " " in token or token.startswith("-") or _is_suffix_only(token):
        return False
    return bool(_FILE_EXTENSION_RE.search(token))


def _is_suffix_only(token: str) -> bool:
    return bool(_SUFFIX_ONLY_RE.fullmatch(token.rsplit("/", 1)[-1]))


def _is_scope_path(token: str) -> bool:
    """A ``path=`` argument names a file or a folder, so a slash is enough."""
    if not token or " " in token or token.startswith("-") or _is_suffix_only(token):
        return False
    return "/" in token or bool(_FILE_EXTENSION_RE.search(token))


def _names_a_run(before_span: str) -> bool:
    """True when the text before a code span ends in a run verb that names the span as run."""
    match = _RUN_BEFORE_RE.search(before_span.replace("*", ""))
    return (match is not None and (match["subject"] is None or match["subject"].lower() in _RUNNERS)
            and (match["word"] or "").lower() not in _NOT_THE_SCRIPT)


def _step_reads(line: str) -> list:
    """The resolved paths one Execution Step line names, in order and without repeats:
    each code span that is a file path, and each ``path=`` argument of a tool call. A script
    in a code span that a run verb directly before it names is run and not read, so it is
    left out."""
    found = []
    candidates = [(match.group(1), _is_file_path, match.start()) for match in _CODE_SPAN_RE.finditer(line)]
    candidates += [(match.group(2), _is_scope_path, None) for match in _PATH_ARG_RE.finditer(line)]
    for token, accepts, span_start in candidates:
        path = _clean_path(token)
        if not accepts(path) or _UNRESOLVED_RE.search(path) or path in found:
            continue
        if span_start is not None and _SCRIPT_RE.search(path) and _names_a_run(line[:span_start]):
            continue
        found.append(path)
    return found


def _plain(line: str) -> str:
    """``line`` without the bold and italic stars that stand outside its code spans."""
    return "`".join(part if index % 2 else part.replace("*", "") for index, part in enumerate(line.split("`")))


def _notes_prose(numbered):
    """``(number, text)`` as a reader of the prose sees it: no HTML comment text, and no bold or
    italic marker outside a code span."""
    return ((number, _plain(line)) for number, line in _outside_comments(numbered))


def _asks_no_read(match) -> bool:
    """True when the words between a read verb and its span make the span something other than
    a file to read, such as the term a ``grep for`` searches."""
    between = match["between"]
    if _NOT_THE_READ_RE.search(between):
        return True
    return (match["verb"].lower() in ("grep", "glob") and _SEARCH_FOR_RE.search(between) is not None
            and _SEARCH_PLACE_RE.search(between) is None)


def _notes_reads(line: str) -> list:
    """The resolved paths one Notes for Agent line tells the runner to read, in order and
    without repeats. A read its own clause negates is left out."""
    found = []
    for match in _NOTES_READ_RE.finditer(line):
        if _negated(line, match.start()) or _asks_no_read(match):
            continue
        span, end = match["span"], match.end()
        while span is not None:
            path = _clean_path(span)
            if _is_file_path(path) and not _UNRESOLVED_RE.search(path) and path not in found:
                found.append(path)
            joined = _JOINED_SPAN_RE.match(line, end)
            span, end = (joined.group(1), joined.end()) if joined else (None, end)
    return found


def _named_blocks(line: str):
    """Yield ``(start, name)`` for each pinned block the line names in a code span. The plural
    ``pinned blocks`` carries every span of a joined list. A file name is not taken as a block
    unless it is the one name written right after the words. A span after a colon or in
    brackets is not the block when a name stands before the words."""
    named_before = set()
    for match in _BLOCK_BEFORE_RE.finditer(line):
        names = _CODE_SPAN_RE.findall(match["spans"])
        for name in names if match["plural"] else names[-1:]:
            if not _is_file_path(_clean_path(name)):
                named_before.add(match.start("words"))
                yield match.start(), name
    for match in _BLOCK_AFTER_RE.finditer(line):
        if (match["colon"] or match["paren"]) and match.start() in named_before:
            continue
        if not (match["paren"] and _is_file_path(_clean_path(match["name"]))):
            yield match.start(), match["name"]
        joined = _JOINED_SPAN_RE.match(line, match.end()) if match["plural"] else None
        while joined:
            if not _is_file_path(_clean_path(joined.group(1))):
                yield match.start(), joined.group(1)
            joined = _JOINED_SPAN_RE.match(line, joined.end())
    for match in _BLOCK_INSIDE_RE.finditer(line):
        yield match.start(), match["name"]


def _negated(line: str, start: int) -> bool:
    """True when the clause that leads to ``start`` says not to do what follows, or the line
    labels it as the wrong example."""
    before = line[:start]
    if _WRONG_LABEL_RE.search(before):
        return True
    clause = _CLAUSE_BREAK_RE.split(before)[-1]
    return bool(_NEGATION_RE.search(clause) or _NOTES_SKIP_RE.search(clause))


def _holds(text: str, block: str) -> bool:
    """True when ``text`` names ``block`` as a whole word, in any letter case."""
    return re.search(rf"(?<![\w-]){re.escape(block)}(?![\w-])", text, re.IGNORECASE) is not None


def _row_paths(cells) -> list:
    """Every path a Required Context row names, across all its cells. A row that holds a
    command, such as a ``Grep`` over a folder, names its scope the same way."""
    paths = []
    for cell in cells:
        candidates = [match.group(1) for match in _CODE_SPAN_RE.finditer(cell)]
        candidates += [match.group(2) for match in _PATH_ARG_RE.finditer(cell)]
        for token in candidates:
            path = _clean_path(token)
            if path:
                paths.append(path)
    return paths


def _row_covers(row_path: str, read_path: str) -> bool:
    """A row covers a read when the paths meet, or when the row names a folder
    (a trailing slash) that holds the read."""
    if paths_meet(row_path, read_path):
        return True
    return row_path.endswith("/") and read_path.startswith(row_path)


def _file_place(token: str, task_path: Path, plan_root: Path):
    """Where ``token`` points, as one comparable path, or None when its spelling differs from
    the disk in letter case. A ``../`` token is read from the task's folder. Any other token is
    resolved as a Required Context cell is, and from the project root when no file exists yet,
    because a plan is linted before its outputs are written. Each part that exists must match
    in exact letter case: a file system that ignores case resolves a spelling that fails on one
    that does not."""
    parts = Path(token).parts
    if not parts or Path(token).is_absolute():
        return None
    project_root = _lint_project_root(plan_root)
    if token.startswith("../"):
        base = task_path.parent
    else:
        found = resolve_context_path(token, task_path, plan_root, project_root)
        under = found is not None and len(found.parts) > len(parts)
        base = found.parents[len(parts) - 1] if under else project_root
    current = base.resolve()
    for part in parts:
        if part == "..":
            current = current.parent
            continue
        try:
            if (current / part).exists() and part not in os.listdir(current):
                return None
        except OSError:
            return None
        current = current / part
    return os.path.normcase(os.path.realpath(current)) if current.is_file() else str(current)


def _names_listed_file(path: str, listed, task_path: Path, plan_root: Path, places: dict) -> bool:
    """True when ``path`` is another spelling of a file that a ``listed`` path names. ``places``
    holds the task's resolved tokens, so each one is read from the disk once."""
    def place(token):
        if token not in places:
            places[token] = _file_place(token, task_path, plan_root)
        return places[token]

    target = place(path)
    return target is not None and any(place(other) == target for other in listed)


def _listed_file_holds(block: str, listed, task_path: Path, plan_root: Path) -> bool:
    """True when a Required Context path names a file other than the task file itself whose
    text holds the block's name, or names a session Orchestration that cannot be opened."""
    project_root = _lint_project_root(plan_root)
    for token in listed:
        # The resolver expands the root placeholders, so they do not make a path unresolved.
        if not _is_file_path(token) or _UNRESOLVED_RE.search(_ROOT_PLACEHOLDER_RE.sub("", token)):
            continue
        found = resolve_context_path(token, task_path, plan_root, project_root)
        if found is None or not found.is_file():
            if token.lower().endswith(_ORCHESTRATION_SUFFIX.lower()):
                return True
            continue
        if found.samefile(task_path):
            continue
        try:
            text = found.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if _holds(text, block):
            return True
    return False


# (section, its lines as the path reader takes them, the path reader, the opening of its message,
# the lines that reader skips)
_CHECK54_SECTIONS = (
    ("execution steps", iter, _step_reads, "This Execution Step names {!r}", (_NEGATION_RE, _BASE_NAME_RE)),
    ("notes for agent", _notes_prose, _notes_reads, "This Notes for Agent line tells the runner to read {!r}",
     (_BASE_NAME_RE,)),
)


def _check54_step_reads_path_without_required_context_row(context) -> list:
    """Check 54 -- an Execution Step names a path that no Required Context row covers
    and that the task's ``**Output:**`` line does not name (task-content-fidelity.md
    §9.A.17, Reviewer Check 123). The token budget trusts Required Context, so a file
    a step reads with no row is unpriced and the estimate runs low by its size. Input:
    the unfenced lines of the Execution Steps section, reading each code span that is
    a path and each ``path=`` argument of a tool call. The unfenced lines of the Notes
    for Agent section are read too, for each code-span path that follows a read verb
    (read, consult, load, grep, glob) and each span joined to it. A row covers a read when any
    path the row names, in any cell, equals the read or meets it on a path-component
    boundary, or when the row names a folder that holds it. A read that points, in exact
    letter case, at the same file as a row or Output path is covered too, whether or not
    the file exists yet. A name made only of extensions, such as ``.md``, is no path,
    and a script that a run verb directly before it names is not read. ``run`` counts as that
    verb only where it is clearly one, so a noun such as ``the last run`` hides nothing. A task file with a
    Required Context heading and no table is read as having no rows. A task file
    with no Required Context heading is skipped, because it has nothing to compare
    with. A path with a placeholder, a
    glob, a regex operator or a URL, a line that negates (never, do not, WRONG), and a
    line that names a ``_BASE`` marker (read from the spawn prompt's ``Base commit:``
    line) are skipped. In a Notes line a negation, ``don't`` included, silences only what
    its own clause names, so ``Read `x`. Do not edit it.`` still reports the read.

    Both sections are also read for a pinned block named in a code span. The finding
    is reported when no Orchestration file in the task's own folder holds the block's
    name as a whole word, no listed file holds it, and no Required Context row names a
    session Orchestration that cannot be opened, so the dispatch has nothing to paste
    (agent-orchestration-delegated.md section 1.6.1). Only a negation in the same clause,
    before the block, silences it. An Orchestration has no fixed form for defining a block,
    so a common one-word name can read as held by unrelated text.

    Advisory, so WARNING, as Check 123 states; Check 123's ERROR
    tier needs a measured cost and is not applied here. It cannot see a read written
    without a code span, a Notes read whose verb is more than a few words before the
    path or that follows another code span, a read inside a fenced block, a placeholder path, a row that
    names a file the step does not read (a row is never reported), or whether a row
    that covers the path prices it at the right size.
    """
    findings = []
    root = Path(context.plan_root)
    orchestrations = {}
    for rel, lines in _orchestration_files(context):
        orchestrations.setdefault(Path(rel).parent.as_posix(), []).append("\n".join(lines))
    for rel, lines in _task_files(context):
        if not any(True for _hit in _walk_section(lines, ("required context",), first_only=True)):
            continue
        output = output_paths("\n".join(lines)) or set()
        covered = [
            path for _number, _line, cells, _header in _required_context_rows(lines)
            for path in _row_paths(cells)
        ]
        beside = orchestrations.get(Path(rel).parent.as_posix(), [])
        seen, places, blocks = set(), {}, set()
        for section, prepare, reads, opening, skips in _CHECK54_SECTIONS:
            numbered = list(_section_lines(lines, (section,)))
            for number, line in prepare(numbered):
                if any(skip.search(line) for skip in skips):
                    continue
                for path in reads(line):
                    if path in seen:
                        continue
                    if any(paths_meet(path, declared) for declared in output):
                        continue
                    if any(_row_covers(row, path) for row in covered):
                        continue
                    if _names_listed_file(path, [*covered, *output], root / rel, root, places):
                        continue
                    seen.add(path)
                    findings.append(_finding(
                        check=54, severity=SEVERITY_WARNING, file=rel, line=number, command=line.strip(),
                        message=(
                            f"{opening.format(path)}, and no Required Context row covers it "
                            "or the Output field names it. The token budget trusts Required Context, so "
                            "the file is unpriced and the estimate runs low by its size. Add a measured "
                            "row and re-derive the subtotal and Estimated Tokens "
                            "(task-content-fidelity.md, Reviewer Check 123)"
                        ),
                    ))
            for number, line in _notes_prose(numbered):
                for start, block in _named_blocks(line):
                    if block.casefold() in blocks or _negated(line, start):
                        continue
                    if any(_holds(held, block) for held in beside):
                        continue
                    if _listed_file_holds(block, covered, root / rel, root):
                        continue
                    blocks.add(block.casefold())
                    findings.append(_finding(
                        check=54, severity=SEVERITY_WARNING, file=rel, line=number, command=line.strip(),
                        message=(
                            f"This line names the pinned block {block!r}. No Orchestration file in the "
                            "task's folder holds that name, and no Required Context file does, so the "
                            "dispatch has nothing to paste on the spawn prompt's `Pinned blocks:` line. "
                            "Add the block to the session Orchestration, or add its file to Required "
                            "Context (agent-orchestration-delegated.md section 1.6.1)"
                        ),
                    ))
    return findings


# --- Check 57: one task's Depends On differs across the three layers that state it ---
# --- Check 58: a cross-sprint Required Context row with no Cross-Sprint Refs field ---
_DEPENDS_HEADER_RE = re.compile(r"^\*\*Depends On:\*\*(.*)$")
_TASK_ID_HEADER_RE = re.compile(r"^\*\*Task ID:\*\*(.*)$")
_CROSS_SPRINT_REFS_RE = re.compile(r"^\*\*Cross-Sprint Refs:\*\*")
# A list item, or an indented line that continues one.
_LIST_LINE_RE = re.compile(r"\s*(?:[-*+]|\d+\.)\s|\s+\S")
_NONE_VALUE_RE = re.compile(r"\s*[*_`\"']*none(?![A-Za-z0-9])", re.IGNORECASE)
_LIST_SEPARATOR_RE = re.compile(r"[\s,;()\[\]\u2013\u2014]+")
# The end of a path, and what no word inside one path does: start an argument or hold a pattern.
_PATH_END_RE = re.compile(r"(?:\.[A-Za-z][A-Za-z0-9]{0,7}|/)\Z")
_ARGUMENT_START_RE = re.compile(r"-|\.{0,2}/|\{|[A-Za-z]:")
_PATTERN_CHAR_RE = re.compile(r"[*?<>|$]")
# A quoted string, or a run of text with no space.
_QUOTED_WORD_RE = re.compile(r"(?:[\w.-]+=)?(?:'[^']*'|\"[^\"]*\")|\S+")
_ASSIGNMENT_RE = re.compile(r"^[\w.-]+=")
# A root a listed path can start from, which stands for no folder to compare.
_PLAN_ALIAS_RE = re.compile(r"^\{(?:project_root|planwise_root|plan_path)\}/*")
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->")
# A folder, so a last component with an extension, such as ``Sprint-NN-retro.md``, is none.
_SPRINT_FOLDER_RE = re.compile(r"(?:^|/)Sprint-(\d{2})(?=/|-[^/]*/|-[^/.]*$)")
_TASK_NUMBER_RE = re.compile(r"-(\d+)\s*$")
_ORCHESTRATION_SUFFIX = "-Orchestration.md"


def _header_fields(lines):
    """The task file's header lines, down to its first ``## `` heading, as ``(number, line)``."""
    for number, line in enumerate(lines, start=1):
        if line.startswith("## "):
            return
        yield number, line


def _read_lines(path):
    """A file's lines with carriage returns removed, or None when it cannot be read."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    return [raw.rstrip("\r") for raw in text.split("\n")]


def _depends_by_task(lines, start, stop):
    """``{task number: Depends On cell}`` for the one task table in ``lines[start:stop]`` that
    has ``#``, ``Task`` and ``Depends On`` columns, or None when there is not exactly one."""
    tables = []
    for _header_index, _token_col, rows, header in _token_tables(lines, start, stop):
        columns = (_col(header, ("#",)), _col(header, ("task",)), _col(header, ("depends on",)))
        if None not in columns:
            tables.append((rows, header, columns[0], columns[2]))
    if len(tables) != 1:
        return None
    rows, header, number_col, depends_col = tables[0]
    found = {}
    for row in rows:
        cells = _cells(_split_eol(lines[row])[0], len(header))
        if len(cells) == len(header) and cells[number_col].strip().isdigit():
            found.setdefault(int(cells[number_col].strip()), cells[depends_col])
    return found


def _orchestration_layer(folder):
    """The Orchestration's ``Session Task List`` map in ``folder``, or None."""
    files = sorted(folder.glob(f"*{_ORCHESTRATION_SUFFIX}"))
    lines = _read_lines(files[0]) if len(files) == 1 else None
    bounds = _section_bounds(lines, "Session Task List") if lines is not None else None
    if lines is None or bounds is None:
        return None
    return _depends_by_task(lines, *bounds)


def _sprint_layer(folder, session_id):
    """The Sprint Plan's ``Session Details`` map for ``session_id``, or None. The Sprint Plan
    sits one folder above the session folder."""
    files = sorted(folder.parent.glob("*-Sprint-Plan.md"))
    lines = _read_lines(files[0]) if len(files) == 1 else None
    details = _section_bounds(lines, "Session Details") if lines is not None else None
    if lines is None or details is None:
        return None
    id_re = rf"(?<![\w-]){re.escape(session_id)}(?![\w-])"
    start = next((i for i in range(*details)
                  if lines[i].startswith("### ") and re.search(id_re, lines[i])), None)
    if start is None:
        return None
    stop = next((j for j in range(start + 1, details[1]) if re.match(r"^#{1,3}\s", lines[j])), details[1])
    return _depends_by_task(lines, start, stop)


def _session_layers(folder, session_id, cache):
    """``(orchestration, sprint plan)`` maps of task number to ``Depends On`` cell for the session
    in ``folder``. A layer that is missing, ambiguous or has no such table is None. The result is
    cached per folder, so each file is read once however many tasks the session holds."""
    if folder not in cache:
        cache[folder] = _orchestration_layer(folder), _sprint_layer(folder, session_id)
    return cache[folder]


def _check57_depends_on_layers_disagree(context) -> list:
    """Check 57 -- a task's ``Depends On`` differs across the task-file header, the Orchestration
    ``## Session Task List`` cell and the Sprint Plan ``## Session Details`` cell for the same
    task (Reviewer Check 137). The task file is the layer written with the task's Required
    Context in front of the author, and the other two restate it, so any difference is drift
    in a restated layer. Input: each task file's ``**Depends On:**`` header line, and the row
    numbered like the task in the Orchestration in the same folder and in the Sprint Plan one
    folder up. The task number comes from the ``**Task ID:**`` suffix. A task-file header
    outside the first block above its first ``## `` heading is not read. Cells compare as
    sets after the normalisation in ``_dependency_set``: backticks, bold and comments are
    dropped, ``-``, ``None`` and an empty cell are the empty set, a bare number compares as
    an integer, and a prefixed entry compares as the pair of its prefix and full Task ID.
    ERROR, because each layer states the same dependency and the layers cannot all be right.
    A layer that is missing, whose file is not unique in its folder, that has no table with
    ``#``, ``Task`` and ``Depends On`` columns, or that has no row for the task is skipped,
    and a task with no other layer to compare is silent. It does not read the Orchestration
    ``**Prerequisite:**`` header, because that header names sessions and
    ``plan_dependencies.py`` reads them. It cannot see a task listed in a table outside the
    two sections named above.
    """
    findings = []
    root = Path(context.plan_root)
    cache: dict = {}
    for rel, lines in _task_files(context):
        header = list(_header_fields(lines))
        depends = next(((n, m.group(1)) for n, ln in header if (m := _DEPENDS_HEADER_RE.match(ln))), None)
        task_id = next((m.group(1) for _n, ln in header if (m := _TASK_ID_HEADER_RE.match(ln))), "")
        task_id = task_id.replace("`", "").replace("*", "").strip()
        number = _TASK_NUMBER_RE.search(task_id)
        if depends is None or number is None:
            continue
        orchestration, sprint = _session_layers((root / rel).parent, task_id.rsplit("-", 1)[0], cache)
        values = {"the task header": _dependency_set(depends[1])}
        for name, layer in (("the Orchestration Session Task List", orchestration),
                            ("the Sprint Plan Session Details", sprint)):
            if layer is not None and int(number.group(1)) in layer:
                values[name] = _dependency_set(layer[int(number.group(1))])
        if len(set(values.values())) < 2:
            continue
        shown = "; ".join(f"{name}: {_describe(entries)}" for name, entries in values.items())
        findings.append(_finding(
            check=57, severity=SEVERITY_ERROR, file=rel, line=depends[0],
            command=f"**Depends On:**{depends[1]}".strip(),
            message=(
                f"Task {task_id} states different Depends On sets in its layers ({shown}). "
                "Copy the task header's value into the other layers, or correct the header "
                "(task-file-and-tracking-requirements.md, Reviewer Check 137)"
            ),
        ))
    return findings


def _norm_folder(text: str) -> str:
    return os.path.normcase(os.path.normpath(text))


def in_own_tree(prefix: str, *, own_tree, task_dir) -> bool:
    """True when ``prefix``, the text of a path before its ``Sprint-NN`` folder, can name the
    folder that holds the task's sprint folders. An empty prefix does. A ``.`` or ``..`` prefix
    is read from the task's folder. Any other prefix must be that folder or end it on a
    component boundary. A missing ``own_tree`` or ``task_dir`` counts a prefix as the own
    tree where it cannot be compared."""
    if not prefix:
        return True
    if prefix in (".", "..") or prefix.startswith(("./", "../")):
        if task_dir is None:
            return True
        tree = own_tree if own_tree is not None else "."
        return _norm_folder(os.path.join(task_dir, prefix)) == _norm_folder(tree)
    if own_tree is None:
        return True
    tree, head = _norm_folder(own_tree), _norm_folder(prefix)
    return tree == head or tree.endswith(os.sep + head)


def _is_spaced_path(text: str, *, own_tree, task_dir) -> bool:
    """True when ``text`` is one path that holds spaces. It ends in an extension or a slash, no
    later word starts an argument or a sprint folder or holds a pattern character, and no two words
    hold a sprint folder. A
    spaced folder name above the sprint folder must belong to the own tree. Without one, the first
    word is a folder and no script."""
    words = text.split()
    if len(words) < 2 or not _PATH_END_RE.search(words[-1]):
        return False
    if any(_ARGUMENT_START_RE.match(word) or _SPRINT_FOLDER_RE.match(word) or _PATTERN_CHAR_RE.search(word)
           for word in words[1:]):
        return False
    if sum(1 for word in words if _SPRINT_FOLDER_RE.search(word)) > 1:
        return False
    sprint = _SPRINT_FOLDER_RE.search(text)
    if sprint is not None and " " in text[:sprint.start()]:
        prefix = _PLAN_ALIAS_RE.sub("", text[:sprint.start()])
        return own_tree is not None and in_own_tree(prefix, own_tree=own_tree, task_dir=task_dir)
    return "/" in words[0] and not _FILE_EXTENSION_RE.search(words[0])


def _command_words(command: str, *, own_tree, task_dir):
    """The words of ``command``. A quoted path with spaces in it stays one word."""
    for token in _QUOTED_WORD_RE.findall(command):
        quoted = _ASSIGNMENT_RE.sub("", token).strip("'\",;")
        if _is_spaced_path(normalise_path(quoted), own_tree=own_tree, task_dir=task_dir):
            yield quoted
            continue
        for word in token.split():
            yield _ASSIGNMENT_RE.sub("", word.strip("'\",;")).strip("'\"")


def row_path_words(cells, *, own_tree=None, task_dir=None) -> list:
    """The paths of a Required Context row. A code span that holds a space, such as a command,
    gives its words that look like a path, each without a leading ``name=``. A span that is one
    path, as ``_is_spaced_path`` reads it, keeps its spaces."""
    paths = []
    for path in _row_paths(cells):
        if " " not in path or _is_spaced_path(path, own_tree=own_tree, task_dir=task_dir):
            paths.append(_ASSIGNMENT_RE.sub("", path))
            continue
        words = _command_words(path, own_tree=own_tree, task_dir=task_dir)
        paths.extend(_clean_path(word) for word in words
                     if looks_like_path(word)
                     or _is_spaced_path(normalise_path(word), own_tree=own_tree, task_dir=task_dir))
    return paths


def cross_sprint_reads(own_sprint: str, rows, *, own_tree=None, task_dir=None) -> list:
    """``[(row index, path, sprint)]`` for each distinct path of ``rows``, a list of cell lists,
    that lies under a ``Sprint-NN`` folder of the own plan tree with a number other than
    ``own_sprint``. A path with a placeholder, a glob, a regex operator or a URL is skipped."""
    reads, seen = [], set()
    for index, cells in enumerate(rows):
        for path in row_path_words(cells, own_tree=own_tree, task_dir=task_dir):
            bare = _PLAN_ALIAS_RE.sub("", path)
            other = _SPRINT_FOLDER_RE.search(bare)
            if other is None or other.group(1) == own_sprint or _UNRESOLVED_RE.search(bare):
                continue
            tail = posixpath.normpath(bare[other.start():].lstrip("/"))
            if tail in seen or not in_own_tree(bare[:other.start()], own_tree=own_tree, task_dir=task_dir):
                continue
            seen.add(tail)
            reads.append((index, path, other.group(1)))
    return reads


def _refs_value(lines):
    """The ``Cross-Sprint Refs`` value of a task file's header: the text of its line and of the
    list lines under it, without HTML comments. None when the header has no such line."""
    value = None
    for _number, line in _outside_comments(_header_fields(lines)):
        if value is None:
            if _CROSS_SPRINT_REFS_RE.match(line):
                value = [_CROSS_SPRINT_REFS_RE.sub("", line)]
        elif _LIST_LINE_RE.match(line):
            value.append(line)
        elif line.strip():
            break
    return None if value is None else "\n".join(value)


def _listed_paths(value: str, *, own_tree, task_dir) -> list:
    """The paths a ``Cross-Sprint Refs`` value writes, in a code span or outside one. A value
    that starts with ``None`` writes none."""
    if _NONE_VALUE_RE.match(value):
        return []
    paths = row_path_words([value], own_tree=own_tree, task_dir=task_dir)
    for word in _LIST_SEPARATOR_RE.split(_CODE_SPAN_RE.sub(" ", value)):
        word = word.strip("`'\":*<>").rstrip(".")
        if word.startswith("_") and word.endswith("_"):
            word = word.strip("_")
        if looks_like_path(word):
            paths.append(_clean_path(word))
    return paths


def _tree_tail(path: str, *, own_tree, task_dir):
    """``path`` from its ``Sprint-NN`` folder on, when it is a path of the own tree, else None."""
    sprint = _SPRINT_FOLDER_RE.search(path)
    if sprint is None:
        return None
    prefix = _PLAN_ALIAS_RE.sub("", path[:sprint.start()])
    if not in_own_tree(prefix, own_tree=own_tree, task_dir=task_dir):
        return None
    return posixpath.normpath(path[sprint.start():].lstrip("/"))


def _lists_path(value: str, path: str, *, own_tree=None, task_dir=None) -> bool:
    """True when a ``Cross-Sprint Refs`` value names ``path``, a path of the own tree. A value
    that holds ``path`` whole does, whatever text touches it, unless it starts with ``None``. A
    path it writes with a ``Sprint-NN`` folder must be of the own tree too and read the same from
    that folder on. A shorter spelling, such as a file name or an ``Outputs/`` path, must end
    ``path``."""
    target = _tree_tail(path, own_tree=own_tree, task_dir=task_dir)
    if target is None:
        return False
    # No path or name character before it, and none that makes a longer file name after it.
    whole = rf"(?<![A-Za-z0-9./-]){re.escape(path)}(?!_*[A-Za-z0-9-]|\.[A-Za-z0-9]|/)"
    if not _NONE_VALUE_RE.match(value) and re.search(whole, value):
        return True
    for listed in _listed_paths(value, own_tree=own_tree, task_dir=task_dir):
        if _SPRINT_FOLDER_RE.search(listed):
            if _tree_tail(listed, own_tree=own_tree, task_dir=task_dir) == target:
                return True
        elif paths_meet(target, posixpath.normpath(listed)):
            return True
    return False


def _check58_cross_sprint_read_without_refs_field(context) -> list:
    """Check 58 -- a Required Context row names a path under another sprint's folder, and the
    task header's ``**Cross-Sprint Refs:**`` field is missing or does not list it (Reviewer
    Check 138). The task-file template makes that field conditional on such a read. Input: each
    task file's header block, and the paths named in every cell of its ``## Required Context``
    rows. ``cross_sprint_reads`` picks the paths: the task's own sprint is the ``Sprint-NN``
    folder in its path under the plan root, and another plan's ``Sprint-NN`` folder is no
    cross-sprint read. The field's value is its line and the list lines under it, without HTML
    comments. ``_lists_path`` decides what it lists. A value that starts with ``None``, a Task ID
    or prose lists none. One finding per distinct path. WARNING, because the field is a navigation aid and the dependency itself
    is Check 57's and the ``Depends On`` prefix checks' concern. A task whose path holds no
    ``Sprint-NN`` folder is skipped, because its own sprint is unknown. It cannot see a
    cross-sprint read cited without a ``Sprint-NN`` folder in the path, or a path that names a
    sprint by something other than that folder.
    """
    findings = []
    root = Path(context.plan_root).resolve()
    for rel, lines in _task_files(context):
        own = _SPRINT_FOLDER_RE.search(rel)
        if own is None:
            continue
        value = _refs_value(lines)
        rows = list(_required_context_rows(lines))
        own_tree, task_dir = os.path.join(str(root), rel[:own.start()]), str((root / rel).parent)
        reads = cross_sprint_reads(
            own.group(1), [cells for _number, _line, cells, _header in rows],
            own_tree=own_tree, task_dir=task_dir)
        for index, path, sprint in reads:
            if value is not None and _lists_path(value, path, own_tree=own_tree, task_dir=task_dir):
                continue
            number, line = rows[index][:2]
            lack = ("the task header has no **Cross-Sprint Refs:** field" if value is None
                    else "the **Cross-Sprint Refs:** field does not list it")
            findings.append(_finding(
                check=58, severity=SEVERITY_WARNING, file=rel, line=number, command=line.strip(),
                message=(
                    f"This Required Context row names {path!r} under Sprint-{sprint}, and {lack}. "
                    "The template requires the field to list each cross-sprint file that Required "
                    "Context cites. List the file there, and keep the producer's Task ID in "
                    "Depends On (task-file-and-tracking-requirements.md, Reviewer Check 138)"
                ),
            ))
    return findings


# --- Check 59: the Sprint Plan Write-Set, the Orchestration write-targets, a task's Output line and its Expected Output paths agree ---
_OUTPUT_LINE_RE = re.compile(r"^\s*\*\*Output:\*\*")
_OUTPUTS_FOLDER_RE = re.compile(r"(?:^|/)Outputs/")
_SPRINT_PLAN_SUFFIX = "-Sprint-Plan.md"
_MEMBERS_COLUMN = ("members",)
_MEMBER_TARGETS_COLUMN = ("member write-targets",)
# A slash that stands alone as a word parts one member's write-targets from the next.
_MEMBER_PART_RE = re.compile(r"(?:^|(?<=\s))/(?=\s|$)")
_QUALIFIER_EDGE = " \t,;.:+-/()—–"
_QUALIFIER_JOINER_RE = re.compile(r"^(?:and|or)\b|\b(?:and|or)$")
# A span that shortens a path, is a bare extension or starts with a hyphen names no one file.
_SHORTENED_PATH_RE = re.compile(r"…|\.\.\.|^-|^\.[A-Za-z0-9]+$")
# A first segment in the alias shape that no legend expanded.
_UNEXPANDED_ALIAS_RE = re.compile(r"^[A-Z][A-Z0-9]{0,3}/")
_OUTPUT_SURFACE = "the Output line"
_WRITE_SET_SURFACE = "the Sprint Plan Write-Set"
_MEMBER_SURFACE = 'the Orchestration "Member write-targets" cell'


def _path_covers(declared: str, path: str) -> bool:
    """Two paths cover each other when they meet on a path-component boundary, or when one
    is a folder (a trailing slash) that holds the other at a component boundary."""
    if paths_meet(declared, path):
        return True
    return any(
        folder.endswith("/") and f"/{folder}" in f"/{other}"
        for folder, other in ((declared, path), (path, declared))
    )


def _attached_text(text: str, path_follows: bool) -> str:
    """The free text attached to a path, folded for comparison. When another path follows,
    the text ends where the lead-in to that path starts: at the matching close bracket when
    the text opens with a round bracket, and otherwise at the first comma or semicolon outside
    round brackets. With no path after it, the whole text counts. Backticks are dropped,
    whitespace runs become one space and case is folded. Edge separators (a comma, a
    semicolon, a period, a colon, a plus sign, a hyphen, a dash, a slash, a round bracket) and
    an edge ``and`` or ``or`` are dropped, because they join two paths and qualify neither."""
    text = text.replace("`", "").lstrip()
    if path_follows:
        opens = text.startswith("(")
        depth = 0
        for position, char in enumerate(text):
            depth += (char == "(") - (char == ")")
            if opens and depth == 0:
                text = text[1:position]
                break
            if not opens and depth <= 0 and char in ",;":
                text = text[:position]
                break
    text = " ".join(text.split()).casefold()
    while True:
        trimmed = _QUALIFIER_JOINER_RE.sub("", text.strip(_QUALIFIER_EDGE)).strip(_QUALIFIER_EDGE)
        if trimmed == text:
            return text
        text = trimmed


def _path_texts(text: str) -> list:
    """``(path token, attached text)`` for each code span of ``text`` that names a path, in
    order. A span names a path when its first word looks like one. The plan writer puts a
    spec output's trailing text inside the span, so the words after the first belong to the
    attached text. That text runs on to the next such span, or the end of ``text``, and
    ``_attached_text`` folds it. A code span that names no path stays inside the text. HTML
    comment text is removed first."""
    text = _HTML_COMMENT_RE.sub("", text)
    found = []
    for span in _CODE_SPAN_RE.finditer(text):
        words = span.group(1).split(None, 1)
        if words and looks_like_path(words[0]):
            found.append((words[0], words[1] if len(words) > 1 else "", span))
    stops = [span.start() for _token, _inner, span in found[1:]] + [len(text)]
    return [
        (token, _attached_text(f"{inner} {text[span.end():stop]}", position + 1 < len(found)))
        for position, ((token, inner, span), stop) in enumerate(zip(found, stops))
    ]


def _write_set_rows(lines) -> list:
    """The first Write-Set table of a Sprint Plan as ``(row index, path, task ids)``, alias
    legend expanded and paths normalised. The reader is ``lint_execution_input_plan``'s
    ``_write_set``, which needs the core module bound. Importing ``lint_execution_input``
    binds it, so the import sits here and the module is read only when a plan is."""
    import lint_execution_input as core

    doc = core.Doc(Path("Sprint-Plan.md"), list(lines))
    return [
        (index, normalise_path(path), tasks)
        for index, path, tasks in lint_execution_input_plan._write_set(doc)
    ]


def _write_set_texts(lines) -> tuple:
    """``([(path, task ids, attached text), ...], alias legend)`` of a Sprint Plan. The entries
    come from the path cell of each row of the first Write-Set table, read by ``_path_texts``,
    so a path whose text sits inside its code span is included. The legend is the one every
    Write-Set section of the plan states, merged."""
    import lint_execution_input as core

    plan = lint_execution_input_plan
    doc = core.Doc(Path("Sprint-Plan.md"), list(lines))
    texts = []
    for span in core.ranges_titled(doc.lines, plan.WRITE_SET_TITLE_RE):
        legend = plan._alias_legend(doc.lines, span)
        header, rows = core.first_table(doc.lines, span)
        path_at = plan._column_index(header, r"path|file") or 0
        task_at = plan._column_index(header, r"task")
        for _index, cells in rows:
            if path_at >= len(cells):
                continue
            tasks = plan.TASK_ID_RE.findall(cells[task_at]) if task_at is not None and task_at < len(cells) else []
            for token, text in _path_texts(cells[path_at]):
                texts.append((normalise_path(plan._expand_alias(token.rstrip(",.;"), legend)), tasks, text))
        break
    return texts, plan._plan_legend(doc)


def _sprint_plan(task_path, cache) -> tuple:
    """``(Write-Set rows, Write-Set texts, alias legend)`` of the one Sprint Plan one folder
    above the task's session folder, read by ``_sprint_plan_in``."""
    return _sprint_plan_in(task_path.parent.parent, cache)


def _sprint_plan_in(folder, cache) -> tuple:
    """``(Write-Set rows, Write-Set texts, alias legend)`` of the one Sprint Plan in
    ``folder``. The rows are None when that file is missing, not unique, unreadable or has no
    Write-Set heading. The rows are empty when the heading's table holds no path row, such as
    the one ``none`` row. The texts and the legend are empty when the file is missing, not
    unique or unreadable. Cached per Sprint Plan, so each plan is read once however many tasks
    it holds."""
    import lint_execution_input as core

    plans = sorted(folder.glob(f"*{_SPRINT_PLAN_SUFFIX}"))
    if len(plans) != 1:
        return None, [], {}
    if plans[0] not in cache:
        lines = _read_lines(plans[0])
        if lines is None:
            cache[plans[0]] = (None, [], {})
        else:
            title = lint_execution_input_plan.WRITE_SET_TITLE_RE
            rows = _write_set_rows(lines) if core.ranges_titled(lines, title) else None
            cache[plans[0]] = (rows, *_write_set_texts(lines))
    return cache[plans[0]]


def _expected_output_lines(lines):
    """Yield ``(number, line)`` for each unfenced line directly under the Expected Output
    heading, down to its first sub-heading. The task-file template puts a conditional
    sub-section of its own prose under that heading, and that prose is not the task's claim."""
    opened = False
    for number, line, is_heading in _walk_section(lines, ("expected output",)):
        if not is_heading:
            yield number, line
        elif opened:
            return
        else:
            opened = True


def _outside_comments(numbered):
    """Yield ``(number, text)`` for each ``(number, line)`` with HTML comment text removed, a
    comment that spans several lines included. A line that is wholly inside a comment is
    dropped. The task-file template leaves long guidance comments under its headings, and
    their code spans name reference files the task does not touch."""
    inside = False
    for number, line in numbered:
        kept = []
        rest = line
        while rest:
            if inside:
                end = rest.find("-->")
                if end < 0:
                    rest = ""
                    break
                rest = rest[end + 3:]
                inside = False
                continue
            # A marker inside a code span is text the line quotes, and opens no comment.
            start = _CODE_SPAN_RE.sub(lambda span: "`" * len(span.group()), rest).find("<!--")
            if start < 0:
                kept.append(rest)
                break
            kept.append(rest[:start])
            rest = rest[start + 4:]
            inside = True
        text = "".join(kept)
        if text.strip():
            yield number, text


def _is_comparable(path: str) -> bool:
    """A path names one file or folder: no placeholder, glob, regex operator or URL."""
    return bool(path) and not _UNRESOLVED_RE.search(path)


def _member_parts(cell: str) -> list:
    """One text per member of a ``Member write-targets`` cell. The cell is cut at each slash
    that stands alone as a word outside a code span, which is how the plan writer joins the
    members' write-targets. HTML comment text is removed first."""
    parts = [""]
    for position, segment in enumerate(re.split(r"(`[^`]*`)", _HTML_COMMENT_RE.sub("", cell))):
        if position % 2:
            parts[-1] += segment
            continue
        pieces = _MEMBER_PART_RE.split(segment)
        parts[-1] += pieces[0]
        parts.extend(pieces[1:])
    return parts


def _member_path(token: str, legend: dict) -> str:
    """The comparable path a ``Member write-targets`` span names, or an empty string. An alias
    the legend defines is expanded, and leading ``../`` segments are dropped, because a cell
    may name a file relative to the session folder. A span that shortens a path with an
    ellipsis, is a bare extension, starts with a hyphen, or keeps an alias no legend defines
    names no one file."""
    path = normalise_path(lint_execution_input_plan._expand_alias(token.rstrip(",.;"), legend))
    while path.startswith("../"):
        path = path[3:]
    shortened = _SHORTENED_PATH_RE.search(token.strip()) or _SHORTENED_PATH_RE.search(path)
    if shortened or _UNEXPANDED_ALIAS_RE.match(path) or not _is_comparable(path):
        return ""
    return path


def _member_write_targets(folder, sprint_legend):
    """``{task number: [(path, attached text), ...]}`` from the one Orchestration in ``folder``.
    None when that file is missing, not unique or unreadable, or when it does not hold exactly
    one unfenced table with ``Members`` and ``Member write-targets`` columns. A row whose part
    count differs from its member count is left out, because its parts cannot be given to
    members. A task that sits in several rows takes the paths of each. A path written with an
    alias is expanded from the legend the Orchestration's own prose states, in the Write-Set
    legend form, and then from ``sprint_legend``, the Sprint Plan's. A span that
    ``_member_path`` cannot resolve keeps its entry with an empty path, so a caller can tell
    that the cell names something it could not read."""
    files = sorted(folder.glob(f"*{_ORCHESTRATION_SUFFIX}"))
    lines = _read_lines(files[0]) if len(files) == 1 else None
    if lines is None:
        return None
    fenced = {number - 1 for number, _line, is_fenced in _fence_marked(lines) if is_fenced}
    tables = []
    for index in range(len(lines)):
        header = None if index in fenced else _table_header_at(lines, index)
        if header is None:
            continue
        columns = (_col(header, _MEMBERS_COLUMN), _col(header, _MEMBER_TARGETS_COLUMN))
        if None not in columns:
            tables.append((index, header, columns))
    if len(tables) != 1:
        return None
    index, header, (members_col, targets_col) = tables[0]
    plan = lint_execution_input_plan
    legend: dict = {}
    for position, line in enumerate(lines):
        if position in fenced or line.lstrip().startswith("|"):
            continue
        for match in plan.ALIAS_LEGEND_RE.finditer(line):
            legend.setdefault(match["alias"], match["prefix"])
    for alias, prefix in sprint_legend.items():
        legend.setdefault(alias, prefix)
    targets: dict = {}
    for row in _table_rows(lines, index):
        cells = _cells(_split_eol(lines[row])[0], len(header))
        if len(cells) != len(header):
            continue
        members = [int(found) for found in re.findall(r"\d+", _HTML_COMMENT_RE.sub("", cells[members_col]))]
        parts = _member_parts(cells[targets_col])
        if not members or len(parts) != len(members):
            continue
        for member, part in zip(members, parts):
            targets.setdefault(member, []).extend(
                (_member_path(token, legend), text) for token, text in _path_texts(part)
            )
    return targets


def _check59_write_set_output_expected_output_agree(context) -> list:
    """Check 59 -- a task's Sprint Plan Write-Set rows, its Orchestration write-targets, its
    ``**Output:**`` line and the paths its Expected Output section names disagree.
    ``dispatch_preflight overlap`` reads the
    Output line as the task's write set (the task-file template's Output comment), so a write
    the Output line leaves out is invisible to it. Input: each task file's ``**Output:**``
    line and the code-span paths in the unfenced lines directly under its Expected Output
    heading, down to the first sub-heading, and the first
    Write-Set table of the one Sprint Plan one folder above the session folder, read with
    ``lint_execution_input_plan._write_set`` (alias legend expanded). The task is matched by
    the full Task ID in the row's task cell. A third input is the one Orchestration in the
    task's own session folder: its one unfenced table with ``Members`` and ``Member
    write-targets`` columns. That cell is cut at each slash that stands alone outside a code
    span, and the parts go to the task numbers of the ``Members`` cell in order. The task is
    matched by the number that ends its Task ID. Two paths cover each other when they meet on a
    path-component boundary or one is a folder, shown by a trailing slash, that holds the
    other. Seven branches. ERROR: a path on the Output line outside a code span, one finding
    for the line, because the declared output set holds code-span paths only. A bare token is a path when it
    ends in a known file extension or in a slash. ERROR: a Write-Set path given to the task
    that no Output path covers, because ``overlap`` cannot see that write. WARNING: an Output
    path outside an ``Outputs/`` folder that no Write-Set row of the task covers, when the
    Sprint Plan has a Write-Set section, a table holding only the ``none`` row counting as no
    rows. ERROR: a ``Member write-targets`` path given to the task that no Output
    path covers, unless the Write-Set branch already reported that path. WARNING: an Output
    path outside an ``Outputs/`` folder that the task's ``Member write-targets`` paths do not
    cover. WARNING: a path on the Output line whose attached text differs on two or more of the
    three surfaces. The attached text is the words after the path inside its code span, where
    the plan writer puts a spec output's text, plus what follows the span, up to the next code
    span that names a path or the end of the line or cell, with HTML comment text left out.
    Before another path, the text ends at the close of an opening round bracket, or at the
    first comma or semicolon. It compares after whitespace and case folding, and edge
    separators and a joining ``and`` or ``or`` are dropped. Two texts on one surface are not
    compared with each other. The check reports the texts, and the reader decides whether one
    is narrower.
    WARNING: a path in the Expected Output section that is neither covered by
    the Output line nor by a Required Context row, as Check 54 reads and covers a step's paths, with HTML
    comment text left out because the task-file template carries guidance comments there; a task
    with no Required Context heading is not read for this branch. A task with no ``**Output:**``
    line is skipped, because there is no write set to compare. A path with a placeholder, a
    glob, a regex operator or a URL is skipped. Two Orchestration cases are skipped: a row
    whose part count differs from its member count, and an Orchestration that is missing, not
    unique or without exactly one such table. A task whose ``Member write-targets`` part names
    no path is not read for the two Orchestration path branches. A bare path on the Output
    line is one ERROR and counts as stated for every other branch, and an Output line with no
    path at all is compared with an empty set. A cell path takes its alias from the
    Orchestration's own legend, then from the Sprint Plan's, and drops leading ``../`` segments. A cell span
    that shortens a path with an ellipsis, is a bare extension, starts with a hyphen or keeps
    an alias no legend defines is not compared, and a cell that holds one is not read for the
    Output-path WARNING. It cannot see a Write-Set row
    whose task cell names no full Task ID, a second Write-Set table, a Sprint Plan that is
    missing, not unique or without a Write-Set section, a write the plan states nowhere, an Expected Output path written
    without a code span, or attached text that only one surface states.
    """
    findings = []
    root = Path(context.plan_root)
    cache: dict = {}
    orchestrations: dict = {}
    for rel, lines in _task_files(context):
        output_line = next(((n, ln) for n, ln in enumerate(lines, start=1) if _OUTPUT_LINE_RE.match(ln)), None)
        output = output_paths("\n".join(lines))
        if output_line is None or output is None:
            continue
        header = list(_header_fields(lines))
        task_id = next((m.group(1) for _n, ln in header if (m := _TASK_ID_HEADER_RE.match(ln))), "")
        task_id = task_id.replace("`", "").replace("*", "").strip()
        plan_rows, plan_texts, sprint_legend = _sprint_plan(root / rel, cache)
        rows = plan_rows if task_id else None
        number, text = output_line
        folder = (root / rel).parent
        if folder not in orchestrations:
            orchestrations[folder] = _member_write_targets(folder, sprint_legend)
        task_number = _TASK_NUMBER_RE.search(task_id)
        member = (orchestrations[folder] or {}).get(int(task_number.group(1)), []) if task_number else []
        output_texts = [
            (normalise_path(token), own) for token, own in _path_texts(_OUTPUT_LINE_RE.sub("", text, count=1))
        ]
        # A word pair such as ``read/write`` and an id such as ``1.1`` look like paths to a loose reader.
        # Only a token with a known file extension, or a trailing slash, is read as a path written bare.
        bare = {
            path for path in bare_path_tokens(_HTML_COMMENT_RE.sub("", _OUTPUT_LINE_RE.sub("", text, count=1)))
            if _is_file_path(path) or path.endswith("/")
        } - output
        stated_paths = output | bare
        write_set_texts = [
            (path, other) for path, tasks, other in plan_texts if task_id and task_id in tasks and _is_comparable(path)
        ]
        reported = []
        if bare:
            findings.append(_finding(
                check=59, severity=SEVERITY_ERROR, file=rel, line=number, command=text.strip(),
                message=(
                    f"This task's **Output:** line names {sorted(bare)!r} outside a code span. "
                    "The declared output set holds code-span paths only, so the runner-return check cannot see these writes. Wrap each path in "
                    "backticks (templates/task-file.md, the Output comment)"
                ),
            ))
        if rows is not None:
            owned = []
            for _index, path, tasks in rows:
                if task_id in tasks and _is_comparable(path) and path not in owned:
                    owned.append(path)
            for path in owned:
                if not any(_path_covers(declared, path) for declared in stated_paths):
                    reported.append(path)
                    findings.append(_finding(
                        check=59, severity=SEVERITY_ERROR, file=rel, line=number, command=text.strip(),
                        message=(
                            f"The Sprint Plan Write-Set gives {path!r} to {task_id}, and no path on this "
                            "task's **Output:** line covers it. The overlap check reads the Output line as "
                            "the task's write set, so it cannot see this write. Add the path to the Output "
                            "line, or correct the Write-Set row (templates/task-file.md, the Output comment)"
                        ),
                    ))
            for path in sorted(output):
                if _OUTPUTS_FOLDER_RE.search(path) or not _is_comparable(path):
                    continue
                if not any(_path_covers(declared, path) for declared in owned):
                    findings.append(_finding(
                        check=59, severity=SEVERITY_WARNING, file=rel, line=number, command=text.strip(),
                        message=(
                            f"This task's **Output:** line names {path!r} outside an Outputs/ folder, and no "
                            f"Sprint Plan Write-Set row gives it to {task_id}. The Write-Set is what the "
                            "Master Plan intersects across parallel sprints, so the file is invisible there. "
                            "Add a Write-Set row, or drop the path from the Output line "
                            "(templates/sprint-plan.md, the Write-Set section)"
                        ),
                    ))
        named = list(dict.fromkeys(path for path, _other in member if path))
        for path in named:
            if any(_path_covers(declared, path) for declared in stated_paths):
                continue
            if any(_path_covers(done, path) for done in reported):
                continue
            findings.append(_finding(
                check=59, severity=SEVERITY_ERROR, file=rel, line=number, command=text.strip(),
                message=(
                    f'The Orchestration "Member write-targets" cell gives {path!r} to {task_id}, and no '
                    "path on this task's **Output:** line covers it. The overlap check reads the Output "
                    "line as the task's write set, so it cannot see this write. Add the path to the Output "
                    "line, or correct the cell (templates/task-file.md, the Output comment)"
                ),
            ))
        # A span the reader could not resolve may be the path the Output line names.
        resolved = named and all(path for path, _other in member)
        for path in sorted(stated_paths) if resolved else ():
            if _OUTPUTS_FOLDER_RE.search(path) or not _is_comparable(path):
                continue
            if not any(_path_covers(declared, path) for declared in named):
                findings.append(_finding(
                    check=59, severity=SEVERITY_WARNING, file=rel, line=number, command=text.strip(),
                    message=(
                        f"This task's **Output:** line names {path!r} outside an Outputs/ folder, and "
                        f"{_MEMBER_SURFACE} does not give it to {task_id}. The layer's write-target "
                        "intersection is computed from that cell, so the file is missing from it. Add the "
                        "path to the cell, or drop it from the Output line "
                        "(templates/orchestration.md, the Computed Write-Target Intersection table)"
                    ),
                ))
        for path in dict.fromkeys(path for path, _own in output_texts if _is_comparable(path)):
            surfaces = (
                (_OUTPUT_SURFACE, [own for declared, own in output_texts if declared == path]),
                (_WRITE_SET_SURFACE, [other for declared, other in write_set_texts if paths_meet(declared, path)]),
                (_MEMBER_SURFACE, [other for declared, other in member if declared and paths_meet(declared, path)]),
            )
            # Each surface states a set of texts. Two texts on one surface are no disagreement.
            if len({frozenset(other for other in texts if other) for _surface, texts in surfaces} - {frozenset()}) < 2:
                continue
            stated = [
                (surface, other) for surface, texts in surfaces for other in dict.fromkeys(texts) if other
            ]
            shown = "; ".join(f"{surface}: {other!r}" for surface, other in stated)
            findings.append(_finding(
                check=59, severity=SEVERITY_WARNING, file=rel, line=number, command=text.strip(),
                message=(
                    f"The text attached to {path!r} differs across this task's write surfaces ({shown}). "
                    "The runner reads the Output line, so a narrower text there narrows the work. Decide "
                    "whether the texts state one scope, then make every surface state it "
                    "(templates/task-file.md, the Output comment)"
                ),
            ))
        if not any(True for _hit in _walk_section(lines, ("required context",), first_only=True)):
            continue
        covered = [
            path for _n, _ln, cells, _header_cells in _required_context_rows(lines)
            for path in _row_paths(cells)
        ]
        seen, places = set(), {}
        for line_number, line in _outside_comments(_expected_output_lines(lines)):
            if _NEGATION_RE.search(line):
                continue
            for path in _step_reads(line):
                if path in seen or any(_path_covers(declared, path) for declared in stated_paths):
                    continue
                if any(_row_covers(row, path) for row in covered):
                    continue
                if _names_listed_file(path, [*covered, *stated_paths], root / rel, root, places):
                    continue
                seen.add(path)
                findings.append(_finding(
                    check=59, severity=SEVERITY_WARNING, file=rel, line=line_number, command=line.strip(),
                    message=(
                        f"This Expected Output line names {path!r}, and neither the **Output:** line nor a "
                        "Required Context row covers it. Add the path to the Output line if the task writes "
                        "it, or to Required Context if the task reads it"
                    ),
                ))
    return findings


# --- Check 81: a closing count equality over a directory in a sprint whose Sprint Plan names a Write-Set ---
# A pathspec that holds one of these characters is a slot the author fills, not a path.
_PATHSPEC_SLOT_CHARS = frozenset("<>{}$")
_GLOB_CHARS = frozenset("*?[")


def _sprint_folder(path: Path, root: Path):
    """The nearest folder, from ``path``'s own folder up to ``root``, whose name has the
    sprint folder shape. None when no folder on that walk has it."""
    for folder in (path.parent, *path.parent.parents):
        if folder != root and root not in folder.parents:
            return None
        if _SPRINT_DIR_RE.match(folder.name):
            return folder
        if folder == root:
            return None
    return None


def _directory_form(form: str):
    """The folder a normalised pathspec form names, with no trailing slash, or None when it
    names one file. ``.`` and an empty form name the root, which is the empty string. A glob
    names the folder before its first segment with a wildcard. A path that ends in a slash
    names itself, a dot in its name included, and so does a path whose last segment has no
    extension."""
    slashed = form.endswith("/")
    form = form.rstrip("/")
    while form.endswith("/."):
        form = form[:-2].rstrip("/")
    if form in ("", "."):
        return ""
    segments = form.split("/")
    for index, segment in enumerate(segments):
        if any(char in _GLOB_CHARS for char in segment):
            return "/".join(segments[:index])
    last = segments[-1]
    return form if slashed or last == ".." or "." not in last else None


def _is_directory_spec(spec: str) -> bool:
    """True when a positive pathspec names a directory: ``.``, a path that ends in ``/``, a
    glob, or a last segment with no extension. A slot, an exclude and other magic are not."""
    if not spec or spec.startswith(":") or any(char in _PATHSPEC_SLOT_CHARS for char in spec):
        return False
    norm = _norm(spec)
    return norm.endswith("/") or norm in ("", ".") or _directory_form(norm) is not None


def _write_set_names(folder, cache) -> set:
    """The first word of every code span in a path cell of the first Write-Set table of the
    one Sprint Plan in ``folder``, alias legend expanded, normalised and with no trailing
    slash. Unlike ``_write_set_rows``, no path-shape filter applies, so a bare file name with
    no extension, such as ``Makefile``, is kept. Empty when the file is missing, not unique or
    unreadable. Cached per Sprint Plan."""
    plans = sorted(folder.glob(f"*{_SPRINT_PLAN_SUFFIX}"))
    if len(plans) != 1:
        return set()
    if plans[0] not in cache:
        lines = _read_lines(plans[0])
        cache[plans[0]] = _write_set_spans(lines) if lines is not None else set()
    return cache[plans[0]]


def _write_set_spans(lines) -> set:
    """See ``_write_set_names``: the reading of one Sprint Plan's lines."""
    import lint_execution_input as core

    plan = lint_execution_input_plan
    doc = core.Doc(Path("Sprint-Plan.md"), list(lines))
    names = set()
    for span in core.ranges_titled(doc.lines, plan.WRITE_SET_TITLE_RE):
        legend = plan._alias_legend(doc.lines, span)
        header, rows = core.first_table(doc.lines, span)
        path_at = plan._column_index(header, r"path|file") or 0
        for _index, cells in rows:
            if path_at >= len(cells):
                continue
            for code in _CODE_SPAN_RE.findall(cells[path_at]):
                words = code.split(None, 1)
                if words:
                    names.add(normalise_path(plan._expand_alias(words[0].rstrip(",.;"), legend)).rstrip("/"))
        break
    return names


def _held_by_write_set(spec: str, repo_dir, rows, names) -> bool:
    """True when the Write-Set holds the path a directory-shaped pathspec names, in either of
    the pathspec's anchored forms. A Write-Set path cell that names that very path holds it, a
    file included, because a file with no extension looks like a directory: ``names`` is that
    unfiltered set. A folder row, one that ends in ``/``, also holds every directory under it."""
    paths = {path.rstrip("/") for _index, path, _tasks in rows} | names
    folders = [path.rstrip("/") for _index, path, _tasks in rows if path.endswith("/")]
    for form in _anchored_forms(spec, repo_dir):
        if form.rstrip("/") in paths:
            return True
        directory = _directory_form(form if form.endswith("/") else form + "/")
        if directory is None:
            continue
        if any(not folder or directory == folder or directory.startswith(folder + "/") for folder in folders):
            return True
    return False


def _check81_count_equality_over_directory_beside_write_set(context) -> list:
    """Check 81 -- a gate states one expected count of ``git diff --name-only ... | wc -l``,
    or of the ``{ git diff --name-only ...; git ls-files ...; } | sort -u | wc -l`` union,
    over a directory pathspec, in a sprint whose Sprint Plan names a Write-Set
    (gate-diff-baseline-pinning.md section 8.6). A directory count also counts every file a
    peer writes under it, so the equality fails correct work. The Write-Set paths after
    ``--`` carry the equality, and the directory listing is printed with no count. ERROR.

    Input: every gate in ``context.commands`` whose note states one count (``expect N``,
    ``MUST equal N`` or a bare ``# N``) and no inequality, read by ``_count_sources``. A
    directory pathspec is ``.``, a path that ends in ``/``, a glob, or a last segment with no
    extension. A ``git diff`` with no ``--`` contributes its operands that are ``.`` or end in
    ``/``. The gate's file sits under a folder named ``Sprint-NN-...``, up to the plan root,
    and the one ``*-Sprint-Plan.md`` in that folder states Write-Set rows. A Write-Set row
    that names the pathspec's own path exempts it, a file row included, and so does a folder
    row, one that ends in ``/``, that is the directory or a folder above it. Both anchored forms of the pathspec are compared: as written, and joined to a
    relative ``-C`` directory. A pathspec with a slot (``<``, ``>``, ``{``, ``}``, ``$``), an
    exclude and other magic are not read. One finding per gate.

    It cannot see a count gate with no pathspec and no directory operand, such as
    ``git diff --name-only <base> | wc -l``, because without ``--`` a revision and a file path
    look alike. It cannot see a sprint whose Sprint Plan is missing, not unique or states no
    Write-Set rows, or a gate outside a sprint folder.
    """
    root = Path(context.plan_root)
    cache: dict = {}
    name_cache: dict = {}
    findings = []
    for command in context.commands:
        if not command.is_gate:
            continue
        if _INEQUALITY_RE.search(f"{command.comment} {command.annotation}"):
            continue
        stated = _stated_count(command)
        if stated is None:
            continue
        sources = _count_sources(command)
        if not sources:
            continue
        sprint = _sprint_folder(Path(command.path), root)
        if sprint is None:
            continue
        rows = _sprint_plan_in(sprint, cache)[0]
        if not rows:
            continue
        names = _write_set_names(sprint, name_cache)
        directories = list(dict.fromkeys(
            _norm(spec)
            for group in sources for repo_dir, specs in group for spec in specs
            if not _EXCLUDE_PATHSPEC_RE.match(spec)
            and _is_directory_spec(spec) and not _held_by_write_set(spec, repo_dir, rows, names)
        ))
        if not directories:
            continue
        named = ", ".join(repr(directory) for directory in directories)
        count = len({path for _index, path, _tasks in rows})
        findings.append(_finding(
            check=81, severity=SEVERITY_ERROR, file=command.file, line=command.line, command=command.command,
            message=(
                f"This gate asserts a count of {stated} over the directory pathspec {named}, and the "
                f"Sprint Plan names {count} Write-Set path(s) with no folder row that holds it. A directory "
                "count also counts every file a peer writes under it, so the equality fails correct work. "
                "Put the Write-Set paths after `--`, and print the directory listing with no expected count "
                "(gate-diff-baseline-pinning.md section 8.6)"
            ),
        ))
    return findings


# --- Check 60: Depends On mirrors the producers of the files a task's Required Context reads ---
_TASK_ID_RE = re.compile(r"^(?P<prefix>.+)-S(?P<sprint>\d+)-(?P<session>\d+)-(?P<number>\d+)$")
_CROSS_PREFIXES = ("cross-session", "cross-sprint")


def _parse_task_id(task_id: str):
    """``(plan prefix, sprint, session, task number)`` of a full Task ID such as
    ``QZX-S01-01-02``, or None when the text is not one."""
    match = _TASK_ID_RE.match(task_id)
    if match is None:
        return None
    return (
        match.group("prefix"),
        int(match.group("sprint")),
        int(match.group("session")),
        int(match.group("number")),
    )


def _counts(path: str) -> bool:
    """A path Check 60 compares: a folder, a path that holds at least one folder, or a bare file
    name with a known extension, which names a file at the project root."""
    return path.endswith("/") or "/" in path or _is_file_path(path)


def _covers(declared: str, path: str) -> bool:
    """``_path_covers``, except for the two forms that name one place at the project root. A bare
    file name covers only the identical bare name, never a longer path by suffix. A root folder
    such as ``tests/`` holds only the paths that start with it."""
    if "/" not in declared or "/" not in path:
        return declared == path
    for folder, other in ((declared, path), (path, declared)):
        if folder.endswith("/") and folder.count("/") == 1:
            return other.startswith(folder)
    return _path_covers(declared, path)


def _root_places(plan_root: Path) -> tuple:
    """The plan folder and the planwise folder, each as a path under the project root. The plan
    folder reads "" when it is the project root. With no config above the plan, the planwise
    folder takes its default name."""
    project = _lint_project_root(plan_root)
    config = _lint_config(plan_root)

    def under(folder: Path, default: str) -> str:
        with contextlib.suppress(ValueError):
            relative = folder.resolve().relative_to(project).as_posix()
            return "" if relative == "." else relative
        return default

    return under(plan_root, ""), "planwise" if config is None else under(config.parent, "planwise")


def _whole_path(path: str, folder: str, planwise: str):
    """``path`` as one path under the project root. ``{project_root}`` is dropped,
    ``{planwise_root}`` reads as ``planwise``, and an ``Outputs/`` or ``../`` path is read under
    ``folder``, the task's own session folder. None when the path names no file that a task
    writes: a ``{plugin_root}`` path is the installed plugin, a path above the project root is
    outside it, and another placeholder, a glob or a URL names no one file."""
    if "{plugin_root}" in path:
        return None
    rooted = path.replace("{planwise_root}", planwise).replace("{project_root}", "")
    if rooted != path:
        rooted = rooted.lstrip("/")
    elif path.startswith(("Outputs/", "../")):
        rooted = posixpath.normpath(posixpath.join(folder, path)) + ("/" if path.endswith("/") else "")
    if rooted.rstrip("/") in ("", ".") or rooted.startswith("../") or _UNRESOLVED_RE.search(rooted):
        return None
    return rooted


def _declared_outputs(place, text: str) -> list:
    """The paths a task's ``**Output:**`` value declares, the list under an empty line included,
    as paths another task can cite. ``place`` is the task's ``_whole_path``."""
    declared = {
        _clean_path(path) for value in _output_value(text) or () for span in _CODE_SPAN_RE.findall(value)
        if (path := span_path(span)) is not None
    }
    # A root folder beside the files it holds, as in "`a.py` in `tests/`", only says where they go.
    declared -= {folder for folder in _locator_folders(declared) if folder.count("/") == 1}
    found = (place(path) for path in sorted(declared))
    return [path for path in found if path is not None and _counts(path)]


def _required_context_reads(place, lines) -> list:
    """The whole paths a task's Required Context rows name, in order and without repeats. A
    folder names no one file and is left out, as is a path that ``_whole_path`` refuses."""
    reads = []
    for _number, _line, cells, _header in _required_context_rows(lines):
        for token in _row_paths(cells):
            if token.endswith("/") or not _is_scope_path(_ROOT_PLACEHOLDER_RE.sub("", token)):
                continue
            path = place(token)
            if path is not None and _counts(path) and path not in reads:
                reads.append(path)
    return reads


def _step_names(place, lines) -> list:
    """Every path the Execution Steps and their step headings name, in a code span, a fenced
    command or a ``path=`` argument: a file a step reads, a script it runs and the paths a command takes."""
    steps = ("execution steps",)
    prose = [(number, line) for number, line, _heading in _walk_section(lines, steps)]
    numbers = {number for number, _line in prose}
    code = [line for number, line, _heading in _walk_section(lines, steps, with_fenced=True) if number not in numbers]
    texts = [(line, _CODE_SPAN_RE.findall(line)) for _number, line in _outside_comments(prose)]
    found = []
    for line, spans in texts + [(line, [line]) for line in code]:
        words = [word for span in spans for word in re.split(r"[\s=]+", span)]
        words += [match.group(2) for match in _PATH_ARG_RE.finditer(line)]
        for word in words:
            # A test node id such as ``tests/test_x.py::TestA`` names its file.
            path = place(_clean_path(word.split("::", 1)[0].strip("'\",;()")))
            if path is not None and _counts(path) and path not in found:
                found.append(path)
    return found


def _dependency_class(reader, producer):
    """How ``reader``'s ``Depends On`` must name ``producer``: ``same-session`` for an earlier
    task of the same session, ``cross-session`` for an earlier session of the same sprint, and
    ``cross-sprint`` for an earlier sprint. None when ``producer`` does not come first."""
    if reader[0] != producer[0]:
        return None
    if producer[1] != reader[1]:
        return "cross-sprint" if producer[1] < reader[1] else None
    if producer[2] != reader[2]:
        return "cross-session" if producer[2] < reader[2] else None
    return "same-session" if producer[3] < reader[3] else None


def _reads_a_product(reader_reads, producer_outputs):
    """The first path ``reader_reads`` names that a declared output of the producer covers."""
    return next(
        (read for read in reader_reads if any(_covers(out, read) for out in producer_outputs)),
        None,
    )


def _mirror_tasks(context) -> list:
    """One record per task file that carries a parseable ``**Task ID:**``, with its Output
    paths, Required Context reads, the paths its Execution Steps name and its ``Depends On``
    header."""
    tasks = []
    plan_folder, planwise = _root_places(Path(context.plan_root))
    for rel, lines in _task_files(context):
        place = functools.partial(
            _whole_path, folder=posixpath.join(plan_folder, posixpath.dirname(rel)), planwise=planwise
        )
        header = list(_header_fields(lines))
        task_id = next((m.group(1) for _n, ln in header if (m := _TASK_ID_HEADER_RE.match(ln))), "")
        task_id = task_id.replace("`", "").replace("*", "").strip()
        key = _parse_task_id(task_id)
        if key is None:
            continue
        depends = next(((n, m.group(1)) for n, ln in header if (m := _DEPENDS_HEADER_RE.match(ln))), None)
        tasks.append({
            "rel": rel, "id": task_id, "key": key, "depends": depends,
            "outputs": _declared_outputs(place, "\n".join(lines)),
            "reads": _required_context_reads(place, lines), "steps": _step_names(place, lines),
        })
    return tasks


def _register_files(context) -> dict:
    """``{path from the plan root: text}`` of the Master Plan files and the Sprint Plan files. A file
    below an ``Outputs/`` folder is a session's product, not a document of the plan, so it is left out."""
    root = Path(context.plan_root)
    files = {}
    for path in context.markdown_files():
        rel = path.relative_to(root).as_posix()
        if _OUTPUTS_FOLDER_RE.search(rel):
            continue
        if MASTER_FILE_RE.search(path.name) or path.name.endswith(_SPRINT_PLAN_SUFFIX):
            lines = _read_lines(path)
            if lines is not None:
                files[rel] = "\n".join(lines)
    return files


def _own_abbrevs(name, text, tasks):
    """The plan abbreviations whose ranges the register document ``name`` has to write out: the one of
    each task file, and the one in the document's own file name. In a plan with no task file, the file
    name counts only when a whole id in the register rows of ``text`` carries its abbreviation. None
    stands for every plan, so a document with an unusual name hides no range."""
    abbrev = document_abbrev(name)
    if tasks:
        return {task["key"][0].removesuffix("-META") for task in tasks} | ({abbrev} if abbrev else set())
    ids = (tid for pair in register_pairs({name: text}) for tid in pair[:2])
    return {abbrev} if any(_parse_task_id(tid)[0] == abbrev for tid in ids) else None


def _register_producers(files) -> dict:
    """``{consumer task id: {producer task id: the register row that names the pair}}``, from the
    ``## Contract Keys`` rows of the Master Plan files and the ``## Consumes`` rows of the Sprint
    Plan files."""
    producers = {}
    for producer, consumer, source in register_pairs(files):
        producers.setdefault(consumer, {}).setdefault(producer, source)
    return producers


def _backed(reader, target, named) -> bool:
    """True when something in the plan shows why ``reader`` lists ``target``: a register row names
    the pair, or a file on the target's Output is one the reader's Required Context reads, one an
    Execution Step names (a marker gate) or one the reader's own Output names (a shared file)."""
    if target["id"] in named:
        return True
    used = [*reader["reads"], *reader["steps"], *reader["outputs"]]
    return _reads_a_product(used, target["outputs"]) is not None


def _check60_depends_on_mirrors_required_context_producers(context) -> list:
    """Check 60 -- a task's ``Depends On`` does not mirror its producers (Reviewer Checks 037 and
    038, and the same-session row of the mirroring table in
    task-file-and-tracking-requirements.md). Input: every task file's ``**Task ID:**``,
    ``**Depends On:**`` header and ``**Output:**`` line, the paths named in every cell of its
    Required Context rows and in its Execution Steps, and the register rows: ``## Contract Keys``
    in the Master Plan files and ``## Consumes`` in the Sprint Plan files.

    A task needs another task as a producer when a register row names the pair, or when the other
    task's Output path covers a path of the reader's Required Context, as Check 59 reads a cover:
    the paths meet on a path-component boundary, or one is a folder that holds the other. A path
    counts when it holds a folder or is a bare file name with a known extension. A bare name
    covers only the identical bare name, so ``README.md`` never meets ``docs/README.md``, and a
    root folder such as ``tests/`` holds only the paths that start with it. Paths are compared
    from the project root: ``{project_root}`` is dropped, ``{planwise_root}`` is the planwise
    folder, and an ``Outputs/`` or ``../`` path is read under its own task's session folder. A
    ``{plugin_root}`` path is the installed plugin and names no product of the plan. An entry
    may carry a note in brackets, such as ``01 (parser)``, and the note is no entry. Earlier
    means the Task ID's order: a lower task number in the same session, an earlier session of the
    same sprint, or an earlier sprint.

    ERROR: a needed producer whose entry is missing, or is present under the wrong form. The form
    is the task number for the same session, ``cross-session:`` and the full Task ID for an
    earlier session of the same sprint, and ``cross-sprint:`` and the full Task ID for an earlier
    sprint. A ``Cross-Sprint Refs`` listing does not replace the entry (templates/task-file.md).
    ERROR: a register row that names its tasks by a range or a short number, such as
    ``{id} to {id}`` or ``{id}, 02``. It gives no pair, so the check cannot read its producers.
    A range of another plan's ids draws none. Another plan is one that no task file here belongs to
    and that the register's document is not named for. A plan document below an ``Outputs/`` folder
    is not read.
    WARNING: a ``Depends On`` entry that no register row names, and whose task declares no file
    that this task's Required Context reads, that its Execution Steps name or that its own Output
    line names. An ordering gate can be legitimate.

    A task with no ``**Task ID:**`` or ``**Depends On:**`` header is skipped. A task whose
    Required Context names no path is checked only when a register row names it, and then draws
    no WARNING. It cannot see a read written outside Required Context, a read of a file the
    producer writes without declaring it in a code span of its Output value, a path with a
    placeholder other than a root one, a glob or a URL, a bare name with no known extension, a
    register row whose producer does not come first (the build write-back reports that one), a
    task that appears twice under one Task ID, or a read producer in a plan with another
    abbreviation.
    """
    files = _register_files(context)
    tasks = _mirror_tasks(context)
    findings = [
        _finding(check=60, severity=SEVERITY_ERROR, file=rel, line=i + 1,
                 command=files[rel].split("\n")[i].strip(), message=message[0].upper() + message[1:])
        for name in sorted(files)
        for rel, i, message in register_gaps({name: files[name]}, _own_abbrevs(name, files[name], tasks))
    ]
    by_key = {}
    for task in tasks:
        by_key.setdefault(task["key"], task)
    registered = _register_producers(files)
    for reader in tasks:
        named = registered.get(reader["id"], {})
        if reader["depends"] is None or not (reader["reads"] or named):
            continue
        line, cell = reader["depends"]
        entries = _stated_entries(cell)
        command = f"**Depends On:**{cell}".strip()
        needed = {
            producer: f"{source[0].upper()}{source[1:]} names task {producer} as a producer for task {reader['id']}"
            for producer, source in named.items()
        }
        for producer in tasks:
            if producer is reader or producer["id"] in needed:
                continue
            read = _reads_a_product(reader["reads"], producer["outputs"])
            if read is not None:
                needed[producer["id"]] = (f"Task {reader['id']} reads {read!r} in Required Context, and task "
                                          f"{producer['id']} declares that file on its Output line")
        for producer_id, reason in sorted(needed.items()):
            key = _parse_task_id(producer_id)
            kind = None if key is None else _dependency_class(reader["key"], key)
            if kind is None:
                continue
            number = producer_id.rsplit("-", 1)[-1]
            if kind == "same-session":
                # The build write-back reads an annotated number as the task, so this check does too.
                if any(_names_number(entry, key[3]) for entry in entries):
                    continue
            elif (kind, producer_id) in entries:
                continue
            wanted = number if kind == "same-session" else f"{kind}: {producer_id}"
            wrong = sorted(f"{prefix}: {body}" if prefix else str(body)
                           for prefix, body in entries if body == producer_id)
            how = (f"names it as {wrong[0]!r}, and the {kind} form is {wanted!r}" if wrong
                   else f"has no {wanted!r} entry")
            findings.append(_finding(
                check=60, severity=SEVERITY_ERROR, file=reader["rel"], line=line, command=command,
                message=(
                    f"{reason}, but this Depends On {how}. A producer in {kind.replace('-', ' ')} is "
                    "mirrored in that form, and Cross-Sprint Refs does not replace it "
                    "(task-file-and-tracking-requirements.md, Reviewer Checks 037 and 038)"
                ),
            ))
        if not reader["reads"]:
            continue
        for prefix, body in sorted(entries, key=str):
            number = None if prefix else ENTRY_NUMBER_RE.match(str(body))
            if number:
                key = (*reader["key"][:3], int(number.group(1)))
            elif prefix in _CROSS_PREFIXES and isinstance(body, str):
                key = _parse_task_id(body)
            else:
                continue
            target = by_key.get(key)
            if target is None or target is reader or _backed(reader, target, named):
                continue
            shown = f"{prefix}: {body}" if prefix else f"{target['key'][3]:02d}"
            findings.append(_finding(
                check=60, severity=SEVERITY_WARNING, file=reader["rel"], line=line, command=command,
                message=(
                    f"Task {reader['id']} lists {shown!r} in Depends On, and nothing shows why: task "
                    f"{target['id']} declares no file that this task's Required Context reads, that an "
                    "Execution Step names or that both Output lines name, and no register row names the "
                    "pair. An ordering gate can be legitimate. Remove the entry, or add the file it "
                    "produces to Required Context (task-file-and-tracking-requirements.md, Reviewer "
                    "Checks 037 and 038)"
                ),
            ))
    return findings


# --- Checks 72-74 and 90: a single-task brief sized for the turn cap (§1.23.1 of the delegated-dispatch Part 3) ---
_TURN_CAP_DOCTRINE = (
    "(agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md, "
    "'Size a single-task brief for the turn cap at scaffold')"
)
_PROOF_RUN_RE = re.compile(
    r"\b(smokes?|run (it |them |(?:each|the|this) [^\n]{0,40})?once|before and after|projections?)\b",
    re.IGNORECASE,
)
_SUBTOTAL_LINE_RE = re.compile(r"^\s*\*\*Context subtotal:\*\*")
# The doctrine's addend form: a figure inside the ``(proof runs: ...)`` group.
_PRICED_RUN_RE = re.compile(r"proof runs?:[^)]*?[0-9]K\b", re.IGNORECASE)
_SUITE_GATE_RE = re.compile(r"\bsuite\.py\b|\b(?:full|whole|entire)[- ]suite\b", re.IGNORECASE)
# One more than four deliverables, plus one span of slack for a name that is not a path.
_DELIVERABLE_SPANS = 6
_PER_ITEM = r"every listed|each listed|for each|for every|one call per|per[- ](?:term|item|row|entry)"
_NATIVE_TOOL = r"native `?(?:Grep|Read)\b"
_PER_ITEM_NATIVE_RE = re.compile(
    rf"\b(?:{_PER_ITEM})\b[^\n]{{0,100}}\b{_NATIVE_TOOL}"
    rf"|\b{_NATIVE_TOOL}[^\n]{{0,100}}\b(?:one call per|per[- ](?:term|item|row|entry))\b",
    re.IGNORECASE,
)
# A budget names calls, a reader or the tool itself, so a size limit on a ``Read`` is not one.
_CALL_BUDGET_RE = re.compile(
    r"\b(?i:up to|at most|above|more than) [0-9]+\b[^\n]{0,50}?"
    r"(?:\b(?i:calls?|reader)\b|(?i:native) `?(?:Grep|Read)\b|\bGrep\b|\bRead each\b)"
)
_NEGATING_RE = re.compile(r"\b(?:WRONG|no|not|never)\b", re.IGNORECASE)
_CLAUSE_END_RE = re.compile(r"[.;]\s")


def _unfenced(lines):
    """Yield ``(number, line)`` for each line outside a fenced block."""
    for number, line, fenced in _fence_marked(lines):
        if not fenced:
            yield number, line


def _asks_for(pattern, text: str) -> bool:
    """``pattern`` matches ``text`` somewhere that its own clause does not negate."""
    return any(
        not _NEGATING_RE.search(_CLAUSE_END_RE.split(text[:match.start()])[-1])
        for match in pattern.finditer(text)
    )


def _names_suite_gate(lines) -> bool:
    """A suite gate is a command in a fence or a plain line. A fenced line is read up to its
    ``#`` comment. An unfenced quote line is callout prose, which the task template carries
    into every rendered task, so it is not read."""
    for _number, line, fenced in _fence_marked(lines):
        if fenced:
            text = re.split(r"(?:^|\s)#", line.lstrip("> "), maxsplit=1)[0]
        elif line.lstrip().startswith(">"):
            continue
        else:
            text = line
        if _asks_for(_SUITE_GATE_RE, text):
            return True
    return False


def _check72_proof_runs_unpriced(context) -> list:
    """Check 72 -- an Execution Step asks for a proof run and the ``**Context subtotal:**`` line
    prices none (agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md,
    "Size a single-task brief for the turn cap at scaffold", count 1). Predicate: an unfenced
    Execution Steps line holds ``smoke``, ``run once`` (also ``run it once``, ``run them once``,
    ``run the/this/each ... once``), ``before and after`` or ``projection`` in a clause that does
    not negate it, and no unfenced Context subtotal line holds a figure inside a
    ``(proof runs: ...)`` group. A task with no subtotal line prices nothing and is reported
    too. Input: each task file. One finding per task, at the first such step line. WARNING. It
    cannot see whether every run is priced (one figure satisfies the check), a run worded
    another way, a plain suite run, or whether ``before and after`` speaks of a run at all.
    """
    findings = []
    for rel, lines in _task_files(context):
        trigger = next(
            ((n, ln) for n, ln in _section_lines(lines, ("execution steps",)) if _asks_for(_PROOF_RUN_RE, ln)),
            None,
        )
        if trigger is None or any(
            _SUBTOTAL_LINE_RE.match(ln) and _PRICED_RUN_RE.search(ln) for _n, ln in _unfenced(lines)
        ):
            continue
        findings.append(_finding(
            check=72, severity=SEVERITY_WARNING, file=rel, line=trigger[0], command=trigger[1].strip(),
            message=(
                "This step asks for a proof run, and the Context subtotal line prices none. Each run costs "
                "turns and tokens that the estimate leaves out. Add one addend such as "
                f"'+ ~{{P}}K (proof runs: {{n}} {{kind}} x ~{{price}}K)' {_TURN_CAP_DOCTRINE}"
            ),
        ))
    return findings


def _turn_limit() -> int | None:
    """The turn limit of the dispatched agent, read from the installed agent file."""
    return turn_estimate.turn_limit(Path(__file__).resolve().parent.parent)


def _check73_deliverables_plus_suite_gate(context) -> list:
    """Check 73 -- a task writes more than four deliverables and also gates on the test suite
    (agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md, "Size a
    single-task brief for the turn cap at scaffold", count 2). Predicate: the first unfenced
    ``**Output:**`` line holds six or more code spans, a span that starts with ``-`` being a
    flag and not counted, and a fenced command or a plain line names ``suite.py`` or a full,
    whole or entire suite (see ``_names_suite_gate``). The sixth span is slack for a span that
    names no file. Input: each task file. One finding per task, at the Output line. WARNING. It
    cannot see a suite gate worded another way, such as a bare ``pytest`` call over a folder or
    an affected-suite run, or a gate stated only in a callout. It cannot see what kind each
    deliverable is, a deliverable the Output line leaves out, or a path written without a code
    span, and it counts a code span that is not a path.
    """
    findings = []
    limit = _turn_limit()
    article = "an" if str(limit).startswith("8") else "a"
    cap = f"{article} {limit}-turn cap" if limit else f"the turn cap of {turn_estimate.DISPATCHED_AGENT}"
    for rel, lines in _task_files(context):
        output = next(((n, ln) for n, ln in _unfenced(lines) if _OUTPUT_LINE_RE.match(ln)), None)
        if output is None:
            continue
        spans = [span for span in _CODE_SPAN_RE.findall(output[1]) if not span.startswith("-")]
        if len(spans) < _DELIVERABLE_SPANS or not _names_suite_gate(lines):
            continue
        findings.append(_finding(
            check=73, severity=SEVERITY_WARNING, file=rel, line=output[0], command=output[1].strip(),
            message=(
                f"The Output line holds {len(spans)} code spans and the task gates on the test suite. A brief "
                f"with more than about four write deliverables plus a suite gate does not fit {cap}. "
                f"Split the task along its deliverable seams {_TURN_CAP_DOCTRINE}"
            ),
        ))
    return findings


def _check74_per_item_native_gate_without_budget(context) -> list:
    """Check 74 -- a step gates each item of a list with a native tool call and the task states
    no call budget (agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md,
    "Size a single-task brief for the turn cap at scaffold", count 3). Predicate: an unfenced
    Execution Steps line holds a per-item phrase (``every listed``, ``each listed``, ``for
    each``, ``for every``, ``one call per``, ``per term/item/row/entry``) within 100 characters
    before ``native Grep`` or ``native Read``, or that tool before ``one call per`` or ``per
    term/item/row/entry``. No line of the file states a budget: ``up to``, ``at most``,
    ``above`` or ``more than`` a number, then ``calls``, ``reader`` or the tool, such as ``up to
    20 terms: one native Grep each``. Input: each task file. One finding per such step line.
    WARNING. It cannot see whether the list is written by an earlier task, a gate worded without
    ``native``, or a budget line that belongs to another step.
    """
    findings = []
    for rel, lines in _task_files(context):
        if any(_CALL_BUDGET_RE.search(ln) for ln in lines):
            continue
        for number, line in _section_lines(lines, ("execution steps",)):
            if not _PER_ITEM_NATIVE_RE.search(line):
                continue
            findings.append(_finding(
                check=74, severity=SEVERITY_WARNING, file=rel, line=number, command=line.strip(),
                message=(
                    "This step makes one native tool call per item and no line states a call budget. A list "
                    "written by another task can be far longer than the turn cap allows. State the budget and "
                    f"the batch form beside the gate {_TURN_CAP_DOCTRINE}"
                ),
            ))
    return findings


def _session_is_direct(folder) -> bool:
    """True when the one Orchestration file in ``folder`` declares DIRECT."""
    files = sorted(folder.glob(f"*{_ORCHESTRATION_SUFFIX}"))
    lines = _read_lines(files[0]) if len(files) == 1 else None
    return lines is not None and mode_of("\n".join(lines))[0] == "DIRECT"


def _check90_turn_estimate_over_turn_limit(context) -> list:
    """Check 90 -- a task's turn estimate per dispatch is above 80 percent of the task-runner's
    turn limit (agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md, "Size a
    single-task brief for the turn cap at scaffold", count 4). Predicate:
    ``turn_estimate.over_limit`` over the count of ``turn_estimate.estimate`` and the
    ``maxTurns`` of ``agents/task-runner.md``. A task with no estimate line is compared on the
    count derived from its file. A ``**Turn estimate:**`` header line that reads as neither
    form is reported whatever the count, because its extra calls are lost. A task whose
    folder's Orchestration declares DIRECT, or whose own ``**Runs In:** main session`` line is
    valid, is skipped, because no task-runner runs it. Input:
    each task file. One finding per task, at the estimate line, or at the Output line when
    there is no estimate line. When the limit cannot be read, one finding per run says that
    nothing was compared. WARNING. It cannot see a dispatch split worded in free words, an
    estimate written in lowercase prose or on a ``Turn budget`` line, or batched commands and
    scripted writes, which make the derived count run high.
    """
    findings = []
    root = Path(context.plan_root)
    limit = _turn_limit()
    direct = {}
    for rel, lines in _task_files(context):
        folder = (root / rel).parent
        if folder not in direct:
            direct[folder] = _session_is_direct(folder)
        marker = None if direct[folder] else task_marker("\n".join(lines))
        if direct[folder] or (marker is not None and not marker[2]):
            continue
        if limit is None:
            return [_finding(
                check=90, severity=SEVERITY_WARNING, file=rel, line=1, command="",
                message=(
                    f"No turn estimate was compared: agents/{turn_estimate.DISPATCHED_AGENT}.md "
                    f"gives no readable maxTurns {_TURN_CAP_DOCTRINE}"
                ),
            )]
        stated = turn_estimate.read_line(lines)
        result = turn_estimate.estimate(lines)
        output = next(((n, ln) for n, ln in _unfenced(lines) if _OUTPUT_LINE_RE.match(ln)), None)
        line = stated.number if stated else output[0] if output else 1
        command = lines[line - 1].strip()
        if stated is not None and stated.kind == "unreadable":
            findings.append(_finding(
                check=90, severity=SEVERITY_WARNING, file=rel, line=line, command=command,
                message=(
                    "The Turn estimate line is not readable, so its extra calls and dispatches are not "
                    "counted. Write 'derived count + about <number> tool calls, in <number> "
                    f"dispatch(es)' {_TURN_CAP_DOCTRINE}"
                ),
            ))
        if not turn_estimate.over_limit(result, limit):
            continue
        findings.append(_finding(
            check=90, severity=SEVERITY_WARNING, file=rel, line=line, command=command,
            message=(
                f"The turn estimate is about {result.total} tool calls in {result.dispatches} dispatch(es), "
                f"about {result.per_dispatch} per dispatch, above 80 percent of the {limit}-turn limit of "
                f"{turn_estimate.DISPATCHED_AGENT} ({4 * limit // 5} turns). Source: {result.source}. Split "
                "the task at a natural seam, or plan its dispatches on the estimate line "
                f"{_TURN_CAP_DOCTRINE}"
            ),
        ))
    return findings


# --- Check 91: a task that reads as blind and declares nothing, or declares and lists a Recovery file
# (dispatch-boundary-evidence.md §1) ---
_CUE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_CUE_WORD_RE = re.compile(r"\bblind|before you read", re.IGNORECASE)
_BLIND_DOCTRINE = "(references/dispatch-boundary-evidence.md §1)"


def _cue_line(lines, sentence: str) -> int:
    """The number of the line where the cue ``sentence`` starts, else of the first line that holds a cue word
    of it, else 1. A line is read as ``blind_cue`` reads it: no quote marks, no HTML comment."""
    pieces = [(number, piece) for number, line in _unfenced(lines)
              for piece in _CUE_SPLIT_RE.split(_COMMENT_RE.sub(" ", _QUOTE_RE.sub("", line)).strip()) if piece]
    starts = (n for n, piece in pieces if sentence.startswith(piece) and len(piece) >= min(12, len(sentence)))
    holds = (n for n, piece in pieces if piece in sentence and _CUE_WORD_RE.search(piece))
    return next(starts, next(holds, 1))


def _check91_blind_task_declaration(context) -> list:
    """Check 91 -- a task file reads as a blind judging task and declares no ``**Blind To:**`` line, or declares
    entries and has a Required Context row for a Recovery file (dispatch-boundary-evidence.md, section 1).
    Predicate: the first fires when ``dispatch_preflight.blind_findings`` reports ``undeclared:`` and the file
    holds no ``**Blind To:**`` line at all, so a line that says ``-`` or ``none`` declares the task not blind.
    The second fires when the line has at least one entry and a Required Context File cell holds
    ``-Recovery.md``. Input: each task file, and the Recovery file beside it for its ``BLIND`` lines. WARNING.
    It cannot see a blind task worded without the cue, or a Recovery file that another row's file quotes.
    """
    findings = []
    root = Path(context.plan_root)
    for rel, lines in _task_files(context):
        text = "\n".join(lines)
        session = header_field(text, "Task ID")[0].strip("`* ").rsplit("-", 1)[0]
        cell = header_field(text, "Blind To")[0]
        if blind_entries(cell, session):
            for row in _context_cells(text):
                if "-Recovery.md" not in row:
                    continue
                number = next((n for n, line in enumerate(lines, start=1) if row in line), 1)
                findings.append(_finding(
                    check=91, severity=SEVERITY_WARNING, file=rel, line=number, command=lines[number - 1].strip(),
                    message=(
                        "This task declares **Blind To:** and its Required Context names a Recovery file. A blind "
                        "runner gets no Recovery file, so the dispatch check refuses this row. Remove the row, and "
                        f"put each value the task may see in the task file {_BLIND_DOCTRINE}"
                    ),
                ))
            continue
        if cell or any(_BLIND_LINE_RE.match(line) for _number, line in _unfenced(lines)):
            continue
        recovery = (root / rel).parent / f"{session}-Recovery.md"
        try:
            report = blind_findings(root / rel, recovery if recovery.is_file() else None)
        except (OSError, ValueError):
            continue
        sentence = next((line.split(": ", 1)[1] for line in report if line.startswith("undeclared: ")), None)
        if sentence is None:
            continue
        number = _cue_line(lines, sentence)
        findings.append(_finding(
            check=91, severity=SEVERITY_WARNING, file=rel, line=number, command=lines[number - 1].strip(),
            message=(
                "This task reads as a blind judging task and declares no **Blind To:** field, so no check keeps "
                "the answer out of its runner. Name what it must not see on a **Blind To:** line, or write "
                f"'**Blind To:** -' when it is not blind {_BLIND_DOCTRINE}"
            ),
        ))
    return findings


CHECKS = [
    _check54_step_reads_path_without_required_context_row,
    _check57_depends_on_layers_disagree,
    _check58_cross_sprint_read_without_refs_field,
    _check59_write_set_output_expected_output_agree,
    _check60_depends_on_mirrors_required_context_producers,
    _check72_proof_runs_unpriced,
    _check73_deliverables_plus_suite_gate,
    _check74_per_item_native_gate_without_budget,
    _check81_count_equality_over_directory_beside_write_set,
    _check90_turn_estimate_over_turn_limit,
    _check91_blind_task_declaration,
]
