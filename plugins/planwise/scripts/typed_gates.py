#!/usr/bin/env python3
"""The gates of a session from the typed checks of its fields copy, and the test for a command that only a text holds.

``lint_verification_gates`` takes ``ExtractedCommand`` and ``looks_like_command`` from here, and ``plan_checks`` calls
``loose_commands`` for its entry ``loose-command``. This module imports nothing from either of them, and it imports the plan
scripts inside the function that needs them.

* ``ExtractedCommand`` is one command of a plan file. A typed check fills ``kind`` (``work`` or ``invariant``), ``expect`` (the
  forms of the plan), ``folder``, ``shell`` and ``check_id``. They are empty for a command that a text gave.
* ``with_typed_gates(context, path, found, build)`` returns the commands of a file. For a task file whose session has a fields
  copy of version 2 the blocks of ``## Verification Commands`` give way to one record per typed check with a command. ``build``
  is the linter's function that makes a record of a text. For each other file it returns ``found`` as it is.
* ``is_typed(context, path)`` says whether the fields copy holds the checks of a task file.
* ``folder_of(context, command)`` returns the folder in which a typed command runs, or None for a command of a text.
* ``looks_like_command(span)`` says whether the text of a code span is a command.
* ``loose_commands(up, text)`` returns a ``Loose`` for each command that the step texts or the task file hold, and no run and no
  check of the task. ``up`` holds the ``plan`` and the ``task`` of the fields, and ``text`` is the task file.

What it cannot see: a command of a text without code marks, the order that a text gives beside a command, a command in a fence
outside the steps, and a path below ``Outputs/``, which stays an open slot because only the run knows the plan folder.
"""

import contextlib
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from lint_gate_checks_commands import _is_task_file
from lint_gate_checks_plan import _repo_root
from lint_gate_checks_verify import _lint_project_root
from typed_surfaces import _read_lines, copy_of, typed_task


@dataclass
class ExtractedCommand:
    """One command lifted out of a plan file, with the provenance to cite it.

    ``command`` is the command text exactly as written, with only the trailing
    comment removed. It is never whitespace-normalised, unquoted, or rewritten:
    a check that looks for a missing flag reads the text as the author typed
    it, so normalising here would destroy the evidence the checks depend on.
    The one exception is the ``{plugin_root}`` token, which is replaced with
    the plugin root. Nothing else changes. ``raw`` keeps the whole source line,
    comment and token included.

    The executor's reading lives apart from that text. ``resolved`` is the
    command with the task file's declared variables substituted, and is empty
    when nothing was substituted. ``resolve_refusal`` says why a variable the
    command reads has no static value, or why a typed command cannot run here.
    """

    file: str
    path: Path
    line: int
    block: str
    command: str
    comment: str = ""
    annotation: str = ""
    raw: str = ""
    is_placeholder: bool = False
    result: dict | None = None
    resolved: str = ""
    resolve_refusal: str = ""
    # A marker line written above this command. ``annotation`` holds it too.
    above: str = ""
    # The bold block label above the command's fence names it an invariant.
    label_names_invariant: bool = False
    # What a typed check of a fields copy says of itself.
    kind: str = ""
    expect: tuple = ()
    folder: str = ""
    shell: str = ""
    check_id: str = ""

    @property
    def executed_text(self) -> str:
        """The text the executor reads, and the one that names a gate's target.

        A check that reasons about the variables themselves reads ``command``.
        """
        return self.resolved or self.command

    @property
    def is_gate(self) -> bool:
        """True when the author recorded an expectation against this command.

        A command with neither a trailing comment nor an adjacent annotation
        line states no expectation, so there is nothing for a check to compare
        a measurement against and nothing to run it for.
        """
        return bool(self.comment or self.annotation)


# ---------------------------------------------------------------- what a command looks like

# A command-shaped inline span: a bare lowercase executable name followed by at
# least one argument. A bare path, a table cell, and a lone token are not
# commands and must not be treated as though somebody meant to run them.
COMMAND_SHAPED_RE = re.compile(r"^[a-z][a-z0-9_.-]*\s+\S")
# A code span of command shape counts as a command when its first word is a
# known executable, or when its arguments carry a flag. A span of plain words,
# such as ``all tests pass`` or ``see notes.md``, is prose, and so is a
# comparison of a variable such as ``unaccounted == 0``.
KNOWN_EXECUTABLES = frozenset(
    {
        "python", "python3", "pytest", "ruff", "pip", "uv", "uvx", "git", "gh",
        "grep", "egrep", "rg", "wc", "ls", "cat", "head", "tail", "sed", "awk",
        "find", "test", "diff", "sort", "uniq", "jq", "claude", "node", "npm",
        "npx", "tsc", "bash", "sh", "make", "cargo", "go", "echo", "cd", "cp",
        "mv", "rm", "mkdir", "touch", "curl",
    }
)
_COMMAND_FLAG_RE = re.compile(r"(?:^|\s)-\S")


def looks_like_command(span: str) -> bool:
    """True when a code span of command shape is a command and not prose or a
    comparison of a variable."""
    if not COMMAND_SHAPED_RE.match(span):
        return False
    first, _, rest = span.partition(" ")
    return first in KNOWN_EXECUTABLES or bool(_COMMAND_FLAG_RE.search(rest))


# ---------------------------------------------------------------- the records of the typed checks

_BLOCK_AFTER = "After"
_TYPED_BLOCKS = ("Before", _BLOCK_AFTER)
_CHECKS_HEADING = "## verification commands"
# The generated line of a check: a comment below its command, or an item below the fence.
_COMMENT_RE = re.compile(r"(?:#|-) (?P<id>[^·]+?) · ")
_QUOTE_RE = re.compile(r"^(?:\s*>[ \t]?)+")


def _typed_of(context, path) -> tuple:
    """(the ``Typed`` of a task file or None, the lines of the file), kept in the context."""
    kept, path = vars(context).setdefault("_typed_files", {}), Path(path)
    if path not in kept:
        lines = _read_lines(path) if copy_of(context, path.parent) and _is_task_file(path) else None
        kept[path] = (typed_task(context, path, lines) if lines else None, lines or [])
    return kept[path]


def is_typed(context, path) -> bool:
    """True when the fields copy of its session holds this task file, so its checks are typed."""
    return _typed_of(context, path)[0] is not None


def _project_root(context, path) -> Path:
    """The root that the config above the plan names, else the repository of the file, else the plan folder."""
    kept = vars(context)
    if "_typed_root" not in kept:
        plan_root = Path(context.plan_root)
        root = _lint_project_root(plan_root)
        kept["_typed_root"] = (_repo_root(path) or root) if root == plan_root.resolve() else root
    return kept["_typed_root"]


def folder_of(context, command):
    """The folder in which a typed command runs, or None. ``Outputs`` stands beside the task file."""
    if not command.folder:
        return None
    folder = Path(command.folder.replace("\\", "/")).expanduser()
    return (command.path.parent if folder.parts[:1] == ("Outputs",) else _project_root(context, command.path)) / folder


def _comments(lines) -> tuple:
    """({check id: (comment, line)}, the line of the section or 1). The After block stands last, so its comment counts."""
    found, at = {}, None
    for number, line in enumerate(lines, 1):
        if line.startswith("## "):  # the generated blocks are quoted, so a heading in a command does not count
            if at is not None:
                break
            at = number if line.lower().startswith(_CHECKS_HEADING) else None
        elif at is not None and (match := _COMMENT_RE.match(text := _QUOTE_RE.sub("", line).strip())):
            found[match["id"]] = (f"#{text[1:]}", number)
    return found, at or 1


def _typed_records(context, path, typed, lines, rel, build):
    """One record for each check of the task that has a command, or whose claim has one."""
    import scaffold_plan as sp
    from plan_fields import _plain, substitute
    from plan_output_rules import _check_ids
    from render_checks import check_row, rooted
    from render_rows import printed_ids
    up, task, root = typed.up, typed.up["task"], _project_root(context, path)
    plan = {**up["plan"], "sprints": [{**up["sprint"], "sessions": [up["session"]]}]}
    env = SimpleNamespace(typed_task=task, sprint=up["sprint"], session=up["session"])
    comments, section = _comments(lines)

    def own(check, key, default):
        return next((_plain(row[key], up).strip() for row in (check, task) if sp._is_text(row.get(key))), default)

    for criterion in sp._rows(task, "criteria"):
        for name, check in zip(_check_ids(criterion, task), sp._rows(criterion, "checks"), strict=True):
            command = check["command"] if sp._is_text(check.get("command")) else sp._claimed_command(check, up)
            if not command:
                continue
            refusal, expect = "", tuple(sp._spec_strings(check.get("expect")))
            shell = own(check, "shell", "bash")
            try:
                command = printed_ids(substitute(rooted(command, check, env), plan, task, True, root=root)[0], up["plan"]).strip()
                expect = tuple(substitute(text, plan, task, root=root)[0] for text in expect)
            except Exception as exc:  # noqa: BLE001 -- a broken field is told with its gate, and the lint goes on
                refusal = f"the values of this command cannot be read from the fields copy ({type(exc).__name__}: {exc})"
            if not re.match(r"\s*(?:bash|sh|zsh)\b", shell):
                refusal = refusal or f"the command is written for {shell}, and this executor reads a command as bash does"
            fails = "".join(sp._spec_strings(check.get("fails_on"))).strip()
            kind = "work" if fails == "today" else "invariant"
            record = build(command, rel, path, section, _BLOCK_AFTER)
            if record is None:
                continue
            owner = check["owner"] if sp._is_text(check.get("owner")) else "runner"
            record.comment, record.line = comments.get(name) or (check_row(name, command, expect, owner=owner, kind=kind, fails=fails).after, section)
            record.kind, record.expect, record.folder, record.shell, record.check_id = kind, expect, own(check, "folder", "."), shell, name
            record.resolve_refusal = refusal
            yield record


def with_typed_gates(context, path, found, build) -> list:
    """The commands of a file, with the typed checks in place of the text of ``## Verification Commands``."""
    typed, lines = _typed_of(context, path)
    if typed is None:
        return found
    rel = path.relative_to(context.plan_root).as_posix()
    return [*_typed_records(context, path, typed, lines, rel, build), *(command for command in found if command.block not in _TYPED_BLOCKS)]


# ---------------------------------------------------------------- the commands that only a text holds

class Loose(NamedTuple):
    """A command of a text: its spelling with single blanks, the number of the step whose typed text holds it or None, and else its line of the task file."""

    command: str
    step: int | None
    line: int


_SPAN_RE = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)", re.DOTALL)
_FENCE_RE = re.compile(r"(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)*(`{3,}|~{3,})([^`]*)$")
_BLOCK_START_RE = re.compile(r"(?:[-*+]|\d{1,9}[.)]|#{1,6})[ \t]|\|")
_PAIR_RE = re.compile(r"<!-- (?P<close>/?)from: (?P<name>\S+) -->\s*$")
_NOTE_RE = re.compile(r"^[ \t>]*<!--.*?-->", re.DOTALL | re.MULTILINE)
_STEP_RE = re.compile(r"\d+\. ")
_LABEL_RE = re.compile(r"- \*\*[^*]+:\*\*")
_CHAIN_RE = re.compile(r"\n|&&|\|\|?|;")


def _folded(command: str) -> str:
    return " ".join(re.sub(r"\\\r?\n", " ", command).split())


def _commands_in(text, fences):
    """Yield (command, line) for each code span of a text that is a command, and with ``fences`` for each line of a fence too."""
    fence, block, start, open_line = "", [], 1, ""

    def spans():
        joined = "\n".join(block)
        for match in _SPAN_RE.finditer(joined):
            if looks_like_command(span := _folded(match[2])):
                yield span, start + joined.count("\n", 0, match.start())

    for number, raw in enumerate(text.split("\n"), 1):
        line = _QUOTE_RE.sub("", raw).strip()
        mark = _FENCE_RE.match(line)
        if fence:
            if mark and mark[1].startswith(fence) and line == mark[1]:
                fence = ""
            elif line.endswith("\\"):
                start, open_line = (start if open_line else number), f"{open_line}{line[:-1]} "
            elif fences:
                command = _folded(open_line + line).removeprefix("$ ")
                if looks_like_command(command):
                    yield command, start if open_line else number
                open_line = ""
            continue
        if mark or not line or _BLOCK_START_RE.match(line):
            yield from spans()
            block = []
        if mark:
            fence, open_line = mark[1], ""
        elif line:
            start = start if block else number
            block.append(line)
    yield from spans()


def _authored(text) -> tuple:
    """(the texts of the author, the texts of the steps, the generated blocks of the checks), each with an empty line in place of each other line.

    Of the steps it leaves out the line before step 1 and each labelled line with what stands indented below it.
    """
    rest, steps, checks, pair, section, item, inside = [], [], [], "", "", None, False
    for raw in text.split("\n"):
        line = raw.rstrip("\r")
        mark = _PAIR_RE.match(line)
        if mark:
            pair, item, inside = "" if mark["close"] else mark["name"], None, False
        elif not pair and line.startswith("## "):
            section = line[3:].split("<!--")[0].strip().lower()
        indent, bare = len(line) - len(line.lstrip()), line.strip()
        if pair == "steps" and bare:
            if indent == 0:
                inside, item = bool(_STEP_RE.match(line)), None
            elif _LABEL_RE.match(bare) and (item is None or indent <= item):
                item = indent
            elif item is not None and indent <= item:
                item = None
        is_free = not mark and not pair and not section.startswith(("verification commands", "success criteria"))
        rest.append(line if is_free else "")
        steps.append(line if pair == "steps" and not mark and inside and item is None else "")
        checks.append(_QUOTE_RE.sub("", line) if pair == "checks" and not mark else "")
    # A note of the template says how to fill a place, and orders nothing.
    kept = _NOTE_RE.sub(lambda note: "\n" * note[0].count("\n"), "\n".join(rest))
    return kept, "\n".join(steps), "\n".join(checks)


def _spellings(command, up) -> set:
    """The spellings of a command: as typed, and with the values that a reader and the build put into it."""
    from plan_fields import _spread, substitute
    found = {command}
    with contextlib.suppress(Exception):  # the typed spelling stays, and the build reports a fault of a citation
        found.add(_spread(command, up))
        found.add(substitute(command, up["plan"], up["task"], True)[0])
    return found


def _held_commands(up, checks) -> set:
    """Each command of the runs and the checks of a task, whole, and each part of a chain or a line of it."""
    import scaffold_plan as sp
    task, found = up["task"], [checks]
    typed = [run.get("command") for step in sp._rows(task, "steps") for run in sp._rows(step, "runs")]
    for criterion in sp._rows(task, "criteria"):
        typed += [check["command"] if sp._is_text(check.get("command")) else sp._claimed_command(check, up) for check in sp._rows(criterion, "checks")]
    for command in typed:
        if sp._is_text(command):
            found += _spellings(command, up)
    return {_folded(part) for command in found for part in (command, *_CHAIN_RE.split(re.sub(r"\\\r?\n", " ", command)))}


def loose_commands(up, text="") -> list:
    """A ``Loose`` for each command that a step text or the task file holds, and no run and no check of the task. One command counts once."""
    import scaffold_plan as sp
    rest, steps, checks = _authored(text)
    seen, found, typed = _held_commands(up, checks), [], up["task"].get("steps")
    rows = [(command, number, 1) for number, step in enumerate(typed if isinstance(typed, list) else []) if isinstance(step, dict) and sp._is_text(step.get("text"))
            for command, _line in _commands_in(step["text"], True)]
    rows += [(command, None, line) for part, fences in ((steps, True), (rest, False)) for command, line in _commands_in(part, fences)]
    for command, step, line in rows:
        spelled = {_folded(own) for own in _spellings(command, up)}
        if not spelled & seen:
            found.append(Loose(command, step, line))
        seen |= spelled
    return found
