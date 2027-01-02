#!/usr/bin/env python3
"""Lint checks that read more than one plan file, registered into the linter.

``lint_verification_gates`` imports ``CHECKS`` from this module and extends its
``CHECK_REGISTRY`` with it. Like ``lint_gate_checks_commands``, this module
imports nothing from the linter (the linter runs as ``__main__`` when invoked
as a script, so an import back would load a second copy). Each check takes
the lint context duck-typed -- it reads only ``commands``, ``plan_root`` and
``markdown_files()`` -- and builds findings with the six keys the linter's
``make_finding`` writes. The severity strings equal the linter's
``SEVERITY_*`` constants, and a test pins both agreements.

The command-text parsers (``_tokens``, ``_pipelines``, ``_diff_parts``,
``_norm``, ``_is_task_file``) come from ``lint_gate_checks_commands``, which
imports nothing from the linter either, so the import adds no cycle. The
project-root finder comes from ``lint_gate_checks_verify``, the lint base
module, which imports nothing from this module.

These checks read files the command extractor never opens: a Signoff's anchor
tables, a sibling task's ``**Output:**`` line, a task file's Verification Commands
section, a sprint's Recovery files, and a Master Plan's requirement traceability
table.
Each reads them itself from ``markdown_files()``. Nothing here runs a command.

A sprint folder is a directory named ``Sprint-NN-{Name}``; a task file is a
markdown file whose first heading starts ``# Task:``.
"""

import re
import shlex
from pathlib import Path

from lint_gate_checks_commands import (
    _diff_parts,
    _git_subcommand,
    _is_task_file,
    _norm,
    _pipelines,
    _tokens,
)
from lint_gate_checks_verify import _project_root
from plan_files import files_below

SEVERITY_ERROR = "ERROR"
SEVERITY_WARNING = "WARNING"
SEVERITY_UNCERTAIN = "UNCERTAIN"

_HEADING_RE = re.compile(r"^(#{1,6})\s")
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_LIST_BULLET_RE = re.compile(r"^[-*+]\s+")
_TABLE_SEPARATOR_RE = re.compile(r"^\|?\s*:?-{3,}")
_CELL_SPLIT_RE = re.compile(r"(?<!\\)\|")
_SIGNOFF_NAME_RE = re.compile(r"signoff\.md$", re.IGNORECASE)

# Two or more inline-code outcomes joined into one "or" list after a verb or
# arrow that states what the anchor accepts:
# "records `repoint`, `route`, or `CLOSED-NO-ACTION`". A list after any other
# word ("under `## A` or `## B`") names places, not outcomes.
_OUTCOME_LIST = r"(?:either\s+|one of\s+)?(`[^`\n]+`(?:\s*,\s*`[^`\n]+`)*\s*,?\s*\bor\s+`[^`\n]+`)"
_OUTCOME_LIST_RE = re.compile(
    r"(?:\b(?:records?|accepts?|reports?|reads?|prints?|returns?|shows?|equals?|is|are)\b|→|->)\s+" + _OUTCOME_LIST,
    re.IGNORECASE,
)
# An ``Expect`` cell holds the outcomes themselves, so its list may open the cell.
_EXPECT_LIST_RE = re.compile(r"^\s*(?:exit(?:\s+codes?)?\s+)?" + _OUTCOME_LIST, re.IGNORECASE)
_BRANCH_PARENTHETICAL_RE = re.compile(r"\((\d+)\s+branch(?:es)?\b", re.IGNORECASE)
_BRANCH_CELL_RE = re.compile(r"^\s*(\d+)\s*/\s*\d+")

# A sentence or header cell that declares where the anchors run:
# "Run all anchors from `<dir>/`." or "cwd: `<dir>`".
_CWD_DECLARATION_RE = re.compile(
    r"\b(?:run|execute)\b[^`|]*?\bfrom\s+`([^`]+)`|\bcwd\b\s*(?:is|:|=)?\s*`([^`]+)`",
    re.IGNORECASE,
)
_PLACEHOLDER_CHARS = frozenset("<>{}$*?")
_PATH_TOKEN_RE = re.compile(r"^[A-Za-z0-9_.][A-Za-z0-9_./-]*$")

_INEQUALITY_RE = re.compile(r">=|<=|≥|≤|\bat (?:least|most)\b|\bor (?:more|fewer)\b|\s[<>]\s", re.IGNORECASE)
# The session-sweep note, in its own words or as the identifier battery's form 3b
# writes it ("3b. SESSION SWEEP", "MUST equal the SESSION's edited-file count").
_SESSION_SWEEP_RE = re.compile(r"\bsession sweep\b|\bsession's edited-file count\b", re.IGNORECASE)

_SPRINT_DIR_RE = re.compile(r"^Sprint-\d+")
_BASE_NAME_RE = re.compile(r"\b([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*_BASE)\b")
_DIFF_LINE_RE = re.compile(r"\bgit\b.*\bdiff\b")
# The line of the spawn-prompt skeleton in templates/orchestration.md that hands the
# base to a runner. Its own text says "git diff", and it runs none.
_BASE_HANDOVER_RE = re.compile(r"^\s*Base commit:")
# A git diff command in the raw text of a line, up to the operator that ends it. A shell
# tokenizer fails on the quotes, spaces and escapes that a markdown plan puts around one.
_GIT_DIFF_RE = re.compile(
    r"(?<![\w./-])git(?P<options>(?:\s+(?:-C\s+(?:\"[^\"]*\"|'[^']*'|<[^<>]*>|\S+)|-c\s+\S+|--?[\w.=/-]+))*)"
    r"\s+diff(?![\w-])(?P<args>[^|;&)`]*)"
)
_GIT_DIR_RE = re.compile(r"-C\s+(\"[^\"]*\"|'[^']*'|<[^<>]*>|\S+)")
# The arguments of a diff whose first revision is a placeholder or a variable.
_SLOT_ARGS_RE = re.compile(
    r"^(?P<before>(?:\s+(?:(?!--\s)-\S+|HEAD\S*))*)\s+[\"']?"
    r"(?P<slot><[\w -]+>|\{[\w -]+\}|\$\{\w+(?::[^}]*)?\}|\$\w+)(?:\.\.\.?[^\s\"']*)?[\"']?"
    r"(?P<rest>(?:\s.*)?)$"
)
_PATHS_RE = re.compile(r"(?:^|\s)--\s+(?P<paths>.*?)(?:\s(?:#|\d?>).*)?$")
_PLACEHOLDER_RE = re.compile(r"<[^<>]*>|\{[^{}]*\}")
_WRONG_LABEL_RE = re.compile(r"^\W*WRONG\b|\s#[^'\"]*\bWRONG\b")
# A lead that makes the next fence an exemplar, or the output it introduces with a colon.
_EXEMPLAR_LEAD_RE = re.compile(r"^[*_]*(?:(?:WRONG|CORRECT)\b|(?i:expected output)(?:[*_]*$|.*:[*_\s]*$))")
# The prose right before a code span that forbids the command in it: "Never write",
# "Do not run", also over an "or" list of spans.
_PROHIBITION_RE = re.compile(
    r"(?:\b(?:never|not|don['’]t)\s+(?:write|run|use|type|pin|call|execute|paste|copy|add|gate\s+on)"
    r"|\binstead\s+of|\brather\s+than|\bavoid)\s+"
    r"(?:(?:a|an|the|bare)\s+)*(?:`[^`]*`[\s,]*(?:(?:or|nor|and)\s+)?)*$",
    re.IGNORECASE,
)
# The plan files whose commands run: a task file, and these by name.
_GATE_FILE_RE = re.compile(r"orchestration|sprint-plan|signoff", re.IGNORECASE)
# The order key of a sprint-level Sprint Plan or Signoff, after every session file.
_LAST_KEY = (("\uffff",), 1, "")
_PIN_WORD_RE = re.compile(r"rev-parse|\brecords?\b|\bpin(?:s|ned)?\b", re.IGNORECASE)
_STATUS_PRECONDITION_RE = re.compile(r"\bstatus\s+--porcelain\b")
_SHA_RE = re.compile(r"\b[0-9a-f]{7,40}\b")
_PATH_BACKSLASH_RE = re.compile(r"\\(?=\w)")


def _finding(*, check, severity, file, line, command, message) -> dict:
    """Build a finding with the six keys the linter's ``make_finding`` writes."""
    return {
        "check": check,
        "severity": severity,
        "file": file,
        "line": line,
        "command": command,
        "message": message,
    }


def _lines(path: Path) -> list:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    return [line.rstrip("\r") for line in text.split("\n")]


def _rel(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.name


def _unquote(line: str) -> str:
    """Drop blockquote markers, so a table inside a callout still reads."""
    stripped = line.lstrip()
    while stripped.startswith(">"):
        stripped = stripped[1:].lstrip()
    return stripped


def _has_placeholder(text: str) -> bool:
    return any(char in _PLACEHOLDER_CHARS for char in text)


# ---------------------------------------------------------------------------
# Signoff anchor tables (Checks 26 and 27)
# ---------------------------------------------------------------------------


def _cells(row: str) -> list:
    cells = [cell.strip() for cell in _CELL_SPLIT_RE.split(row.strip())]
    if cells and not cells[0]:
        cells = cells[1:]
    if cells and not cells[-1]:
        cells = cells[:-1]
    return cells


def _cwd_declaration(text: str):
    match = _CWD_DECLARATION_RE.search(text)
    if not match:
        return None
    return (match.group(1) or match.group(2)).strip()


def _anchor_tables(lines: list) -> list:
    """Tables under a heading that names anchors, each with its header cells,
    data rows ``(line, cells, text)`` and the cwd declared above it or in its
    header row (``(dir, line)`` or None). A deeper heading inside an anchor
    section keeps the section open."""
    tables: list = []
    anchor_level = 0
    cwd = None
    current = None
    in_fence = False
    for number, raw in enumerate(lines, start=1):
        stripped = _unquote(raw).strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            current = None
            continue
        if in_fence:
            continue
        heading = _HEADING_RE.match(stripped)
        if heading:
            level = len(heading.group(1))
            if "anchor" in stripped.lower():
                anchor_level, cwd = level, None
            elif anchor_level and level <= anchor_level:
                anchor_level, cwd = 0, None
            current = None
            continue
        if not anchor_level:
            continue
        if stripped.startswith("|"):
            if current is None:
                header = _cells(stripped)
                declared = _cwd_declaration(stripped)
                current = {
                    "header": header,
                    "cwd": (declared, number) if declared else cwd,
                    "rows": [],
                }
                tables.append(current)
            elif not _TABLE_SEPARATOR_RE.match(stripped):
                current["rows"].append((number, _cells(stripped), stripped))
            continue
        current = None
        declared = _cwd_declaration(stripped)
        if declared:
            cwd = (declared, number)
    return tables


def _column(header: list, word: str):
    for index, cell in enumerate(header):
        if word in cell.lower():
            return index
    return None


def _anchor_text(table: dict, cells: list, row: str) -> str:
    index = _column(table["header"], "anchor")
    if index is not None and index < len(cells):
        return cells[index]
    return row


def _row_cell(table: dict, cells: list, name: str) -> str:
    """The cell of the column whose whole header is ``name``, without regard to case and code marks, or an empty text."""
    names = [cell.strip("`* ").lower() for cell in table["header"]]
    index = names.index(name) if name in names else None
    return cells[index] if index is not None and index < len(cells) else ""


def _row_folder(table: dict, cells: list):
    """The folder in the ``Folder`` cell of an anchor row, or None when the row names none."""
    cell = _row_cell(table, cells, "folder")
    code = _INLINE_CODE_RE.search(cell)
    folder = (code.group(1) if code else cell).strip()
    return None if folder.lower() in ("", "-", "–", "—", "n/a", "none") else folder


def _signoff_tables(context):
    """Yield ``(rel, table)`` for every anchor table in a Signoff file."""
    root = Path(context.plan_root)
    for path in context.markdown_files():
        if not _SIGNOFF_NAME_RE.search(path.name) or _is_task_file(path):
            continue
        rel = _rel(path, root)
        for table in _anchor_tables(_lines(path)):
            yield path, rel, table


def _listed_outcomes(text: str, *patterns) -> int:
    return max((len(_INLINE_CODE_RE.findall(m.group(1)))
                for pattern in (_OUTCOME_LIST_RE, *patterns) for m in pattern.finditer(text)), default=0)


def _stated_branches(table: dict, cells: list, row: str):
    match = _BRANCH_PARENTHETICAL_RE.search(row)
    if match:
        return int(match.group(1))
    index = _column(table["header"], "branch")
    if index is not None and index < len(cells):
        cell = _BRANCH_CELL_RE.match(cells[index])
        if cell:
            return int(cell.group(1))
    return None


def _check26_anchor_branch_count(context) -> list:
    """Check 26 -- a Signoff anchor row lists two or more outcomes and carries
    no branch count equal to them (gate-anchor-outcome-set.md §10.7). The
    outcomes are inline-code values joined into one "or" list in the ``Expect``
    cell, or in the anchor cell when no ``Expect`` cell lists them. The count is a parenthetical ``(N branches`` or the accepted figure
    of a ``Branches`` cell written ``accepted/task``. Without the count, parity
    with the owning task's terminal branches is not checkable without
    re-reading both files. Deriving the task's branches from its prose stays
    Reviewer Check 095. WARNING, the severity that check states.
    """
    findings = []
    for _, rel, table in _signoff_tables(context):
        for number, cells, row in table["rows"]:
            listed = (_listed_outcomes(_row_cell(table, cells, "expect"), _EXPECT_LIST_RE)
                      or _listed_outcomes(_anchor_text(table, cells, row)))
            if listed < 2:
                continue
            stated = _stated_branches(table, cells, row)
            if stated == listed:
                continue
            if stated is None:
                detail = "carries no branch count"
            else:
                detail = f"states {stated} branches"
            findings.append(_finding(
                check=26, severity=SEVERITY_WARNING, file=rel, line=number, command=row,
                message=(
                    f"This anchor lists {listed} accepted outcomes and {detail}. Carry the "
                    f"count inline, as ({listed} branches -- matches the task's terminal "
                    "outcomes), so set parity with the owning task is checkable"
                ),
            ))
    return findings


def _resolve_dir(declared: str, plan_root: Path):
    if _has_placeholder(declared):
        return None
    candidate = Path(declared)
    if candidate.is_absolute():
        return candidate if candidate.is_dir() else None
    for base in (plan_root, *plan_root.parents):
        if (base / candidate).is_dir():
            return base / candidate
    return None


def _relative_paths(tokens):
    """Relative path tokens among command tokens. A token qualifies when every
    segment holds a letter and it ends in a file extension or a slash;
    placeholders, flags and absolute paths are skipped."""
    for token in tokens:
        if token.startswith(("-", "/", "~")) or "://" in token or _has_placeholder(token):
            continue
        if "/" not in token or not _PATH_TOKEN_RE.match(token):
            continue
        segments = [s for s in token.split("/") if s]
        if not all(s in (".", "..") or re.search(r"[A-Za-z]", s) for s in segments):
            continue
        if token.endswith("/") or "." in segments[-1].lstrip("."):
            yield _norm(token)


def _paths_with_git_dir(text: str):
    """``(token, c_dir)`` for each relative path in a command text. ``c_dir`` is
    the ``git -C`` directory of the command stage that holds the token, or None
    outside a ``git -C`` stage. Git joins repeated ``-C`` operands in order, so
    ``c_dir`` is their join. Each ``-C`` operand is still a path to check from
    the block's own base, as it was before the pathspecs took the ``-C`` base.
    A stage yields nothing when an operand holds a placeholder or starts with
    ``/`` or ``~``, because the base it names cannot be resolved here."""
    tokens = _tokens(text)
    if not tokens:
        return
    for pipeline in _pipelines(tokens):
        for stage in pipeline:
            _, at = _git_subcommand(stage)
            operands = [stage[i + 1] for i in range(at or 0) if stage[i] == "-C"]
            if any(_has_placeholder(op) or op.startswith(("/", "~")) or Path(op).is_absolute() for op in operands):
                continue
            c_dir = Path(*operands).as_posix() if operands else None
            skip = {j for i in range(at or 0) if stage[i] == "-C" for j in (i, i + 1)}
            yield from ((token, None) for token in _relative_paths(operands))
            words = [word for j, word in enumerate(stage) if j not in skip]
            for token in _relative_paths(words):
                yield token, c_dir


def _anchor_paths(text: str):
    """``(token, c_dir)`` for each relative path inside the inline code of an
    anchor cell. A path after ``git -C <dir>`` resolves from ``<dir>``."""
    for span in _INLINE_CODE_RE.findall(text):
        yield from _paths_with_git_dir(span)


def _resolves(cwd: Path, token: str) -> bool:
    target = cwd / token
    if target.exists():
        return True
    first = Path(token).parts[0]
    if first == "..":
        return target.parent.exists()
    return (cwd / first).exists()


def _check27_anchor_path_outside_declared_cwd(context) -> list:
    """Check 27 -- a path in a Signoff anchor row does not resolve from the
    folder that its row or its table declares (gate-command-semantics.md §10.8
    trap 4). The ``Folder`` cell of the row counts first, where `.` is the repo
    root. A row without one takes the cwd of a "Run all anchors from `<dir>`" or
    "cwd: `<dir>`" sentence above the table, or of its header row. A path whose first segment is
    absent under that cwd cannot resolve whatever the task produces, so the
    anchor fails correct work. A path that may be created later is accepted
    when its first segment exists. A path after ``git -C <dir>`` resolves from
    ``<dir>`` under the cwd. WARNING; UNCERTAIN, once for each folder of a
    table, when the declared folder itself does not resolve from the plan root
    or any parent. A ``Folder`` cell beside no path is not reported.
    """
    root = Path(context.plan_root)
    findings = []
    for path, rel, table in _signoff_tables(context):
        repo = _repo_root(path)
        unknown = set()
        for number, cells, row in table["rows"]:
            folder = _row_folder(table, cells)
            if folder is None and not table["cwd"]:
                continue
            declared, declared_line = (folder, number) if folder else table["cwd"]
            cwd = _declared_folder(folder.rstrip("/"), root, repo) if folder else _resolve_dir(declared, root)
            paths = list(_anchor_paths(_anchor_text(table, cells, row)))
            if cwd is None:
                if declared not in unknown and (paths or not folder):
                    unknown.add(declared)
                    findings.append(_finding(
                        check=27, severity=SEVERITY_UNCERTAIN, file=rel, line=declared_line,
                        command=declared,
                        message=(
                            f"The anchor {'row' if folder else 'table'} declares the cwd {declared!r}, which does "
                            "not resolve from the plan root or any parent, so its paths were not checked"
                        ),
                    ))
                continue
            for token, c_dir in paths:
                if _resolves(cwd / c_dir if c_dir else cwd, token):
                    continue
                lead = Path(c_dir) if c_dir else Path()
                elsewhere = [
                    _rel(base, root) or "."
                    for base in (path.parent, root)
                    if (base / lead / token).exists() or (base / lead / Path(token).parts[0]).is_dir()
                ]
                hint = f" It resolves from {elsewhere[0]!r} instead." if elsewhere else ""
                origin = f"{c_dir!r} (git -C, under the declared cwd {declared!r})" if c_dir else f"the declared cwd {declared!r}"
                findings.append(_finding(
                    check=27, severity=SEVERITY_WARNING, file=rel, line=number, command=token,
                    message=(
                        f"The path {token!r} does not resolve from {origin}, so this anchor "
                        f"fails on every run.{hint} Write the path from the declared cwd, or "
                        f"{'correct the `Folder` cell' if folder else 'state the exception in the header'}"
                    ),
                ))
    return findings


# ---------------------------------------------------------------------------
# Cross-task count (Check 28)
# ---------------------------------------------------------------------------


def _output_paths(lines: list) -> list:
    """Paths in the first ``**Output:**`` line: the first word of each inline
    code span, placeholders skipped."""
    for raw in lines:
        stripped = _LIST_BULLET_RE.sub("", _unquote(raw).strip())
        if not stripped.startswith(("**Output:**", "**Outputs:**")):
            continue
        paths = []
        for span in _INLINE_CODE_RE.findall(stripped):
            words = span.split()
            if words and not _has_placeholder(words[0]):
                paths.append(_norm(words[0]))
        return paths
    return []


def _components(path: str) -> str:
    """A path as its whole components with every ``.`` segment dropped, so
    ``.`` and ``./`` are the empty root and ``repo/.`` is ``repo``. A leading
    slash is kept."""
    path = _norm(path)
    lead = "/" if path.startswith("/") else ""
    return lead + "/".join(part for part in path.split("/") if part not in ("", "."))


def _covers(gate_forms, output: str) -> bool:
    """True when any anchored form of a gate pathspec covers an Output path,
    compared by whole path components from the same root: the two are equal,
    the pathspec is a directory holding the Output, or the Output is a
    directory holding the pathspec. A ``.`` pathspec is the whole tree, so
    it holds every Output. A pathspec that is only a suffix or a middle
    segment of the Output (``tests`` against ``a/tests/b.py``) does not
    match."""
    out = _components(output)
    if not out:
        return False
    for form in gate_forms:
        gate = _components(form)
        if not gate or gate == out or out.startswith(gate + "/") or gate.startswith(out + "/"):
            return True
    return False


def _anchored_forms(spec: str, repo_dir) -> tuple:
    """The pathspec as written, and joined to the gate's relative ``-C``
    directory, so an Output written from the outer root compares with the
    pathspec from the same root. A ``.`` pathspec under ``-C`` keeps only the
    joined form: as written it is the whole outer tree, which would cover an
    Output the repo's diff can never list."""
    spec = _norm(spec)
    if repo_dir is None or Path(repo_dir).is_absolute() or Path(spec).is_absolute():
        return (spec,)
    joined = _norm(repo_dir.rstrip("/\\") + "/" + spec)
    return (joined,) if not _components(spec) else (spec, joined)


_EXCLUDE_PATHSPEC_RE = re.compile(r"^:(?:\(exclude\)|!|\^)(.+)$")


def _counts_lines(stages) -> bool:
    """True when any stage is ``wc -l`` (or ``wc --lines``)."""
    return any(stage[0] == "wc" and ("-l" in stage or "--lines" in stage) for stage in stages)


def _listing_pathspecs(stage, allow_ls_files: bool):
    """For a ``git diff --name-only`` stage, and for a ``git ls-files`` stage
    when ``allow_ls_files`` is set, return ``(repo_dir, pathspecs)`` with the
    pathspecs written after ``--``. A ``git diff`` stage with no ``--`` takes
    each operand that is ``.`` or ends in ``/`` as a pathspec, because a
    revision never ends in a slash. None for any other stage."""
    repo_dir, at = _git_subcommand(stage)
    if at is None:
        return None
    if stage[at] == "diff" and "--name-only" in stage:
        _repo, operands, paths, scoped = _diff_parts(stage)
        if scoped:
            return repo_dir, paths
        return repo_dir, [operand for operand in operands if operand == "." or operand.endswith("/")]
    if stage[at] == "ls-files" and allow_ls_files:
        rest = stage[at + 1:]
        return repo_dir, (rest[rest.index("--") + 1:] if "--" in rest else [])
    return None


def _count_sources(command) -> list:
    """Return one list per ``wc -l`` count over listed file names in the
    command. Each list holds ``(repo_dir, pathspecs)`` for every listing stage
    that feeds the count: the one ``git diff --name-only`` of a plain pipeline,
    or the ``git diff --name-only`` and ``git ls-files`` stages of a
    ``{ ...; ...; } | sort -u | wc -l`` group. ``_pipelines`` splits the brace
    group on ``;``, so the group is read across consecutive pipelines up to
    the one that starts with ``}``."""
    counts: list = []
    group = None
    for stages in _pipelines(_tokens(command.executed_text) or []):
        if group is None and stages[0][0] == "{":
            group = []
        if group is not None:
            listing = _listing_pathspecs(stages[0], allow_ls_files=True)
            if listing is not None:
                group.append(listing)
            if stages[0] == ["}"]:
                if group and _counts_lines(stages[1:]):
                    counts.append(group)
                group = None
            continue
        for index, stage in enumerate(stages):
            listing = _listing_pathspecs(stage, allow_ls_files=False)
            if listing is not None and _counts_lines(stages[index + 1:]):
                counts.append([listing])
    return counts


def _name_only_count_paths(command):
    """Return ``(paths, excludes)`` of every ``git diff --name-only -- <paths>
    | wc -l`` count in the command, including the ``{ git diff --name-only
    ...; git ls-files --others ...; } | sort -u | wc -l`` union form, each
    entry a tuple of anchored forms (see ``_anchored_forms``). An exclude
    pathspec (``:(exclude)X``, ``:!X``, ``:^X``) removes files from the count;
    other magic is skipped."""
    paths, excludes = [], []
    for sources in _count_sources(command):
        for repo_dir, specs in sources:
            for spec in specs:
                if _has_placeholder(spec):
                    continue
                exclude = _EXCLUDE_PATHSPEC_RE.match(spec)
                if exclude:
                    excludes.append(_anchored_forms(exclude.group(1), repo_dir))
                elif not spec.startswith(":"):
                    paths.append(_anchored_forms(spec, repo_dir))
    return paths, excludes


def _comment_block_above(command) -> str:
    """The ``#`` comment lines directly above the command's line, joined, so a
    label written over a gate (the identifier battery's ``3b. SESSION
    SWEEP``) is read with the gate's own note."""
    lines = _lines(command.path)
    block = []
    index = command.line - 2
    while 0 <= index < len(lines):
        text = _unquote(lines[index]).strip()
        if not text.startswith("#"):
            break
        block.append(text)
        index -= 1
    return " ".join(reversed(block))


def _check28_count_over_sibling_output(context) -> list:
    """Check 28 -- a gate asserts ``git diff --name-only -- <files> | wc -l``
    equals N while a sibling task's ``**Output:**`` names one of those files
    (gate-denominator-integrity.md §2). The sibling's edit supplies part of
    the count, so the gate passes with this task's work missing and fails
    correct additive work. A ``git diff --name-only`` with no ``--`` counts
    its ``.`` or slash-ended operand as a pathspec (``_listing_pathspecs``),
    so the whole-directory form ``git diff --name-only <dir>/ | wc -l`` is read
    too. A sibling is another task file in the same folder
    as the gate, the tasks one session dispatches into one working tree. An
    Output an exclude pathspec removes is not counted. A gate whose note
    states an inequality (``>=``, "at least") is skipped. A gate whose note
    says ``session sweep`` is skipped when it sits in the last task file of
    its folder, by file name: the session-closing sweep task owns the whole
    session's diff. The same note in an earlier task is still reported, with
    a sentence that names the last-task condition. Placeholder lines are
    read, because the pathspec is usually literal beside a base slot.
    ERROR.
    """
    root = Path(context.plan_root)
    outputs = {}
    for path in context.markdown_files():
        if _is_task_file(path):
            outputs[path] = _output_paths(_lines(path))
    last = {}
    for path in outputs:
        if path.parent not in last or path.name > last[path.parent].name:
            last[path.parent] = path
    findings = []
    for command in context.commands:
        if not command.is_gate:
            continue
        note = f"{command.comment} {command.annotation}"
        if _INEQUALITY_RE.search(note):
            continue
        sweep_note = bool(_SESSION_SWEEP_RE.search(f"{note} {_comment_block_above(command)}"))
        if sweep_note and last.get(command.path.parent) == command.path:
            continue
        paths, excludes = _name_only_count_paths(command)
        if not paths:
            continue
        hits = sorted({
            (_rel(path, root), gate[0])
            for path, owned in outputs.items()
            if path != command.path and path.parent == command.path.parent
            for gate in paths for output in owned
            if _covers(gate, output) and not any(_covers(ex, output) for ex in excludes)
        })
        if not hits:
            continue
        named = "; ".join(f"{gate} (Output of {task})" for task, gate in hits[:3])
        more = f"; and {len(hits) - 3} more" if len(hits) > 3 else ""
        sweep = (
            ". The `session sweep` note is read only in the last task file of the session folder"
            if sweep_note else ""
        )
        findings.append(_finding(
            check=28, severity=SEVERITY_ERROR, file=command.file, line=command.line,
            command=command.command,
            message=(
                f"This gate counts changed files over pathspecs a sibling task also writes: "
                f"{named}{more}. The sibling's edit supplies part of the count, so the gate "
                f"passes with this task's work missing. Prove each file's content separately{sweep}"
            ),
        ))
    return findings


# ---------------------------------------------------------------------------
# Count expectation above the pathspecs it counts (Check 55)
# ---------------------------------------------------------------------------

_COUNT_EXPECT_RE = re.compile(r"\b(?:expects?|must\s+(?:equal|be|print)|equals?)\s*[:=]?\s*(\d+)\b", re.IGNORECASE)
_BARE_COUNT_RE = re.compile(r"#?\s*(\d+)")


def _stated_count(command):
    """The one count a gate's comment or annotation states (``expect N``,
    ``MUST equal N`` or a bare ``# N``), or None when it states none or states
    two different values."""
    note = f"{command.comment} {command.annotation}"
    values = {int(value) for value in _COUNT_EXPECT_RE.findall(note)}
    if not values:
        bare = _BARE_COUNT_RE.fullmatch(command.comment.strip())
        values = {int(bare.group(1))} if bare else set()
    return values.pop() if len(values) == 1 else None


def _literal_bound(sources):
    """The most file names a count over these listing stages can print: the
    number of distinct literal file pathspecs they name. None when no bound is
    computable: a stage with no positive pathspec, or a pathspec that is a
    placeholder, a glob, other magic, ``.``, or has no extension (possibly a
    directory). An exclude pathspec only removes files, so it is ignored."""
    names = set()
    for repo_dir, specs in sources:
        positives = [spec for spec in specs if not _EXCLUDE_PATHSPEC_RE.match(spec)]
        if not positives:
            return None
        for spec in positives:
            norm = _norm(spec)
            last = norm.rsplit("/", 1)[-1]
            if (
                spec.startswith(":") or _has_placeholder(spec) or "[" in spec
                or norm.endswith("/") or last in ("", ".", "..") or "." not in last
            ):
                return None
            names.add((repo_dir or "", norm))
    return len(names)


def _check55_count_expect_exceeds_pathspecs(context) -> list:
    """Check 55 -- a gate pipes ``git diff --name-only`` (or the ``{ diff;
    ls-files; } | sort -u`` union form) into ``wc -l`` and states an expected
    count above the number of distinct literal file pathspecs the command
    names (gate-denominator-integrity.md §2). ``wc -l`` prints at most one
    line per listed file, so the gate can never reach the stated count and
    fails correct work. A command with a placeholder, glob, ``.``, other
    magic or extension-less (possibly a directory) pathspec has no computable
    bound and is skipped, and so is a gate whose note states an inequality.
    ERROR.
    """
    findings = []
    for command in context.commands:
        if not command.is_gate:
            continue
        if _INEQUALITY_RE.search(f"{command.comment} {command.annotation}"):
            continue
        stated = _stated_count(command)
        if stated is None:
            continue
        for sources in _count_sources(command):
            bound = _literal_bound(sources)
            if bound is None or stated <= bound:
                continue
            findings.append(_finding(
                check=55, severity=SEVERITY_ERROR, file=command.file, line=command.line,
                command=command.command,
                message=(
                    f"This gate expects {stated} from a `wc -l` over file names, but its command "
                    f"names only {bound} distinct file pathspec(s), so the count cannot reach "
                    f"{stated} and the gate fails correct work. Update the expected value, or add "
                    "the missing path to the command in the same edit"
                ),
            ))
            break
    return findings


# ---------------------------------------------------------------------------
# Sprint base pin (Check 29)
# ---------------------------------------------------------------------------


def _sprint_dirs(root: Path, files: list) -> list:
    """The sprint folders that hold one of ``files``, which stand below ``root``: the root itself first, then the others by path."""
    above = {folder for path in files for folder in path.parents if folder != root and folder.is_relative_to(root)}
    dirs = [root] if _SPRINT_DIR_RE.match(root.name) else []
    dirs.extend(sorted(folder for folder in above if _SPRINT_DIR_RE.match(folder.name)))
    return dirs


def _order_key(rel: Path, is_task: bool) -> tuple:
    """Session-level files sort before the session's task files."""
    return (rel.parent.parts, 1 if is_task else 0, rel.name)


def _is_repo_touching(path: Path, outputs: list) -> bool:
    """True when an Output path lies outside the plan: not under ``Outputs/``,
    not reached through ``../``, and not an existing plan-relative file."""
    return any(
        "/" in out and not out.startswith(("Outputs/", "../")) and not (path.parent / out).exists()
        for out in outputs
    )


def _sprint_files(sprint: Path, files: list):
    """Return ``(plan_files, recovery_files)`` for the files of one sprint, each a list of
    ``(path, rel, lines, is_task)``. ``Outputs`` folders are skipped."""
    plan, recovery = [], []
    for path in (path for path in files if path.is_relative_to(sprint)):
        rel = path.relative_to(sprint)
        if not path.is_file() or "Outputs" in rel.parts:
            continue
        entry = (path, rel, _lines(path), _is_task_file(path))
        (recovery if "recovery" in path.name.lower() else plan).append(entry)
    return plan, recovery


def _slot_words(name: str) -> list:
    """The lower-case words of a slot or base name, without the words that say
    what kind of value it holds: ``<base-commit-sha>`` is ``base``."""
    words = re.findall(r"[a-z0-9]+", name.lower().split(":")[0])
    while words and words[-1] in ("sha", "commit", "literal", "id", "value"):
        words.pop()
    return words


def _in_comment(text: str, at: int) -> bool:
    """True when ``text[at]`` follows a ``#`` that starts a shell comment."""
    return any(
        text.count("'", 0, mark.start()) % 2 == 0 and text.count('"', 0, mark.start()) % 2 == 0
        for mark in re.finditer(r"(?:^|\s)#", text[:at])
    )


def _command_texts(lines: list) -> list:
    """``(line, text, fenced)`` for each place a plan file writes a command: a
    line of a shell fence, joined over its continuations, a prompt line of a
    console fence, and a code span outside a fence. Left out are a ``#`` line,
    a line labelled WRONG, a span whose prose forbids it, a fence whose lead
    opens with WRONG or CORRECT, and one that an "Expected output" lead
    introduces. "Expected output: all pass." states a result and introduces
    nothing.
    A fence closes at its own quote level: a ``> ```` line inside a plain fence
    is text, and a fence in a callout ends with the callout."""
    texts, fenced, fence, lead = [], [], None, ""
    quoted = skipped = console = False

    def close():
        texts.extend((n, text, True) for n, text in _gate_lines(fenced) if not _WRONG_LABEL_RE.search(text))
        fenced.clear()

    for number, raw in enumerate(lines, start=1):
        in_quote = raw.lstrip().startswith(">")
        if fence is not None and quoted and not in_quote:
            close()
            fence, lead = None, ""
        stripped = raw.strip() if fence is not None and not quoted else _unquote(raw).strip()
        marker = _FENCE_RE.match(stripped)
        if marker:
            token = marker.group(1)
            if fence is None:
                fence, quoted = token, in_quote
                info = stripped[len(token):].split()
                language = info[0].lower() if info else ""
                console = language in _CONSOLE_FENCE_LANGUAGES
                shell = console or language in _SHELL_FENCE_LANGUAGES
                skipped = not shell or bool(_EXEMPLAR_LEAD_RE.match(lead))
            elif token[0] == fence[0] and len(token) >= len(fence) and stripped == token:
                close()
                fence, lead = None, ""
        elif fence is not None:
            prompt = _CONSOLE_PROMPT_RE.match(stripped) if console else None
            if not (skipped or stripped.startswith("#") or (console and prompt is None)):
                fenced.append((number, stripped[prompt.end():] if prompt else stripped))
        else:
            lead = stripped or lead
            for span in _INLINE_CODE_RE.finditer(stripped):
                before = re.sub(r"[*_]", "", stripped[:span.start()])
                if not (_WRONG_LABEL_RE.search(stripped) or _PROHIBITION_RE.search(before)):
                    texts.append((number, span.group(1), False))
    close()
    return texts


def _sets_its_base(texts: list, slot: str) -> bool:
    """True when the file gives the slot's variable a commit id, such as
    ``BASE=5b53607``. Any other value leaves the base open: a placeholder, a
    ``*_BASE`` name, or a ``rev-parse`` that reads a ``HEAD`` that has moved."""
    value = re.compile(rf"(?<![\w$]){re.escape(slot)}=[\"']?[0-9a-f]{{7,40}}\b")
    return any(value.search(text) for _, text, _ in texts)


def _slot_diffs(lines: list) -> list:
    """``(line, text, words, git_dir)`` for each ``git diff`` of a plan file
    that names its base by a slot, such as ``<base-sha>`` or ``$BASE``, which
    the file does not fill. ``words`` are the words of the slot's name. Four
    diffs are left out: one of a full ``*_BASE`` name or a series base, a
    ``--no-index`` comparison, a code span whose every path is a placeholder
    (the description of a gate), and a code span that is only
    ``git diff <slot>`` (a mention)."""
    texts = _command_texts(lines)
    found = []
    for number, text, fenced in texts:
        for diff in _GIT_DIFF_RE.finditer(text):
            args = _SLOT_ARGS_RE.match(diff["args"].rstrip())
            if args is None or "--no-index" in diff["args"] or _in_comment(text, diff.start()):
                continue
            slot, words = args["slot"], _slot_words(args["slot"])
            if not words or words[-1] != "base" or "series" in words or _BASE_NAME_RE.search(slot):
                continue
            paths = _PATHS_RE.search(args["rest"])
            described = paths and not re.search(r"\w", _PLACEHOLDER_RE.sub("", paths["paths"]))
            mention = not (args["before"] or args["rest"].strip() or text[diff.end():].strip())
            if (not fenced and (described or mention)) or _sets_its_base(texts, slot.strip("${}").split(":")[0]):
                continue
            found.append((number, text, words, _joined_dir(_GIT_DIR_RE.findall(diff["options"]))))
    return found


def _in_session(path: Path, rel: Path, is_task: bool) -> bool:
    """False for a sprint-level file, such as a Sprint Plan or a Signoff. A flat
    sprint keeps its tasks and its Orchestration in the sprint folder."""
    return bool(is_task or rel.parent.parts or "orchestration" in path.name.lower())


def _bases_in_force(folder: Path, sprint_level: bool, handovers, named: set) -> set:
    """The handed-out bases that a slot in ``folder`` may stand for: the ones
    the session hands out itself. A sprint-level file may mean any. A session
    that hands out none means the bases its own files name (``named``, series
    bases included), and with no name at all, those of the sessions before it."""
    own = {name for home, name in handovers if home == folder}
    if own:
        return own
    if sprint_level:
        return {name for _, name in handovers}
    if named:
        return {name for _, name in handovers} & named
    return {name for home, name in handovers if home.parts < folder.parts}


def _slot_uses(plan_files, handovers) -> list:
    """The ``(name, rank, use)`` of each slot diff in a task file, an
    Orchestration, a Sprint Plan or a Signoff. ``handovers`` holds the
    ``(folder, name)`` pairs of the ``Base commit:`` lines. A slot stands for
    a base in force in its session (``_bases_in_force``). The words of the
    slot pick the base, so
    ``<other-base-sha>`` is ``ABC_OTHER_BASE``, and a slot that spells out one
    whole name is that base alone. When the words pick none or several, the
    slot may be each of them, and the use then names no repo. A sprint-level
    Signoff or Sprint Plan is read last: its gates run after every session."""
    named: dict = {}
    for _, rel, lines, _ in plan_files:
        named.setdefault(rel.parent, set()).update(name for line in lines for name in _BASE_NAME_RE.findall(line))
    found = []
    for path, rel, lines, is_task in plan_files:
        sprint_level = not _in_session(path, rel, is_task)
        names = sorted(_bases_in_force(rel.parent, sprint_level, handovers, named[rel.parent]))
        if not names or not (is_task or _GATE_FILE_RE.search(path.name)):
            continue
        key = _LAST_KEY if sprint_level else _order_key(rel, is_task)
        for number, text, words, git_dir in _slot_diffs(lines):
            picked = (
                [name for name in names if words == _slot_words(name)]
                or [name for name in names if set(words) <= set(_slot_words(name))]
                or names
            )
            clear = len(picked) == 1
            use = (key, path, number, text, git_dir if clear else "<the repo of this base>")
            found.extend((name, (key, not clear, number), use) for name in picked)
    return found


def _first_diff_uses(plan_files) -> tuple:
    """``(uses, handed)``. ``uses`` maps each ``*_BASE`` name to the
    ``(key, path, line, text, git_dir)`` of the first line that runs a git
    diff against it, and ``handed`` maps each name that a ``Base commit:``
    line of a spawn prompt hands out to the order key of the first file that
    hands it out or diffs against it. That line runs no diff. It names the
    base behind a slot such as ``<base-sha>``, so a diff against a slot is a
    use of that name (``_slot_uses``). Series bases are adopted, not pinned,
    per sprint, so they are left out."""
    candidates, handovers, handed = [], set(), {}
    for path, rel, lines, is_task in plan_files:
        key = _order_key(rel, is_task)
        for number, line in enumerate(lines, start=1):
            names = [name for name in _BASE_NAME_RE.findall(line) if "SERIES" not in name]
            if _BASE_HANDOVER_RE.match(line):
                for name in names:
                    handovers.add((rel.parent, name))
                    handed[name] = min(key, handed.get(name, key))
            elif _DIFF_LINE_RE.search(line):
                candidates.extend(
                    (name, (key, False, number), (key, path, number, line.strip(), _diff_git_dir(line, name)))
                    for name in names
                )
    candidates.extend(_slot_uses(plan_files, handovers))
    first: dict = {}
    for name, rank, use in candidates:
        if name in handed:
            handed[name] = min(handed[name], use[0])
        if name not in first or rank < first[name][0]:
            first[name] = (rank, use)
    return {name: use for name, (_, use) in first.items()}, handed


def _pins(lines: list, name: str) -> bool:
    if not any(_STATUS_PRECONDITION_RE.search(line) for line in lines):
        return False
    return any(name in line and _PIN_WORD_RE.search(line) for line in lines)


def _joined_dir(operands: list):
    """``git -C`` operands joined into one shell word, or None for none. Quotes
    around an operand are dropped first, and a backslash path comes back with
    forward slashes."""
    if not operands:
        return None
    words = [_PATH_BACKSLASH_RE.sub("/", operand.strip("\"'")) for operand in operands]
    joined = Path(*words).as_posix()
    if not any(char.isspace() for char in joined):
        return joined
    # Single quotes would stop the shell from expanding a variable.
    return f'"{joined}"' if "$" in joined else shlex.quote(joined)


def _diff_git_dir(line: str, name: str):
    """The joined ``git -C`` operands of the line's ``git diff`` command, or
    None when it has none. The command that names ``name`` wins over another
    one. Inline code spans are read before the whole line, so a command behind
    prose is found, and a placeholder operand comes back as written. A
    backslash path comes back with forward slashes."""
    commands = []
    for text in [*_INLINE_CODE_RE.findall(line), line]:
        # The tokenizer reads a backslash as an escape, which eats a Windows path.
        text = _PATH_BACKSLASH_RE.sub("/", _COMMENT_RE.sub("", text))
        for pipeline in _pipelines(_tokens(text) or []):
            for stage in pipeline:
                for start, word in enumerate(stage):
                    if word.lstrip("`$(") != "git":
                        continue
                    command = ["git", *stage[start + 1:]]
                    _, at = _git_subcommand(command)
                    if at is not None and command[at].rstrip("`)") == "diff":
                        operands = [command[i + 1].rstrip("`") for i in range(at) if command[i] == "-C"]
                        commands.append((any(name in w for w in command), operands))
    operands = max(commands, key=lambda c: c[0], default=(False, []))[1]
    return _joined_dir(operands)


def _check29_sprint_base_not_pinned(context) -> list:
    """Check 29 -- a sprint runs ``git diff`` against a ``*_BASE`` name that no
    task or Orchestration file pins behind an empty-status precondition by
    the sprint's first repo-touching task, and no Recovery file records with a
    commit id (gate-diff-baseline-pinning.md §8.1 and §8.4; Reviewer Check 077
    steps c and d). A pin is a line naming the base beside ``rev-parse``,
    "record" or "pin", in a file that also runs ``git status --porcelain``.
    The pin may sit no later than the first repo-touching task (a task whose
    Output names a path outside the plan) or the base's first diff use,
    whichever comes later. A gate scoped to a base nobody pinned reads the
    whole working tree. Ordering inside one file stays Reviewer Check 077.
    The ``Base commit:`` line of a spawn prompt is not a diff. It names the
    base behind a slot such as ``<base-sha>``, and the diff against that slot
    is the use. A base handed out this way is due by the first repo-touching
    task, or by the first file that hands it out or diffs against it,
    whichever comes later. Series bases are skipped. ERROR.
    """
    root = Path(context.plan_root)
    findings, files = [], files_below(root, outputs=True)
    for sprint in _sprint_dirs(root, files):
        plan_files, recovery_files = _sprint_files(sprint, files)
        uses, handed = _first_diff_uses(plan_files)
        if not uses:
            continue
        repo_keys = [
            _order_key(rel, True) for path, rel, lines, is_task in plan_files
            if is_task and _is_repo_touching(path, _output_paths(lines))
        ]
        first_repo = min(repo_keys) if repo_keys else None
        for name, (use_key, use_path, use_line, use_text, git_dir) in sorted(uses.items()):
            if first_repo is None:
                cutoff = use_key
            else:
                cutoff = max(handed.get(name, use_key), first_repo)
            pinned = any(
                _order_key(rel, is_task) <= cutoff and _pins(lines, name)
                for path, rel, lines, is_task in plan_files
                if is_task or "orchestration" in path.name.lower()
            )
            recorded = any(
                name in line and _SHA_RE.search(line)
                for _, _, lines, _ in recovery_files for line in lines
            )
            if pinned or recorded:
                continue
            rev_parse = f"git -C {git_dir} rev-parse HEAD" if git_dir else "git rev-parse HEAD"
            findings.append(_finding(
                check=29, severity=SEVERITY_ERROR, file=_rel(use_path, root), line=use_line,
                command=use_text,
                message=(
                    f"This sprint diffs against {name}, but no task or Orchestration file "
                    "pins it behind an empty git status --porcelain precondition by the "
                    "first repo-touching task, and no Recovery file records its value. "
                    f'Run "{rev_parse}" before the first edit, record {name}=<the printed SHA> '
                    "in Recovery Key Findings, and type that SHA into each gate"
                ),
            ))
    return findings


# ---------------------------------------------------------------------------
# Verification Commands working directory (Check 34)
# ---------------------------------------------------------------------------

_H2_RE = re.compile(r"^##\s")
_VERIFICATION_HEADING_RE = re.compile(r"^##\s+Verification Commands\b")
_FENCE_RE = re.compile(r"^(`{3,}|~{3,})")
_WORKING_DIRECTORY_RE = re.compile(r"\*\*Working directory:\*\*\s*`([^`]+)`")
_SESSION_RELATIVE_RE = re.compile(r"^(?:Outputs/|\.\./)")
_COMMENT_RE = re.compile(r"\s#.*$")
_STATE_WAIVER_RE = re.compile(r"\bno state property is at risk\b", re.IGNORECASE)
_SHELL_FENCE_LANGUAGES = frozenset({
    "", "bash", "sh", "shell", "zsh", "powershell", "pwsh", "ps1", "cmd", "bat", "python", "py", "python3",
})
# A console fence holds prompt lines and their output: only a prompt line is a command.
_CONSOLE_FENCE_LANGUAGES = frozenset({"console", "shell-session"})
_CONSOLE_PROMPT_RE = re.compile(r"^(?:\$|>|PS>|PS [^>]*>)\s+")
# A lead that opens with WRONG or CORRECT (an exemplar) or with "Expected output".
_OUTPUT_LEAD_RE = re.compile(r"^[*_]*(?:WRONG|CORRECT|expected output)\b", re.IGNORECASE)
# A native tool row (a state-detecting read of a file as it stands).
_NATIVE_ROW_RE = re.compile(r"\b(?:Grep|Glob|Read)\b\s+(?:\w+=)")


def _repo_root(path: Path):
    """The nearest ancestor of ``path`` that holds a ``.git`` entry, else None."""
    for base in path.resolve().parents:
        if (base / ".git").exists():
            return base
    return None


def _resolves_from(base: Path, token: str) -> bool:
    """``_resolves`` for a path below a base. A ``..`` path must exist today:
    the folder above the base always exists, so the lenient rule cannot see a
    wrong depth."""
    if Path(token).parts[0] == "..":
        return (base / token).exists()
    return _resolves(base, token)


def _verification_sections(lines: list) -> list:
    """Each ``## Verification Commands`` section of a task file as a dict:
    ``field`` is ``(declared directory, line)`` from its first
    ``**Working directory:** `<dir>``` line outside a fence, or None,
    ``commands`` lists ``(line, text)`` for every line inside a fenced block,
    ``output_lines`` holds the numbers of the fenced lines that are not
    commands, ``state_rows`` lists ``(line, text)`` for each native
    ``Grep``/``Glob``/``Read`` row the section holds in a table cell or in a
    fence of another language, and ``waived`` is True when a line outside a
    fence holds the words ``no state property is at risk``. A fence holds no
    commands when its info string names neither a shell nor Python
    (```` ```text ````), or when the last prose line before it opens with
    ``Expected output``, ``WRONG`` or ``CORRECT`` (an exemplar); a fence's
    lead ends when the fence closes. In a ``console`` fence only a prompt
    line is a command, read without its prompt. Prose is not read for
    commands, because a callout that describes the rule would otherwise
    match it."""
    sections, current, fence, lead = [], None, None, ""
    output_fence, exemplar_fence, console_fence = False, False, False
    for number, raw in enumerate(lines, 1):
        stripped = _unquote(raw).strip()
        marker = _FENCE_RE.match(stripped)
        if marker:
            token = marker.group(1)
            if fence is None:
                fence = token
                info = stripped[len(token):].split()
                language = info[0].lower() if info else ""
                led = bool(_OUTPUT_LEAD_RE.match(lead))
                exemplar_fence = led
                console_fence = language in _CONSOLE_FENCE_LANGUAGES and not led
                output_fence = led or (language not in _SHELL_FENCE_LANGUAGES and not console_fence)
            elif token[0] == fence[0] and len(token) >= len(fence) and stripped == token:
                fence, lead = None, ""
            continue
        if fence is not None:
            if current is not None:
                prompt = _CONSOLE_PROMPT_RE.match(stripped) if console_fence else None
                current["commands"].append((number, stripped[prompt.end():] if prompt else stripped))
                if output_fence or (console_fence and prompt is None):
                    current["output_lines"].add(number)
                    if not exemplar_fence and _NATIVE_ROW_RE.search(stripped):
                        current["state_rows"].append((number, stripped))
            continue
        if _H2_RE.match(raw):
            current, lead = None, ""
            if _VERIFICATION_HEADING_RE.match(raw):
                current = {
                    "field": None, "commands": [], "output_lines": set(), "state_rows": [], "waived": False,
                }
                sections.append(current)
            continue
        if stripped:
            lead = stripped
        if current is not None and stripped.startswith("|") and _NATIVE_ROW_RE.search(stripped):
            current["state_rows"].append((number, stripped))
        if current is not None and _STATE_WAIVER_RE.search(stripped):
            current["waived"] = True
        if current is not None and current["field"] is None:
            declared = _WORKING_DIRECTORY_RE.search(stripped)
            if declared:
                current["field"] = (declared.group(1).strip(), number)
    return sections


def _declared_folder(declared: str, root: Path, repo):
    """The folder a declared working directory names: ``.`` is the repository
    root ``repo``, and any other value resolves as ``_resolve_dir`` reads it.
    None when it does not resolve."""
    return repo if declared == "." else _resolve_dir(declared, root)


def _gate_bases(path: Path, root: Path) -> tuple:
    """``(default, by_line)`` for the gates of a task file. ``by_line`` maps
    each command line of a Verification Commands section to the folder that
    section declares, and ``default`` is the first declared folder, for a
    gate outside those sections. None stands for no folder: the file is no
    task file, declares none, or declares one that does not resolve."""
    if not _is_task_file(path):
        return None, {}
    default, by_line, declared_one = None, {}, False
    repo = _repo_root(path)
    for section in _verification_sections(_lines(path)):
        base = None
        if section["field"]:
            base = _declared_folder(section["field"][0], root, repo)
            if not declared_one:
                default, declared_one = base, True
        for number, _ in section["commands"]:
            by_line[number] = base
    return default, by_line


def _section_paths(commands: list) -> list:
    """``(line, token, c_dir)`` for each relative path in a section's command
    lines. ``c_dir`` is the ``git -C`` directory of the command that holds the
    token, or None."""
    found, seen = [], set()
    for number, text in commands:
        if text.startswith("#"):
            continue
        for token, c_dir in _paths_with_git_dir(_COMMENT_RE.sub("", text)):
            if (number, token, c_dir) not in seen:
                seen.add((number, token, c_dir))
                found.append((number, token, c_dir))
    return found


def _declared_base_findings(path, rel, root, repo, field, tokens) -> list:
    declared, field_line = field
    base = _declared_folder(declared, root, repo)
    if base is None:
        return [_finding(
            check=34, severity=SEVERITY_UNCERTAIN, file=rel, line=field_line, command=declared,
            message=(
                f"The Verification Commands block declares the working directory {declared!r}, "
                "which does not resolve to a folder, so its gates run from the plan root and "
                "its paths were not checked"
            ),
        )]
    findings = []
    for number, token, c_dir in tokens:
        start = base / c_dir if c_dir else base
        if _resolves_from(start, token):
            continue
        elsewhere = [
            _rel(other, root) or "."
            for other in (path.parent, root)
            if (other / c_dir if c_dir else other) != start
            and _resolves_from(other / c_dir if c_dir else other, token)
        ]
        hint = f" It resolves from {elsewhere[0]!r} instead." if elsewhere else ""
        origin = (
            f"{c_dir!r} (git -C, under the declared working directory {declared!r})"
            if c_dir else f"the declared working directory {declared!r}"
        )
        findings.append(_finding(
            check=34, severity=SEVERITY_WARNING, file=rel, line=number, command=token,
            message=(
                f"The path {token!r} does not resolve from {origin}, so this command fails "
                f"on every run.{hint} Write the path from the declared base, or change the "
                "declared base"
            ),
        ))
    return findings


def _mixed_base_findings(path, rel, root, repo, tokens) -> list:
    # A path after ``git -C <dir>`` names its own base, so it takes no part in
    # the one-directory test of a block that declares none.
    tokens = [(number, token) for number, token, c_dir in tokens if c_dir is None]
    repo_side = [
        token for _, token in tokens
        if not _SESSION_RELATIVE_RE.match(token)
        and _resolves(repo, token) and not _resolves(path.parent, token)
    ]
    if not repo_side:
        return []
    findings = []
    for number, token in tokens:
        if not _SESSION_RELATIVE_RE.match(token) or _resolves_from(repo, token):
            continue
        elsewhere = [
            _rel(other, root) or "."
            for other in (path.parent, root)
            if other != repo and _resolves_from(other, token)
        ]
        hint = f" It resolves from {elsewhere[0]!r}." if elsewhere else ""
        findings.append(_finding(
            check=34, severity=SEVERITY_WARNING, file=rel, line=number, command=token,
            message=(
                f"This block mixes the repo-root path {repo_side[0]!r} with the session-relative "
                f"path {token!r} and declares no working directory, so no one directory "
                f"satisfies both.{hint} Add a **Working directory:** line (`.` is the default) "
                "and write every path from it"
            ),
        ))
    return findings


def _check34_verification_path_outside_working_directory(context) -> list:
    """Check 34 -- a path in a task file's Verification Commands block does
    not resolve from the block's working directory (gate-command-semantics.md
    §10.8 trap 4). The command lines are the fenced lines of the section, and
    prose is not read. With a ``**Working directory:**`` line the base is that
    directory (``.`` is the repo root: the nearest ancestor holding ``.git``),
    and each relative path token must resolve from it. A ``..`` path must
    exist today, which catches ``../../X`` written for ``../../../X``; any
    other path may be created later when its first segment exists. A path
    after ``git -C <dir>`` resolves from ``<dir>`` under that base, and a
    ``git -C`` directory that holds a placeholder is skipped. WARNING;
    UNCERTAIN when the declared base itself does not resolve. With no line, a
    block is flagged when a token resolves only from the repo root and a bare
    ``Outputs/`` or ``../`` token does not: no one directory satisfies both.
    A no-line block that keeps to one base stays silent. WARNING.
    """
    root = Path(context.plan_root)
    findings = []
    for path in context.markdown_files():
        if not _is_task_file(path):
            continue
        rel = _rel(path, root)
        repo = _repo_root(path)
        for section in _verification_sections(_lines(path)):
            tokens = _section_paths(section["commands"])
            if section["field"]:
                findings.extend(_declared_base_findings(path, rel, root, repo, section["field"], tokens))
            elif repo is not None:
                findings.extend(_mixed_base_findings(path, rel, root, repo, tokens))
    return findings


# ---------------------------------------------------------------------------
# A Verification Commands battery of only change-shaped gates (Check 82)
# ---------------------------------------------------------------------------

_SETUP_GIT_SUBCOMMANDS = frozenset({"add", "rev-parse", "cat-file", "status", "log"})
_DIFF_GIT_SUBCOMMANDS = frozenset({"diff-tree", "diff-index", "diff-files", "whatchanged"})
_PATCH_LOG_OPTIONS = frozenset({
    "-p", "-u", "--patch", "--stat", "--numstat", "--shortstat", "--name-only", "--name-status",
})
_CONTINUED_RE = re.compile(r"(?:\||&&)$")
_PLACEHOLDER_LINE_RE = re.compile(r"^(?:\{[A-Za-z_][\w-]*\}|<!--)")
_CHANGE, _NEUTRAL, _STATE = "change", "neutral", "state"


def _gate_lines(commands: list) -> list:
    """``(line, text)`` for each gate of a section's fenced lines. A line that
    ends in a continuation backslash, or in ``|``, ``||`` or ``&&`` once its
    comment is cut, is joined to the next, and the gate keeps the number of
    its first line."""
    gates, pending = [], None
    for number, text in commands:
        pending = (number, text) if pending is None else (pending[0], f"{pending[1]} {text}")
        body = _COMMENT_RE.sub("", pending[1]).rstrip()
        if body.endswith("\\"):
            pending = (pending[0], body[:-1].rstrip())
            continue
        if _CONTINUED_RE.search(body):
            pending = (pending[0], body)
            continue
        gates.append(pending)
        pending = None
    if pending is not None:
        gates.append(pending)
    return gates


def _from_git(stage):
    """The stage from its first ``git`` token on, or None. A ``VAR=value``
    prefix, ``xargs``, a loop's ``do`` or a subshell's ``(`` before git is
    skipped this way."""
    for index, token in enumerate(stage):
        if token in ("git", "(git"):
            return ["git", *stage[index + 1:]]
    return None


def _reads_a_diff(stage) -> bool:
    """True when the stage runs git so that it prints a diff: ``git diff``
    other than ``--no-index`` (a two-file comparison reads two surfaces as
    they stand), the ``diff-*`` plumbing, ``git show`` of a commit rather than
    of a ``<rev>:<path>`` blob (and without ``-s``), and ``git log`` with a
    patch, stat or name option."""
    git = _from_git(stage)
    if git is None:
        return False
    _, at = _git_subcommand(git)
    if at is None:
        return False
    subcommand, rest = git[at], git[at + 1:]
    head = rest[:rest.index("--")] if "--" in rest else rest
    if subcommand == "diff":
        return "--no-index" not in head
    if subcommand in _DIFF_GIT_SUBCOMMANDS:
        return True
    if subcommand == "show":
        if "-s" in head or "--no-patch" in head:
            return False
        operands = [token for token in head if not token.startswith("-")]
        return not operands or not all(":" in token for token in operands)
    if subcommand == "log":
        return any(token.split("=")[0] in _PATCH_LOG_OPTIONS for token in head)
    if subcommand == "stash":
        return bool(rest) and rest[0] == "show"
    return subcommand in ("range-diff", "format-patch")


# A command whose only effect on a battery is setup or display.
_NEUTRAL_COMMANDS = frozenset({
    "echo", "printf", "cd", "pushd", "popd", "export", "set", "unset", "local", "readonly", "true", ":",
})
_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_]\w*=")
# A result line in a command fence: "Expected: empty", "Result: 0".
_RESULT_LINE_RE = re.compile(r"^[A-Za-z][\w ()-]*:(?:\s|$)")
# Text a shell runs as a command inside a line: $(...), `...` and a -c string.
_EMBEDDED_COMMAND_RES = (
    (re.compile(r"\$\(([^()]*(?:\([^()]*\)[^()]*)*)\)"), 1),
    (re.compile(r"`([^`]+)`"), 1),
    (re.compile(r"\b(?:bash|sh|zsh|dash)\s+-\w*c\s+(['\"])(.+?)\1"), 2),
)


def _embedded_commands(text: str) -> list:
    """The command text a shell runs inside the line: each ``$(...)`` and
    backtick substitution, and the string of a ``bash -c``."""
    return [
        match.group(group)
        for pattern, group in _EMBEDDED_COMMAND_RES
        for match in pattern.finditer(text)
    ]


def _command_words(stage):
    """The stage's command and its arguments, with leading ``NAME=value``
    words dropped. None when the stage only assigns, including an assignment
    whose value opens a command substitution that the tokeniser split."""
    words = list(stage)
    if words and words[0] in ("export", "local", "readonly") and len(words) > 1 and _ASSIGNMENT_RE.match(words[1]):
        return None
    while words and _ASSIGNMENT_RE.match(words[0]):
        value = words[0].split("=", 1)[1]
        if value.startswith(("$(", "`", '"$(', "'$(")):
            return None
        words = words[1:]
    return words or None


def _gate_shape(text: str) -> str:
    """The shape of one gate. Change-shaped when any pipeline stage prints a
    diff (``_reads_a_diff``), whatever reads its output, or when a command
    the line runs inside a substitution or a ``bash -c`` string does.
    Neutral when the line is blank, a ``#`` comment, a ``{placeholder}`` or
    ``<!--`` line, a result line such as ``Expected: empty``, or when each
    pipeline only assigns a variable, runs ``echo``, ``cd``, ``export`` or
    ``set``, or runs git ``add``, ``rev-parse``, ``cat-file``, ``status`` or
    ``log`` setup, with or without a ``NAME=value`` prefix. State-detecting
    otherwise: a native ``Grep`` row, a ``test -f``, a test run, a
    whole-file count, a ``<rev>:<path>`` blob read. A line that does not
    tokenise is change-shaped when it names git and then diff."""
    if not text or text.startswith("#") or _PLACEHOLDER_LINE_RE.match(text):
        return _NEUTRAL
    text = _COMMENT_RE.sub("", text).strip()
    if any(_gate_shape(inner.strip()) == _CHANGE for inner in _embedded_commands(text)):
        return _CHANGE
    if _RESULT_LINE_RE.match(text):
        return _NEUTRAL
    tokens = _tokens(text)
    if tokens is None:
        return _CHANGE if _DIFF_LINE_RE.search(text) else _STATE
    pipelines = _pipelines(tokens)
    if any(_reads_a_diff(stage) for stages in pipelines for stage in stages):
        return _CHANGE
    for stages in pipelines:
        first = _command_words(stages[0])
        if first is None or first[0] in _NEUTRAL_COMMANDS:
            continue
        if first[0] == "(git":
            first = ["git", *first[1:]]
        _, at = _git_subcommand(first)
        if at is None or first[at] not in _SETUP_GIT_SUBCOMMANDS:
            return _STATE
    return _NEUTRAL


def _check82_change_shaped_battery_without_state_gate(context) -> list:
    """Check 82 -- every gate in a task file's Verification Commands reads a
    diff, and the section names no state-detecting gate
    (gate-change-vs-state-detecting.md section 11). A change-shaped battery
    proves the change was clean and says nothing about the file as it
    stands, so a defect older than the diff passes it. The gates are the
    fenced lines of the task's Verification Commands sections, read by
    ``_verification_sections`` as Check 34 reads them, less the fences of
    expected output and of WRONG/CORRECT exemplars, with a continued line
    joined to the next (``_gate_lines``). Each gate is change-shaped, neutral
    or state-detecting (``_gate_shape``). The check fires once per task file
    that holds at least one change-shaped gate and no state-detecting one,
    at the first change-shaped gate. A line outside a fence in the same
    section that holds the words ``no state property is at risk`` is the
    waiver the reference names, and it silences the check. A native
    ``Grep``, ``Glob`` or ``Read`` row in a table cell or in a fence of
    another language is a state-detecting gate too (``state_rows``). Gates
    in other sections, such as Success Criteria, are not read. ERROR.
    """
    root = Path(context.plan_root)
    findings = []
    for path in context.markdown_files():
        if not _is_task_file(path):
            continue
        sections = _verification_sections(_lines(path))
        if not sections or any(section["waived"] or section["state_rows"] for section in sections):
            continue
        shapes = [
            (number, text, _gate_shape(text))
            for section in sections
            for number, text in _gate_lines(
                [line for line in section["commands"] if line[0] not in section["output_lines"]]
            )
        ]
        if any(shape == _STATE for _, _, shape in shapes):
            continue
        changed = [(number, text) for number, text, shape in shapes if shape == _CHANGE]
        if not changed:
            continue
        number, text = changed[0]
        findings.append(_finding(
            check=82, severity=SEVERITY_ERROR, file=_rel(path, root), line=number, command=text,
            message=(
                "Every gate in this task's Verification Commands reads a git diff, so the "
                "battery proves the change was clean and says nothing about the file as it "
                "stands: a defect older than the diff passes it "
                "(references/gate-change-vs-state-detecting.md section 11). Add one "
                "state-detecting gate, such as a Grep count over the file, or write a line "
                "in the section that says no state property is at risk, and why"
            ),
        ))
    return findings


# ---------------------------------------------------------------------------
# A plan-level id a task names with no definition it can read (Check 56)
# ---------------------------------------------------------------------------

_MASTER_PLAN_NAME_RE = re.compile(r"Master-Plan\.md$")
# A file that can define a plan-level id: a Master Plan, a design file
# (`-Design`, `-Design-Document`, `-Design-Spec`, `-Design-Reference`), or one
# of its `-Part-N-{Topic}` files. Any other `-Design-` suffix, such as a review
# or findings log, records ids rather than defining them.
_DEFINING_FILE_NAME_RE = re.compile(
    r"(?:Master-Plan|-Design(?:-(?:Document|Spec|Reference))?(?:-Part-\d+-[^/\\]+)?)\.md$"
)
_PLAN_ID_RE = re.compile(r"^[A-Z]{1,2}\d+$")
_PLAN_ID_MENTION_RE = re.compile(r"(?<![\w.-])([A-Z]{1,2}\d+)(?![\w-]|\.\w)")
_REQUIRED_CONTEXT_HEADING_RE = re.compile(r"^##\s+Required Context\b", re.IGNORECASE)
_ID_TABLE_HEADERS = frozenset({"id", "#"})
# A markdown link target, without its ``#fragment``.
_LINK_TARGET_RE = re.compile(r"\]\(([^)#\s]+)")


def _outside_fences(lines: list):
    """``(line number, text)`` for each line outside a fenced block. A fence closes
    only on a bare marker of its own character, at least as long as the opener."""
    fence = None
    for number, raw in enumerate(lines, 1):
        stripped = _unquote(raw).strip()
        marker = _FENCE_RE.match(stripped)
        if marker:
            token = marker.group(1)
            if fence is None:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence) and stripped == token:
                fence = None
            continue
        if fence is None:
            yield number, stripped


def _master_plan_ids(lines: list) -> set:
    """The ids a Master Plan or a plan design file defines: the first cell of each
    row, when it reads ``^[A-Z]{1,2}\\d+$``, in a table whose header's first cell is
    ``ID`` or ``#``."""
    defined, in_id_table, previous_was_row = set(), False, False
    for _number, text in _outside_fences(lines):
        if not text.startswith("|"):
            previous_was_row = False
            continue
        cells = _cells(text)
        first = cells[0].strip("*_` ") if cells else ""
        if not previous_was_row:
            in_id_table = first.lower() in _ID_TABLE_HEADERS
        elif in_id_table and _PLAN_ID_RE.match(first):
            defined.add(first)
        previous_was_row = True
    return defined


def _defining_files(path: Path, root: Path, known: dict) -> list:
    """Every file that can define a plan-level id (``_DEFINING_FILE_NAME_RE``: a
    Master Plan, a design file or a design part file) in each folder from the
    folder of ``path`` up to ``root``,
    as ``(path, ids)`` pairs, nearest folder first and by name within a folder. A
    task file whose name matches, such as ``...-API-Design.md``, is not a defining
    file. ``known`` caches each folder."""
    found = []
    for folder in [path.parent, *path.parent.parents]:
        if folder not in known:
            try:
                names = sorted(
                    item for item in folder.iterdir()
                    if item.is_file() and _DEFINING_FILE_NAME_RE.search(item.name)
                    and not _is_task_file(item)
                )
            except OSError:
                names = []
            known[folder] = [(name, _master_plan_ids(_lines(name))) for name in names]
        found.extend(known[folder])
        if folder == root:
            break
    return found


def _required_context_names(lines: list, name: str) -> bool:
    """True when the task's Required Context section names the file ``name``."""
    inside = False
    for raw in lines:
        if _H2_RE.match(raw):
            inside = bool(_REQUIRED_CONTEXT_HEADING_RE.match(raw))
        elif inside and name in raw:
            return True
    return False


def _defines_id(lines: list, ident: str) -> bool:
    """True when the task file itself defines ``ident``: a table row whose first cell
    is the id, or a line where the id is followed by ``:`` or a dash."""
    spelled = re.compile(rf"(?<![\w.-]){ident}\s*(?::|[—–]|-(?=\s))")
    for _number, text in _outside_fences(lines):
        if text.startswith("|"):
            cells = _cells(text)
            if cells and cells[0].strip("*_` ") == ident:
                return True
        elif spelled.search(text):
            return True
    return False


def _listed_markdown_files(lines: list, task: Path, root: Path, project_root: Path) -> list:
    """The ``.md`` files the task's ``## Required Context`` section lists. It reads
    each code span, link target and table cell of the section."""
    from token_saver_scan import resolve_context_path

    found, inside = [], False
    for raw in lines:
        if _H2_RE.match(raw):
            inside = bool(_REQUIRED_CONTEXT_HEADING_RE.match(raw))
            continue
        if not inside:
            continue
        cells = _cells(raw.strip()) if raw.strip().startswith("|") else []
        for candidate in [*_INLINE_CODE_RE.findall(raw), *_LINK_TARGET_RE.findall(raw), *cells]:
            if ".md" not in candidate.lower():
                continue
            path = resolve_context_path(candidate, task, root, project_root)
            if path is not None and path.suffix.lower() == ".md" and path not in found:
                found.append(path)
    return found


def _check56_plan_level_id_without_definition(context) -> list:
    """Check 56 -- a task file names a plan-level id (a hypothesis ``H4``, a decision
    ``D2`` or a premise ``PR7``) that only a Master Plan or a plan design file defines
    (task-content-fidelity.md §9.A.19, Reviewer Check 136). A runner under a DELEGATED
    context boundary cannot read those files, so it must guess what the id means.
    Input: the task files under ``plan_root`` and every ``*Master-Plan.md``,
    ``*-Design.md``, ``*-Design-Document.md``, ``*-Design-Spec.md`` and
    ``*-Design-Reference.md``, or a ``-Part-N-`` file of one, in each folder from
    the task's folder up to ``plan_root``. A defining file's ids are the first cells matching
    ``^[A-Z]{1,2}\\d+$`` in tables whose header's first cell is ``ID`` or ``#``.
    It also reads every ``.md`` file that the task's ``## Required Context``
    section lists, whatever its name. For each task file, an id is flagged when it
    is named as a whole word outside fenced blocks, the section names none of the
    files that define it, and neither the task nor a listed file defines the id (a
    table row whose first cell is the id, or a line where the id is followed by
    ``:`` or a dash). The message names the nearest defining file. One finding per
    task and id, at the first mention. WARNING, because the name may be a
    coincidence, such as an ``H2`` that means a heading. Silent when no defining
    file is found. It reads a listed file whole, also when the row cites one span
    of it. It cannot see an id a plan file defines only in prose, an id table whose
    header's first cell is neither ``ID`` nor ``#``, a ``Required Context:`` line
    outside a ``## Required Context`` section, or a listed path that does not
    resolve to a file.
    """
    root = Path(context.plan_root)
    plan_root = root.resolve()
    project_root = _project_root(plan_root) or plan_root
    known: dict = {}
    read: dict = {}
    findings = []
    for path in context.markdown_files():
        if not _is_task_file(path):
            continue
        owners: dict = {}
        for defining, ids in _defining_files(path, root, known):
            for ident in ids:
                owners.setdefault(ident, []).append(defining)
        if not owners:
            continue
        lines = _lines(path)
        rel = _rel(path, root)
        reported = set()
        listed = None
        for number, text in _outside_fences(lines):
            for match in _PLAN_ID_MENTION_RE.finditer(text):
                ident = match.group(1)
                if ident not in owners or ident in reported:
                    continue
                reported.add(ident)
                if any(_required_context_names(lines, owner.name) for owner in owners[ident]):
                    continue
                if _defines_id(lines, ident):
                    continue
                if listed is None:
                    listed = _listed_markdown_files(lines, path.resolve(), plan_root, project_root)
                    for item in listed:
                        if item not in read:
                            read[item] = _lines(item)
                if any(_defines_id(read[item], ident) for item in listed):
                    continue
                findings.append(_finding(
                    check=56, severity=SEVERITY_WARNING, file=rel, line=number, command=text,
                    message=(
                        f"This task names the plan-level id {ident}, which {owners[ident][0].name} "
                        "defines, and the task neither defines it nor lists a file that defines it in "
                        "Required Context. A runner under a DELEGATED context boundary cannot read the "
                        "Master Plan or a plan design file, so it must guess the meaning. Inline the "
                        "id's definition row in the task, or add a measured Required Context row for "
                        "the section of the Master Plan or design file that defines it "
                        "(task-content-fidelity.md §9.A.19, Reviewer Check 136)"
                    ),
                ))
    return findings


# ---------------------------------------------------------------------------
# A requirement surface that no owning task's Output line writes (Check 75)
# ---------------------------------------------------------------------------

_TRACE_HEADER = ("req", "requirement", "surface", "owning task", "file")
_FLAG_TOKEN_RE = re.compile(r"(?<![\w-])--[A-Za-z][\w-]*")


def _trace_tables(lines: list):
    """Requirement traceability tables of one Master Plan: ``(line, cells)`` for each
    data row of a table whose header cells equal ``_TRACE_HEADER``, compared in
    lower case."""
    in_table, previous_was_row = False, False
    for number, text in _outside_fences(lines):
        if not text.startswith("|"):
            previous_was_row = False
            in_table = False
            continue
        cells = _cells(text)
        if not previous_was_row:
            in_table = tuple(cell.strip("*_` ").lower() for cell in cells) == _TRACE_HEADER
        elif in_table and not _TABLE_SEPARATOR_RE.match(text):
            yield number, cells
        previous_was_row = True


_SURFACE_SPAN_RE = re.compile(r"[A-Za-z_./-][\w./:-]*")


def _requirement_tokens(text: str) -> list:
    """The command, flag and path tokens of a Requirement cell, once each: the
    backticked spans that are one word starting with a letter, ``_``, ``.``, ``/``
    or ``-``, and the ``--flag`` words. A span with a space or a leading digit, such
    as ``exit 0``, is a value and not a surface."""
    tokens = [span.strip() for span in _INLINE_CODE_RE.findall(text)]
    tokens = [token for token in tokens if _SURFACE_SPAN_RE.fullmatch(token)]
    tokens.extend(_FLAG_TOKEN_RE.findall(text))
    return list(dict.fromkeys(tokens))


def _names_token(text: str, token: str) -> bool:
    """True when ``token`` stands in ``text`` as a whole word: no word character or
    hyphen sits directly before or after it, so ``run`` is not in ``--dry-run``."""
    return re.search(rf"(?<![\w-]){re.escape(token)}(?![\w-])", text) is not None


def _check75_requirement_surface_without_owner(context) -> list:
    """Check 75 -- a Master Plan requirement names a surface that no owning task's
    ``**Output:**`` line writes (exit-criteria-fidelity-Part-2-DecisionLeavesCriteriaStale.md
    §16.20, Reviewer Check 142). A requirement that names a command can map to a task
    whose Output never holds the file that implements it, and no other check notices.
    Input: each ``*-Master-Plan.md`` under ``plan_root`` and the task files in its
    folder. The check reads the table whose header cells are ``Req``, ``Requirement``,
    ``Surface``, ``Owning Task`` and ``File``; a row with an empty Req cell continues
    the Req above it. ERROR when a row's File is not on the Output line of its owning
    task (equal to an Output path, or under an Output directory), when no task file
    name holds the owner as a whole id, or when the Owning Task or File cell of a row
    with a Surface is empty. WARNING when a command, flag or path token in a
    Requirement cell (a one-word code span or a ``--flag`` word) is named as a whole
    word by no Surface cell of the same Req. A Master Plan with no such table gets no
    finding. It reads the Output line through ``_output_paths``, so an Output path
    written without a code span, or with a placeholder or glob character, is invisible
    to it, and it matches the owner by the name of the task file.
    """
    root = Path(context.plan_root)
    files = list(context.markdown_files())
    findings = []
    for master in files:
        if not _MASTER_PLAN_NAME_RE.search(master.name):
            continue
        rows = list(_trace_tables(_lines(master)))
        if not rows:
            continue
        rel = _rel(master, root)
        tasks = [
            (path, _output_paths(_lines(path)))
            for path in files
            if _is_task_file(path) and master.parent in path.parents
        ]
        groups: dict = {}
        current = ""
        for number, cells in rows:
            cells = (cells + [""] * 5)[:5]
            req, requirement, surface, owner, declared = (cell.strip() for cell in cells)
            current = req or current
            group = groups.setdefault(current, {"line": number, "requirement": [], "surface": []})
            group["requirement"].append(requirement)
            group["surface"].append(surface)
            owner_name = owner.strip("`")
            declared_path = _norm(declared.strip("`"))
            if not (surface or owner_name or declared_path):
                continue
            if not owner_name or not declared_path:
                missing = "Owning Task" if not owner_name else "File"
                findings.append(_finding(
                    check=75, severity=SEVERITY_ERROR, file=rel, line=number, command=surface,
                    message=(
                        f"Requirement {current} maps the surface {surface!r} with an empty {missing} cell, "
                        "so no task is shown to write it. Name the owning task and the file it writes "
                        "(exit-criteria-fidelity-Part-2-DecisionLeavesCriteriaStale.md §16.20)"
                    ),
                ))
                continue
            owner_re = re.compile(rf"(?<![\w-]){re.escape(owner_name)}(?![\w])")
            owned = [(path, outputs) for path, outputs in tasks if owner_re.search(path.name)]
            if not owned:
                findings.append(_finding(
                    check=75, severity=SEVERITY_ERROR, file=rel, line=number, command=declared,
                    message=(
                        f"Requirement {current} names the file {declared_path!r} with owning task "
                        f"{owner_name!r}, and no task file under {master.parent.name!r} has that name in "
                        "its file name. No task owns the surface, so nothing writes it "
                        "(exit-criteria-fidelity-Part-2-DecisionLeavesCriteriaStale.md §16.20)"
                    ),
                ))
                continue
            if not any(
                declared_path == out.rstrip("/") or declared_path.startswith(out.rstrip("/") + "/")
                for _path, outputs in owned
                for out in outputs
            ):
                findings.append(_finding(
                    check=75, severity=SEVERITY_ERROR, file=rel, line=number, command=declared,
                    message=(
                        f"Requirement {current} names the file {declared_path!r}, and the Output line of "
                        f"the owning task {owner_name!r} does not hold it. The task that owns the "
                        "surface never writes its file. Add the file to that task's Output line, or "
                        "name the task that writes it "
                        "(exit-criteria-fidelity-Part-2-DecisionLeavesCriteriaStale.md §16.20)"
                    ),
                ))
        for req, group in groups.items():
            named = " ".join(group["surface"])
            for token in _requirement_tokens(" ".join(group["requirement"])):
                if not _names_token(named, token):
                    findings.append(_finding(
                        check=75, severity=SEVERITY_WARNING, file=rel, line=group["line"], command=token,
                        message=(
                            f"Requirement {req} names {token!r}, and no Surface cell of that requirement "
                            "names it. Add a row that maps the token to a file an owning task writes, or "
                            "reword the requirement "
                            "(exit-criteria-fidelity-Part-2-DecisionLeavesCriteriaStale.md §16.20)"
                        ),
                    ))
    return findings


# ---------------------------------------------------------------------------
# A lesson survivor of a cut task outside Required Context (Check 84)
# ---------------------------------------------------------------------------

_CUT_TASK_NAME_RE = re.compile(r"Compress|Collapse|Dedupe")
_EI_PATH_RE = re.compile(r"[\w./~-]*-Execution-Input[\w.-]*\.md")
# "§N" or "§N.M", and the template's word form "Section N" or "Section N.M".
_SECTION_REF_RE = re.compile(r"(?:§\s*|\bSection\s+)(\d+)(?:\.(\d+))?")
_SECTION_HEADING_RE = re.compile(r"^##\s+Section\s+(\d+)\s*:")
_SUBSECTION_HEADING_RE = re.compile(r"^###\s+(\d+)\.(\d+)(?![\d])")
_LEVEL_RE = re.compile(r"^(#{1,6})\s")
# A lesson id as a whole word: a hyphen may follow it, as in a lesson file name.
_LESSON_ID_RE = re.compile(r"(?<![\w-])LL-[A-Z0-9]+(?!\w)")
_GREP_ONLY_RE = re.compile(r"\bgrep[ -]only\b", re.IGNORECASE)
_PATH_SPLIT_RE = re.compile(r"[\s`|()\[\],;]+")


def _required_context_lines(lines: list):
    """``(line number, text)`` for each line of the task's ``## Required Context``
    section, outside fenced blocks."""
    inside = False
    for number, text in _outside_fences(lines):
        if _H2_RE.match(text):
            inside = bool(_REQUIRED_CONTEXT_HEADING_RE.match(text))
        elif inside and text:
            yield number, text


def _ei_reference(text: str):
    """The Execution Input path a Required Context line names, and the text its
    section numbers are read from: the table cell that holds the path, or the
    whole line when the line is not a table row. ``None`` when the line names no
    Execution Input."""
    if text.startswith("|"):
        for cell in _cells(text):
            match = _EI_PATH_RE.search(cell)
            if match:
                return match.group(0), cell
        return None
    match = _EI_PATH_RE.search(text)
    return (match.group(0), text) if match else None


def _resolve_ei(token: str, task: Path, root: Path, files: list):
    """The Execution Input file a path token names: the token read from the task's
    folder, then from ``root``, then the one markdown file with that name whose
    folder is nearest above the task. ``None`` when nothing matches."""
    for base in (task.parent, root):
        candidate = (base / token).resolve()
        if candidate.is_file():
            return candidate
    name = Path(token).name
    for folder in [task.parent, *task.parent.parents]:
        for path in files:
            if path.name == name and path.parent == folder:
                return path
        if folder == root:
            break
    return None


def _ei_sections(lines: list, refs: list) -> list:
    """``(line, text)`` pairs of the parts of an Execution Input that ``refs`` names,
    outside fenced blocks. A ``(N, None)`` ref reads the ``## Section N:`` block, a
    ``(N, M)`` ref reads the ``### N.M`` block, and an empty list reads the whole file."""
    body = list(_outside_fences(lines))
    if not refs:
        return body
    picked = []
    for section, sub in refs:
        level, inside = 0, False
        for number, text in body:
            heading = _LEVEL_RE.match(text)
            if heading:
                depth = len(heading.group(1))
                if inside and depth <= level:
                    inside = False
                if not inside:
                    if sub is None:
                        match = _SECTION_HEADING_RE.match(text)
                        inside = bool(match) and match.group(1) == section
                    else:
                        match = _SUBSECTION_HEADING_RE.match(text)
                        inside = bool(match) and match.groups() == (section, sub)
                    if inside:
                        level = depth
                        continue
            if inside:
                picked.append((number, text))
    return picked


def _path_tokens(text: str) -> list:
    """The words of ``text`` that read as a path: a word with a ``/`` or ending ``.md``."""
    words = (word.strip(".:'\"") for word in _PATH_SPLIT_RE.split(text))
    return [word for word in words if "/" in word or word.endswith(".md")]


def _file_names(text: str) -> set:
    """The file names of the path tokens in ``text``, without the folders."""
    return {Path(token).name for token in _path_tokens(text)}


def _row_subject(text: str) -> set:
    """The file names a line is about. For a table row, those of its first cell
    that holds a path token, such as the File column of a disposition table, so a
    later cell that names a sibling or a checker does not change the subject. For
    any other line, every file it names. Empty for a line that names no file."""
    if not text.startswith("|"):
        return _file_names(text)
    for cell in _cells(text):
        names = _file_names(cell)
        if names:
            return names
    return set()


def _own_rows(picked: list, own: set) -> list:
    """The lines of ``picked`` that map this task's own files. A shared table or
    list, such as a sprint's disposition table, gives one line per file; a line
    whose subject is a file the task's Required Context does not list belongs to
    another task and is dropped. A line that names no file is kept. When no line's
    subject is a file the task lists, every line is kept."""
    subjects = [(number, text, _row_subject(text)) for number, text in picked]
    if not any(subject & own for _number, _text, subject in subjects):
        return picked
    return [(number, text) for number, text, subject in subjects if not subject or subject & own]


def _lesson_rows(rc_lines: list, ident: str) -> list:
    """The Required Context lines that hold ``ident`` inside a path token."""
    pattern = re.compile(rf"(?<![A-Za-z0-9]){re.escape(ident)}(?![A-Za-z0-9])")
    return [text for _number, text in rc_lines if any(pattern.search(token) for token in _path_tokens(text))]


def _check84_cut_survivor_outside_required_context(context) -> list:
    """Check 84 -- a compress, collapse or dedupe task's Execution Input maps a claim
    to a lesson that survives the cut, and the task's Required Context does not list
    that lesson as a scoped read (task-content-fidelity-Part-2-DerivedFigures.md
    §9.A.23). A cut task cuts a claim only where a named survivor holds it, and a
    runner that cannot read the survivor cannot cite the line that holds it.
    Input: each task file under ``plan_root`` whose name holds ``Compress``,
    ``Collapse`` or ``Dedupe`` (case-sensitive). For each line of its
    ``## Required Context`` section that names a ``-Execution-Input`` file, the check
    reads that file: ``§N`` or ``Section N`` in the cell that holds the path reads the
    ``## Section N:`` block, ``§N.M`` or ``Section N.M`` reads the ``### N.M`` block,
    and a cell with no section reads the whole file. A shared table or list gives one line per file:
    a line whose subject (a table row's first cell that names a file, or every file
    another line names) is a file the task's Required Context does not list belongs
    to another task and is skipped, unless no line's subject is a listed file. It
    takes every lesson id (``LL-{NNN}``: ``LL-`` followed by capitals or digits, as a
    whole word) outside fenced blocks in what it kept. WARNING when no Required
    Context line holds the id inside a path token (a word with a ``/`` or ending
    ``.md``), and WARNING when the lines that do hold it never say ``Grep only`` (any
    case, hyphen or space). One finding per task and id, at the first Execution Input
    row that maps it. WARNING, not ERROR, because the id may name no survivor of this
    task's cut, and the plan review sorts that. It cannot see a survivor with no
    lesson id shape, such as a sibling reference or a decision record; an Execution
    Input outside ``plan_root`` or not listed in Required Context; ``Grep only``
    beyond the word itself; or whether the runner cites the survivor line. It
    over-reports the ids of a line about a file the task lists for another reason,
    such as a merge sibling, and the ids a shared line maps when no line names the
    task's own file.
    """
    root = Path(context.plan_root)
    files = list(context.markdown_files())
    findings = []
    for path in files:
        if not _CUT_TASK_NAME_RE.search(path.name) or not _is_task_file(path):
            continue
        rc_lines = list(_required_context_lines(_lines(path)))
        own = set().union(*(_file_names(text) for _number, text in rc_lines)) if rc_lines else set()
        rel = _rel(path, root)
        reported = set()
        for number, text in rc_lines:
            reference = _ei_reference(text)
            if reference is None:
                continue
            token, cell = reference
            ei = _resolve_ei(token, path, root, files)
            if ei is None:
                continue
            refs = [(match.group(1), match.group(2)) for match in _SECTION_REF_RE.finditer(cell)]
            for _line, part in _own_rows(_ei_sections(_lines(ei), refs), own - {ei.name}):
                for ident in _LESSON_ID_RE.findall(part):
                    if ident in reported:
                        continue
                    reported.add(ident)
                    rows = _lesson_rows(rc_lines, ident)
                    if not rows:
                        problem = (
                            f"no Required Context row names the lesson {ident}, which "
                            f"{ei.name} maps as a survivor of the cut"
                        )
                    elif not any(_GREP_ONLY_RE.search(row) for row in rows):
                        problem = (
                            f"the Required Context row that names the lesson {ident}, which "
                            f"{ei.name} maps as a survivor of the cut, does not say Grep only"
                        )
                    else:
                        continue
                    findings.append(_finding(
                        check=84, severity=SEVERITY_WARNING, file=rel, line=number, command=text,
                        message=(
                            f"This cut task reads {ei.name}, and {problem}. A runner cuts a claim "
                            "only where a named survivor holds it, and it cannot cite a survivor it "
                            "may not read. Add a Required Context row whose path names the lesson "
                            "file, marked Grep only, to cite the survivor line for a cut "
                            "(task-content-fidelity-Part-2-DerivedFigures.md §9.A.23)"
                        ),
                    ))
    return findings


CHECKS = [
    _check26_anchor_branch_count,
    _check27_anchor_path_outside_declared_cwd,
    _check28_count_over_sibling_output,
    _check29_sprint_base_not_pinned,
    _check34_verification_path_outside_working_directory,
    _check55_count_expect_exceeds_pathspecs,
    _check56_plan_level_id_without_definition,
    _check75_requirement_surface_without_owner,
    _check82_change_shaped_battery_without_state_gate,
    _check84_cut_survivor_outside_required_context,
]
