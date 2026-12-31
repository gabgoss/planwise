#!/usr/bin/env python3
"""The typed branches of three layer checks, and the one reader of a fields copy for the whole gate linter.

``lint_gate_checks_layers`` holds Checks 54 and 59 and calls this module for a task whose session
has a fields copy of version 2. Check 90 stands here whole. A session without such a copy takes the
text readers of ``lint_gate_checks_layers``. This module imports nothing from that module or from
the linter, and it imports the plan scripts inside the function that needs them.

* ``copy_of(context, folder)`` returns the parsed fields copy of a session folder, or None. It reads
  each folder once per context. None stands for a folder without a copy, for a copy of version 1 and
  for a broken copy.
* ``copy_fault(context, folder)`` returns None, or ``(file, line, reason)`` of a copy that cannot be
  used. ``broken_copies(context)`` returns one ERROR finding of Check 59 for each such file.
* ``typed_task(context, path, lines)`` returns the ``Typed`` of a task file, or None when no copy
  holds the task. The Task ID of the file gives the numbers, and its name does without a Task ID.
* ``held_paths(typed, project_root)`` returns the ``Held`` of a task: ``paths``, the typed paths of its
  reads, checks, claims, outputs and takes, and ``words``, the words of its commands.
  ``is_held(held, path)`` says whether one of them holds a path.
* ``write_surface_findings(context, rel, lines, typed, cache)`` returns the findings of Check 59 that
  compare the three write surfaces of a task with its typed ``outputs``.
* ``member_cells(folder)`` returns the lines of the one Orchestration of a folder, its fenced line
  indices and its ``Member write-targets`` parts, or None.

What it cannot see: a path that a script of a command opens, a pattern of a command that reads like a
path and so counts as one, and a changed ``when`` or growth of a write surface.
"""

import fnmatch
import posixpath
import re
import sys
from pathlib import Path
from typing import NamedTuple

sys.dont_write_bytecode = True

import turn_estimate
from dispatch_preflight import normalise_path
from lint_gate_checks_verify import (
    SEVERITY_ERROR,
    SEVERITY_WARNING,
    _fence_marked,
    _finding,
    _lint_project_root,
    _task_files,
)
from lint_plan_strategy import mode_of, task_marker
from token_saver_writeback import (
    _cells,
    _col,
    _split_eol,
    _table_header_at,
    _table_rows,
)

# --- what this module and ``lint_gate_checks_layers`` both read ---
_PATH_SUFFIX_RE = re.compile(r"(?:#.*|:\d[\d,\-–]*)\Z")
_TASK_ID_HEADER_RE = re.compile(r"^\*\*Task ID:\*\*(.*)$")
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->")
_ORCHESTRATION_SUFFIX = "-Orchestration.md"
_OUTPUT_LINE_RE = re.compile(r"^\s*\*\*Output:\*\*")
_SPRINT_PLAN_SUFFIX = "-Sprint-Plan.md"
_MEMBERS_COLUMN = ("members",)
_MEMBER_TARGETS_COLUMN = ("member write-targets",)
# A slash that stands alone as a word parts one member's write-targets from the next.
_MEMBER_PART_RE = re.compile(r"(?:^|(?<=\s))/(?=\s|$)")
_OUTPUT_SURFACE = "the Output line"
_WRITE_SET_SURFACE = "the Sprint Plan Write-Set"
_MEMBER_SURFACE = 'the Orchestration "Member write-targets" cell'
_TURN_CAP_DOCTRINE = (
    "(agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md, "
    "'Size a single-task brief for the turn cap at scaffold')"
)

# The numbers of a Task ID, with or without the word META in it.
_TASK_NUMBERS_RE = re.compile(r"[\w-]*?-S(\d+)-(\d+)-(\d+)(?!\w)")
# ``D=docs`` at the start of a command, and ``$D`` or ``${D}`` behind it.
_ASSIGNED_RE = re.compile(r"(?:^|[\s;(&])\$?(\w+)\s?=\s?([^\s;&|)]+)")
_VARIABLE_RE = re.compile(r"\$(?:(\w+)|\{(\w+)\})")
_SPAN_OR_BRACKET_RE = re.compile(r"`[^`]*`|[()]")
# The words between two write targets, which limit neither.
_JOINERS_RE = re.compile(r"^(?:[\s,;.*+-]|and\b|or\b)+|(?:[\s,;.*+-]|\band|\bor)+$")
# The places at which the text between the brackets of a write target goes on with its next part.
_PART_BREAK_RE = re.compile(r"[,;]\s+(?=(?:files|section|split|when): |adds )")
_WORDS = {"action": "action", "section": "section", "split": "split names", "endings": "endings"}


def _clean_path(token: str) -> str:
    """Normalise a cited path and drop a trailing ``#heading`` or ``:line`` qualifier."""
    return _PATH_SUFFIX_RE.sub("", normalise_path(token))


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


def _unfenced(lines):
    """Yield ``(number, line)`` for each line outside a fenced block."""
    for number, line, fenced in _fence_marked(lines):
        if not fenced:
            yield number, line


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


# --- the fields copy of a session ---

def _copies(context) -> dict:
    """``{folder: (copy or None, fault or None)}``, kept in the context."""
    return vars(context).setdefault("_fields_copies", {})


def _read_copy_of(folder: Path) -> tuple:
    from plan_fields import read_copy, version_of
    try:
        copy = read_copy(folder)
    except (OSError, ValueError, RecursionError) as exc:
        name = next(iter(sorted(folder.glob("*-S*-*-Fields.json"))), folder)
        return None, (name, getattr(exc, "lineno", 1), f"it cannot be read as JSON: {exc}")
    if copy is None:
        return None, None
    name = min(folder.glob("*-S*-*-Fields.json"))
    if not isinstance(copy, dict):
        return None, (name, 1, "it holds no object")
    for key in ("plan", "sprint", "session"):
        if not isinstance(copy.get(key), dict):
            return None, (name, 1, f"it holds no object `{key}`")
    if version_of(copy["plan"], copy["session"]) != 2:
        return None, None
    tasks = copy["session"].get("tasks")
    if not isinstance(tasks, list) or not all(isinstance(task, dict) for task in tasks):
        return None, (name, 1, "its `session` holds no list `tasks` of objects")
    return copy, None


def _entry_of(context, folder) -> tuple:
    copies, folder = _copies(context), Path(folder)
    if folder not in copies:
        copies[folder] = _read_copy_of(folder)
    return copies[folder]


def copy_of(context, folder):
    """The parsed fields copy of version 2 in a session folder, or None.

    The context keeps the answer for each folder, None included, so a folder is read once per lint.
    None also stands for a copy that cannot be used, and the caller then reads the text as for a
    session without a copy. ``copy_fault`` tells the two apart, and Check 59 reports the file once.
    """
    return _entry_of(context, folder)[0]


def copy_fault(context, folder):
    """None, or ``(file, line, reason)`` when the folder has a fields copy that cannot be used."""
    return _entry_of(context, folder)[1]


def broken_copies(context) -> list:
    """One finding for each fields copy of the plan that cannot be used."""
    findings, root = [], Path(context.plan_root)
    for folder in sorted({path.parent for path in context.markdown_files()}):
        if fault := copy_fault(context, folder):
            file, line, reason = fault
            findings.append(_finding(
                check=59, severity=SEVERITY_ERROR, file=file.relative_to(root).as_posix(), line=line, command="",
                message=(
                    f"No check can use this fields copy, because {reason}. The linter reads the text of this "
                    "session instead, as for a session without a copy. Run the build again, which writes the copy"
                ),
            ))
    return findings


class Typed(NamedTuple):
    """A task in the fields copy of its session."""

    task_id: str  # as the task file prints it
    up: dict  # the plan, sprint, session and task as the copy holds them
    plain: dict  # the task with the value of each fact that is one text or number


def _numbers_of(path: Path, lines) -> tuple:
    """(Task ID, sprint, session and task number as text) of a task file. The file name does without a Task ID."""
    stated = next((match[1] for _n, line in _header_fields(lines) if (match := _TASK_ID_HEADER_RE.match(line))), "")
    task_id = stated.split("<!--")[0].replace("`", "").replace("*", "").strip()
    found = _TASK_NUMBERS_RE.search(task_id)
    if not found and (found := _TASK_NUMBERS_RE.match(path.name)):
        task_id = found[0]
    return (task_id, *map(int, found.groups())) if found else ("", None, None, None)


def typed_task(context, path, lines):
    """The ``Typed`` of a task file, or None when no fields copy beside it holds the task."""
    copy = copy_of(context, Path(path).parent)
    if copy is None:
        return None
    task_id, sprint, session, number = _numbers_of(Path(path), lines)
    if (copy["sprint"].get("number"), copy["session"].get("number")) != (sprint, session):
        return None
    plain = turn_estimate.task_in(copy, number)
    if plain is None:
        return None
    task = next(row for row in copy["session"]["tasks"] if row.get("number") == number)
    return Typed(task_id, {**copy, "task": task}, plain)


# --- Check 54 with a fields copy ---

class Held(NamedTuple):
    """What the fields of a task hold: its typed paths, and the words of its commands."""

    paths: list
    words: list


def _dicts(value):
    """Each object in a value of the fields, at any depth."""
    if isinstance(value, dict):
        yield value
    for below in value.values() if isinstance(value, dict) else value if isinstance(value, list) else ():
        yield from _dicts(below)


def _tidy(path: str) -> str:
    """One spelling of a path: forward slashes, no ``./``, no closing slash, no heading or line behind it."""
    path = _clean_path(path)
    return posixpath.normpath(path) if path else ""


def _command_words(command: str) -> list:
    """The words of a command that can name a file, without quotes. A variable that the command sets
    has its value, and one that it does not set is cut off the front of a path."""
    text = re.sub(r"[\"']", "", command)
    values = dict(_ASSIGNED_RE.findall(text))
    text = _VARIABLE_RE.sub(lambda match: values.get(match[1] or match[2], match[0]), text)
    found = []
    for word in re.split(r"[\s(),;=|&<>`]+", text):
        for piece in (word, *re.split(r"::?(?!\\)", word)):
            path = _tidy(re.sub(r"^(?:\$\w+|\$?\{[^{}]*\})[/\\]", "", piece))
            if path not in ("", ".", "..", "/") and path not in found:
                found.append(f"{path}/" if piece.endswith("/") else path)
    return found


def held_paths(typed, project_root) -> Held:
    """The ``Held`` of a task. A bare word of a command, such as ``src``, counts only when it is a folder of the project."""
    import scaffold_plan as sp
    from plan_edges import paths_of
    from plan_fields import _spread
    up, task, paths, words = typed.up, typed.up["task"], [], []
    given = [read.get("path") for step in sp._rows(task, "steps") for read in sp._rows(step, "reads")]
    given += [take.get("name") for take in sp._rows(task, "takes")]
    for claim in sp._rows(task, "claims"):
        given += [source.get("path") for source in [claim.get("source")] if isinstance(source, dict)]
    for criterion in sp._rows(task, "criteria"):
        for check in sp._rows(criterion, "checks"):
            # A read of a check is one text, the path and behind it the part.
            given += [text for read in sp._spec_strings(check.get("reads")) for text in (read, read.split(None, 1)[0] if read.strip() else "")]
    for out in sp._rows(task, "outputs"):
        given += [out.get("path"), out.get("moved_from")]
        given += sp._split_paths(out) if sp._is_text(out.get("path")) else []
    for value in given:
        if sp._is_text(value):
            paths += [_tidy(path) for path in paths_of(value, up)]
    for row in _dicts(task):
        if sp._is_text(row.get("command")):
            words += _command_words(_spread(row["command"], up))
    root = Path(project_root)
    kept = [word for word in dict.fromkeys(words) if re.search(r"[/.]", word) or (re.fullmatch(r"[\w-]+", word) and (root / word).is_dir())]
    return Held([path for path in dict.fromkeys(paths) if path], kept)


def _meets(held: str, path: str) -> bool:
    """A typed path is the path itself or a folder above it, from any folder above both."""
    held = held.rstrip("/")
    return f"/{path}".endswith(f"/{held}") or f"/{held}".endswith(f"/{path}") or f"{path}/".startswith(f"{held}/")


def is_held(held: Held, path: str) -> bool:
    """True when a typed path or a word of a command names the path, a folder above it or a pattern that fits it."""
    path = _tidy(path)
    if "." in held.paths or any(_meets(own, path) for own in (*held.paths, *held.words)):
        return True
    return any(fnmatch.fnmatchcase(path, word) and ("**" in word or word.count("/") == path.count("/"))
               for word in held.words if re.search(r"[*?\[]", word))


# --- Check 59 with a fields copy ---

def member_cells(folder):
    """``(lines, fenced line indices, [(line index, task number, part of the cell), ...])`` of the one Orchestration
    in ``folder``. None when that file is missing, not unique or unreadable, or when it does not hold exactly one
    unfenced table with ``Members`` and ``Member write-targets`` columns. A row whose part count differs from
    its member count is left out, because its parts cannot be given to members."""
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
    found = []
    for row in _table_rows(lines, index):
        cells = _cells(_split_eol(lines[row])[0], len(header))
        if len(cells) != len(header):
            continue
        members = [int(number) for number in re.findall(r"\d+", _HTML_COMMENT_RE.sub("", cells[members_col]))]
        parts = _member_parts(cells[targets_col])
        if members and len(parts) == len(members):
            found.extend((row, member, part) for member, part in zip(members, parts))
    return lines, fenced, found


# The parts of a write target that a surface shows, and the key of the output that holds each one.
_PARTS = ("action", "section", "split", "endings")


class Target(NamedTuple):
    """One write target: its path and the parts behind it, as a text or a sorted tuple of names."""

    path: str
    parts: dict
    line: int = 0  # 0-based, on a surface
    at: int = -1  # the place in `outputs`, for a typed one


def _targets(text: str, line: int = 0, at: int = -1) -> list:
    """The write targets of a text of ``render_rows.output_text``: each code span outside round brackets is a
    path, and the brackets behind it hold its parts. Words outside the brackets limit the write as a section does.
    No path is recognized by its spelling."""
    found, depth, last = [], 0, 0  # each entry holds the path, the text between the brackets and the text outside them
    text = _HTML_COMMENT_RE.sub("", text)
    for match in _SPAN_OR_BRACKET_RE.finditer(f"{text}`end`"):
        if depth == 0 and found:
            found[-1][2] += f" {text[last:match.start()]}"
        if match[0] == "(":
            last, depth = last if depth else match.end(), depth + 1
        elif match[0] == ")":
            if depth == 1 and found:
                found[-1][1] += text[last:match.start()]
            last, depth = match.end() if depth <= 1 else last, max(depth - 1, 0)
        elif depth == 0:
            found.append([match[0].strip("`").strip(), "", ""])
            last = match.end()
    if depth == 0:
        found.pop()  # the closing mark of the walk
    targets = []
    for path, told, outside in found:
        parts = _parts_of(told)
        if outside := " ".join(_JOINERS_RE.sub("", outside).split()):
            parts["section"] = f"{parts['section']} {outside}".strip()
        targets.append(Target(_tidied(path), parts, line, at))
    return targets


def _tidied(path: str) -> str:
    path = normalise_path(path)
    return posixpath.normpath(path) if path else ""


def _names(text: str) -> tuple:
    spans = re.findall(r"`([^`]*)`", text) or text.split(",")
    return tuple(sorted({_tidied(name) for name in spans if name.strip()}))


def _parts_of(told: str) -> dict:
    """The parts of a write target from the text between its brackets."""
    action, *rest = _PART_BREAK_RE.split(told.strip())
    parts = dict.fromkeys(_PARTS, "")
    parts["action"] = " ".join(action.split()).casefold().strip(" ,;")
    for piece in rest:
        label, _colon, value = piece.partition(":")
        if label == "section":
            parts["section"] = " ".join(value.split())
        elif label == "split":
            parts["split"] = _names(value)
        elif label == "files":
            parts["endings"] = _names(value)
    return parts


def _typed_outputs(typed, project_root) -> list:
    """(place, output with the values that the surfaces show) for each typed output, as ``with_outputs`` of ``render_rows.py`` gives them."""
    import scaffold_plan as sp
    from render_rows import plan_text
    up, found = typed.up, []
    plan = {**up["plan"], "sprints": [{**up["sprint"], "sessions": [up["session"]]}]}

    def valued(text):
        if not isinstance(text, str):
            return text
        try:
            return plan_text(text, plan, typed.task_id, project_root, task=up["task"])
        except ValueError:  # a citation that the copy cannot resolve stays, and `_same` accepts what stands in its place
            return text

    for at, out in enumerate(up["task"].get("outputs") if isinstance(up["task"].get("outputs"), list) else ()):
        if isinstance(out, dict) and sp._is_text(out.get("path")):
            shown = {key: valued(out[key]) for key in ("section", "when", "adds_bytes") if key in out}
            if isinstance(out.get("split"), list):
                shown["split"] = [valued(part) for part in out["split"] if isinstance(part, str)]
            if isinstance(out.get("endings"), list):
                shown["endings"] = [ending for ending in out["endings"] if isinstance(ending, str)]
            else:
                shown["endings"] = None
            found.append((at, {**out, **shown, "path": sp._plain_text(out["path"], up).strip()}))
    return found


def _same(wanted, shown) -> bool:
    """Two values of a part agree. A value that moves in another session is open on the surface, and the copy
    of this session cannot tell so."""
    if wanted == shown:
        return True
    texts = [value if isinstance(value, str) else " ".join(value) for value in (wanted, shown)]
    return any("{census:" in text or "{fact:" in text or "{claim:" in text for text in texts)


def _spoken(value) -> str:
    text = value if isinstance(value, str) else ", ".join(value)
    return repr(text) if text else "nothing"


def _differences(wanted: list, shown: list):
    """Yield ``(output or None, target or None, part)`` for each difference: a typed output that the surface lacks,
    a target that no output holds, and a part of a pair that differs."""
    rest = list(shown)
    pairs, left = [], []
    for output in wanted:  # equal ones first, so two outputs of one file do not take each other's text
        twin = next((target for target in rest if target.path == output.path and all(_same(output.parts[key], target.parts[key]) for key in _PARTS)), None)
        if twin is None:
            left.append(output)
        else:
            rest.remove(twin)
    for output in left:
        near = [target for target in rest if target.path == output.path]
        if near:
            best = max(near, key=lambda target: sum(_same(output.parts[key], target.parts[key]) for key in _PARTS))
            rest.remove(best)
            pairs.append((output, best))
        else:
            yield output, None, "path"
    for output, target in pairs:
        for key in _PARTS:
            if not _same(output.parts[key], target.parts[key]):
                yield output, target, key
    for target in rest:
        yield None, target, "path"


def _write_set_targets(folder, task_id: str, cache: dict):
    """``(file, lines, 0-based header line, targets, columns)`` of the first Write-Set table in the one Sprint
    Plan of ``folder``, or None without one. The targets are those of the rows of ``task_id``. ``columns`` holds
    ``(line, path, action cell, section cell)`` for each of these rows, None for an absent column."""
    if folder not in cache:
        cache[folder] = _write_set_table(folder)
    if cache[folder] is None:
        return None
    file, lines, at, header, rows = cache[folder]
    where = {name: next((k for k, cell in enumerate(header) if re.search(name, cell, re.IGNORECASE)), None)
             for name in ("path|file", "task", "action", "section")}
    path_at, task_at = where["path|file"] or 0, where["task"]
    if task_at is None:
        return None
    targets, columns = [], []
    for index, cells in rows:
        if max(path_at, task_at) >= len(cells) or task_id not in re.split(r"[^\w-]+", cells[task_at]):
            continue
        own = _targets(cells[path_at], index)
        targets += own
        action, section = (cells[k] if (k := where[name]) is not None and k < len(cells) else None for name in ("action", "section"))
        columns += [(target, action, section) for target in own[:1]]
    return file, lines, at, targets, columns


def _write_set_table(folder):
    import lint_execution_input as core
    import lint_execution_input_plan as plan
    files = sorted(folder.glob(f"*{_SPRINT_PLAN_SUFFIX}"))
    lines = _read_lines(files[0]) if len(files) == 1 else None
    for span in core.ranges_titled(lines, plan.WRITE_SET_TITLE_RE) if lines is not None else ():
        header, rows = core.first_table(lines, span)
        if header:
            at = rows[0][0] - 2 if rows else span.start
            return files[0], lines, at, header, rows
    return None


def _output_line(lines):
    """``(0-based line, text)`` of the Output line with the list under an empty one, or None."""
    at = next((n for n, line in enumerate(lines) if _OUTPUT_LINE_RE.match(line)), None)
    if at is None:
        return None
    text, below = _OUTPUT_LINE_RE.sub("", lines[at], count=1), at + 1
    if not text.strip():
        while below < len(lines) and re.match(r"\s*[-*+]\s", lines[below]):
            text, below = f"{text}, {lines[below]}", below + 1
    return at, text


def write_surface_findings(context, rel, lines, typed, cache) -> list:
    """The differences between the typed ``outputs`` of a task and its three write surfaces: the Output line of the
    task file, its rows of the Sprint Plan Write-Set and its part of the Orchestration "Member write-targets" cell.

    The build prints one text for an output on each surface, so each part is compared: the path, the action, the
    section, the names of a split and the endings of a folder. The Write-Set also has a column for the action and
    one for the section, and it leaves out the ``Outputs/`` folder of the session. A surface that is missing gives
    no finding. ``cache`` keeps the tables that were read, for the next task."""
    from render_rows import is_outputs_path, output_text
    root = Path(context.plan_root)
    folder, findings = (root / rel).parent, []
    outputs = _typed_outputs(typed, _lint_project_root(root))
    wanted = [target._replace(at=at) for at, out in outputs for target in _targets(output_text(out))[:1]]
    not_in_outputs = {at for at, out in outputs if not is_outputs_path(out["path"])}

    def report(surface, file, text_lines, at, message):
        findings.append(_finding(
            check=59, severity=SEVERITY_ERROR, file=file, line=at + 1, command=text_lines[at].strip(),
            message=(
                f"{surface[0].upper()}{surface[1:]} {message}, and run the build again. The build writes this line from the "
                f"fields of {typed.task_id}, so an edit of the line itself is lost"
            ),
        ))

    def compare(surface, file, text_lines, at, own, shown):
        for output, target, part in _differences(own, shown):
            field = f"`outputs[{output.at}].{part}`" if output else "`outputs`"
            where = target.line if target else at
            if output is None:
                told = f"names {target.path!r}, and no entry of {field} holds it. Add the entry when the task writes the file"
            elif target is None:
                told = f"lacks {output.path!r}, which {field} holds. Change the field when the task does not write the file"
            else:
                told = (f"gives {output.path!r} the {_WORDS[part]} {_spoken(target.parts[part])}, and {field} holds "
                        f"{_spoken(output.parts[part])}. Change the field when its value is wrong")
            report(surface, file, text_lines, where, told)

    if (line := _output_line(lines)) is not None:
        compare(_OUTPUT_SURFACE, rel, lines, line[0], wanted, _targets(line[1], line[0]))
    sprint = folder.parent
    if (table := _write_set_targets(sprint, typed.task_id, cache)) is not None:
        file, plan_lines, at, shown, columns = table
        name = file.relative_to(root).as_posix() if file.is_relative_to(root) else file.name
        own = [target for target in wanted if target.at in not_in_outputs]
        compare(_WRITE_SET_SURFACE, name, plan_lines, at, own, shown)
        for target, *cells in columns:
            near = [(at, out) for at, out in outputs if _tidied(out["path"]) == target.path]
            held = [[" ".join(str(out.get(part) or "-").split()) for part in ("action", "section")] for _at, out in near]
            seen = [" ".join(cell.split()) if cell is not None else None for cell in cells]
            if not near or any(all(cell is None or _same(value, cell) for value, cell in zip(row, seen)) for row in held):
                continue
            twin = next((k for k, (at, _out) in enumerate(near) if any(own_one.at == at and own_one.parts == target.parts for own_one in own)), 0)
            for part, value, cell in zip(("action", "section"), held[twin], seen):
                if cell is not None and not _same(value, cell):
                    report(_WRITE_SET_SURFACE, name, plan_lines, target.line,
                           f"shows {cell!r} in the column {part} of {target.path!r}, and `outputs[{near[twin][0]}].{part}` holds {value!r}. "
                           "Change the field when its value is wrong")
    if folder not in cache:
        cache[folder] = member_cells(folder)
    if cache[folder] is not None:
        member_lines, _fenced, cells = cache[folder]
        number = typed.up["task"]["number"]
        shown = [(row, target) for row, member, part in cells if member == number for target in _targets(part, row)]
        rows = [row for row, member, _part in cells if member == number]
        if rows:
            file = min(folder.glob(f"*{_ORCHESTRATION_SUFFIX}")).relative_to(root).as_posix()
            compare(_MEMBER_SURFACE, file, member_lines, rows[0], wanted, [target for _row, target in shown])
    return findings


# --- Check 90 ---

def _turn_limit() -> int | None:
    """The turn limit of the dispatched agent, read from the installed agent file."""
    return turn_estimate.turn_limit(Path(__file__).resolve().parent.parent)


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
    valid, is skipped, because no task-runner runs it. For a task whose session has a fields copy
    the count comes from its fields and from the generated commands of the file. Its header line is
    generated and holds no extra calls, so none is reported as unreadable. Input:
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
        typed = typed_task(context, root / rel, lines)
        stated = turn_estimate.read_line(lines)
        result = turn_estimate.estimate(lines, typed.plain if typed else None)
        output = next(((n, ln) for n, ln in _unfenced(lines) if _OUTPUT_LINE_RE.match(ln)), None)
        line = stated.number if stated else output[0] if output else 1
        command = lines[line - 1].strip()
        if typed is None and stated is not None and stated.kind == "unreadable":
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
                "the task at a natural seam, or "
                + ("name in `stops` each step after which a dispatch ends, and run the build again "
                   if typed else "plan its dispatches on the estimate line ")
                + _TURN_CAP_DOCTRINE
            ),
        ))
    return findings
