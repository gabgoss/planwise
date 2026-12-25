#!/usr/bin/env python3
"""Lint check that reports a gate path whose first segment is an alias no shell expands.

``lint_verification_gates`` imports ``CHECKS`` from this module and extends its
``CHECK_REGISTRY`` with it. This module imports nothing from the linter: the
linter runs as ``__main__`` when invoked as a script, so importing it here would
load a second copy that imports this module half-initialised.

Check 87 reads every extracted command, a gate or not and with a template slot or
not. It reads only path operands that hold a ``/``: the pattern files of a search
command and its files after the pattern, also behind ``xargs``, ``find -exec`` or
``timeout``; every positional of another command; the ``-C`` directory and the
paths after ``--`` of a git command; and the ``path=`` value of a native ``Grep``
or ``Glob`` call. ``echo`` and ``printf`` read no path, ``test`` reads one only
after a file operator, and an output redirection writes its file. It judges the
text before the first ``/``, in three forms.

- ``$NAME`` or ``${NAME}``: ERROR. A shell command is exempt for a name inside
  single quotes, a name the shell or the environment sets, a name the same line
  sets, and a command whose variables have no static value, whose refusal names
  them. A declared ``NAME=value`` is already substituted. A native tool expands
  nothing, so there every name counts.
- ``{NAME}`` or ``<NAME>``, where ``NAME`` is one capital and then up to three
  capitals or digits: ERROR, because the dispatcher fills only ``{plugin_root}``.
- A bare segment that names no file or folder under the task file's folder, any
  folder above it, the declared ``**Working directory:**``, an earlier ``cd`` of
  the line or the command's ``git -C`` directory, and that either has that shape or is defined by the task
  file as ``NAME`` stands for a path: WARNING, because a later task may create
  the folder. The plan's Output lines are not read, because an Output line that
  writes the alias would hide it.

It writes one finding for each command line and severity. It does not see an
alias with no ``/`` after it, a path inside a quoted script, or an alias in a
``pattern=`` value.
"""

import re
import sys
from itertools import pairwise
from pathlib import Path

sys.dont_write_bytecode = True

from lint_gate_checks_commands import _git_subcommand, _pipelines, _tokens
from lint_gate_checks_layers import _UNEXPANDED_ALIAS_RE
from lint_gate_checks_measure import (
    _ENVIRONMENT_NAME_RE,
    _SHELL_SET_NAMES,
    _expanding_names,
    _names_set_by_stage,
    _stage_words,
)
from lint_gate_checks_plan import _resolve_dir, _verification_sections
from lint_gate_checks_verify import SEVERITY_ERROR, SEVERITY_WARNING, _finding

_NATIVE_TOOLS = ("Grep", "Glob")
# One ``key=value`` argument of a native call. Matching them in order keeps a
# ``path=`` inside a quoted pattern part of that pattern.
_NATIVE_ARG_RE = re.compile(r"""([-\w]+)\s*=\s*(?:'([^']*)'|"([^"]*)"|([^\s'"`]+))""")

# Commands whose arguments are text, not paths.
_TEXT_COMMANDS = frozenset({"echo", "printf"})
# Commands whose first positional is a pattern, and the commands that run one.
_SEARCH_COMMANDS = frozenset({"grep", "egrep", "fgrep", "rg"})
_WRAPPER_COMMANDS = frozenset({"xargs", "find", "timeout", "env", "nice", "stdbuf", "sudo"})
# ``test`` reads a path only after a file operator. Its other words are strings.
_TEST_COMMANDS = frozenset({"test", "[", "[["})
_FILE_OPERATORS = frozenset({"-e", "-f", "-d", "-s", "-r", "-w", "-x", "-L", "-h"})
_FOLDER_COMMANDS = frozenset({"cd", "pushd"})
# Search options whose value is the next word. A short option may end a cluster.
_SEARCH_VALUE_LETTERS = frozenset("efABCmdDgtT")
_SEARCH_VALUE_OPTIONS = frozenset({
    "--regexp", "--file", "--glob", "--type", "--type-not", "--include", "--exclude", "--exclude-dir",
    "--max-count",
})
# A template slot such as ``<NAME>``, which is no redirection.
_ANGLE_SLOT_RE = re.compile(r"<[^<>\s'\"|;&]+>")
_SLOT_SEGMENT_RE = re.compile(r"^(?:\{([^{}]+)\}|<([^<>]+)>)$")
_VARIABLE_SEGMENT_RE = re.compile(r"^\$(?:\{([A-Za-z_]\w*)\}|([A-Za-z_]\w*))")
# Characters that mark a segment as no plain folder name.
_NOT_BARE = frozenset("$<>{}*?:\"'`()=,")


def _search_operands(words) -> list:
    """The file operands of a ``grep`` or ``rg`` stage: every pattern file, and every
    positional after the pattern, or every positional when an option gives the pattern."""
    positionals, files, has_pattern, value_of = [], [], False, ""
    for word in words[1:]:
        if value_of:
            if value_of == "f":
                files.append(word)
            value_of = ""
        elif word in _SEARCH_VALUE_OPTIONS:
            value_of = {"--regexp": "e", "--file": "f"}.get(word, "-")
            has_pattern = has_pattern or value_of in ("e", "f")
        elif word.startswith(("--regexp=", "--file=")):
            has_pattern = True
            if word.startswith("--file="):
                files.append(word.partition("=")[2])
        elif word.startswith("-") and not word.startswith("--") and len(word) > 1:
            if word[-1] in _SEARCH_VALUE_LETTERS:
                value_of = word[-1]
                has_pattern = has_pattern or value_of in ("e", "f")
            elif word.startswith("-e"):
                has_pattern = True
        elif not word.startswith("-"):
            positionals.append(word)
    return files + (positionals if has_pattern else positionals[1:])


def _end_of_word(text: str, index: int) -> int:
    """The index after the shell word that starts at ``index``, quoted spans included."""
    quote = ""
    while index < len(text):
        char = text[index]
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"":
            quote = char
        elif char.isspace() or char in ";|&<>()":
            break
        index += 1
    return index


def _without_redirections(text: str) -> str:
    """``text`` without its redirections, read before the quotes are removed, so a
    quoted ``>`` stays part of its word. The target of an input redirection is a file
    the command reads, so it stays. A ``<NAME>`` slot is no redirection."""
    out, quote, index = [], "", 0
    while index < len(text):
        char = text[index]
        if quote:
            quote = "" if char == quote else quote
        elif char == "\\":
            out.append(text[index:index + 2])
            index += 2
            continue
        elif char in "'\"":
            quote = char
        elif char == "<":
            slot = _ANGLE_SLOT_RE.match(text, index)
            if slot:
                out.append(slot.group())
                index = slot.end()
                continue
            operator = len(text[index:]) - len(text[index:].lstrip("<"))
            index += operator
            out.append(" ")
            if operator > 1:  # a here-document mark or a here-string is no file
                while index < len(text) and text[index].isspace():
                    index += 1
                index = _end_of_word(text, index)
            continue
        elif char == ">":
            # The descriptor before the operator, such as ``2>`` or ``&>``, goes with it.
            head = "".join(out)
            out = [re.sub(r"(?:(?<=\s)\d|(?<!&)&)$", "", head)]
            while index < len(text) and text[index] in ">|":
                index += 1
            if text[index:index + 1] == "&":
                index += 1
            while index < len(text) and text[index].isspace():
                index += 1
            index = _end_of_word(text, index)
            out.append(" ")
            continue
        out.append(char)
        index += 1
    return "".join(out)


def _stage_operands(words) -> list:
    """``(operand, git -C directory)`` for each path operand of one stage."""
    if not words or words[0] in _TEXT_COMMANDS:
        return []
    _, at = _git_subcommand(words)
    if at is not None:
        folders = [words[i + 1] for i in range(at) if words[i] == "-C"]
        repo_dir = Path(*folders).as_posix() if folders else None
        paths = words[words.index("--") + 1:] if "--" in words else []
        return [(folder, None) for folder in folders] + [(path, repo_dir) for path in paths]
    name = Path(words[0]).name
    if name in _TEST_COMMANDS:
        return [(word, None) for before, word in pairwise(words) if before in _FILE_OPERATORS]
    search = 0 if name in _SEARCH_COMMANDS else None
    if search is None and name in _WRAPPER_COMMANDS:
        search = next((i for i, word in enumerate(words) if Path(word).name in _SEARCH_COMMANDS), None)
    if search is None:
        return [(word, None) for word in words[1:] if not word.startswith("-")]
    before = [word for word in words[1:search] if not word.startswith("-")]
    return [(word, None) for word in before + _search_operands(words[search:])]


def _operands(command):
    """``(native, [(operand, folders the stage runs in)], names the line sets)`` of one
    command. The folders are the earlier ``cd`` targets of the line, then ``git -C``."""
    text = command.command.strip()
    if text.split(None, 1)[:1] in [[name] for name in _NATIVE_TOOLS]:
        values = [
            (next(value for value in match.groups()[1:] if value is not None), ())
            for match in _NATIVE_ARG_RE.finditer(text)
            if match.group(1) == "path"
        ]
        return True, values, set()
    found, set_names, entered = [], set(), []
    for stages in _pipelines(_tokens(_without_redirections(command.executed_text)) or []):
        for stage in stages:
            assignments, rest = _stage_words(stage)
            found.extend(
                (operand, (*entered, repo_dir) if repo_dir else tuple(entered))
                for operand, repo_dir in _stage_operands(rest)
            )
            set_names |= _names_set_by_stage(assignments, rest)
            if len(rest) > 1 and rest[0] in _FOLDER_COMMANDS and not rest[1].startswith("-"):
                entered.append(rest[1])
    return False, found, set_names


class _TaskFile:
    """What the check reads from one task file: its folder and the folders above
    it, its declared working directories and its alias definitions."""

    def __init__(self, path: Path, plan_root: Path):
        try:
            self.text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            self.text = ""
        folder = path.resolve().parent
        self.bases = [folder, *folder.parents]
        self.plan_root = plan_root
        self.sections = _verification_sections(self.text.split("\n"))

    def working_directories(self, line: int) -> list:
        """The directory declared by the section that holds ``line``, else every
        declared directory of the file."""
        own = [s for s in self.sections if any(number == line for number, _ in s["commands"])]
        declared = [s["field"][0] for s in (own or self.sections) if s["field"]]
        return [found for name in declared if (found := _resolve_dir(name, self.plan_root)) is not None]

    def names_an_entry(self, segment: str, line: int, folders: tuple) -> bool:
        """True when ``segment`` is a file or folder under a folder the path may start in."""
        bases = self.bases + self.working_directories(line)
        try:
            for folder in folders:
                bases = bases + [base / folder for base in bases if (base / folder).is_dir()]
            return any((base / segment).exists() for base in bases)
        except OSError:
            return True

    def defines(self, name: str) -> bool:
        """True when the file says that ``name`` stands for a path."""
        return re.search(
            r"`\$?" + re.escape(name) + r"`\s*(?:=|:|\bis\b|\bstands for\b)\s*`[^`\n]*/[^`\n]*`", self.text
        ) is not None


def _alias(operand: str, native: bool, set_names: set, expanding: set, refused: bool,
           task: _TaskFile, line: int, folders: tuple):
    """``(severity, description)`` when the first segment of ``operand`` is an alias
    no shell expands, else None."""
    segment, slash, _ = operand.partition("/")
    if not slash or not segment or "://" in operand:
        return None
    variable = _VARIABLE_SEGMENT_RE.match(segment)
    if variable:
        name = variable.group(1) or variable.group(2)
        if not native and (
            refused
            or name not in expanding
            or name in set_names
            or name in _SHELL_SET_NAMES
            or _ENVIRONMENT_NAME_RE.match(name)
            # ``$env:NAME`` is a PowerShell drive variable.
            or segment[variable.end():].startswith(":")
        ):
            return None
        why = "a variable no native tool expands" if native else "a variable the task file does not declare"
        return SEVERITY_ERROR, f"'{variable.group(0)}' in {operand!r} ({why})"
    slot = _SLOT_SEGMENT_RE.match(segment)
    if slot:
        name = slot.group(1) or slot.group(2)
        if not _UNEXPANDED_ALIAS_RE.match(f"{name}/"):
            return None
        return SEVERITY_ERROR, f"'{segment}' in {operand!r} (a slot the dispatcher does not fill)"
    if _NOT_BARE & set(segment) or segment.startswith((".", "-", "~")):
        return None
    if not (_UNEXPANDED_ALIAS_RE.match(f"{segment}/") or task.defines(segment)):
        return None
    if task.names_an_entry(segment, line, folders):
        return None
    return SEVERITY_WARNING, f"'{segment}' in {operand!r} (a bare name that is no file or folder)"


def _check87_path_alias_no_shell_expands(context) -> list:
    """Check 87 -- a gate path starts with an alias no shell expands
    (gate-command-semantics.md §10.8). The module docstring states the operands it
    reads, the three forms, their severities and what it cannot see.
    """
    plan_root = Path(context.plan_root)
    tasks: dict = {}
    findings = []
    for command in context.commands:
        native, operands, set_names = _operands(command)
        if not any("/" in operand for operand, _ in operands):
            continue
        task = tasks.get(command.path)
        if task is None:
            task = tasks[command.path] = _TaskFile(command.path, plan_root)
        expanding = set() if native else _expanding_names(command.executed_text)
        refused = bool(command.resolve_refusal)
        aliases: dict = {}
        for operand, folders in operands:
            found = _alias(operand, native, set_names, expanding, refused, task, command.line, folders)
            if found:
                aliases.setdefault(found[0], {})[found[1]] = None
        for severity, described in aliases.items():
            remedy = (
                "Write the path from the working directory, because a native tool expands nothing."
                if native else
                "Write the path from the working directory, or declare NAME=<path> in a bash fence "
                "of the task file and write $NAME."
            )
            findings.append(_finding(
                check=87, severity=severity, file=command.file, line=command.line, command=command.command,
                message=(
                    f"A path starts with an alias that no shell expands: {'; '.join(described)}. {remedy} "
                    "A Write-Set legend or a prose definition reaches no shell and no linter"
                ),
            ))
    return findings


CHECKS = [_check87_path_alias_no_shell_expands]
