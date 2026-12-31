#!/usr/bin/env python3
"""The four rules on a task that edits a file in another repository.

``lint_task_file_structure.py`` calls them on each task file. Its docstring says what each rule asks, and
``references/verify-cross-repo-fix-discipline.md`` §7 says why.

``cross-repo-binding-source`` and ``cross-repo-step1-read`` ask for a label and a sentence that make the
runner read the whole file. So they report a target only when no row names the whole file:

* A row names the whole file when its File cell holds the bare path. A line range, a section, an anchor or
  other text behind the path makes it a part. In a cell with several files each one is judged alone. A file
  with a whole row and a part row counts as whole.
* In a session with a fields copy the build writes the label and the sentence, so both rules ask for them on
  every target. A copy that cannot be read counts as a copy, and one of version 1 does not.

Functions:

* ``fields_of(name)``: ``(version 2, data)`` for the session of a task file. ``data`` is the parsed fields copy,
  or None where no copy stands or nobody can read it.
* ``whole_files(items)``: the paths that the File cells of Required Context name as whole files.

What it cannot see: a table whose header names no File column, a path with a space, and a sentence behind a
part row that asks for the whole file.
"""

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__
from file_checks import exists
from markdown_parser import split_row_cells_code_aware

RULE_CROSS_REPO_BINDING = "cross-repo-binding-source"
RULE_CROSS_REPO_STEP_ONE = "cross-repo-step1-read"
RULE_CROSS_REPO_PARSER = "cross-repo-parser-gate"
RULE_CROSS_REPO_LINE_REF = "cross-repo-naked-line-ref"

_OUTPUT_FIELD_RE = re.compile(r"^\*\*Output:\*\*(.*)$")
# A file path token with an extension: backticked spans and bare words both.
_PATH_TOKEN_RE = re.compile(r"[\w./\\{}*-]+\.([A-Za-z0-9]+)\b")

# Cross-repo fix-task rules (references/verify-cross-repo-fix-discipline.md §7).
_CODE_SPAN_RE = re.compile(r"`([^`\n]+)`")
_PATH_SUFFIX_RE = re.compile(r"(?:#[\w-]*|:\d+(?:-\d+)?)$")
_TABLE_RULE_CELL_RE = re.compile(r"^:?-+:?$")
# What stands between two files of one cell, outside a code span.
_BETWEEN_FILES_RE = re.compile(
    r"(?:\s*[,;](?:\s+and\b)?(?:\s+|(?=[`*\[]))|\s+(?:\+|&|and)\s+|\s*<br\s*/?>\s*)(?=(?:[^`]*`[^`]*`)*[^`]*$)"
)
_LINK_RE = re.compile(r"\[([^\]]*)\]\(([^()\s]*)\)")
_BINDING_ROW_RE = re.compile(r"BINDING SOURCE\s*[—–-]{1,2}\s*full read required")
_PRIORITY_ONE_ROW_RE = re.compile(r"^\|\s*1\s*\|")
_STEP1_READ_RE = re.compile(r"\bRead .* in full before any fix reasoning")
_TOP_STEP_RE = re.compile(r"^(\d+)\.\s")
_STRUCTURED_EXT_RE = re.compile(r"\.(?:ya?ml|json|toml)\b", re.IGNORECASE)
_PARSER_GATE_RE = re.compile(r"safe_load|json\.loads?\b|tomllib")
_NAKED_LINE_REF_RE = re.compile(r"\blines? \d+|\bStep \d+\.\d+|\bL\d+\b", re.IGNORECASE)
_QUOTED_ANCHOR_RE = re.compile(r"\"[^\"\n]{3,}\"|“[^”\n]{3,}”")
_PATH_LIKE_SPAN_RE = re.compile(
    r"^[\w.~-]*(?:[/\\][\w.~-]+)*\.[A-Za-z0-9]+(?::\d+(?:-\d+)?)?$|^[\w.~-]*(?:[/\\][\w.~-]*)+$"
)
_LINE_NUMBER_SPAN_RE = re.compile(r"^(?:L?\d+|lines? \d+|Step \d+(?:\.\d+)?)$", re.IGNORECASE)
_SECTION_ANCHOR_RE = re.compile(r"§\s?\d")
_XREF = "verify-cross-repo-fix-discipline.md"


def _repo_root(path: Path):
    """Return the nearest ancestor of ``path`` (itself included) holding ``.git``, or None."""
    for candidate in (path, *path.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def _plan_root(path: Path) -> tuple:
    """Return ``(root, has_git)`` for the plan whose task folder is ``path``.

    The root is the nearest ancestor holding ``.git``. With none, it is the
    nearest ancestor holding ``planwise/config.yaml``, the project root of a
    plan not under git. ``(None, False)`` when neither exists.
    """
    root = _repo_root(path)
    if root is not None:
        return root, True
    for candidate in (path, *path.parents):
        if (candidate / "planwise" / "config.yaml").is_file():
            return candidate, False
    return None, False


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _path_tokens(text: str) -> list:
    """Return the file paths written as inline code in ``text``.

    A span with a space, a placeholder brace or a glob star is not a path. A
    trailing ``#anchor`` or ``:line`` is cut off.
    """
    tokens = []
    for span in _CODE_SPAN_RE.findall(text):
        span = span.strip()
        if not span or any(c in span for c in " {}*<>|"):
            continue
        span = _PATH_SUFFIX_RE.sub("", span)
        if "/" in span or "\\" in span or _PATH_TOKEN_RE.fullmatch(span):
            tokens.append(span)
    return tokens


def _resolve(token: str, task_dir: Path, plan_root: Path) -> Path:
    """Resolve a written path: absolute as given, relative against the task's folder
    when it exists there, else against the plan's repository root."""
    path = Path(token).expanduser()
    if path.is_absolute():
        return Path(os.path.normpath(path))
    local = Path(os.path.normpath(task_dir / path))
    if exists(local):
        return local
    return Path(os.path.normpath(plan_root / path))


def _is_cross_repo(path: Path, plan_root: Path) -> bool:
    """True when ``path`` lives outside the plan's repository (§7, §7.7).

    Outside the plan's root is cross-repo. Inside it, a nested repository (an
    ancestor below the root that holds ``.git``) is cross-repo too.
    """
    try:
        path.relative_to(plan_root)
    except ValueError:
        return True
    existing = path
    while not exists(existing) and existing != plan_root:
        existing = existing.parent
    root = _repo_root(existing)
    return root is not None and root != plan_root


def _canonical_targets(name: str, lines: list, sections: dict) -> tuple:
    """Return (cross-repo targets, undecided targets) for a task file.

    A target is a path the ``**Output:**`` line names that a Required Context
    row names too: the existing file the task fixes (§7.2). A Required Context
    path the task only reads is no target, so audit, research, decision and
    triage tasks (the §7.6 exempt types, which write an in-repo report) never
    trigger. A target is undecided when the task file has no repository root to
    resolve against. Each list holds (path text, Required Context line).
    """
    import lint_task_file_structure as lint  # that module imports this one
    _line, output_tokens = _output_paths(lines)
    context = [(n, t) for n, t, f in lint._section_items(lint._section_starting(sections, "required context"))
               if not f and t.lstrip().startswith("|")]
    if not output_tokens or not context:
        return [], []
    location = Path(name)
    plan_root, has_git = _plan_root(location.resolve().parent) if location.is_file() else (None, False)
    if plan_root is None:
        names = {Path(t).as_posix() for t in output_tokens}
        undecided = []
        for number, text in context:
            undecided.extend((t, number) for t in _path_tokens(text) if Path(t).as_posix() in names)
        return [], _first_per_path(undecided)
    task_dir = location.resolve().parent
    outputs = {_resolve(t, task_dir, plan_root) for t in output_tokens}
    targets = []
    undecided = []
    for number, text in context:
        for token in _path_tokens(text):
            resolved = _resolve(token, task_dir, plan_root)
            if resolved not in outputs:
                continue
            # With no git, a path outside the project root cannot be decided:
            # it may sit in another repository or in a plain folder.
            if not has_git and not _inside(resolved, plan_root):
                undecided.append((token, number))
            elif _is_cross_repo(resolved, plan_root):
                targets.append((token, number, resolved))
    return _first_per_path(targets), _first_per_path(undecided)


def _output_paths(lines: list) -> tuple:
    """Return (Output line number, paths written as inline code on the Output line)."""
    import lint_task_file_structure as lint  # that module imports this one
    for number, line in lint._unfenced_lines(lines):
        match = _OUTPUT_FIELD_RE.match(line.strip())
        if match:
            return number, _path_tokens(match.group(1))
    return 1, []


def _first_per_path(items: list) -> list:
    seen: set = set()
    kept = []
    for item in items:
        key = item[-1] if len(item) == 3 else item[0]
        if key not in seen:
            seen.add(key)
            kept.append(item)
    return kept


def fields_of(name: str) -> tuple:
    """Return (the session has version 2, its parsed fields copy or None) for a task file."""
    path = Path(name)
    if not path.is_file():
        return False, None
    from plan_fields import read_copy, version_of
    try:
        data = read_copy(path.parent)
    except (OSError, ValueError, RecursionError):
        return True, None
    if data is None:
        return False, None
    if not isinstance(data, dict) or not all(isinstance(data.get(key), dict) for key in ("plan", "session")):
        return True, None
    return version_of(data["plan"], data["session"]) == 2, data


def whole_files(items: list) -> list:
    """Return the paths that a File cell names as whole files.

    ``items`` holds (line number, text, in a fence) for each line of Required Context.
    """
    paths: list = []
    above: list = []
    file_at = None
    for _number, text, in_fence in items:
        cells = split_row_cells_code_aware(text) if not in_fence and text.lstrip().startswith("|") else []
        if cells and all(_TABLE_RULE_CELL_RE.match(cell) for cell in cells):
            file_at = next((k for k, cell in enumerate(above) if cell.strip("* ").lower().startswith("file")), None)
        elif file_at is not None and file_at < len(cells):
            paths += _bare_paths(cells[file_at])
        above = cells
    return paths


def _bare_paths(cell: str) -> list:
    """Return the paths of a cell with nothing but a path between two separators.

    A piece that names no file, such as ``lines 4-9``, belongs to the file before it and makes it a part.
    """
    paths: list = []
    follows = False
    for piece in _BETWEEN_FILES_RE.split(cell):
        path = piece.strip().strip("*").strip()
        link = _LINK_RE.fullmatch(path)
        if link:
            path = "" if "#" in link[2] else link[1].strip()
        if len(path) > 2 and path[0] == path[-1] == "`":
            path = path[1:-1].strip()
        if path and not any(c in path for c in " `{}*<>|") and not _PATH_SUFFIX_RE.search(path) and (
                "/" in path or "\\" in path or _PATH_TOKEN_RE.fullmatch(path)):
            paths.append(path)
            follows = True
        else:
            if follows and path and not _path_tokens(piece):
                paths.pop()
            follows = False
    return paths


def _spelled(path: Path) -> Path:
    """One spelling of a path, whatever slashes it has."""
    return Path(os.path.normpath(str(path).replace("\\", "/")))


def _binding_row_names(text: str, target, task_dir, plan_root) -> bool:
    """True when a Required Context row is a Priority 1 BINDING SOURCE row for ``target``."""
    plain = text.replace("*", "")
    if not _PRIORITY_ONE_ROW_RE.match(plain.lstrip()) or not _BINDING_ROW_RE.search(plain):
        return False
    tokens = _path_tokens(text)
    if plan_root is None:
        return target in tokens
    return any(_resolve(t, task_dir, plan_root) == target for t in tokens)


def _steps(sections: dict) -> tuple:
    """Return (Execution Steps section, step 1 items, later items) as (line, text) pairs.

    A step starts at a line opening with ``N.``. Fenced lines belong to the step
    they sit in.
    """
    import lint_task_file_structure as lint  # that module imports this one
    section = lint._section_starting(sections, "execution steps")
    first: list = []
    later: list = []
    current = 0
    for number, text, _in_fence in lint._section_items(section):
        match = _TOP_STEP_RE.match(text)
        if match and not _in_fence:
            current = int(match.group(1))
        if current == 1:
            first.append((number, text))
        elif current > 1:
            later.append((number, text))
    return section, first, later


def _has_content_anchor(text: str) -> bool:
    """True when a line names its edit target by content: a quoted string or a
    code span that is neither a bare path nor a line or step number. A section
    citation (``§6``) names a heading, so it is an anchor too."""
    if _QUOTED_ANCHOR_RE.search(text) or _SECTION_ANCHOR_RE.search(text):
        return True
    for span in _CODE_SPAN_RE.findall(text):
        span = span.strip()
        if span and not _LINE_NUMBER_SPAN_RE.match(span) and not _PATH_LIKE_SPAN_RE.match(span):
            return True
    return False


def _cross_repo_findings(name: str, lines: list, sections: dict) -> list:
    """Rules 34 to 37 of the cross-repo fix-task discipline (§7.2, §7.3, §7.3d, §7.3a).

    They run on every task type that is not exempt, documentation tasks included,
    because a cross-repo fix may edit markdown. The verification exemption
    comment does not silence them: it exempts verification, not the fix.
    """
    import lint_task_file_structure as lint  # that module imports this one
    targets, undecided = _canonical_targets(name, lines, sections)
    findings: list = []
    context = lint._section_items(lint._section_starting(sections, "required context"))
    # A target that a row names as a whole file needs neither the label nor the sentence.
    partial = targets
    if (targets or undecided) and not fields_of(name)[0]:
        folder = Path(name).resolve().parent
        root = _plan_root(folder)[0] if Path(name).is_file() else None

        def placed(token):
            return _spelled(Path(token) if root is None else _resolve(token, folder, root))
        whole = {placed(path) for path in whole_files(context)}
        undecided = [row for row in undecided if placed(row[0]) not in whole]
        partial = [row for row in targets if _spelled(row[2]) not in whole]
    for token, number in undecided:
        if any(_binding_row_names(t, token, None, None) for _n, t, f in context if not f):
            continue
        findings.append(lint.Finding(
            name, number, lint.SEVERITY_WARNING, RULE_CROSS_REPO_BINDING,
            f"{_XREF} §7.2: cannot decide whether '{token}' lives in another repository "
            "(no repository root above the task file); if it does, its Priority 1 row "
            "needs 'BINDING SOURCE — full read required'"))
    if not targets:
        return findings
    location = Path(name).resolve()
    task_dir, plan_root = location.parent, _plan_root(location.parent)[0]
    for token, number, resolved in partial:
        if not any(_binding_row_names(t, resolved, task_dir, plan_root)
                   for _n, t, f in context if not f):
            findings.append(lint.Finding(
                name, number, lint.SEVERITY_BLOCKER, RULE_CROSS_REPO_BINDING,
                f"{_XREF} §7.2: '{token}' lives in another repository and the task edits it, "
                "but no Priority 1 Required Context row names it with 'BINDING SOURCE — "
                "full read required'"))
    section, first, later = _steps(sections)
    step1 = " ".join(t.replace("*", "") for _n, t in first)
    if partial and not _STEP1_READ_RE.search(step1):
        anchor = first[0][0] if first else (section.heading_line if section else 1)
        findings.append(lint.Finding(
            name, anchor, lint.SEVERITY_BLOCKER, RULE_CROSS_REPO_STEP_ONE,
            f"{_XREF} §7.3: Execution Step 1 of a cross-repo fix task does not match "
            "'Read .* in full before any fix reasoning'"))
    # Only a path the Output line declares is a file the task writes. A
    # structured file Expected Output merely mentions (re-read, a report
    # heading) is not an edit.
    output_line, written = _output_paths(lines)
    if any(_STRUCTURED_EXT_RE.search(token) for token in written):
        criteria = lint._section_starting(sections, "success criteria")
        body = "\n".join(criteria.lines) if criteria else ""
        if not _PARSER_GATE_RE.search(body):
            anchor = criteria.heading_line if criteria else output_line
            findings.append(lint.Finding(
                name, anchor, lint.SEVERITY_WARNING, RULE_CROSS_REPO_PARSER,
                f"{_XREF} §7.3d: the output touches a YAML, JSON or TOML file but Success "
                "Criteria holds no parser-load gate (safe_load, json.load or tomllib)"))
    for number, text in later:
        if _NAKED_LINE_REF_RE.search(text) and not _has_content_anchor(text):
            findings.append(lint.Finding(
                name, number, lint.SEVERITY_WARNING, RULE_CROSS_REPO_LINE_REF,
                f"{_XREF} §7.3a: a later step names a line or step number with no content "
                "anchor (heading text, function name or quoted string); a heuristic signal"))
    return findings
