#!/usr/bin/env python3
"""Detect verification gates that cannot answer the question they were written to answer.

A verification gate exists to establish one thing: did the work happen? It does
that only when its value differs before and after the work. A gate whose
pre-edit value already satisfies its post-edit expectation, whose pattern can
never match under the interpreter it runs in, or whose target file no longer
owns the thing being asserted, passes whether or not the work was done. A gate
that cannot fail is indistinguishable, downstream, from a gate that verified
something.

This module has two halves.

``extract_commands``
    Walks a plan tree and pulls every command out of task files'
    ``Verification Commands`` Before/After blocks and out of exit-criteria
    sections, preserving each command verbatim and carrying the provenance a
    finding needs in order to name its source: file, line, block, trailing
    comment, and adjacent annotation line.

``run_command``
    Runs a command only when its executable is one of five read-only names, and
    a ``git`` command only when ``lint_gate_git_policy`` admits its subcommand
    and flags. Anything else is refused, reported, and never run.

The executor is a security boundary, not a convenience. Its input is command
text lifted verbatim out of markdown that a person or an agent wrote, which
makes it untrusted by construction however trustworthy the author was. The
rules are absolute:

* Five bare executable names are allowed. Nothing else, ever. ``git`` is
  allowed only for the read-only queries its policy module names.
* Refusal is the default. The predicate is "is this on the allowlist?", never
  "is this on a denylist?". A path form of an allowed name is refused too, so
  the allowlist cannot be widened by spelling.
* No interpreter. A command is tokenised into an argument vector and run
  directly, so metacharacters in a plan file stay inert instead of being
  interpreted on the author's behalf.
* A command carrying an unquoted metacharacter -- a pipeline, a redirection, a
  chain, a substitution, an expansion, a wildcard -- is refused whole. It is
  never decomposed and partly run. One rewrite happens before this scan: a
  variable the gate's own task file declares with a literal value is
  substituted (``lint_gate_variables``). The substituted command then meets the
  scan and the allowlist like any other. No environment variable is read.
* A native ``Grep`` or ``Glob`` tool call is decided in-process and reaches no
  interpreter and no process, so those characters are data in it.
* No bypass. No argument, no attribute, and no environment variable re-enables
  a refused command.
* A refused command is UNCERTAIN, never a pass. Reporting "no finding" for a
  command nobody ran would let a clean report stand over gates nobody
  inspected, which is the single failure mode that makes the whole tool
  unsound.

Four allowed executables read and none writes, so their read-only behaviour
follows from the allowlist itself. ``git`` can write, so it runs with the
hardened argument vector and environment from ``lint_gate_git_policy``.

The checks are registered separately in ``CHECK_REGISTRY``; this module
supplies the extraction and execution substrate they are built on.
"""

import argparse
import os
import re
import shlex
import subprocess
import sys
import traceback
import warnings
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from itertools import pairwise
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__
from dispatch_preflight import (
    _SESSION_ID,
    depends_entries,
    header_field,
    named_producers,
    runs_on,
    step_key,
    write_targets,
)
from lint_gate_checks_commands import (
    _EMPTY_EXPECT_RE,
    _WORDED_EXPECT_RE,
    _Expectation,
    _grep_digit_escape_as_letter,
    _is_task_file,
    _norm,
)
from lint_gate_checks_commands import _is_absence_gate as _is_absence_note
from lint_gate_checks_commands import _parse_expectation as _expectation_of
from lint_gate_checks_plan import _gate_bases, _lines, _output_paths, _repo_root
from lint_gate_checks_verify import _session_state_reader
from lint_gate_git_policy import git_refusal, hardened_git_argv_env
from lint_gate_glob_tool import measured_value as glob_tool_measured_value
from lint_gate_glob_tool import parse_glob_call, run_glob_call
from lint_gate_grep_tool import (
    grep_call_files,
    grep_call_scope,
    locate_relative_path,
    name_filter,
    parse_grep_call,
    run_grep_call,
    saw_no_file,
    shell_grep_files,
    shell_grep_scope,
    translate_posix_classes,
)
from lint_gate_grep_tool import measured_value as grep_tool_measured_value

# The note grammar holds the deferral phrases, so that each is written once.
from lint_gate_notes import DEFERRAL_RE as _PRE_EDIT_DEFERRAL_RE
from lint_gate_notes import control_status, parse_control, run_control, shell_stages
from lint_gate_tool_calls import (
    GLOB_FOLDER_LED_MESSAGE,
    GLOB_TOOL_CALL_RE,
    GREP_ALTERNATION_MESSAGE,
    GREP_TOOL_CALL_RE,
    glob_folder_led_call,
    grep_alternation_call,
    iter_tool_calls,
)
from lint_gate_variables import METACHARACTERS as _METACHARACTERS
from lint_gate_variables import declared_variables, substitute
from markdown_parser import is_section_boundary

# The whole allowlist. Five bare names, each of which only ever reads. Four of
# them read by construction. ``git`` reads only through the subcommand-and-flag
# policy in ``lint_gate_git_policy``, which ``_argv_refusal`` applies.
ALLOWED_EXECUTABLES = frozenset(
    {
        'git',
        'grep',
        'wc',
        'ls',
        'test',
    }
)

DEFAULT_TIMEOUT_SECONDS = 30

SEVERITY_ERROR = "ERROR"
SEVERITY_WARNING = "WARNING"
SEVERITY_UNCERTAIN = "UNCERTAIN"

# A command that could not be run has no verdict, so it reports the same value
# as a check that could not reach one. There is deliberately no passing
# disposition in this module: nothing here may conclude that a gate is fine.
DISPOSITION_UNCERTAIN = SEVERITY_UNCERTAIN

BLOCK_BEFORE = "Before"
BLOCK_AFTER = "After"
BLOCK_EXIT_CRITERION = "exit-criterion"

_SECTION_VERIFICATION = "verification-commands"
_SECTION_EXIT_CRITERIA = "exit-criteria"

# Native tool calls, decided in-process. None is an executable.
_NATIVE_TOOLS = frozenset({"Grep", "Glob"})

# ``_METACHARACTERS``, imported above, holds the characters that would change a
# command's meaning if an interpreter ever saw them. Their presence outside
# quotes refuses the command whole. Substitution stays live inside double
# quotes, so it is refused there too.
_INTERPOLATING = frozenset("$`")

_HEADING_RE = re.compile(r"^(#{1,6})\s+\S")
_BLOCKQUOTE_RE = re.compile(r"^\s*>[ \t]?")
_BLOCK_LABEL_RE = re.compile(r"^\*\*(Before|After)\b", re.IGNORECASE)
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")

# An unresolved template slot is not a command. Recognising one keeps a
# template's illustrative Before/After block from being linted as though an
# author had written a real gate there. ``${NAME}`` is a shell variable, not a
# slot.
_PLACEHOLDER_RE = re.compile(r"(?<!\$)\{[^{}]*\}|<[^<>\s][^<>]*>")

# A brace group that belongs to a pattern and is no slot: a regex quantifier
# (``{2}``, ``{1,3}``) or a comma list with no space (``{py,md}``).
_PATTERN_BRACE_RE = re.compile(r"\{(?:\d+(?:,\d*)?|,\d+|[^{}\s]*,[^{}\s]*)\}")

# A brace group is a slot until it proves that it is code. The first patterns hold for a
# group in any place: a closed shell group ``{ ls; }``, a PowerShell block
# ``{ $_.Name }`` and a brace range ``{1..5}``.
_SHELL_GROUP_RE = re.compile(r"\{\s.*;\s*\}|\{.*\$_\b.*\}|\{(?:\d+\.\.\d+|[A-Za-z]\.\.[A-Za-z])\}", re.DOTALL)

# The empty braces and the tokens of ``parallel``, and the programs that fill them.
_FILLED_BRACE_RE = re.compile(r"\{(?:\.|//?|/\.)?\}")
_FILLER_RE = re.compile(r"(?:^|[\s|;&(])(?:xargs|parallel|find|fd)\s")

# A git revision suffix: ``HEAD^{commit}`` or ``@{u}``.
_REVISION_BRACE_RE = re.compile(
    r"(?<=[\w@}>]\^)\{(?:commit|tree|blob|tag|object)\}|(?<=@)\{(?:u|upstream|push|\d[^{}]*)\}"
)

# An awk, jq or Python program, and a search pattern, stand inside quotes. The patterns
# from here on read the text of a quoted group only.

# A search pattern: ``{\w+\}`` or the start of ``{[^}]+}``.
_REGEX_TEXT_RE = re.compile(r"\\[wdsWDS]|\[\^")

# A quoted string: ``"a b"`` in ``{print "a b" n}``.
_QUOTED_RE = re.compile(r"""\\?"[^"]*"|'[^']*'""")

# The words of awk and Python, and two other words with only a space between them. Two
# such words are the mark of prose, as in ``{print the path}``.
_KEYWORD_RE = re.compile(r"\b(?:printf?|exit|next|if|else|while|for|in|delete|return|not|and|or)\b")
_PROSE_RE = re.compile(r"\w[ \t]+\w")

# One awk statement, with each string emptied: ``print n+0``, ``n++``, ``max=NR`` or ``if (NR==1) next``.
_STATEMENT_RE = re.compile(
    r"next|exit(?:\s+\d+)?|printf?(?:[\s(\"].*)?|\w+(?:\[[^\]]*\])?(?:\+\+|--)|g?sub\(.*\)"
    r"|\$?\w+(?:\[[^\]]*\])?\s*(?:[-+*/%^]=.*|=\s*(?:-?\d+|\"\"|(?:NR|NF|FNR|FILENAME)\b.*))"
    r"|(?:if|while|for)\s*\(.*(?:[=<>!~]|\sin\s).*",
    re.DOTALL,
)

# A field of awk: ``$1``, ``$NF`` or ``$(NF-1)``.
_FIELD_RE = re.compile(r"\$(?:\d|\(|N[FR]\b)")

# The first entry of a jq or Python object: ``{a: .b}``, ``{"a": x}`` or ``{a: 1, b: .c}``.
_OBJECT_RE = re.compile(
    r"""(?:\\?"[^"]*"|'[^']*')\s*[:,]"""
    r"""|\w+:\s*(?:\.[\w.\[\]]*(?:\s*\|[^,]*)?|\$\w+|\\?"[^"]*"|'[^']*'|-?\d+(?:\.\d+)?|true|false|null)\s*(?:,|$)"""
)

# A Python comprehension: ``{a for a, b in rows}``. Its first part uses a loop variable.
_COMPREHENSION_RE = re.compile(r"(.*?\S)\s+for\s+(\w+(?:\s*,\s*\w+)*)\s+in\s", re.DOTALL)

# Two redirects that read as one angle slot: ``<in >`` in ``sort <in >out``. A target
# follows the ``>``. With a space before the target, or with a descriptor as in
# ``<a.md 2>err.txt``, the first word must look like a path. After a descriptor, a target
# that opens with ``/`` or ``.`` can be the rest of a path, as in ``<docs/step 2>/x.md``.
_REDIRECT_RE = re.compile(
    r"<[^<>\s]+\s+>(?=>?&?[\"']?[\w./$~{])"
    r"|<[^<>\s]*[./][^<>\s]*\s+(?:[012]?>(?=>?&?\s*[\"']?[\w$~{]|>?\s*[\"']?/(?:dev|tmp)/)|[012]?>(?=>?\s+[\"']?[./]))"
)


def _is_program(text: str) -> bool:
    """True when the text of a quoted brace group is code of awk, jq, Python or a search pattern."""
    if not text or _REGEX_TEXT_RE.match(text):
        return True
    bare = _QUOTED_RE.sub('""', text)
    found = _COMPREHENSION_RE.match(bare)
    if found and not _PROSE_RE.search(found[1]):
        return not set(re.findall(r"\w+", found[1])).isdisjoint(re.findall(r"\w+", found[2]))
    if _PROSE_RE.search(_KEYWORD_RE.sub(",", bare)):
        return False
    return bool(
        _FIELD_RE.search(bare)
        or _OBJECT_RE.match(text)
        or any(_STATEMENT_RE.fullmatch(part.strip()) for part in re.split(r"[;\n]", bare))
    )


def _is_slot(found: re.Match, masked: str) -> bool:
    """True when a ``_PLACEHOLDER_RE`` match is a template slot, not shell text.

    ``masked`` is the text with its quoted spans blanked.
    """
    text, command, at = found.group(), found.string, found.start()
    if text.startswith("<"):
        return not _REDIRECT_RE.match(command, at)
    if _PATTERN_BRACE_RE.fullmatch(text) or _SHELL_GROUP_RE.fullmatch(text) or _REVISION_BRACE_RE.match(command, at):
        return False
    if text.endswith("\\}") and command[:at].endswith("\\"):
        return False
    if _FILLED_BRACE_RE.fullmatch(text) and _FILLER_RE.search(command):
        return False
    return masked[at] != " " or not _is_program(text[1:-1].strip())


def _holds_slot(text: str) -> bool:
    """True when the text holds an unresolved template slot.

    Shell text can hold a slot too, as in ``{ wc -l <path>; }``, so the search
    goes on inside a match that is no slot.
    """
    found = _PLACEHOLDER_RE.search(text)
    masked = _scan(text).masked if found else ""
    while found and not _is_slot(found, masked):
        found = _PLACEHOLDER_RE.search(text, found.start() + 1)
    return found is not None


# The one template slot the linter can resolve: a task file keeps the literal
# token in its gates, and the dispatcher fills it with the root of the plugin
# the linter itself runs from. Resolving it keeps such a gate in the coverage
# denominator and in front of the static checks instead of skipping it.
_PLUGIN_ROOT_TOKEN = "{plugin_root}"
_PLUGIN_ROOT = Path(__file__).resolve().parent.parent.as_posix()

# A command-shaped inline span: a bare lowercase executable name followed by at
# least one argument. A bare path, a table cell, and a lone token are not
# commands and must not be treated as though somebody meant to run them.
_COMMAND_SHAPED_RE = re.compile(r"^[a-z][a-z0-9_.-]*\s+\S")


@dataclass
class _Scan:
    """Where the quoting boundaries fall in one line of command text."""

    comment_at: int
    metacharacters: list
    unterminated: bool
    masked: str


def _scan(text: str) -> _Scan:
    """Locate the trailing comment and any live metacharacters in ``text``.

    Quoting is honoured the way an interpreter would honour it, because that is
    the only reading under which "outside a quoted pattern" means anything: a
    wildcard inside a search pattern is data, and the same wildcard outside one
    would be expanded. ``masked`` returns the text with quoted spans blanked to
    spaces and its length preserved, so a caller can search the unquoted
    regions by index without re-deriving the boundaries.
    """
    metacharacters: list = []
    masked = list(text)
    comment_at = -1
    quote = ""
    index = 0
    length = len(text)

    while index < length:
        char = text[index]
        if quote == "'":
            masked[index] = " "
            if char == "'":
                quote = ""
        elif quote == '"':
            masked[index] = " "
            if char == "\\" and index + 1 < length:
                masked[index + 1] = " "
                index += 2
                continue
            if char == '"':
                quote = ""
            elif char in _INTERPOLATING:
                metacharacters.append(char)
        else:
            if char == "\\" and index + 1 < length:
                # An escaped character is literal, so it changes nothing.
                index += 2
                continue
            if char in ("'", '"'):
                quote = char
                masked[index] = " "
            elif char == "#" and (index == 0 or text[index - 1].isspace()):
                comment_at = index
                break
            elif char in _METACHARACTERS:
                metacharacters.append(char)
        index += 1

    return _Scan(comment_at, metacharacters, bool(quote), "".join(masked))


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
    command reads has no static value.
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


def _strip_blockquote(line: str) -> str:
    """Drop one level of blockquote marker, leaving the content untouched."""
    match = _BLOCKQUOTE_RE.match(line)
    return line[match.end():] if match else line


def _relative_name(path: Path, plan_root: Path) -> str:
    try:
        return path.relative_to(plan_root).as_posix()
    except ValueError:
        return path.name


def _section_for_heading(stripped: str) -> str | None:
    """Classify a heading, or return None when it opens neither section.

    The heading text must *begin* with the section name. A prose heading that
    merely mentions one -- a document title naming its subject, say -- opens
    nothing, which is the difference between reading a plan's gates and reading
    every document that talks about gates.
    """
    text = stripped.lstrip("#").strip().lower()
    if text.startswith("verification commands"):
        return _SECTION_VERIFICATION
    if text.startswith("exit criteria"):
        return _SECTION_EXIT_CRITERIA
    return None


def _build_command(line: str, rel: str, path: Path, number: int, block: str):
    """Split one source line into command text, trailing comment, provenance."""
    scan = _scan(line)
    head = line if scan.comment_at < 0 else line[: scan.comment_at]
    comment = "" if scan.comment_at < 0 else line[scan.comment_at:].strip()
    head = head.replace(_PLUGIN_ROOT_TOKEN, _PLUGIN_ROOT)
    command = head.rstrip()
    if not command.strip():
        return None
    return ExtractedCommand(
        file=rel,
        path=path,
        line=number,
        block=block,
        command=command,
        comment=comment,
        raw=line,
        # Searched over the UNMASKED command text, not scan.masked: a
        # template placeholder ({ABBREV}, {NN}) normally lives inside a
        # quoted grep pattern, and the masking pass blanks quoted spans to
        # spaces -- which would make exactly that, the normal place for a
        # placeholder to live, invisible to this check. `{plugin_root}` is
        # resolved above first; any other {...} or <...> slot still marks the
        # gate as a placeholder.
        is_placeholder=_holds_slot(head),
    )


def _exit_criterion_commands(line: str, rel: str, path: Path, number: int) -> list:
    """Pull command-shaped text out of one exit-criterion line.

    Exit criteria are prose, so a command usually arrives inside an inline code
    span alongside file names, verdict tokens and table fragments that are not
    commands at all. Those are filtered by shape rather than by guesswork.
    """
    found = []
    for span in _INLINE_CODE_RE.findall(line):
        candidate = span.strip()
        if not _COMMAND_SHAPED_RE.match(candidate):
            continue
        command = _build_command(candidate, rel, path, number, BLOCK_EXIT_CRITERION)
        if command is not None:
            found.append(command)
    if found:
        return found

    stripped = line.strip()
    if stripped.startswith(("-", "*", "|", ">", "#", "`")):
        return []
    if not _COMMAND_SHAPED_RE.match(stripped):
        return []
    command = _build_command(line, rel, path, number, BLOCK_EXIT_CRITERION)
    return [command] if command is not None else []


def _quote_closes_in_fence(lines: list, index: int) -> bool:
    """True when the quote left open on ``lines[index]`` closes before the fence ends.

    A stray quote in a one-line command must not swallow the gates after it, so
    a line is joined with its successors only when the join is known to close.
    Otherwise the line stays a command of its own and the resolver refuses it
    as an unterminated quote, as it always has.
    """
    joined = _strip_blockquote(lines[index]).rstrip()
    for raw in lines[index + 1:]:
        line = _strip_blockquote(raw).rstrip()
        if line.strip().startswith("```"):
            return False
        joined = joined + "\n" + line
        if not _scan(joined).unterminated:
            return True
    return False


def _is_labelled(command) -> bool:
    """True when a command already has its own annotation: a trailing comment, a
    line below it or a marker above it that records a value, carries the marker or
    states an expectation. A prose comment is not one."""
    note = _note_for(command)
    return bool(
        _PRE_EDIT_RE.search(note)
        or _BASELINE_RE.search(note)
        or _INVARIANT_MARKER_RE.search(note)
        or _states_expectation(note)
        or _EXPECT_WORDING_RE.search(note)
    )


def _attach_comment(previous, stripped: str, held: str) -> str:
    """Give a standalone comment line of a fence to its command, and return the
    marker text still held for the next command. ``previous`` is the command above,
    or a backlog item gate of the same shape, or None.

    A comment annotates the command above it. A line that opens with the
    ``invariant:`` marker belongs to the command below it when no command
    precedes it, or when the command above has its own annotation. The comment
    lines under a held marker go with it.
    """
    marker = _INVARIANT_MARKER_RE.match(stripped.lstrip("#").lstrip(" *"))
    if held or (marker and (previous is None or _is_labelled(previous))):
        return f"{held} {stripped}".strip()
    if previous is not None:
        if previous.annotation == previous.above:
            previous.annotation = f"{stripped} {previous.above}".strip()
        elif _INVARIANT_MARKER_RE.search(stripped):
            previous.annotation = f"{previous.annotation} {stripped}"
    return held


def _take_held(command, held: str) -> str:
    """Give ``command`` the marker text written above it. Returns the empty
    string, which clears what was held."""
    if held:
        command.annotation = command.above = held
    return ""


def _close_held(previous, held: str) -> str:
    """At the end of a fence, give marker text with no command below it to the
    command above. Returns the empty string, which clears what was held."""
    if held and previous is not None:
        previous.annotation = f"{previous.annotation} {held}".strip()
    return ""


def _extract_from_file(path: Path, plan_root: Path, text: str) -> list:
    """Extract every command from one markdown file."""
    rel = _relative_name(path, plan_root)
    found: list = []
    section: str | None = None
    pending_block: str | None = None
    fence_block: str | None = None
    in_fence = False
    previous: ExtractedCommand | None = None
    # A quoted argument can span lines (``python -c "`` followed by a script
    # body). The lines of one such command are held here, with the number of
    # the first, until the quote closes -- otherwise each continuation line
    # would be linted as a command of its own.
    open_lines: list = []
    open_start = 0
    # A marker line waiting for the command below it, and whether the label of
    # the open fence names its gates invariants. Neither outlives its fence.
    held = ""
    label_named = fence_named = False
    # How many commands were found before the open fence.
    fence_start = 0

    lines = text.split("\n")
    for number, raw in enumerate(lines, start=1):
        line = _strip_blockquote(raw).rstrip()
        stripped = line.strip()

        if in_fence:
            if open_lines:
                open_lines.append(line)
                joined = "\n".join(open_lines)
                if _scan(joined).unterminated:
                    continue
                command = _build_command(joined, rel, path, open_start, fence_block)
                open_lines = []
                if command is not None:
                    held = _take_held(command, held)
                    command.label_names_invariant = fence_named
                    found.append(command)
                    previous = command
                continue
            if stripped.startswith("```"):
                in_fence = False
                fence_block = None
                # A prose line can clear ``previous``, so read the fence's own list.
                held = _close_held(found[-1] if len(found) > fence_start else None, held)
                previous = None
                continue
            if not stripped:
                continue
            if section == _SECTION_EXIT_CRITERIA:
                if stripped.startswith("#"):
                    # A standalone comment line annotates a gate, as it does
                    # in an After block. Only a line that records a pre-edit
                    # value, states an expectation or carries the marker does: a
                    # prose comment would turn a command with no stated
                    # expectation into a gate.
                    if (
                        _PRE_EDIT_RE.search(stripped)
                        or _INVARIANT_MARKER_RE.search(stripped)
                        or _parse_expectation(stripped) is not None
                    ):
                        held = _attach_comment(previous, stripped, held)
                    continue
                commands = _exit_criterion_commands(line, rel, path, number)
                if commands:
                    held = _take_held(commands[0], held)
                found.extend(commands)
                previous = commands[-1] if commands else None
                continue
            if fence_block is None:
                continue
            if stripped.startswith("#"):
                # A standalone comment line annotates the command above it --
                # this is where a recorded pre-edit value lives. A marker line
                # may belong to the command below instead.
                held = _attach_comment(previous, stripped, held)
                continue
            if _scan(line).unterminated and _quote_closes_in_fence(lines, number - 1):
                open_lines = [line]
                open_start = number
                continue
            command = _build_command(line, rel, path, number, fence_block)
            if command is not None:
                held = _take_held(command, held)
                command.label_names_invariant = fence_named
                found.append(command)
                previous = command
            continue

        heading_match = _HEADING_RE.match(stripped)
        if heading_match and not _is_annotation_comment(stripped):
            heading_section = _section_for_heading(stripped)
            if heading_section is not None:
                # A heading that itself opens a recognized section always
                # takes effect, whatever section (if any) was open before.
                section = heading_section
                pending_block = None
                continue
            if section is not None and len(heading_match.group(1)) > 2:
                # A ###-or-deeper subheading nested inside an already-open
                # Verification Commands / Exit Criteria section does not
                # open a *different* recognized section, so it must be
                # transparent to extraction -- the section stays open
                # through it. Only a top-level (#/##) heading, or one that
                # itself names a recognized section, is a real boundary.
                continue
            section = None
            pending_block = None
            continue
        if is_section_boundary(stripped):
            section = None
            pending_block = None
            continue
        if section is None:
            continue

        if section == _SECTION_VERIFICATION:
            label = _BLOCK_LABEL_RE.match(stripped)
            if label:
                pending_block = (
                    BLOCK_BEFORE if label.group(1).lower() == "before" else BLOCK_AFTER
                )
                bold = _BOLD_SPAN_RE.match(stripped)
                label_named = bool(bold and _INVARIANT_NAME_RE.search(bold.group()))
                continue

        if stripped.startswith("```"):
            in_fence = True
            previous = None
            fence_start = len(found)
            if section == _SECTION_VERIFICATION:
                # A fenced block claims the label above it, once. A block with
                # no label -- an illustrative aside inside the same section --
                # carries no Before/After identity and is not a gate.
                fence_block = pending_block
                pending_block = None
                fence_named = label_named
            else:
                fence_block = BLOCK_EXIT_CRITERION
                fence_named = False
            continue

        if section == _SECTION_EXIT_CRITERIA:
            if _is_annotation_comment(stripped):
                # An annotation line outside a fence belongs to the command on
                # the line above it, and it does not end the section.
                if previous is not None and not previous.annotation:
                    previous.annotation = stripped
                continue
            commands = _exit_criterion_commands(line, rel, path, number)
            found.extend(commands)
            previous = commands[-1] if commands else None

    # A fence the file never closes ends with the file.
    _close_held(found[-1] if len(found) > fence_start else None, held)
    return found


def extract_commands(plan_root) -> list:
    """Walk a plan tree and return every command it states a gate for.

    Each command carries the file, line and block it came from, so a finding
    can cite its source rather than describe it.
    """
    plan_root = Path(plan_root)
    commands: list = []
    for path in sorted(plan_root.rglob("*.md")):
        if not path.is_file():
            continue
        try:
            commands.extend(extract_file_commands(path, plan_root))
        except (OSError, UnicodeDecodeError):
            continue
    return commands


def extract_file_commands(path, plan_root) -> list:
    """Return every command one markdown file states a gate for, with its
    declared variables substituted. Raises OSError or UnicodeDecodeError when
    the file cannot be read."""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    found = _extract_from_file(path, Path(plan_root), text)
    _substitute_variables(found, text)
    return found


def _is_native_call(command_text: str) -> bool:
    """True when the first word of the text is literally a native tool name."""
    return command_text.split(None, 1)[:1] in [[name] for name in _NATIVE_TOOLS]


def _substitute_variables(commands: list, text: str) -> None:
    """Fill ``resolved`` or ``resolve_refusal`` on the shell commands of one file.

    A native tool call is left alone, because the tool expands nothing.
    """
    variables = declared_variables(text, _PLUGIN_ROOT)
    if not variables:
        return
    for command in commands:
        if _is_native_call(command.command):
            continue
        resolved, refusal = substitute(command.command, variables)
        if refusal is not None:
            command.resolve_refusal = refusal
        elif resolved != command.command:
            command.resolved = resolved


_REFUSAL_TAIL = ", so it was not run and this gate could not be checked"


def _refused(detail: str) -> dict:
    """Build the one refusal shape, so every path reports refusal identically."""
    return {
        "executed": False,
        "disposition": DISPOSITION_UNCERTAIN,
        "reason": f"{detail}{_REFUSAL_TAIL}",
    }


def resolve_argv(command_text: str):
    """Tokenise command text into an argument vector, or explain the refusal.

    Returns ``(argv, None)`` when the text is a single plain command, and
    ``(None, reason)`` otherwise. Quotes are resolved here because an argument
    vector is what gets run; the extracted text itself is left verbatim for the
    checks to read.

    A native tool call reaches no interpreter and no process, so its
    metacharacters are data. One exception stays refused: an unquoted backslash
    beside them, which tokenising would drop from the pattern.
    """
    scan = _scan(command_text)
    if scan.unterminated:
        return None, "the command has an unterminated quote"
    data_only = _is_native_call(command_text) and "\\" not in scan.masked
    if scan.metacharacters and not data_only:
        offenders = "".join(sorted(set(scan.metacharacters)))
        return None, (
            f"the command carries unquoted metacharacters ({offenders}) that "
            "would change its meaning under an interpreter"
        )
    try:
        argv = shlex.split(command_text, posix=True)
    except ValueError:
        return None, "the command could not be tokenised into an argument vector"
    if not argv:
        return None, "the command is empty"
    return argv, None


def _argv_refusal(argv) -> str | None:
    """Return why ``argv`` may not run, or None when the allowlist admits it."""
    if not isinstance(argv, (list, tuple)) or not argv:
        return "no command was supplied"
    if not all(isinstance(part, str) for part in argv):
        return "the command is not a list of strings"
    executable = argv[0]
    if not executable:
        return "the command names no executable"
    if "/" in executable or "\\" in executable:
        return (
            f"{executable!r} is a path rather than a bare name, and the "
            "allowlist admits bare names only"
        )
    if executable not in ALLOWED_EXECUTABLES:
        return f"{executable!r} is not on the read-only allowlist"
    if executable == "git":
        return git_refusal(argv)
    return None


def _msys_argv_refusal(argv) -> str | None:
    """Return why an MSYS tool would not receive ``argv`` as written, or None.

    ``noglob`` stops the glob pass and the backslash loss. Two rewrites remain
    under it. A quote character is consumed, so ``it's`` arrives as ``its``.
    An argument that starts with ``@`` is read as a response file and replaced
    by that file's content when the file exists. Either one changes the
    pattern or the path the gate names, so the command is refused.
    """
    for token in argv[1:]:
        if "'" in token or '"' in token:
            return (
                f"the argument {token!r} holds a quote character, which the "
                "Windows tool consumes when it parses its command line"
            )
        if token.startswith("@"):
            return (
                f"the argument {token!r} starts with '@', which the Windows "
                "tool reads as a response file"
            )
    return None


def _msys_noglob_env() -> dict:
    """The child environment for an MSYS tool: the caller's, with ``noglob``
    added to ``MSYS``. An existing ``MSYS`` value is kept."""
    env = dict(os.environ)
    words = env.get("MSYS", "").split()
    if "noglob" not in words:
        words.append("noglob")
    env["MSYS"] = " ".join(words)
    return env


def run_command(argv, *, cwd=None, timeout: int = DEFAULT_TIMEOUT_SECONDS) -> dict:
    """Run ``argv`` if and only if the allowlist admits its executable.

    Returns ``{"executed": True, "returncode", "stdout", "stderr"}`` on a run,
    and the refusal shape -- ``{"executed": False, "disposition": "UNCERTAIN",
    "reason": ...}`` -- otherwise.

    There is no bypass, and adding one would defeat the module. This function
    takes no flag, reads no environment variable, and consults no attribute
    that could re-admit a refused executable; refusal is decided by membership
    in ``ALLOWED_EXECUTABLES`` and by nothing else. ``cwd`` chooses the
    directory a command's relative paths resolve against and ``timeout`` bounds
    how long it may run -- neither influences whether it runs at all.

    The argument vector is passed straight to the operating system, so no
    interpreter ever sees the text and metacharacters cannot take effect.

    Windows needs one more step for the four tools other than ``git``. Git for
    Windows ships them as MSYS programs, and an MSYS program parses its own
    command line when a native process starts it. That parse expands a glob,
    and drops every backslash of an argument that holds a glob character. The
    child therefore runs with ``noglob`` in ``MSYS``, which switches the parse
    off, and ``_msys_argv_refusal`` refuses the arguments the parse still
    rewrites. A native build of one of the tools ignores the variable.
    """
    refusal = _argv_refusal(argv)
    if refusal is not None:
        return _refused(refusal)

    run_argv, run_env = list(argv), None
    if argv[0] == "git":
        run_argv, run_env = hardened_git_argv_env(argv)
    elif _on_windows():
        refusal = _msys_argv_refusal(argv)
        if refusal is not None:
            return _refused(refusal)
        run_env = _msys_noglob_env()

    try:
        completed = subprocess.run(
            run_argv,
            env=run_env,
            cwd=str(cwd) if cwd is not None else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return _refused(f"the command did not finish within {timeout} seconds")
    except OSError as exc:
        return _refused(f"the command could not be started ({exc.strerror or exc})")

    return {
        "executed": True,
        "returncode": completed.returncode,
        "stdout": completed.stdout or "",
        "stderr": completed.stderr or "",
    }


def execute_command(command: ExtractedCommand, *, plan_root=None,
                    timeout: int = DEFAULT_TIMEOUT_SECONDS) -> dict:
    """Resolve one extracted command and run it, or report why it was refused."""
    if command.resolve_refusal:
        return _refused(command.resolve_refusal)
    argv, refusal = resolve_argv(command.executed_text)
    if argv is None:
        return _refused(refusal)
    if command.resolved and argv[0] in _NATIVE_TOOLS:
        return _refused("a variable names a native tool, which no shell can run")
    if argv[0] == "Glob":
        params, refusal = parse_glob_call(argv)
        if params is None:
            return _refused(refusal)
        result, refusal = run_glob_call(params, cwd=plan_root, timeout=timeout)
        return result if result is not None else _refused(refusal)
    if argv[0] == "Grep":
        # A native tool call, not an executable: it is decided in-process and
        # never reaches the allowlist or a subprocess of its own.
        params, refusal = parse_grep_call(argv)
        if params is None:
            return _refused(refusal)
        result, refusal = run_grep_call(params, cwd=plan_root, timeout=timeout)
        return result if result is not None else _refused(refusal)
    return run_command(argv, cwd=plan_root, timeout=timeout)


@dataclass
class LintContext:
    """Everything a check needs, so a new check adds no new plumbing."""

    plan_root: Path
    execute: bool
    commands: list = field(default_factory=list)
    bases: dict = field(default_factory=dict)

    def base_of(self, command) -> Path:
        """The folder ``command`` runs from, and the folder a check reads its
        target from."""
        return self.base_at(command.path, command.line)

    def base_at(self, path: Path, line: int) -> Path:
        """The folder a gate on ``line`` of ``path`` runs from: the one Check 34
        resolves for that line's Verification Commands section, else the plan
        root."""
        if path not in self.bases:
            self.bases[path] = _gate_bases(path, self.plan_root)
        default, by_line = self.bases[path]
        return by_line.get(line, default) or self.plan_root

    def markdown_files(self) -> list:
        """Every markdown file in the plan tree, for checks that read siblings."""
        return sorted(p for p in self.plan_root.rglob("*.md") if p.is_file())


# Each entry takes a LintContext and returns a list of findings. Checks are
# registered rather than hard-wired so that adding one touches this list and
# the check's own function, and nothing else.
CHECK_REGISTRY: list = []


def make_finding(*, check, severity: str, file: str, line: int, command: str,
                 message: str) -> dict:
    """Build a finding.

    Every finding names the check that raised it (or None, when no check did),
    its severity, and the file, line and command text it is about, so a report
    can cite the gate instead of describing it.
    """
    return {
        "check": check,
        "severity": severity,
        "file": file,
        "line": line,
        "command": command,
        "message": message,
    }


def _run_gates(context: LintContext) -> list:
    """Run the gates that state an expectation, and report every refusal.

    Only commands that record an expectation are run: a command with no
    recorded expectation has nothing to compare a measurement against, so
    running it would produce a value no check consumes.

    A refusal is reported here rather than swallowed. Treating "could not run"
    as "no finding" would put a clean report over a gate nobody inspected,
    which reads exactly like a gate that passed.
    """
    findings = []
    for command in context.commands:
        if command.is_placeholder or not command.is_gate:
            continue
        result = execute_command(command, plan_root=context.base_of(command))
        command.result = result
        if not result["executed"]:
            findings.append(
                make_finding(
                    check=None,
                    severity=SEVERITY_UNCERTAIN,
                    file=command.file,
                    line=command.line,
                    command=command.command,
                    message=result["reason"],
                )
            )
    return findings


def _lint(plan_root, execute: bool):
    """Lint a plan tree and return ``(findings, context)``.

    The context keeps each gate's execution result, which is what a coverage
    count is read from.
    """
    plan_root = Path(plan_root)
    context = LintContext(
        plan_root=plan_root,
        execute=execute,
        commands=extract_commands(plan_root),
    )

    findings: list = []
    if execute:
        findings.extend(_run_gates(context))
    for check in CHECK_REGISTRY:
        findings.extend(check(context))
    return findings, context


def lint_plan(plan_root, execute: bool = True) -> list:
    """Lint every verification gate in a plan tree and return its findings.

    With ``execute`` false, no command is run and the checks that need a
    measurement stand down; the checks that read command text still report.
    Nothing is run in that mode, so nothing is refused in it either -- the
    caller turned execution off, rather than the allowlist turning a command
    away.
    """
    findings, _ = _lint(plan_root, execute)
    return findings


def gate_counts(context: LintContext) -> tuple:
    """Return ``(total, checked)`` for the gates of a lint run.

    ``total`` counts gates that are not placeholders. ``checked`` counts the
    ones the executor ran. The coverage line and the exit code both read this
    one count, so the line and the code cannot disagree.
    """
    gates = [c for c in context.commands if c.is_gate and not c.is_placeholder]
    checked = sum(1 for c in gates if c.result and c.result["executed"])
    return len(gates), checked


def none_ran(context: LintContext) -> bool:
    """Say whether execution was on, gates exist, and the executor ran none."""
    if not context.execute:
        return False
    total, checked = gate_counts(context)
    return bool(total) and not checked


def placeholder_gates(context: LintContext) -> list:
    """The gates that are never run because their command holds an authoring slot."""
    return [c for c in context.commands if c.is_gate and c.is_placeholder]


def coverage_line(context: LintContext) -> str:
    """Say how many gates the executor actually ran, in one line.

    A report made only of refusals carries no findings about the gates, yet it
    reads as a quiet scan. This line states the denominator so the two cannot
    be confused: ``checked`` counts gates that ran, ``refused`` counts gates
    the allowlist turned away. When gates exist and none ran, the line starts
    with ``NOT CHECKED``.

    A gate whose command holds an authoring slot is never run and is in no
    count above, so the line ends with the number of those gates. Such a gate
    never makes the line start with ``NOT CHECKED``.
    """
    total, checked = gate_counts(context)
    skipped = len(placeholder_gates(context))
    tail = f"; {skipped} placeholder gates not run." if skipped else "."
    if not context.execute:
        return f"Coverage: execution disabled; {total} gates not run{tail}"
    refused = total - checked
    if total and not checked:
        return (
            f"Coverage: NOT CHECKED -- 0 of {total} gates ran; {refused} refused. "
            f"Derive the verification gates by hand{tail}"
        )
    return f"Coverage: checked {checked} of {total} gates; {refused} refused{tail}"


# ---------------------------------------------------------------------------
# The checks
#
# Checks 2-6 are static: they read extracted command text (and, where a check
# needs cross-file reasoning, sibling file content) and never run anything.
# Check 8 is static too, but reads markdown lines directly, because a native
# tool call in a table row never becomes an extracted command. The extractor
# reads only fenced blocks and lowercase shell verbs. A ``Grep`` or ``Glob``
# call on its own line in a fenced gate block is extracted, and the executor
# decides it in-process (``lint_gate_grep_tool``, ``lint_gate_glob_tool``).
# Check 2 is the one check that runs more commands: the controls of the gates
# it reads, through the same executor.
# Checks 1, 7 and 66 read the ``result`` the executor already stored on a
# command in ``_run_gates`` -- they never execute a command themselves, so a
# refused command they cannot reason about is simply skipped, and its own
# UNCERTAIN finding (already produced by ``_run_gates``) stands as the only
# report for it. Nothing here ever concludes a gate passed.
# Check 67 reads no stored result: it simulates a grep-only pipeline in process
# over a brief's paste-ready block, so it runs with execution off too.
# Checks 9-16 are static shape checks over a gate's command text and, where a
# check needs it, the bytes of the file the gate targets. They read a piped
# command stage by stage, which the executor refuses whole. Each mechanises a
# rule one of the gate references states in prose. Check 9 also reads the host,
# because Git Bash ``grep`` strips a carriage return and other engines keep it.
# ---------------------------------------------------------------------------

# The canonical spelling is ``pre-edit: {value}``. A parenthesised note between
# the word and the colon (``pre-edit (2026-10-07): 0``) records the same
# measurement, so it is accepted too. The note may hold anything except a
# closing parenthesis. Matching stays case-sensitive.
_PRE_EDIT_RE = re.compile(r"pre-edit(?:\s*\([^)]*\))?:")
# A gate whose pre-edit reading is empty has never shown that it can see a
# match: an absence gate that already reads its expected empty result, and a
# presence gate whose 0 is also what a pattern that can never match reads. A
# control beside ``pre-edit:`` records the second run, in which the gate found
# a match that was present. ``lint_gate_notes`` reads it. A runnable control
# runs again in Check 2, so a typed or stale value does not pass.
_CONTROL_FORMS = (
    "'control (pattern='…' path='…'): {n}', 'control: `{command}` -> {n}' or "
    "'control (sample '{line}'): {n}'"
)
# The text after the ``pre-edit:`` token, when it records an empty reading.
_EMPTY_READING_RE = re.compile(
    r"(?i)^\(?\s*(?:0\b|empty|nothing|none\b|no output|no files found|no matches found)"
)
# The readings of a target that does not exist yet. They are empty too, except
# on a test runner or a linter, whose reading of an absent file is its own result.
_ABSENT_START_RE = re.compile(
    r"(?i)^\(?\s*(?:no such file|no file\b|file not found|(?:file )?does not exist"
    r"|absent\b|n/?a\b)"
)
# The same absence worded later in the reading, such as ``file absent``.
_ABSENT_CLAUSE_RE = re.compile(
    r"(?i)\b(?:absent\b|no such file|not found|does not exist|no file\b|no hits?\b"
    r"|no match(?:es)?\b|prints nothing|ModuleNotFoundError|not yet (?:created|written))"
)
# A reading that opens with a number states a count, so a later word about an
# absence describes what was counted.
_NUMBER_READING_RE = re.compile(r"^\(?\s*(?:[<>]=?|[≥≤~≈])?\s*\d")
# Where the reading ends and the expectation begins.
_READING_END_RE = re.compile(r"(?i)→|->|;|\bexpect\b|\binvariant:")
# A test runner or a linter named as a program word. A file name that only holds
# the word, such as ``pytest.ini``, is not one.
_RUNNER_RE = re.compile(r"(?:^|[\s/])(?:pytest|suite\.py|unittest|ruff)(?![\w.-])")
# A command that opens with a search or file tool runs no test, whatever it searches for.
_SEARCH_COMMAND_RE = re.compile(r"^\s*(?:grep|egrep|fgrep|rg|findstr|Grep|Glob|ls|find|wc|cat|test)\b")
_QUOTED_SPAN_RE = re.compile(r"'[^']*'|\"[^\"]*\"")
# The one marker of a gate that must not move, in any letter case. It is a whole
# word, so ``no_invariant:`` is no marker.
_INVARIANT_MARKER_RE = re.compile(r"(?i)\binvariant:")
# A note or block label that calls a gate an invariant, with or without the marker.
_INVARIANT_NAME_RE = re.compile(r"(?i)\binvariants?\b")
_BOLD_SPAN_RE = re.compile(r"\*\*[^*]*\*\*")
# An expectation in words no number reader parses, such as ``expect: all pass``.
_EXPECT_WORDING_RE = re.compile(r"(?i:\bexpect:)|\bMUST\b")
_BASELINE_RE = re.compile(r"baseline:\s*(\d+)", re.IGNORECASE)

_SECTION_ANCHOR_RE = re.compile(r"§(\d+)(?:\.(\d+))?")
_MD_LINK_RE = re.compile(r"[\w./\\-]+\.md")
_OUTPUT_FIELD_RE = re.compile(r"^\*\*Output:\*\*\s*([^\r\n][^\n]*?)(?=\r?$)", re.MULTILINE)
_BACKTICK_SPAN_RE = re.compile(r"`([^`]+)`")
_ATX_HEADING_RE = re.compile(r"^ {0,3}#{1,6}\s")
_LEGEND_LINE_RE = re.compile(r"^\s*(?:[-*>]\s+)?(?:\*\*)?legend\b", re.IGNORECASE)
_BOLD_LABEL_LINE_RE = re.compile(r"^\s*(?:[-*>]\s+)?\*\*[^*\n]+\*\*")
_TABLE_SEPARATOR_RE = re.compile(
    r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)*\|?\s*$"
)

_RECURSIVE_FLAG_CHARS = frozenset("rR")


def _static_argv(command_text: str):
    """Tokenise command text for read-only inspection, never for execution.

    Returns None rather than raising when the text does not tokenise cleanly;
    a static check simply has nothing to look at then.
    """
    try:
        return shlex.split(command_text, posix=True)
    except ValueError:
        return None


def _positional_tokens(argv) -> list:
    return [token for token in argv[1:] if not token.startswith("-")]


def _grep_pattern_and_target(argv, base: Path):
    """Split a grep-shaped argv into its search pattern and its file/dir
    target. The target is None when the command carries only one positional
    token -- a pattern with no explicit target is not a shape any of these
    checks reason about.
    """
    positionals = _positional_tokens(argv)
    if not positionals:
        return None, None
    pattern = positionals[0]
    if len(positionals) < 2:
        return pattern, None
    candidate = positionals[-1]
    target = base if candidate in (".", "./") else base / candidate
    return pattern, target


def _has_recursive_flag(argv) -> bool:
    for token in argv[1:]:
        if token == "--recursive":
            return True
        if token.startswith("-") and not token.startswith("--") and any(
            ch in _RECURSIVE_FLAG_CHARS for ch in token[1:]
        ):
            return True
    return False


def _has_extended_flag(argv) -> bool:
    for token in argv[1:]:
        if token == "--extended-regexp":
            return True
        if token.startswith("-") and not token.startswith("--") and "E" in token[1:]:
            return True
    return False


# grep short options that consume the rest of their token (or the next token)
# as an argument. Letters after one of these are data, never more flags.
_SHORT_OPTIONS_WITH_ARGUMENT = frozenset("efmABCdD")
# The same set for ``rg``, where ``-E`` names an encoding and ``-g`` a glob.
_RG_SHORT_OPTIONS_WITH_ARGUMENT = frozenset("efmABCdgtTrjME")


def _short_options_with_argument(argv) -> frozenset:
    """The argument-taking short options of the tool this command runs."""
    if argv and argv[0] == "rg":
        return _RG_SHORT_OPTIONS_WITH_ARGUMENT
    return _SHORT_OPTIONS_WITH_ARGUMENT


def _has_fixed_flag(argv) -> bool:
    """True when the grep command searches for fixed strings (``-F`` or
    ``--fixed-strings``), so its pattern is a literal and carries no regex
    syntax. Reads option letters only: it stops at ``--``, and stops reading a
    short-option token at a letter that takes an argument, so an ``F`` inside
    a pattern attached to ``-e`` is not mistaken for the flag.
    """
    for token in argv[1:]:
        if token == "--":
            return False
        if token == "--fixed-strings":
            return True
        if token.startswith("-") and not token.startswith("--"):
            for ch in token[1:]:
                if ch == "F":
                    return True
                if ch in _short_options_with_argument(argv):
                    break
    return False


def _has_count_flag(argv) -> bool:
    for token in argv[1:]:
        if token == "--count":
            return True
        if token.startswith("-") and not token.startswith("--") and "c" in token[1:]:
            return True
    return False


def _note_for(command: ExtractedCommand) -> str:
    return f"{command.comment} {command.annotation}"


def _measured_value(command: ExtractedCommand):
    """Read the single number a gate's own output represents.

    ``wc -l`` reports it as the first field of its first output line;
    ``grep -c`` as a bare count (or one ``path:count`` pair per file,
    summed); a bare ``grep`` (no ``-c``) and ``ls`` report it as their
    output's line count -- one match, or one entry, per line. Returns None
    for a command that was not executed or whose shape this module does not
    know how to read a number out of -- a caller must treat that as "cannot
    evaluate", never as zero.
    """
    result = command.result
    if not result or not result.get("executed"):
        return None
    argv = _static_argv(command.executed_text)
    if not argv:
        return None
    executable = argv[0]
    stdout = result.get("stdout", "")
    lines = stdout.splitlines()

    if executable == "Glob":
        params, _ = parse_glob_call(argv)
        return glob_tool_measured_value(params, stdout)

    if executable == "Grep":
        params, _ = parse_grep_call(argv)
        return grep_tool_measured_value(params, stdout)

    if executable == "wc":
        first = next((line for line in lines if line.strip()), "")
        token = first.strip().split()[0] if first.strip() else None
        try:
            return int(token)
        except (TypeError, ValueError):
            return None

    if executable == "grep":
        if _has_count_flag(argv):
            non_empty = [line for line in lines if line.strip()]
            if len(non_empty) == 1:
                candidate = non_empty[0].strip()
                try:
                    return int(candidate)
                except ValueError:
                    candidate = candidate.rsplit(":", 1)[-1]
                    try:
                        return int(candidate)
                    except ValueError:
                        return None
            total = 0
            counted = False
            for line in non_empty:
                try:
                    total += int(line.rsplit(":", 1)[-1])
                    counted = True
                except ValueError:
                    continue
            return total if counted else None
        return len(lines)

    if executable == "ls":
        return len([line for line in lines if line.strip()])

    return None


# Under POSIX basic regular expressions, these seven characters are literal
# unless escaped -- escaping them is what turns on grouping, an interval, an
# alternation, or a one-or-more/zero-or-one repeat (the last three are GNU
# extensions grep itself supports). Python's `re` module -- like extended
# regular expressions -- inverts that convention: unescaped, they are
# special; escaped, they are literal.
_BRE_SPECIAL_WHEN_ESCAPED = frozenset("(){}|+?")


def _translate_bre_to_python(pattern: str) -> str:
    """Translate a grep basic regular expression into the equivalent Python
    ``re`` pattern.

    Swapping the escape state of exactly ``_BRE_SPECIAL_WHEN_ESCAPED`` is the
    whole translation: every other character -- including ``.``, ``*``,
    ``^``, ``$``, ``[...]``, and any other escape such as ``\\.`` -- already
    means the same thing under BRE and under Python, so it passes through
    untouched.
    """
    out = []
    index = 0
    length = len(pattern)
    while index < length:
        char = pattern[index]
        if char == "\\" and index + 1 < length:
            nxt = pattern[index + 1]
            if nxt in _BRE_SPECIAL_WHEN_ESCAPED:
                # BRE: escaped -> special. Python: unescaped -> special.
                out.append(nxt)
            else:
                # Every other escape already agrees between BRE and Python
                # (\. is a literal dot in both, \\ is a literal backslash in
                # both, and so on), so it passes through verbatim.
                out.append(char)
                out.append(nxt)
            index += 2
            continue
        if char in _BRE_SPECIAL_WHEN_ESCAPED:
            # BRE: unescaped -> literal. Python: escaped -> literal.
            out.append("\\" + char)
            index += 1
            continue
        out.append(char)
        index += 1
    return "".join(out)


def _has_perl_flag(argv) -> bool:
    """True when the grep command reads its pattern as a Perl regular
    expression (``-P`` or ``--perl-regexp``). Reads option letters only, the
    way ``_has_fixed_flag`` does."""
    for token in argv[1:]:
        if token == "--":
            return False
        if token == "--perl-regexp":
            return True
        if token.startswith("-") and not token.startswith("--"):
            for ch in token[1:]:
                if ch == "P":
                    return True
                if ch in _short_options_with_argument(argv):
                    break
    return False


def _compile_grep_pattern(pattern: str, extended: bool, fixed: bool = False,
                          perl: bool = False):
    """Compile a grep search pattern into the Python regex grep would
    actually match against, honouring the same BRE/ERE distinction Check 3's
    other branch already tracks via ``_has_extended_flag``. An extended
    (``-E``) pattern already shares Python's own escaping convention for
    ``( ) { } | + ?`` and passes through unchanged; a basic pattern is
    translated first. Both lose ``\\d`` to ``_grep_digit_escape_as_letter``,
    because grep has no digit class outside ``-P``. A Perl (``-P``) pattern
    passes through whole. A fixed-string (``-F``) pattern has no regex syntax at
    all, so it is escaped and matched as a literal. Returns None when the
    result does not compile, so a caller has nothing to count against rather
    than an exception to catch.
    """
    if fixed:
        translated = re.escape(pattern)
    elif perl:
        translated = pattern
    else:
        translated = pattern if extended else _translate_bre_to_python(pattern)
        translated = _grep_digit_escape_as_letter(translated)
    try:
        return re.compile(translated)
    except re.error:
        return None


def _count_line_and_occurrence_totals(
    pattern: str, text: str, extended: bool = False, fixed: bool = False,
    perl: bool = False,
):
    """Count how many lines a grep pattern touches, and how many times it
    occurs in total -- the two quantities ``grep -c`` conflates when a
    pattern can match more than once on the same line.

    The pattern is evaluated as the regex grep actually runs, never as a
    literal substring: a pattern carrying an escaped metacharacter (``\\.``,
    a character class, an escaped-or-bare group) must be matched the way the
    interpreter matches it, or a pattern using exactly the syntax this
    absorption sub-check exists to reason about would miscount. ``extended``
    selects BRE-to-Python translation (the default, matching grep's own
    default with no ``-E``) or passes an ERE pattern through unchanged.
    ``fixed`` (grep's ``-F``) overrides both and matches the pattern as a
    literal string.
    Returns ``(0, 0)`` when the pattern does not compile at all -- nothing to
    count is the safe reading, never a fabricated zero-vs-nonzero disparity.
    """
    compiled = _compile_grep_pattern(pattern, extended, fixed, perl)
    if compiled is None:
        return 0, 0
    occurrence_total = 0
    line_total = 0
    for line in text.split("\n"):
        hits = sum(1 for _ in compiled.finditer(line))
        if hits:
            occurrence_total += hits
            line_total += 1
    return line_total, occurrence_total


def _check1_vacuous_after_gate(context: LintContext) -> list:
    """Check 1 -- a gate whose live pre-edit measurement already satisfies
    its stated expectation cannot tell whether the work happened. Exempt
    when the author marked the gate ``invariant:`` -- ``pre == post`` is the
    intended outcome there, not a defect. A gate whose note or block label
    names it an invariant without the marker draws a WARNING, not an ERROR.

    Skips a task in a session the Master Plan marks anything but NOT STARTED
    (see ``_session_state_reader``). Once a session has begun, the live tree
    may already hold its edits, so a passing After gate is the expected result.
    """
    if not context.execute:
        return []
    may_compare = None
    findings = []
    for command in context.commands:
        if command.block != BLOCK_AFTER or command.is_placeholder or not command.is_gate:
            continue
        if _INVARIANT_MARKER_RE.search(_note_for(command)):
            continue
        expectation = _parse_expectation(_note_for(command))
        if expectation is None:
            continue
        measured = _measured_value(command)
        if measured is None:
            continue
        if expectation.satisfies(measured):
            if may_compare is None:
                may_compare = _session_state_reader()
            if not may_compare(command.path):
                continue
            near_miss = command.label_names_invariant or bool(
                _INVARIANT_NAME_RE.search(_note_for(command))
            )
            remedy = (
                "It is called an invariant without the marker: write"
                if near_miss
                else "If this value must not move, write"
            )
            findings.append(
                make_finding(
                    check=1,
                    severity=SEVERITY_WARNING if near_miss else SEVERITY_ERROR,
                    file=command.file,
                    line=command.line,
                    command=command.command,
                    message=(
                        f"This gate's live pre-edit measurement is {measured}, "
                        "which already satisfies its stated expectation -- it "
                        "would pass with zero work done, so it cannot tell "
                        f"whether the work happened. {remedy} 'invariant:' in "
                        "place of 'expect' on the annotation line "
                        "(references/gate-pre-edit-baseline.md section 10.3)"
                    ),
                )
            )
    return findings


_CHECK2_SUBJECTS = {
    BLOCK_AFTER: "After-block gate",
    BLOCK_EXIT_CRITERION: "exit-criterion gate",
}
_SUCCESS_CRITERIA_SUBJECT = "Success Criteria row"
# A Success Criteria heading is the exact name, with an optional section number
# before it and an optional ``<!-- ... -->`` marker after it. A report heading
# such as "Success Criteria Status" holds readings, not gates, and does not match.
_SUCCESS_CRITERIA_HEADING_RE = re.compile(
    r"^(?:\d+(?:\.\d+)*\.?\s+)?success criteria:?(?:\s*\([^)]*\))?$", re.IGNORECASE
)
_TRAILING_COMMENT_MARKER_RE = re.compile(r"\s*<!--.*?-->\s*$")
_FENCE_RE = re.compile(r"^(`{3,}|~{3,})")
_ANNOTATION_COMMENT_RE = re.compile(r"^#(?!#)\s*(?:pre-edit|expect|invariant:|baseline:)", re.IGNORECASE)
# A native tool call runs from its tool name through its ``key=value`` arguments.
_NATIVE_CALL_ARGS_RE = re.compile(
    r"\b(?:Grep|Glob)\b(?:\s+-?\w+\s*=\s*(?:'[^']*'|\"[^\"]*\"|[^\s'\"`]+))+"
)
_KIND_SUCCESS = "success"
_KIND_EXIT = "exit"
# A code span of command shape counts as a command when its first word is a
# known executable, or when its arguments carry a flag. A span of plain words,
# such as ``all tests pass`` or ``see notes.md``, is prose, and so is a
# comparison of a variable such as ``unaccounted == 0``.
_KNOWN_EXECUTABLES = frozenset(
    {
        "python", "python3", "pytest", "ruff", "pip", "uv", "uvx", "git", "gh",
        "grep", "egrep", "rg", "wc", "ls", "cat", "head", "tail", "sed", "awk",
        "find", "test", "diff", "sort", "uniq", "jq", "claude", "node", "npm",
        "npx", "tsc", "bash", "sh", "make", "cargo", "go", "echo", "cd", "cp",
        "mv", "rm", "mkdir", "touch", "curl",
    }
)
_COMMAND_FLAG_RE = re.compile(r"(?:^|\s)-\S")


# The parts that `render_checks.py` puts behind the expected value of a generated comment. They describe the gate, and a number in them is no expected value.
_BEHIND_EXPECTED_RE = re.compile(
    r"(?P<front>\b(?:(?i:expect)|MUST)\b[^\r\n]*?); (?:fails on |(?:base|exempt|repeats|record_rule|tool|reads|when|record|folder|shell): |before: the runner )[^\r\n]*"
)


def _expected_part(note: str) -> str:
    """The note up to the parts behind its expected value. A note without such a part stays whole."""
    return _BEHIND_EXPECTED_RE.sub(lambda found: found["front"], note)


def _parse_expectation(note: str):
    """The expected value of a note, read only in front of the parts that describe the gate."""
    return _expectation_of(_expected_part(note))


def _is_absence_gate(note: str) -> bool:
    """True when a note expects an empty result, read as `_parse_expectation` reads it."""
    return _is_absence_note(_expected_part(note))


def _states_expectation(note: str) -> bool:
    """True when a note states a numeric expectation or a worded empty one."""
    return _parse_expectation(note) is not None or bool(_WORDED_EXPECT_RE.search(_expected_part(note)))


def _is_presence_gate(note: str) -> bool:
    """True when a note states a numeric expectation that a reading of 0 does
    not satisfy, such as ``expect >=1``, ``expect > 0`` or ``expect 2``, or a
    worded expectation that is not an empty one, such as ``expect non-empty``
    or ``MUST print the line and nothing else``."""
    expectation = _parse_expectation(note)
    if expectation is not None:
        return not expectation.satisfies(0)
    note = _expected_part(note)
    return bool(_WORDED_EXPECT_RE.search(note)) and not _EMPTY_EXPECT_RE.search(note)


def _empty_reading(reading: str, runner: bool) -> bool:
    """True when the text after ``pre-edit:`` records no match. A test runner or
    linter keeps to the plain empty spellings."""
    text = reading.lstrip()
    if _EMPTY_READING_RE.match(text):
        return True
    if runner:
        return False
    if _ABSENT_START_RE.match(text):
        return True
    if _NUMBER_READING_RE.match(text):
        return False
    return bool(_ABSENT_CLAUSE_RE.search(_READING_END_RE.split(text, maxsplit=1)[0]))


def _is_runner_gate(command: str) -> bool:
    """True when the command runs a test runner or a linter."""
    if _SEARCH_COMMAND_RE.match(command):
        return False
    return bool(_RUNNER_RE.search(_QUOTED_SPAN_RE.sub(" ", command)))


def _reads_absent_output(command: str, outputs: list, folder: Path):
    """The path on the task's Output line that ``command`` names and that does not
    exist, else None. A token names it when it equals the path or ends with it. A
    relative token is tested from the first of ``folder`` and its parents that
    holds the token's first segment. When none holds it, the folder the path is
    rooted in is unknown, so no claim is made. A token or a path with an
    expansion, a slot or a wildcard cannot be tested either."""
    wanted = [
        _norm(path).rstrip("/") for path in outputs if not any(mark in path for mark in "*{<$")
    ]
    for word in command.split():
        token = _norm(re.sub(r"^\w+=", "", word).strip("'\"`")).rstrip("/")
        if any(mark in token for mark in "*{<$"):
            continue
        output = next((path for path in wanted if token == path or token.endswith("/" + path)), None)
        if not output:
            continue
        target = Path(token)
        if not target.is_absolute():
            # A drive-less root path, such as ``/c/repo`` on Windows, names no
            # place this host can test.
            if token.startswith("/"):
                continue
            base = next(
                (base for base in (folder, *folder.parents) if (base / target.parts[0]).exists()),
                None,
            )
            if base is None:
                continue
            target = base / target
        if not target.exists():
            return output
    return None


def _control_runner(context: LintContext, *, path: Path, file: str, line: int,
                    gate_text: str, may_read):
    """A callable that runs a gate's control and returns ``(value, reason)``, or
    None with execution off. The callable returns None once a session that the
    file covers has started, as ``may_read`` says: the tree then need not hold
    what the control read."""
    if not context.execute:
        return None

    def command_of(text):
        command = ExtractedCommand(
            file=file, path=path, line=line, block=BLOCK_AFTER,
            command=text.replace(_PLUGIN_ROOT_TOKEN, _PLUGIN_ROOT),
        )
        # A control reads the variables its file declares, as a gate does.
        _substitute_variables([command], path.read_text(encoding="utf-8"))
        return command

    def execute(text, base):
        return execute_command(command_of(text), plan_root=base)

    def measure(text, result):
        command = command_of(text)
        command.result = result
        return _measured_value(command)

    def run(control):
        if not may_read(path):
            return None
        return run_control(
            command_of(gate_text).executed_text, control,
            context.base_at(path, line), execute, measure,
        )

    return run


def _control_message(subject: str, control, run):
    """``(severity, message)`` for a control that does not show what it states,
    or None. ``run`` reads a runnable control. It is None with execution off, and
    it returns None for a control that is not run."""
    if control.value == 0:
        return SEVERITY_WARNING, (
            f"This {subject}'s control run recorded 0, so the control saw nothing; "
            "run it again with a match present that the gate finds"
        )
    if control.form == "bare":
        return SEVERITY_WARNING, (
            f"This {subject}'s control is not runnable, so nothing can check its "
            f"value; write it as {_CONTROL_FORMS}"
        )
    found = run(control) if run else None
    if found is None:
        return None
    value, reason = found
    status = control_status(control, value)
    if status == "ok":
        return None
    stated = f"{'at least ' if control.at_least else ''}{control.value}"
    if status == "refused":
        return SEVERITY_UNCERTAIN, (
            f"This {subject}'s control could not be read: "
            f"{reason.removesuffix(_REFUSAL_TAIL)}. Run it by hand and check that "
            f"it reads {stated}"
        )
    return SEVERITY_WARNING, (
        f"This {subject}'s control reads {value} when run, not the stated {stated}; "
        "run it with a match present and record the value it reads"
    )


def _absence_control_message(
    subject: str, note: str, reading_start: int, *, runner: bool,
    absent_output: str | None, run,
):
    """``(severity, message)`` of the Check 2 finding for a gate whose measured
    ``pre-edit:`` reading is empty and that has not shown it can see a match, or
    None.

    Two kinds of gate qualify. An absence gate expects the empty result it
    already reads. A presence gate expects a match, and its empty reading is
    also what a pattern that can never match gives; ``invariant:`` exempts
    it. Either needs a control, a run in which a match was present. A control
    that reads 0 saw nothing and proves nothing. ``absent_output`` names an
    Output path the gate reads that does not exist yet, which makes any
    reading empty."""
    if absent_output is None and not _empty_reading(note[reading_start:], runner):
        return None
    absence = _is_absence_gate(note)
    if not absence and (not _is_presence_gate(note) or _INVARIANT_MARKER_RE.search(note)):
        return None
    control = parse_control(note)
    if control is not None:
        return _control_message(subject, control, run)
    if absent_output is not None:
        return SEVERITY_WARNING, (
            f"This {subject}'s target {absent_output} does not exist yet, so its "
            "pre-edit reading never saw the file, and it records no control run; "
            "run it once on a scratch file that holds the intended content, and "
            f"write {_CONTROL_FORMS} beside 'pre-edit:'"
        )
    if not absence:
        return SEVERITY_WARNING, (
            f"This {subject}'s pre-edit reading is empty, the same reading a "
            "pattern that can never match gives, and it records no control "
            "run; run it once on a scratch copy of the target with the intended "
            "line added, or, when the target does not exist yet, on a scratch "
            f"file that holds the intended content, and write {_CONTROL_FORMS} "
            "beside 'pre-edit:'"
        )
    return SEVERITY_WARNING, (
        f"This {subject}'s pre-edit reading already equals its expected empty "
        "result and records no control run; run it once with a match present "
        f"that the gate finds, and write {_CONTROL_FORMS} beside 'pre-edit:'"
    )


def _check2_finding(
    *, subject: str, note: str, where: str, file: str, line: int, command: str,
    absent_output: str | None = None, run=None,
):
    """The Check 2 finding for one gate or row, or None when its note holds a
    measured ``pre-edit:`` value and needs no more. ``subject`` names the kind of
    gate in the message, and ``where`` says where the annotation may sit.
    ``absent_output`` names an Output path the gate reads that does not exist
    yet; a test runner or a linter ignores it. ``run`` reads the gate's
    control."""
    runner = _is_runner_gate(command)
    if runner:
        absent_output = None
    match = _PRE_EDIT_RE.search(note)
    severity = SEVERITY_WARNING
    if match and _PRE_EDIT_DEFERRAL_RE.match(note, match.end()):
        message = (
            f"This {subject} defers its pre-edit "
            "measurement ('measure at execution', 'TBD' and "
            "similar are not values). Run the command against "
            "the pre-edit tree and write the measured value "
            "after 'pre-edit:', with the output shape it "
            "counts"
        )
    elif match:
        found = _absence_control_message(
            subject, note, match.end(), runner=runner, absent_output=absent_output, run=run
        )
        if found is None:
            return None
        severity, message = found
    else:
        message = (
            f"This {subject} carries no inline pre-edit "
            "annotation beside its expectation (write it as "
            f"'pre-edit: {{value}}' {where}), so whether it could "
            "ever have failed is unknowable from the artifact"
        )
    return make_finding(
        check=2,
        severity=severity,
        file=file,
        line=line,
        command=command,
        message=message,
    )


def _is_annotation_comment(stripped: str) -> bool:
    """True for a single-``#`` line that opens with ``pre-edit``, ``expect``,
    ``invariant:`` or ``baseline:``. Such a line looks like a level-1 heading,
    and it is the annotation of the gate above it. Any other ``#`` line stays a
    heading, so a title that merely mentions an expectation still ends a section."""
    return bool(_ANNOTATION_COMMENT_RE.match(stripped))


def _criteria_kind(stripped_heading: str):
    """``_KIND_SUCCESS`` or ``_KIND_EXIT`` for a heading that opens one of the
    two criteria sections, else None."""
    text = _TRAILING_COMMENT_MARKER_RE.sub("", stripped_heading.lstrip("#").strip())
    if _SUCCESS_CRITERIA_HEADING_RE.match(text):
        return _KIND_SUCCESS
    if _section_for_heading(stripped_heading) == _SECTION_EXIT_CRITERIA:
        return _KIND_EXIT
    return None


def _looks_like_command(span: str) -> bool:
    """True when a code span of command shape is a command and not prose or a
    comparison of a variable."""
    if not _COMMAND_SHAPED_RE.match(span):
        return False
    first, _, rest = span.partition(" ")
    return first in _KNOWN_EXECUTABLES or bool(_COMMAND_FLAG_RE.search(rest))


def _native_call_text(stripped: str):
    """The text of the first native ``Grep`` or ``Glob`` call on a line, or
    None. A call inside a code span is the whole span. Any other call runs
    through its last ``key=value`` argument, so an argument after ``pattern=``
    is part of it and the prose after the call is not."""
    call = GREP_TOOL_CALL_RE.search(stripped) or GLOB_TOOL_CALL_RE.search(stripped)
    if call is None:
        return None
    for span in _INLINE_CODE_RE.finditer(stripped):
        if span.start() < call.start() < span.end():
            return span.group(1).strip()
    arguments = _NATIVE_CALL_ARGS_RE.match(stripped, call.start())
    return (arguments or call).group(0).strip()


def _criteria_lines(path: Path):
    """Yield ``(kind, index, stripped, fenced, lines)`` for each line of one
    markdown file that sits under a criteria heading. A section opens at its
    heading and closes at the next heading of the same level or higher, so a
    deeper heading keeps it open and a sibling heading such as an Execution
    Steps section closes it. Headings, boundaries and fence marks are not
    yielded."""
    try:
        lines = path.read_text(encoding="utf-8").split("\n")
    except (OSError, UnicodeDecodeError):
        return
    kind = None
    section_level = 0
    fence = None
    for index, raw in enumerate(lines):
        stripped = _strip_blockquote(raw).strip()
        fence_match = _FENCE_RE.match(stripped)
        if fence is not None:
            marker = fence_match.group(1) if fence_match else ""
            if marker[:1] == fence[0] and len(marker) >= fence[1] and stripped == marker:
                fence = None
                continue
        elif fence_match:
            fence = (fence_match.group(1)[0], len(fence_match.group(1)))
            continue
        if fence is None:
            heading = _HEADING_RE.match(stripped)
            if heading and not _is_annotation_comment(stripped):
                opened = _criteria_kind(stripped)
                level = len(heading.group(1))
                if opened is not None:
                    kind, section_level = opened, level
                elif kind is not None and level <= section_level:
                    kind = None
                continue
            if is_section_boundary(stripped):
                kind = None
                continue
        if kind is not None:
            yield kind, index, stripped, fence is not None, lines


def _criteria_rows(path: Path):
    """Yield ``(subject, line_number, call_text, note)`` for each row of one
    markdown file that states a command or a native tool call under a criteria
    heading.

    A Success Criteria row is read outside a fence, as a native ``Grep`` or
    ``Glob`` call or as a code span that is a command. An Exit Criteria
    section already yields its shell commands as extracted commands, so only a
    native call is read there, inside a fence or out of one.
    ``_criteria_lines`` decides where a section opens and closes. A line
    holding WRONG is skipped, and so is a call that holds a template slot. The
    note is the row plus the next line when that line is a ``#`` comment, so a
    pre-edit value may sit on the line below.
    """
    consumed = -1
    for kind, index, stripped, fenced, lines in _criteria_lines(path):
        if index == consumed or "WRONG" in stripped:
            continue
        if fenced and kind != _KIND_EXIT:
            continue
        call_text = _native_call_text(stripped)
        if call_text is None and kind == _KIND_SUCCESS:
            call_text = next(
                (
                    span.strip()
                    for span in _INLINE_CODE_RE.findall(stripped)
                    if _looks_like_command(span.strip())
                ),
                None,
            )
        if call_text is None or _holds_slot(call_text):
            continue
        note = stripped
        if index + 1 < len(lines):
            below = _strip_blockquote(lines[index + 1]).strip()
            if _is_annotation_comment(below):
                note = f"{stripped} {below}"
                consumed = index + 1
        subject = _SUCCESS_CRITERIA_SUBJECT if kind == _KIND_SUCCESS else _CHECK2_SUBJECTS[BLOCK_EXIT_CRITERION]
        yield subject, index + 1, call_text, note


# A PASS directly after one of these words requires nothing, and a FAIL directly
# after a negation names no accepted outcome.
_UNREQUIRED_PASS_RE = re.compile(r"\b(?i:on|never|not|no|if|when|unless)[\s`*]+PASS\b")
_NEGATED_FAIL_RE = re.compile(r"\b(?i:never|not|no)[\s`*]+FAIL\b")


def _pass_only_criteria(path: Path) -> list:
    """``(line_number, text)`` for each unfenced criteria line of one file that
    requires PASS and names no FAIL."""
    return [
        (index + 1, stripped)
        for _, index, stripped, fenced, _ in _criteria_lines(path)
        if not fenced
        and "WRONG" not in stripped
        and re.search(r"\bPASS\b", _UNREQUIRED_PASS_RE.sub(" ", stripped))
        and not re.search(r"\bFAIL\b", _NEGATED_FAIL_RE.sub(" ", stripped))
    ]


def _check2_missing_pre_edit_baseline(context: LintContext) -> list:
    """Check 2 -- a gate with no inline pre-edit annotation beside its
    expectation, or whose annotation defers the measurement ("measure at
    execution", "TBD"). It reads three kinds of gate: each After-block gate,
    each exit-criterion gate, and each Success Criteria row that states an
    expectation beside a command or a native ``Grep`` or ``Glob`` call. It
    skips an Execution Steps row, because a step may state a value that the
    run itself observes. A gate's annotation is read from the command's
    trailing comment and the comment line below it together, plus any
    ``invariant:`` marker line above it, as every other annotation check reads
    it. An exit-criterion gate or a Success Criteria
    row is read only when it states an expectation, since a comment such as
    "prints the count" gives nothing to check a measurement against. A
    Success Criteria row is read from its own line and the ``#`` line below
    it. The gate may be fine; nothing in the artifact establishes that, which
    is indistinguishable from an author who never measured at all.

    A second finding covers an absence gate, whatever its command kind: a Grep
    or Glob call, a single command or a pipeline. When the gate expects an
    empty result and its measured ``pre-edit:`` reading is already empty, the
    gate has never shown that it can see a match. It then needs a control
    beside ``pre-edit:``, one more run in which a match was present, written so
    that it can run again: a parameter override, a backticked call or a sample
    line (``lint_gate_notes``). A missing control, a control of 0 and a control
    that is not runnable each draw a WARNING. With execution on, the control
    runs: a reading of 0 or one that differs from the stated value is a WARNING,
    and a control the executor refuses is UNCERTAIN. A control is not run once a
    session that its file covers has started, because the tree may hold the
    work. A gate whose pre-edit
    reading is not empty needs no control, because that reading already came
    from a run with a match.

    The same finding covers a presence gate, one whose expectation a reading
    of 0 does not satisfy or whose worded expectation is not an empty one
    (``expect non-empty``), when its ``pre-edit:`` reading is empty. That 0 is
    the reading a pattern that can never match gives too, so the gate needs a
    control run on a scratch copy of the target with the intended line added.
    A note that carries ``invariant:`` exempts a presence gate.

    A reading of a target that does not exist, such as ``no such file`` or
    ``n/a``, is empty too. A gate that names a path on the task's Output line
    which does not exist, in a session not yet started, is read the same way
    whatever its reading says. A test runner or a linter is exempt from both.
    """
    findings = []
    outputs: dict = {}
    may_compare = None

    def not_started(task_path: Path) -> bool:
        nonlocal may_compare
        if may_compare is None:
            may_compare = _session_state_reader()
        return may_compare(task_path, covering=True)

    def absent_output(task_path: Path, command_text: str):
        if task_path not in outputs:
            outputs[task_path] = (
                _output_paths(_lines(task_path)) if _is_task_file(task_path) else []
            )
        found = _reads_absent_output(command_text, outputs[task_path], task_path.parent.resolve())
        if found is None:
            return None
        return found if not_started(task_path) else None

    for command in context.commands:
        if (
            command.block not in _CHECK2_SUBJECTS
            or command.is_placeholder
            or not command.is_gate
        ):
            continue
        note = _note_for(command)
        if command.block == BLOCK_EXIT_CRITERION and not _states_expectation(note):
            continue
        finding = _check2_finding(
            subject=_CHECK2_SUBJECTS[command.block],
            note=note,
            where="in the command's trailing comment or on the comment line below it",
            file=command.file,
            line=command.line,
            command=command.command,
            absent_output=absent_output(command.path, command.command),
            run=_control_runner(
                context, path=command.path, file=command.file, line=command.line,
                gate_text=command.executed_text, may_read=not_started,
            ),
        )
        if finding is not None:
            findings.append(finding)
    for path in context.markdown_files():
        rel = _relative_name(path, context.plan_root)
        for subject, number, call_text, note in _criteria_rows(path):
            if not _states_expectation(note):
                continue
            finding = _check2_finding(
                subject=subject,
                note=note,
                where="on the same line or on the comment line below it",
                file=rel,
                line=number,
                command=call_text,
                absent_output=absent_output(path, call_text),
                run=_control_runner(
                    context, path=path, file=rel, line=number, gate_text=call_text,
                    may_read=not_started,
                ),
            )
            if finding is not None:
                findings.append(finding)
    return findings


def _check3_bre_ere_and_line_count_absorption(context: LintContext) -> list:
    """Check 3 -- a grep pattern carrying ``(``, ``)``, or an escaped ``|``
    with no ``-E`` may not group or alternate the way its author intended
    under basic regular expressions. The same check also covers the
    absorbed variant: a ``grep -c`` gate whose stated count was measured as
    occurrences, when ``-c`` itself only ever counts matching LINES.
    """
    findings = []
    for command in context.commands:
        if command.is_placeholder or not command.is_gate:
            continue
        argv = _static_argv(command.executed_text)
        if not argv or argv[0] != "grep":
            continue
        pattern, target = _grep_pattern_and_target(argv, context.base_of(command))
        if pattern is None:
            continue

        # A fixed-string search (-F) reads the pattern as a literal, so a
        # parenthesis or escaped bar in it is not a grouping hazard.
        if (
            not _has_extended_flag(argv)
            and not _has_fixed_flag(argv)
            and ("(" in pattern or ")" in pattern or "\\|" in pattern)
        ):
            findings.append(
                make_finding(
                    check=3,
                    severity=SEVERITY_ERROR,
                    file=command.file,
                    line=command.line,
                    command=command.command,
                    message=(
                        "This grep pattern contains '(', ')', or an escaped "
                        "'|' but the command carries no -E, so under basic "
                        "regular expressions these characters may not group "
                        "or alternate the way the author intended"
                    ),
                )
            )

        if _has_count_flag(argv) and target is not None and target.is_file():
            expectation = _parse_expectation(_note_for(command))
            if expectation is not None and expectation.comparator in (None, "=="):
                try:
                    text = target.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    text = None
                if text is not None:
                    line_total, occurrence_total = _count_line_and_occurrence_totals(
                        pattern,
                        text,
                        extended=_has_extended_flag(argv),
                        fixed=_has_fixed_flag(argv),
                        perl=_has_perl_flag(argv),
                    )
                    if line_total != occurrence_total and occurrence_total == expectation.value:
                        findings.append(
                            make_finding(
                                check=3,
                                severity=SEVERITY_ERROR,
                                file=command.file,
                                line=command.line,
                                command=command.command,
                                message=(
                                    "This pattern matches more than once on "
                                    "at least one line of its target, but "
                                    "grep -c counts matching LINES, not "
                                    "occurrences -- the stated count was "
                                    "measured as occurrences, and the two "
                                    "quantities disagree"
                                ),
                            )
                        )
    return findings


def _sweeps_an_output(target: Path, spans: list, base: Path, task_folder: Path) -> bool:
    """True when a path an Output field names lies under ``target``, or is a
    folder that holds it. An ``Outputs/`` or ``../`` path is read from the
    task's folder, and any other from the gate's base. The path need not
    exist yet."""
    folder = Path(os.path.abspath(target))
    for span in spans:
        start = task_folder if span.startswith(("Outputs/", "../")) else base
        named = Path(os.path.abspath(start / span.replace(_PLUGIN_ROOT_TOKEN, _PLUGIN_ROOT)))
        if named.is_relative_to(folder) or (span.endswith("/") and folder.is_relative_to(named)):
            return True
    return False


def _check4_self_matching_sweep(context: LintContext) -> list:
    """Check 4 -- an expect-0 sweep that recurses over a tree containing the
    very files this task's own Output field names, with no exclusion filter
    for that family, matches the task's own correct output and halts a
    chain that succeeded. A gate that runs from the plan root sweeps the
    plan's own folders, so any Output path counts. A gate with a declared
    base reaches the whole repository, so its target must hold an output.
    """
    findings = []
    for command in context.commands:
        if command.is_placeholder or not command.is_gate:
            continue
        expectation = _parse_expectation(_note_for(command))
        if expectation is None or expectation.value != 0 or expectation.comparator not in (None, "=="):
            continue
        argv = _static_argv(command.executed_text)
        if not argv or argv[0] != "grep" or not _has_recursive_flag(argv):
            continue
        _, target = _grep_pattern_and_target(argv, context.base_of(command))
        if target is None or not target.is_dir():
            continue
        if "--exclude" in command.command:
            continue
        try:
            text = command.path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        output_match = _OUTPUT_FIELD_RE.search(text)
        if not output_match or "new" not in output_match.group(1).lower():
            continue
        base = context.base_of(command)
        spans = _BACKTICK_SPAN_RE.findall(output_match.group(1))
        if base != context.plan_root and not _sweeps_an_output(target, spans, base, command.path.parent):
            continue
        findings.append(
            make_finding(
                check=4,
                severity=SEVERITY_ERROR,
                file=command.file,
                line=command.line,
                command=command.command,
                message=(
                    "This tree-wide expect-0 sweep runs over a tree that "
                    "includes the new files this task's own Output field "
                    "names, with no exclusion filter for that family -- the "
                    "sweep can match the task's own correct output and halt "
                    "a chain that succeeded"
                ),
            )
        )
    return findings


def _check5_stale_ownership(context: LintContext) -> list:
    """Check 5 -- an absence assertion naming a file and a section anchor,
    where a sibling file in the same plan routes that section out of the
    named file. The assertion no longer describes the file it targets.
    """
    findings = []
    for command in context.commands:
        if command.is_placeholder or not command.is_gate:
            continue
        note = _note_for(command)
        expectation = _parse_expectation(note)
        if expectation is None or expectation.value != 0 or expectation.comparator not in (None, "=="):
            continue
        anchor = _SECTION_ANCHOR_RE.search(note)
        if not anchor:
            continue
        major = anchor.group(1)
        argv = _static_argv(command.executed_text)
        if not argv or argv[0] != "grep":
            continue
        _, target = _grep_pattern_and_target(argv, context.base_of(command))
        if target is None or not target.is_file():
            continue
        target_name = target.name
        anchor_token = f"§{major}"
        found = False
        for md_path in context.markdown_files():
            if md_path == command.path:
                continue
            try:
                text = md_path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            for line in text.split("\n"):
                if target_name not in line or anchor_token not in line:
                    continue
                other_files = {
                    m for m in _MD_LINK_RE.findall(line) if Path(m).name != target_name
                }
                if other_files:
                    found = True
                    break
            if found:
                break
        if found:
            findings.append(
                make_finding(
                    check=5,
                    severity=SEVERITY_ERROR,
                    file=command.file,
                    line=command.line,
                    command=command.command,
                    message=(
                        f"This absence assertion names {target_name} and "
                        f"section {anchor_token}, but a routing decision "
                        f"elsewhere in the plan moves {anchor_token} out of "
                        "that file to a different owner in the same plan -- "
                        "the assertion no longer describes the file it "
                        "targets"
                    ),
                )
            )
    return findings


def _has_ignore_case_flag(argv) -> bool:
    """True when the grep command matches case-insensitively (``-i``, ``-y``
    or ``--ignore-case``). Reads option letters only, on the same terms as
    ``_has_fixed_flag``.
    """
    for token in argv[1:]:
        if token == "--":
            return False
        if token == "--ignore-case":
            return True
        if token.startswith("-") and not token.startswith("--"):
            for ch in token[1:]:
                if ch in "iy":
                    return True
                if ch in _short_options_with_argument(argv):
                    break
    return False


def _self_vocabulary_hit_lines(text: str, pattern: str, ignore_case: bool, fixed: bool) -> list:
    """Return the 1-based numbers of the lines of ``text`` that carry
    ``pattern`` AND are the file's own vocabulary: an ATX heading, a legend
    line, a table header row (a ``|`` row directly followed by a ``|---|``
    separator), or a line opening with a bold label. Table data rows and
    plain prose never count. A pattern that is not a valid regular expression
    is matched as a literal, casefolded on both sides under ``-i``.
    """
    token_re = None
    if not fixed:
        try:
            token_re = re.compile(pattern, re.IGNORECASE if ignore_case else 0)
        except re.error:
            token_re = None
    needle = pattern.casefold() if ignore_case else pattern

    def carries_token(line: str) -> bool:
        if token_re is not None:
            return token_re.search(line) is not None
        return needle in (line.casefold() if ignore_case else line)

    lines = text.splitlines()
    hits = []
    for index, line in enumerate(lines):
        if not carries_token(line):
            continue
        is_table_header = (
            line.lstrip().startswith("|")
            and index + 1 < len(lines)
            and "|" in lines[index + 1]
            and _TABLE_SEPARATOR_RE.match(lines[index + 1]) is not None
        )
        if (
            _ATX_HEADING_RE.match(line)
            or _LEGEND_LINE_RE.match(line)
            or _BOLD_LABEL_LINE_RE.match(line)
            or is_table_header
        ):
            hits.append(index + 1)
    return hits


def _check6_substring_over_own_vocabulary(context: LintContext) -> list:
    """Check 6 -- an expect-0 grep for a bare token over a file whose own
    legend, table header or heading line carries that token too. The grep
    counts those lines as well, so it returns a non-zero count over a file
    with no offending data row.
    """
    findings = []
    for command in context.commands:
        if command.is_placeholder or not command.is_gate:
            continue
        expectation = _parse_expectation(_note_for(command))
        if expectation is None or expectation.value != 0 or expectation.comparator not in (None, "=="):
            continue
        argv = _static_argv(command.executed_text)
        if not argv or argv[0] != "grep":
            continue
        pattern, target = _grep_pattern_and_target(argv, context.base_of(command))
        if pattern is None or target is None or not target.is_file():
            continue
        if pattern.startswith("^") or "\\|" in pattern or "Verdict" in pattern:
            continue
        try:
            text = target.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        hit_lines = _self_vocabulary_hit_lines(
            text, pattern, _has_ignore_case_flag(argv), _has_fixed_flag(argv)
        )
        if not hit_lines:
            continue
        findings.append(
            make_finding(
                check=6,
                severity=SEVERITY_WARNING,
                file=command.file,
                line=command.line,
                command=command.command,
                message=(
                    f"This gate expects a bare token ({pattern!r}) to be "
                    f"absent from {target.name}, but that file's own legend, "
                    f"table header or heading line (line {hit_lines[0]}) "
                    "carries the token too -- the count includes those "
                    "lines, so the gate returns a non-zero count over a "
                    "correct file"
                ),
            )
        )
    return findings


def _check7_contradicted_before_baseline(context: LintContext) -> list:
    """Check 7 -- a Before-block gate whose stated baseline disagrees with
    what it measures against the live pre-edit tree. The baseline was
    authored from intent, not from a run.

    Takes Check 66's two guards: a task in a session that has begun is skipped,
    and a contradiction behind a producer that writes a file the gate reads is
    a WARNING.
    """
    if not context.execute:
        return []
    may_compare = None
    task_files: dict = {}
    findings = []
    for command in context.commands:
        if command.block != BLOCK_BEFORE or command.is_placeholder or not command.is_gate:
            continue
        note = _note_for(command)
        match = _BASELINE_RE.search(note)
        stated = _leading_int(note, match.start(1)) if match else None
        if stated is None:
            continue
        measured = _measured_value(command)
        if measured is None:
            continue
        if measured != stated:
            if may_compare is None:
                may_compare = _session_state_reader()
            if not may_compare(command.path):
                continue
            severity = SEVERITY_ERROR
            if _producer_may_write(context, command, task_files):
                severity = SEVERITY_WARNING
            findings.append(
                make_finding(
                    check=7,
                    severity=severity,
                    file=command.file,
                    line=command.line,
                    command=command.command,
                    message=(
                        f"This Before-block gate states a baseline of "
                        f"{stated}, but executing it against the live "
                        f"pre-edit tree measures {measured} -- the recorded "
                        "baseline was authored from intent, not from a run"
                    ),
                )
            )
    return findings


# A stated value counts only when it starts with an integer. A thousands
# separator is read as part of the number (``89,787``), and a decimal or a
# digit glued to a separator (``2.5``) is not an integer, so it is skipped.
_LEADING_INT_RE = re.compile(r"\s*(\d{1,3}(?:,\d{3})+|\d+)(?![.,]?\d)")


def _leading_int(text: str, start: int):
    """Return the integer that opens ``text`` at ``start``, or None."""
    match = _LEADING_INT_RE.match(text, start)
    if not match:
        return None
    return int(match.group(1).replace(",", ""))


def _stated_pre_edit(note: str):
    """The integer a gate states after ``pre-edit:``, or None."""
    match = _PRE_EDIT_RE.search(note)
    return _leading_int(note, match.end()) if match else None


def _stated_invariant(note: str):
    """The integer a gate states after ``invariant:``, or None."""
    match = _INVARIANT_MARKER_RE.search(note)
    # The closing ``**`` of a bold marker sits between it and the integer.
    return _leading_int(note.replace("*", " "), match.end()) if match else None


def _on_windows() -> bool:
    """True when the linter runs on Windows. A test patches this one helper."""
    return os.name == "nt"


# A Depends On entry that names no producer: empty, or ``none``, ``n/a`` or a
# dash, followed by the end, whitespace, ``(`` or an HTML comment.
_NO_PRODUCER_RE = re.compile(r"^(?:$|(?:none|n/a|-+|—|–)(?:$|\s|\(|<!--))", re.IGNORECASE)
# A Depends On entry that names a producer: a task number (``01``, ``Task 01``,
# ``01 (writes X)``), a full task id, or a cross-session/cross-sprint entry.
_PRODUCER_RE = re.compile(
    r"^(?:cross-session:|cross-sprint:|(?:task\s+)?\d{1,3}\b|[A-Za-z][A-Za-z0-9]*-S\d+-\d+-\d+\b)",
    re.IGNORECASE,
)
# A task number or id that prose follows, as ``01: adds the schema`` or
# ``01 - schema``. A range such as ``01 - 03`` is not one.
_NOTED_PRODUCER_RE = re.compile(
    r"^((?:(?:cross-session|cross-sprint):\s*)?(?:task\s+)?"
    r"(?:[A-Za-z][A-Za-z0-9]*(?:-META)?-S\d+-\d+-\d+|\d{1,3}[a-z]?))"
    r"(?=\s*:|\s+[-–—]+\s+(?!\d))",
    re.IGNORECASE,
)
# A task file name: ``{session id}-{task number}-{Agent}-{Name}.md``.
_TASK_NAME_ID_RE = re.compile(rf"^({_SESSION_ID})-(\d+[A-Za-z]?)-")
# A comment on an Output line can name paths the task does not write.
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
# A root placeholder that opens an Output path.
_ROOT_PLACEHOLDER_RE = re.compile(r"^\{(?:plugin|project|planwise)_root\}/")


def _producer_entries(text: str) -> tuple:
    """``(entries, runs_over)`` of a task file's ``**Depends On:**`` value.

    ``entries`` holds the entries that name a producer. An entry that starts
    with ``none``, ``n/a`` or a dash names none, whatever prose follows it, and
    so does prose of another shape. ``runs_over`` is True when the value
    continues on the next line, where this reader cannot follow it.
    """
    cell, following = header_field(text, "Depends On")
    entries = []
    for entry in depends_entries(cell):
        if _NO_PRODUCER_RE.match(entry):
            continue
        if not named_producers(entry):
            noted = _NOTED_PRODUCER_RE.match(entry)
            if noted:
                entry = noted.group(1)
            elif not _PRODUCER_RE.match(entry):
                continue
        entries.append(entry)
    return entries, runs_on(following)


def _task_files_by_id(folder: Path, cache: dict) -> dict:
    """``{(session id, step key): [task files]}`` under ``folder``."""
    if folder not in cache:
        index: dict = {}
        for path in sorted(folder.rglob("*.md")):
            match = _TASK_NAME_ID_RE.match(path.name)
            if match and path.parent.name != "Outputs" and _is_task_file(path):
                index.setdefault((match.group(1), step_key(match.group(2))), []).append(path)
        cache[folder] = index
    return cache[folder]


def _producer_task_files(task: Path, entry: str, plan_folder: Path, cache: dict):
    """The task files one Depends On entry names, or None when it does not
    resolve: it names no task, or a named task has no one file."""
    found: list = []
    for _label, session, key in named_producers(entry):
        if session is None:
            # A bare task number names a task of the same session folder.
            hits = [
                path
                for (_session, step), paths in _task_files_by_id(task.parent, cache).items()
                if step == key
                for path in paths
                if path.parent == task.parent
            ]
        else:
            hits = _task_files_by_id(plan_folder, cache).get((session, key), [])
        if len(hits) != 1:
            return None
        found.append(hits[0])
    return found or None


def _grep_file_operands(argv) -> list:
    """The paths a ``grep`` command reads: its file operands and any ``-f``
    pattern file. A recursive search with no operand reads ``.``."""
    files: list = []
    positionals: list = []
    pattern_given = literal = False
    tokens = iter(argv[1:])
    for token in tokens:
        if literal or token == "-" or not token.startswith("-"):
            positionals.append(token)
        elif token == "--":
            literal = True
        elif token.startswith("--"):
            name, separator, value = token.partition("=")
            if name in ("--regexp", "--file"):
                value = value if separator else next(tokens, "")
                pattern_given = True
                if name == "--file":
                    files.append(value)
        else:
            for index, letter in enumerate(token[1:], 1):
                if letter in _SHORT_OPTIONS_WITH_ARGUMENT:
                    value = token[index + 1:] or next(tokens, "")
                    pattern_given = pattern_given or letter in "ef"
                    if letter == "f":
                        files.append(value)
                    break
    # Without -e or -f, the first positional is the pattern.
    files += positionals if pattern_given else positionals[1:]
    if not files and _has_recursive_flag(argv):
        files = ["."]
    return files


def _name_admits(regex, anchored: bool):
    """The file filter of a native tool call, as that tool applies it."""
    if regex is None:
        return None
    return lambda relative: regex.fullmatch(relative if anchored else relative.rsplit("/", 1)[-1]) is not None


def _include_admits(argv):
    """The file filter of ``grep --include=GLOB``, or None without one."""
    globs = [token.partition("=")[2] for token in argv[1:] if token.startswith("--include=")]
    if not globs:
        return None
    return lambda relative: any(fnmatchcase(relative.rsplit("/", 1)[-1], glob) for glob in globs)


def _gate_read_paths(command: ExtractedCommand, base: Path) -> list:
    """``(path, admits)`` for each file or folder a measured gate reads, the
    paths from ``base``. ``admits`` says which files under a folder the gate
    counts, from their path relative to it, or is None when it counts all."""
    argv = _static_argv(command.executed_text)
    if not argv:
        return []
    tool = argv[0]
    if tool in _NATIVE_TOOLS:
        parse = parse_grep_call if tool == "Grep" else parse_glob_call
        params, _ = parse(argv)
        if params is None:
            return []
        # The same base the in-process tool resolves a relative path against.
        path = params["path"] or "."
        if tool == "Grep":
            admits = _name_admits(params["glob_regex"], params.get("glob_anchored", False))
        else:
            admits = _name_admits(params["regex"], params["anchored"])
        return [((locate_relative_path(path, base) or base) / path, admits)]
    admits = None
    if tool == "grep":
        operands = _grep_file_operands(argv)
        admits = _include_admits(argv)
    elif tool in ("wc", "ls"):
        operands = _positional_tokens(argv) or (["."] if tool == "ls" else [])
    else:
        operands = []
    return [(base / operand, admits) for operand in operands]


def _comparable_path(path) -> str:
    """One spelling for a path on disk, whether or not it exists yet."""
    return os.path.normcase(os.path.realpath(path)).replace("\\", "/")


_OUTPUT_WILDCARD_RE = re.compile(r"[*?\[]")
_OUTPUT_BRACES_RE = re.compile(r"\{[^{}]*\}")


def _output_covers(output: str, read: Path, admits, roots: list, producer_folder: Path,
                   reads_folder: bool | None = None) -> bool:
    """True when the ``**Output:**`` path ``output`` writes a file the gate
    reads at ``read``.

    ``Outputs/`` and ``../`` paths start at the producer's session folder, and
    any other path at one of ``roots``. A path that holds a folder also covers
    a longer spelling of itself. A bare file name does not, so it names only
    the file at a root. A root placeholder is dropped, because ``roots`` holds
    the folders those names stand for. A folder covers what it holds, with or
    without a trailing slash. A wildcard or a ``{...}`` placeholder covers every
    name it can stand for. A file under a folder the gate reads counts only when
    ``admits`` takes its name. ``reads_folder`` says that ``read`` is a folder,
    for one the plan has not created yet.
    """
    output = _ROOT_PLACEHOLDER_RE.sub("", output)
    output = _OUTPUT_BRACES_RE.sub("*", output)
    local = output.startswith(("Outputs/", "../"))
    anchors = [producer_folder] if local else roots
    wildcard = _OUTPUT_WILDCARD_RE.search(output) is not None
    folder = output.endswith("/") or (
        not wildcard and any((anchor / output).is_dir() for anchor in anchors))
    target_read = _comparable_path(read)
    if reads_folder is None:
        reads_folder = read.is_dir()
    tail = os.path.normcase(output).replace("\\", "/").rstrip("/")
    for anchor in anchors:
        if wildcard:
            pattern = _comparable_path(anchor) + "/" + tail
            if fnmatchcase(target_read, pattern):
                return True
            fixed = _OUTPUT_WILDCARD_RE.split(pattern, maxsplit=1)[0]
            if reads_folder and fixed.startswith(target_read + "/"):
                return True
            continue
        target = _comparable_path(anchor / output)
        if target == target_read:
            return True
        if folder and target_read.startswith(target + "/"):
            return True
        if (reads_folder and target.startswith(target_read + "/")
                and (folder or admits is None or admits(target[len(target_read) + 1:]))):
            return True
    if local or "/" not in tail:
        return False
    if wildcard:
        return fnmatchcase(target_read, "*/" + tail)
    return f"/{tail}/" in target_read if folder else target_read.endswith("/" + tail)


def _producer_outputs(text: str) -> set:
    """The paths a producer's ``**Output:**`` value writes. ``write_targets``
    drops a folder that only says where the bare names go, so each such name is
    joined to it again here."""
    text = _HTML_COMMENT_RE.sub(" ", text)
    targets = write_targets(text, keep_locators=True) or set()
    bare = {name for name in targets if "/" not in name}
    folders = {name for name in targets if name.endswith("/")}
    joined = {folder + name for folder in folders for name in bare}
    return (write_targets(text) or set()) | joined


def _output_roots(context: LintContext, command: ExtractedCommand, base: Path) -> list:
    """The folders an ``**Output:**`` path of this plan can start at."""
    from lint_gate_checks_layers import _root_places
    from lint_gate_checks_verify import _lint_project_root

    project_root = _lint_project_root(context.plan_root)
    roots = [
        project_root,
        project_root / _root_places(context.plan_root)[1],
        context.plan_root,
        base,
        _repo_root(command.path),
    ]
    return [root for root in roots if root is not None]


def _producer_may_write(context: LintContext, command: ExtractedCommand, cache: dict) -> bool:
    """True when a producer up the task's ``**Depends On:**`` chain writes a
    file the gate reads, or an entry on that chain resolves to no task file.
    A task that names no producer, or whose producers write none of the files
    the gate reads, gives False."""
    from token_saver_scan import find_master_plan

    base = context.base_of(command)
    reads = _gate_read_paths(command, base)
    master_plan = find_master_plan(command.path)
    plan_folder = master_plan.parent if master_plan else context.plan_root
    roots = _output_roots(context, command, base)

    queue, seen = [command.path], {command.path}
    while queue:
        task = queue.pop()
        try:
            text = task.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        entries, runs_over = _producer_entries(text)
        if runs_over:
            return True
        for entry in entries:
            producers = _producer_task_files(task, entry, plan_folder, cache)
            if producers is None:
                return True
            for producer in producers:
                if producer in seen:
                    continue
                seen.add(producer)
                queue.append(producer)
                produced = producer.read_text(encoding="utf-8", errors="replace")
                if any(
                    _output_covers(output, read, admits, roots, producer.parent)
                    for output in _producer_outputs(produced)
                    for read, admits in reads
                ):
                    return True
    return False


def _check66_stated_value_contradicts_measurement(context: LintContext) -> list:
    """Check 66 -- a value the gate says already holds before the work
    disagrees with what the executor measured on the live tree.

    Three stated values are compared: an After gate's ``invariant:`` integer,
    an After gate's ``pre-edit:`` integer, and a Before gate's stated
    expectation (``expect: N``, ``MUST be N`` and the other spellings
    ``_parse_expectation`` reads). A Before gate that states ``baseline:`` is
    Check 7's subject and is skipped here, so it is never reported twice.

    Stands down with execution off. Skips a placeholder, a command with no
    measured value (a refused command keeps its own refusal finding), a value
    that does not start with an integer, and a task in a session the Master
    Plan marks anything but NOT STARTED -- once a session has begun, the live
    tree need not hold the pre-task state.

    A contradiction is a WARNING, not an ERROR, when a producer up the task's
    ``**Depends On:**`` chain writes a file the gate reads (see
    ``_producer_may_write``): the producer edits the target first, so the stated
    value may project its edits. An entry that resolves to no task file also
    gives a WARNING. Every other contradiction keeps ERROR.
    """
    if not context.execute:
        return []
    may_compare = None
    task_files: dict = {}
    findings = []
    for command in context.commands:
        if command.block not in (BLOCK_BEFORE, BLOCK_AFTER):
            continue
        if command.is_placeholder or not command.is_gate:
            continue
        measured = _measured_value(command)
        if measured is None:
            continue
        note = _note_for(command)
        contradictions = []
        if command.block == BLOCK_AFTER:
            for label, stated in (
                ("invariant:", _stated_invariant(note)),
                ("pre-edit:", _stated_pre_edit(note)),
            ):
                if stated is not None and stated != measured:
                    contradictions.append(f"'{label} {stated}'")
        else:
            if _BASELINE_RE.search(note):
                continue
            expectation = _parse_expectation(note)
            if expectation is not None and not expectation.satisfies(measured):
                comparator = expectation.comparator or ""
                contradictions.append(f"the expectation '{comparator}{expectation.value}'")
        if not contradictions:
            continue
        if may_compare is None:
            may_compare = _session_state_reader()
        if not may_compare(command.path):
            continue
        severity = SEVERITY_ERROR
        if _producer_may_write(context, command, task_files):
            severity = SEVERITY_WARNING
        findings.append(
            make_finding(
                check=66,
                severity=severity,
                file=command.file,
                line=command.line,
                command=command.command,
                message=(
                    f"This {command.block}-block gate states "
                    f"{' and '.join(contradictions)}, but executing it against "
                    f"the live tree measures {measured} -- a value that must "
                    "already hold before the work was written from intent, "
                    "not from a run"
                ),
            )
        )
    return findings


# A paste-ready marker: ``<!--`` opens the line after optional whitespace and
# ``-->`` ends it. A marker inside an inline code span or mid-sentence does not
# open its line, so it never matches.
_PASTE_READY_RE = re.compile(r"^\s*<!--\s*paste-ready:\s*(.+?)\s*-->\s*$")
_FENCE_OPEN_RE = re.compile(r"^\s*(`{3,}|~{3,})")
# The grep options Check 67 can simulate. Anything else makes the gate UNCERTAIN.
_SIMULATED_GREP_FLAGS = frozenset("vciEFne")


def _fold_path(text: str) -> str:
    folded = text.strip().strip("`'\"").replace("\\", "/")
    while folded.startswith("./"):
        folded = folded[2:]
    return folded


def _paths_pair(a: str, b: str) -> bool:
    """Equal after slash folding, or one is the other's suffix on a whole segment."""
    a, b = _fold_path(a), _fold_path(b)
    if not a or not b:
        return False
    return a == b or a.endswith("/" + b) or b.endswith("/" + a)


_FENCE_CLOSE_RE = re.compile(r"^\s*(`{3,}|~{3,})\s*$")


def _closes_fence(line: str, mark: str) -> bool:
    """True when ``line`` closes a fence opened with ``mark``: the same fence
    character, at least as many of them, and no info string after them."""
    closer = _FENCE_CLOSE_RE.match(line)
    return bool(closer) and closer.group(1)[0] == mark[0] and len(closer.group(1)) >= len(mark)


def _paste_ready_blocks(path: Path):
    """Yield ``(marker_line, target, block_lines)`` for each marker in one file.

    ``block_lines`` is None when no fenced block follows the marker. Lines are
    split on LF with any CR dropped, so a CRLF file reads the same as an LF one.
    A marker inside a fenced block is ignored. One blockquote level is
    stripped from every line first, as ``_strip_blockquote`` does for the
    extractor, so a marker or fence inside a callout is read, and a fence
    inside a callout suppresses the markers it holds. A closing fence carries
    no info string.
    """
    try:
        text = path.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return
    raw = [line.rstrip("\r") for line in text.split("\n")]
    # ``lines`` is the blockquote-stripped view, read outside a fence. Inside a
    # fence, a line is stripped only when the fence's opener was quoted: a
    # plain fence's ``> ...`` lines are its content, not a callout.
    lines = [_strip_blockquote(line) for line in raw]

    def inner(at: int, quoted: bool) -> str:
        return lines[at] if quoted else raw[at]

    def is_quoted(at: int) -> bool:
        return _BLOCKQUOTE_RE.match(raw[at]) is not None

    fence = None
    fence_quoted = False
    index = 0
    while index < len(lines):
        line = lines[index]
        opener = _FENCE_OPEN_RE.match(line)
        if fence is not None:
            if fence_quoted and not is_quoted(index):
                # A fence inside a blockquote ends where the blockquote ends.
                fence = None
                continue
            if _closes_fence(inner(index, fence_quoted), fence):
                fence = None
            index += 1
            continue
        if opener:
            fence = opener.group(1)
            fence_quoted = is_quoted(index)
            index += 1
            continue
        marker = _PASTE_READY_RE.match(line)
        if not marker:
            index += 1
            continue
        probe = index + 1
        while probe < len(lines) and not lines[probe].strip():
            probe += 1
        block_open = _FENCE_OPEN_RE.match(lines[probe]) if probe < len(lines) else None
        if not block_open:
            yield index + 1, marker.group(1), None
            index += 1
            continue
        mark = block_open.group(1)
        quoted = is_quoted(probe)
        # As CommonMark does, strip up to the opening fence's indentation from
        # each body line, so a block inside a numbered step reads as written.
        indent = len(lines[probe]) - len(lines[probe].lstrip(" "))
        body = []
        end = probe + 1
        closed = False
        while end < len(lines):
            if quoted and not is_quoted(end):
                # A fence inside a blockquote ends where the blockquote ends.
                break
            line = inner(end, quoted)
            if _closes_fence(line, mark):
                closed = True
                break
            strip = min(indent, len(line) - len(line.lstrip(" ")))
            body.append(line[strip:])
            end += 1
        yield index + 1, marker.group(1), body
        index = end + 1 if closed else end


def _parse_simulated_grep(stage):
    """Read one grep stage into ``(flags, patterns, files)``, or a reason string
    when the stage holds something the simulation does not model."""
    if not stage or stage[0] != "grep":
        return f"stage '{stage[0] if stage else ''}' is not a grep"
    flags: set = set()
    patterns: list = []
    positionals: list = []
    tokens = stage[1:]
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token == "--":
            positionals.extend(tokens[index + 1:])
            break
        if token.startswith("--"):
            return f"option '{token}' is not simulated"
        if token.startswith("-") and len(token) > 1:
            letters = token[1:]
            for at, letter in enumerate(letters):
                if letter not in _SIMULATED_GREP_FLAGS:
                    return f"option '-{letter}' is not simulated"
                if letter == "e":
                    rest = letters[at + 1:]
                    if rest:
                        patterns.append(rest)
                    elif index + 1 < len(tokens):
                        index += 1
                        patterns.append(tokens[index])
                    else:
                        return "option '-e' has no pattern"
                    break
                flags.add(letter)
            index += 1
            continue
        positionals.append(token)
        index += 1
    if not patterns:
        if not positionals:
            return "the grep stage has no pattern"
        patterns.append(positionals.pop(0))
    return flags, patterns, positionals


def _translate_posix_classes(pattern: str):
    """Translate the POSIX classes of a grep pattern for Python ``re``.

    The translation lives in ``lint_gate_grep_tool``, which the native Grep
    reader shares. grep rejects a class outside a bracket expression, so this
    grep-side wrapper keeps that case a refusal.
    """
    return translate_posix_classes(pattern, bare_term_is_error=True)


def _simulate_grep_pipeline(stages, lines):
    """Run a grep-only pipeline over ``lines`` in process.

    Returns ``(count, None)`` -- the number a ``-c`` last stage prints, or the
    number of lines the pipeline outputs -- or ``(None, reason)`` when a stage
    cannot be simulated. Spawns nothing.
    """
    current = list(lines)
    for position, stage in enumerate(stages):
        parsed = _parse_simulated_grep(stage)
        if isinstance(parsed, str):
            return None, parsed
        flags, patterns, files = parsed
        if position == 0 and len(files) != 1:
            return None, "the first grep stage does not read exactly one file"
        if position > 0 and files:
            return None, "a later grep stage reads a file instead of its input"
        compiled = []
        for pattern in patterns:
            source = pattern
            if "F" not in flags:
                source, reason = _translate_posix_classes(pattern)
                if reason:
                    return None, reason
            with warnings.catch_warnings():
                # Python warns about a possible nested set on ``[[``; grep reads
                # it as a bracket holding ``[``, and the warning is noise here.
                warnings.simplefilter("ignore", FutureWarning)
                regex = _compile_grep_pattern(source, "E" in flags, "F" in flags)
                if regex is not None and "i" in flags:
                    regex = re.compile(regex.pattern, re.IGNORECASE)
            if regex is None:
                return None, f"pattern '{pattern}' does not compile"
            compiled.append(regex)
        kept = []
        for number, line in enumerate(current, start=1):
            hit = any(regex.search(line) for regex in compiled)
            if hit != ("v" in flags):
                kept.append(f"{number}:{line}" if "n" in flags else line)
        current = [str(len(kept))] if "c" in flags else kept
    last = _parse_simulated_grep(stages[-1])
    if "c" in last[0]:
        return int(current[0]), None
    return len(current), None


def _upper_bound(expectation):
    """The largest count an expectation admits, or None when it has no upper bound."""
    if expectation.comparator in (None, "==", "<="):
        return expectation.value
    if expectation.comparator == "<":
        return expectation.value - 1
    return None


def _check67_gate_rejects_paste_ready_block(context: LintContext) -> list:
    """Check 67 -- a gate fails against the brief's own paste-ready block.

    Reads each ``<!-- paste-ready: <target path> -->`` marker outside a fence,
    and the one fenced block after it. Pairs the block with every After or
    exit-criterion gate in the same task file whose first grep stage reads
    that path. A Before gate is skipped: it describes the tree before the block
    lands. A command with no expectation note, or one labelled WRONG, is not a
    gate and is skipped too. The gate's grep-only pipeline is simulated over the block's lines in
    process, so nothing is spawned and execution being off changes nothing.

    ERROR when the block alone exceeds the expectation's upper bound or
    equality: the finished file holds at least the block, so the gate cannot
    pass on correct work. WARNING when the gate states an integer ``pre-edit:``
    value and that value plus the block's count fails the expectation. The sum
    assumes the block is inserted. A whole-file write marks its gates with a
    non-integer ``pre-edit:`` value (``pre-edit: replaced``), which skips it.
    UNCERTAIN when a gate states an expectation but a later stage is not a
    grep, an option or a character class is not simulated, or a pattern does
    not compile. A gate with no parseable expectation, or whose first stage is
    ``rg``, gives no finding. A marker with no fenced block after it is a
    WARNING at the marker's line.
    """
    findings = []
    candidates = []
    for command in context.commands:
        if command.block not in (BLOCK_AFTER, BLOCK_EXIT_CRITERION) or command.is_placeholder:
            continue
        # The label is read from the note only: a gate may count WRONG labels.
        if not command.is_gate or "WRONG" in f"{command.comment} {command.annotation}":
            continue
        stage, stages = _first_grep_stage(command)
        if stage is None or stage[0] != "grep":
            continue
        parsed = _parse_simulated_grep(stage)
        files = parsed[2] if not isinstance(parsed, str) else _positional_tokens(stage)[1:]
        candidates.append((command, stages, files))

    for path in context.markdown_files():
        rel = _relative_name(path, context.plan_root)
        for marker_line, target, block in _paste_ready_blocks(path):
            if block is None:
                findings.append(
                    make_finding(
                        check=67,
                        severity=SEVERITY_WARNING,
                        file=rel,
                        line=marker_line,
                        command=f"<!-- paste-ready: {target} -->",
                        message=(
                            "This paste-ready marker has no fenced block after "
                            "it, so no gate can be checked against the block it "
                            "announces"
                        ),
                    )
                )
                continue
            # A gate's command has ``{plugin_root}`` resolved, so the target is too.
            resolved = target.replace(_PLUGIN_ROOT_TOKEN, _PLUGIN_ROOT)
            for command, stages, files in candidates:
                if command.path != path:
                    continue
                if not any(_paths_pair(resolved, name) for name in files):
                    continue
                findings.extend(
                    _paste_ready_finding(command, stages, block, rel, marker_line, target)
                )
    return findings


def _paste_ready_finding(command, stages, block, rel, marker_line, target) -> list:
    where = f"the paste-ready block for {target} at {rel}:{marker_line}"

    def finding(severity, message):
        return [
            make_finding(
                check=67,
                severity=severity,
                file=command.file,
                line=command.line,
                command=command.command,
                message=message,
            )
        ]

    note = _note_for(command)
    expectation = _parse_expectation(note)
    if expectation is None:
        invariant = _stated_invariant(note)
        if invariant is not None:
            expectation = _Expectation(None, invariant)
    if expectation is None:
        # A prose note ("shows the headings", "expect: pass") states nothing
        # to check the block against, so it gives no finding.
        return []
    count, reason = _simulate_grep_pipeline(stages, block)
    if count is None:
        return finding(
            SEVERITY_UNCERTAIN,
            f"This gate reads the target of {where}, but it could not be "
            f"simulated against the block: {reason}",
        )
    stated = f"{expectation.comparator or ''}{expectation.value}"
    upper = _upper_bound(expectation)
    if upper is not None and count > upper:
        return finding(
            SEVERITY_ERROR,
            f"This gate expects {stated}, but {where} alone counts {count} -- "
            "the brief's own block fails the brief's own gate, so the gate "
            "fails on correct work",
        )
    pre_edit = _stated_pre_edit(note)
    if pre_edit is not None and not expectation.satisfies(pre_edit + count):
        return finding(
            SEVERITY_WARNING,
            f"This gate expects {stated}; its pre-edit value {pre_edit} plus "
            f"the {count} counted in {where} gives {pre_edit + count}, which "
            "fails it",
        )
    return []


def _tool_call_findings(context: LintContext, *, check: int, matcher, message: str) -> list:
    """One WARNING per markdown line whose native tool call ``matcher`` flags.

    The matchers live in ``lint_gate_tool_calls``. A ``Grep`` or ``Glob`` call in
    a table row never becomes an extracted command, so these checks read the
    markdown lines directly.
    """
    return [
        make_finding(
            check=check,
            severity=SEVERITY_WARNING,
            file=_relative_name(path, context.plan_root),
            line=number,
            command=call,
            message=message,
        )
        for path, number, call in iter_tool_calls(context.markdown_files(), matcher)
    ]


def _check8_grep_tool_escaped_pipe_alternation(context: LintContext) -> list:
    """Check 8 -- a native ``Grep`` call whose pattern writes alternation as a
    backslash-pipe. The tool uses ripgrep syntax, where that escape matches a
    literal pipe, so the pattern matches nothing and a negative result reads
    as a real absence. A table cell forces the escape for a literal pipe,
    which is how it reaches the agent as raw text.

    Reads markdown lines directly, because a ``Grep`` call in a table row never
    becomes an extracted command. WARNING, not ERROR: the heuristic reads
    intent from the characters beside the escape. A line containing the word
    WRONG is a counter-example, not a gate, and is skipped. A template
    placeholder on the line does not exempt it.
    """
    return _tool_call_findings(
        context, check=8, matcher=grep_alternation_call, message=GREP_ALTERNATION_MESSAGE
    )


def _check17_glob_folder_led_pattern_with_path(context: LintContext) -> list:
    """Check 17 -- a native ``Glob`` call that sets ``path`` and writes a
    pattern starting with a literal folder segment. Inside a project the tool
    anchors a pattern that contains a slash at the project root and uses
    ``path`` only to filter the results, so the pattern matches nothing. An
    absence gate of that shape passes on any tree and a presence gate fails on
    correct work. WARNING, not ERROR: the linter cannot tell whether ``path``
    lies inside the project. A line containing the word WRONG is skipped.
    """
    return _tool_call_findings(
        context, check=17, matcher=glob_folder_led_call, message=GLOB_FOLDER_LED_MESSAGE
    )


# ---------------------------------------------------------------------------
# Checks 9-16 -- static shape checks over a gate's command text.
#
# A pipeline tokenises with a bare ``|`` token between its stages, so a static
# check can read each stage even though the executor refuses the whole command.
# Every check below reads the first stage's pattern and target the way Checks
# 3-6 do, and reads a target file's bytes only to classify a shape it has
# already matched. None of them runs anything, and none concludes a gate passed.
# ---------------------------------------------------------------------------

# A grep pattern that is one bare word: no anchor, no space, no metacharacter.
_SINGLE_WORD_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
# A grep pattern that is nothing but three or more digits.
_BARE_DIGITS_RE = re.compile(r"^\d{3,}$")
# A grep pattern that starts with a Markdown heading marker instead of ``^``.
_HEADING_PATTERN_RE = re.compile(r"^#{1,6} ")
# A verdict, gate, result or status label followed by its value, as a report
# skeleton prescribes it. The group spans label, colon and value so a caller can
# test whether any emphasis marker sits between them.
_VERDICT_LABELS = ("Verdict", "Gate", "Result", "Status")
_VERDICT_LABEL_RE = re.compile(
    r"(" + "|".join(_VERDICT_LABELS) + r"):\s*(PASS|FAIL|HALT|WRITTEN|COMPLETE|UNCERTAIN)\b"
)
# A grep context flag: ``-B1``, ``-A2``, ``-C1``, a combined ``-nB1``, or the
# bare letter whose count follows as the next token.
_CONTEXT_FLAG_RE = re.compile(r"^-[a-zA-Z]*[ABC]\d*$|^--(before-context|after-context|context)(=\d+)?$")
# pytest flags that consume the next token as their value, so that token is
# never a path argument.
_PYTEST_VALUE_FLAGS = frozenset(
    {"-c", "-k", "-m", "-p", "-o", "-W", "-n", "--rootdir", "--confcutdir", "--tb",
     "--maxfail", "--durations", "--deselect", "--ignore"}
)
_PLAN_LEVEL_SUFFIXES = ("Master-Plan.md", "Sprint-Plan.md")


def _pipeline_stages(argv) -> list:
    """Split a tokenised command on bare ``|`` tokens into its stages.

    ``shlex`` leaves a pipe as its own token, so ``grep -B1 x f | grep -c y``
    becomes two stages. A command with no pipe is one stage. Empty stages
    (a leading or doubled pipe) are dropped rather than reasoned about.
    """
    stages: list = []
    current: list = []
    for token in argv:
        if token == "|":
            if current:
                stages.append(current)
            current = []
        else:
            current.append(token)
    if current:
        stages.append(current)
    return stages


def _first_grep_stage(command: ExtractedCommand):
    """Return ``(stage, stages)`` when the command's first stage is a grep, else
    ``(None, stages)``. ``stages`` is None when the text does not tokenise."""
    argv = _static_argv(command.executed_text)
    if not argv:
        return None, None
    stages = _pipeline_stages(argv)
    if not stages or stages[0][0] not in ("grep", "rg"):
        return None, stages
    return stages[0], stages


def _target_bytes(target: Path):
    try:
        return target.read_bytes()
    except OSError:
        return None


# An unescaped ``\r`` in a pattern. Only a Perl pattern reads it as a carriage return.
_BACKSLASH_R_RE = re.compile(r"(?<!\\)(?:\\\\)*\\r")
# The same escape right before the end anchor, with no ``?`` or ``*`` after it,
# so the pattern matches only a line that still holds its carriage return.
_REQUIRED_CR_RE = re.compile(_BACKSLASH_R_RE.pattern + r"\$\Z")


def _shell_grep_strips_cr(stage) -> bool:
    """True when this shell ``grep`` stage drops the carriage return of a CRLF
    line before it matches. Only a Windows build does so, and ``-U`` or
    ``--binary`` turns it off. Reads option letters only, the way
    ``_has_fixed_flag`` does. It runs nothing, so the answer is the same with
    the executor off.
    """
    if not _on_windows():
        return False
    for token in stage[1:]:
        if token == "--":
            break
        if token == "--binary":
            return False
        if token.startswith("-") and not token.startswith("--"):
            for ch in token[1:]:
                if ch == "U":
                    return False
                if ch in _SHORT_OPTIONS_WITH_ARGUMENT:
                    break
    return True


def _check9_dollar_anchor_over_crlf_target(context: LintContext) -> list:
    """Check 9 -- a pattern anchored on ``$``, read by engine. On a CRLF file
    the carriage return sits between the last character and the line break.
    ``rg`` keeps it, and so does ``grep`` outside Windows or with ``-U``, so
    ``$`` never matches there and the gate returns a zero that reads like a
    real absence. Git Bash ``grep`` strips it first, so a plain ``$`` is
    correct there and stays silent.

    Where the engine keeps it: ERROR when the target is a readable file with
    CRLF endings, WARNING when the target does not exist yet (its endings are
    unknown), and silent on an LF-only file, a directory target or an escaped
    ``\\$``. An ``rg`` stage is also silent with ``--crlf`` or a ``\\r`` guard.

    A shell ``grep`` pattern that writes ``\\r`` before the anchor is a WARNING
    on every host and target, because ``grep`` reads it as the letter ``r``.
    Under ``-P`` or ``$'...'`` quoting it is a real carriage return and stays
    silent, unless the pattern requires it on a host whose ``grep`` strips it:
    that gate can never match, so it is an ERROR. ``-F`` has no anchor.
    A native ``Grep`` call is not read here.
    """
    findings = []
    for command in context.commands:
        if command.is_placeholder or not command.is_gate:
            continue
        stage, _ = _first_grep_stage(command)
        if stage is None or _has_fixed_flag(stage):
            continue
        pattern, target = _grep_pattern_and_target(stage, context.base_of(command))
        if pattern is None or not pattern.endswith("$") or pattern.endswith("\\$"):
            continue
        shell_grep = stage[0] == "grep"
        severity = SEVERITY_WARNING
        if _BACKSLASH_R_RE.search(pattern):
            # ``$'...'`` quoting hands grep a real carriage return, and
            # tokenising it leaves the ``$`` at the front of the pattern.
            if not shell_grep:
                continue
            if _has_perl_flag(stage) or pattern.startswith("$"):
                if not (_REQUIRED_CR_RE.search(pattern) and _shell_grep_strips_cr(stage)):
                    continue
                severity = SEVERITY_ERROR
                message = (
                    "This pattern requires a carriage return before `$`, and Git Bash "
                    "`grep` strips it before it matches, so the gate returns 0 on every "
                    "file. Write `grep -P` with `\\r?$`, or add `-U` to keep the "
                    "carriage return"
                )
            else:
                message = (
                    "`grep` reads `\\r` as the letter `r`, not as a carriage return, so "
                    "this guard can also match a line that ends in that letter. Write a "
                    "plain `$` for Git Bash `grep`, or `grep -P` with `\\r?$` for every host"
                )
        else:
            if _shell_grep_strips_cr(stage) if shell_grep else "--crlf" in stage:
                continue
            if target is not None and target.is_dir():
                continue
            detail = "the target cannot be read here, so its line endings are unknown"
            if target is not None and target.is_file():
                data = _target_bytes(target)
                if data is None or b"\r\n" not in data:
                    continue
                severity = SEVERITY_ERROR
                detail = (
                    f"{target.name} carries CRLF line endings, so `$` never matches "
                    "before the carriage return and the gate returns 0 on a correct file"
                )
            guard = "`grep -P` with `\\r?$`" if shell_grep else "`\\r?$` or `--crlf`"
            message = (
                f"This pattern anchors on `$`, and `{stage[0]}` keeps the carriage "
                f"return here; {detail}. Write {guard}, or anchor on `^` alone"
            )
        findings.append(
            make_finding(
                check=9,
                severity=severity,
                file=command.file,
                line=command.line,
                command=command.command,
                message=message,
            )
        )
    return findings


def _check10_single_term_coverage_count(context: LintContext) -> list:
    """Check 10 -- ``grep -c <one word> <file>.md`` against a threshold of two
    or more. ``grep -c`` counts lines, and a soft-wrapped paragraph is one
    line, so the number measures layout: a well-written paragraph that covers
    every clause fails it, and repeating the word anywhere passes it.
    """
    findings = []
    for command in context.commands:
        if command.is_placeholder or not command.is_gate:
            continue
        if _INVARIANT_MARKER_RE.search(_note_for(command)):
            continue
        stage, stages = _first_grep_stage(command)
        if stage is None or stage[0] != "grep" or len(stages) != 1:
            continue
        if not _has_count_flag(stage):
            continue
        pattern, target = _grep_pattern_and_target(stage, context.base_of(command))
        if pattern is None or target is None or not _SINGLE_WORD_RE.match(pattern):
            continue
        if target.suffix.lower() != ".md":
            continue
        expectation = _parse_expectation(_note_for(command))
        if expectation is None or expectation.comparator not in (">=", ">") or expectation.value < 2:
            continue
        findings.append(
            make_finding(
                check=10,
                severity=SEVERITY_WARNING,
                file=command.file,
                line=command.line,
                command=command.command,
                message=(
                    f"This gate counts lines holding the single term {pattern!r} "
                    "in a prose file against a threshold of "
                    f"{expectation.comparator}{expectation.value}. `grep -c` "
                    "counts lines, so the number measures layout, not coverage: "
                    "a well-written paragraph fails it and a padded one passes. "
                    "Assert each clause by its own distinctive phrase, or use "
                    "`grep -o … | wc -l` and say what an occurrence count proves"
                ),
            )
        )
    return findings


def _check11_verdict_pattern_drops_emphasis(context: LintContext) -> list:
    """Check 11 -- a verdict-line pattern typed from the rendered line. A
    skeleton that prescribes ``**Gate:** PASS`` puts two asterisks between the
    label and the value, so ``grep 'Gate: PASS'`` returns 0 on a passing
    artifact. ERROR when the target file exists and carries the bold form,
    WARNING when the target does not exist yet, silent when the target carries
    the bare form the pattern matches.
    """
    findings = []
    for command in context.commands:
        if command.is_placeholder or not command.is_gate:
            continue
        stage, _ = _first_grep_stage(command)
        if stage is None:
            continue
        pattern, target = _grep_pattern_and_target(stage, context.base_of(command))
        if pattern is None:
            continue
        match = _VERDICT_LABEL_RE.search(pattern)
        if not match or "*" in match.group(0):
            continue
        label = match.group(1)
        severity = SEVERITY_WARNING
        detail = "the target cannot be read here, so copy the verdict line's bytes from its skeleton"
        if target is not None and target.is_file():
            data = _target_bytes(target)
            if data is None:
                continue
            text = data.decode("utf-8", errors="replace")
            if f"**{label}:**" in text:
                severity = SEVERITY_ERROR
                detail = (
                    f"{target.name} writes the line as `**{label}:** …`, so the "
                    "literal the pattern wants is absent and the gate returns 0 "
                    "on a passing artifact"
                )
            else:
                continue
        findings.append(
            make_finding(
                check=11,
                severity=severity,
                file=command.file,
                line=command.line,
                command=command.command,
                message=(
                    f"This pattern reads the verdict label `{label}:` with no "
                    f"emphasis between label and value; {detail}. Use "
                    f"`grep -cF '**{label}:** …'` or `\\*\\*{label}:\\*\\* …`, "
                    "and dry-run it on a passing and a failing copy"
                ),
            )
        )
    return findings


# Check 86 asks the engine, not the spelling, whether a gate accepts a failing
# verdict: it compiles the gate's pattern and runs it over probe lines.

# Lines with no label and no verdict. A pattern that keeps one reads any line.
_NEUTRAL_PROBES = ("Xx0", "QZKW")
# Stages that keep or reorder lines without rewriting them.
_LINE_KEEPING_STAGES = frozenset({"cat", "head", "tail", "sort", "uniq"})
_SPRINT_FOLDER_RE = re.compile(r"^Sprint-\d+-")
# Python's ``re`` has no timeout, so a pattern that could backtrack for minutes
# is not probed. The bounds count the points where a match can choose.
_BRACE_RE = re.compile(r"\{(\d*)(,?)(\d*)\}")
_MAX_CHOICES = 8
_MAX_UNBOUNDED = 3
_MAX_BRACE = 100
# The product of the ways each choice can go. An open-ended repeat counts 32.
_MAX_PATHS = 100_000
# Label words a pattern holds before a colon or a table pipe (``\0`` here).
_PATTERN_LABEL_RE = re.compile(r"([A-Za-z][A-Za-z0-9_-]*(?: [A-Za-z0-9_-]+)*)[*+? ]*(?::|\0)")
# A bracket expression that holds whitespace only, and the escapes that do. No
# probe line holds two whitespace characters in a row, so a repeat over one of
# these can take at most one character.
_SPACE_CLASS_RE = re.compile(r"\[(?:\\[strnfv ]|[ \t\r\n\f\v])+\]")
_SPACE_ESCAPES = frozenset("strnfv ")
_SPACE_CHARS = frozenset(" \t\r\n\f\v")
# Under this flag a space in a pattern is layout, so the rule above fails.
_VERBOSE_FLAG_RE = re.compile(r"\(\?[a-zA-Z]*x")
_EXIT_STATUS_RE = re.compile(
    r"(?i)\bexpect\s*:?\s*exits?(?:\s+(?:code|status))?\s*:?\s*(\d+)"
)
_PROBE_LONG_FLAGS = {
    "--invert-match": "v", "--ignore-case": "i", "--word-regexp": "w",
    "--line-regexp": "x", "--extended-regexp": "E", "--fixed-strings": "F",
    "--perl-regexp": "P", "--count": "c", "--files-with-matches": "l",
    "--files-without-match": "files-without", "--quiet": "q", "--silent": "q",
}
# Option letters and long options that take a value, so the value is no pattern.
_PROBE_VALUE_LETTERS = {"grep": frozenset("efmABCdD"), "rg": frozenset("efmABCEdgjMrtT")}
_PROBE_VALUE_OPTIONS = frozenset(
    {
        "--regexp", "--file", "--max-count", "--after-context", "--before-context",
        "--context", "--directories", "--devices", "--label", "--binary-files",
        "--include", "--exclude", "--exclude-dir", "--glob", "--type",
        "--type-not", "--replace", "--max-columns", "--threads", "--encoding",
        "--max-depth",
    }
)
# Long options that take a value for rg only. grep reads ``--color`` alone.
_PROBE_RG_VALUE_OPTIONS = frozenset(
    {
        "--color", "--colors", "--sort", "--sortr", "--engine", "--iglob",
        "--type-add", "--ignore-file", "--max-filesize", "--pre", "--pre-glob",
        "--context-separator", "--path-separator",
    }
)


def _may_stall(source: str) -> bool:
    """True when a compiled pattern could backtrack for a long time. That is a
    repeated group that holds a choice, a brace number over ``_MAX_BRACE``, or
    more choice points, open-ended repeats or paths than the bounds allow. A
    choice point is a repeat, a ``?`` or a group that holds an alternation. A
    repeat over whitespace only is a choice point and never open-ended."""
    if _VERBOSE_FLAG_RE.match(source):
        return True
    choices = unbounded = index = 0
    paths = 1
    groups = [[False, 0]]  # per open group: holds a choice, count of ``|``
    closed_choice = space_atom = False
    while index < len(source):
        char = source[index]
        brace = _BRACE_RE.match(source, index) if char == "{" else None
        if char in "*+?" or (brace and (brace.group(1) or brace.group(3))):
            repeats, open_ended, ways, end = char != "?", char != "?", 2, index + 1
            if brace:
                low = int(brace.group(1) or 0)
                high = int(brace.group(3)) if brace.group(3) else None
                if not brace.group(2):
                    high = low
                if max(low, high or 0) > _MAX_BRACE:
                    return True
                open_ended = high is None or high - low > 3
                repeats = high is None or high > 1
                ways, end = 1 if open_ended else high - low + 1, brace.end()
            if repeats and closed_choice:
                return True
            if space_atom:
                open_ended, ways = False, min(ways, 2)
            choices += 1
            unbounded += open_ended
            paths *= 32 if open_ended else max(ways, 1)
            groups[-1][0] = True
            closed_choice = space_atom = False
            # A following ``?`` or ``+`` only makes the repeat lazy or possessive.
            index = end + 1 if source[end:end + 1] in ("?", "+") else end
            continue
        closed_choice = False
        space_class = _SPACE_CLASS_RE.match(source, index) if char == "[" else None
        space_atom = (
            space_class is not None
            or char in _SPACE_CHARS
            or (char == "\\" and source[index + 1:index + 2] in _SPACE_ESCAPES)
        )
        if space_class:
            index = space_class.end()
            continue
        if char == "\\":
            index += 1
        elif char == "[":
            index += 2 if source[index + 1:index + 2] == "^" else 1
            index += 1 if source[index:index + 1] == "]" else 0
            while index < len(source) and source[index] != "]":
                index += 2 if source[index] == "\\" else 1
        elif char == "(":
            groups.append([False, 0])
            # The ``?`` of ``(?:``, ``(?i)`` or a lookahead is no quantifier.
            index += 1 if source[index + 1:index + 2] == "?" else 0
        elif char == ")" and len(groups) > 1:
            holds, bars = groups.pop()
            if bars:
                choices += 1
                paths *= bars + 1
                holds = True
            closed_choice = holds
            groups[-1][0] = groups[-1][0] or holds
        elif char == "|":
            groups[-1][1] += 1
        index += 1
    return choices > _MAX_CHOICES or unbounded > _MAX_UNBOUNDED or paths > _MAX_PATHS


def _input_files(tokens: list) -> list:
    """The file operands among ``tokens``, with output redirections dropped."""
    files: list = []
    skip = False
    for token in tokens:
        if skip:
            skip = False
        elif ">" in token:
            skip = token.endswith(">")
        elif token != "<":
            files.append(token.replace("\\", "/").removeprefix("./"))
    return files


def _feeding_files(stage: list) -> list:
    """The files a ``cat``, ``head``, ``tail`` or ``tr`` stage reads."""
    if stage[0] == "tr":
        return _input_files(stage[stage.index("<") + 1:]) if "<" in stage else []
    operands = [
        token
        for before, token in pairwise(stage)
        if not token.startswith("-") and before not in ("-n", "-c")
    ]
    return _input_files(operands)


def _grep_stage_patterns(stage: list):
    """Return ``(flags, patterns, files)`` for one grep or rg stage, or None when
    the stage's patterns cannot be read, such as patterns that come from a file."""
    value_letters = _PROBE_VALUE_LETTERS[stage[0]]
    value_options = _PROBE_VALUE_OPTIONS
    if stage[0] == "rg":
        value_options = value_options | _PROBE_RG_VALUE_OPTIONS
    flags: set = set()
    explicit: list = []
    positionals: list = []
    tokens = iter(stage[1:])
    for token in tokens:
        if token == "--":
            positionals.extend(tokens)
        elif token.startswith("--"):
            name, separator, value = token.partition("=")
            flags.add(_PROBE_LONG_FLAGS.get(name, name))
            if name in value_options and not separator:
                value = next(tokens, None)
            if name == "--file":
                return None
            if name == "--regexp":
                explicit.append(value)
        elif token.startswith("-") and len(token) > 1:
            for at, letter in enumerate(token[1:], start=1):
                if letter not in value_letters:
                    flags.add(letter)
                    continue
                value = token[at + 1:] or next(tokens, None)
                if letter == "f":
                    return None
                if letter == "e":
                    explicit.append(value)
                break
        else:
            positionals.append(token)
    patterns = explicit or positionals[:1]
    if not patterns or None in patterns:
        return None
    return flags, patterns, _input_files(positionals if explicit else positionals[1:])


def _probe_regex(pattern: str, flags: set, ripgrep: bool):
    """Compile one pattern the way its stage matches it, with ``-i``, ``-w`` and
    ``-x`` applied, or None when it cannot be probed."""
    fixed = "F" in flags
    if not fixed:
        pattern, reason = translate_posix_classes(pattern, bare_term_is_error=not ripgrep)
        if reason is not None:
            return None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", FutureWarning)
            regex = _compile_grep_pattern(pattern, "E" in flags, fixed, ripgrep or "P" in flags)
            if regex is None or _may_stall(regex.pattern):
                return None
            source = regex.pattern
            if "w" in flags:
                source = rf"(?<!\w)(?:{source})(?!\w)"
            if "x" in flags:
                source = rf"\A(?:{source})\Z"
            return re.compile(source, re.IGNORECASE if flags & {"i", "y"} else 0)
    except (re.error, OverflowError, RecursionError):
        return None


def _shell_stages(text: str):
    """Tokenise one command line into its pipeline stages, or None. Only an
    unquoted, unescaped pipe splits, so ``a.md|grep`` splits and ``'x\\|y'``
    does not. The pipeline ends at ``||``, ``&&`` or ``;``."""
    masked = _scan(text).masked
    pieces: list = []
    start = index = 0
    end = len(text)
    while index < len(masked):
        if masked[index] == "\\":
            index += 2
            continue
        if masked[index] == ";" or masked[index:index + 2] in ("||", "&&"):
            end = index
            break
        if masked[index] == "|":
            pieces.append(text[start:index])
            start = index + 1
        index += 1
    pieces.append(text[start:end])
    stages = [_static_argv(piece) for piece in pieces]
    if None in stages:
        return None
    return [stage for stage in stages if stage]


def _read_gate(text: str):
    """Return ``(filters, targets, quiet)`` for a search gate that can be probed,
    else None. ``filters`` holds ``(inverted, regexes)`` for each line filter, at
    least one of them not inverted. ``targets`` is the set of files searched, and
    ``quiet`` says that the gate answers by exit status."""
    argv = _static_argv(text)
    if not argv:
        return None
    if argv[0] == "Grep":
        params, _ = parse_grep_call(argv)
        if params is None or _may_stall(params["regex"].pattern):
            return None
        targets = _input_files([params["path"]] if params["path"] else [])
        return [(False, [params["regex"]])], frozenset(targets), False
    filters: list = []
    targets: list = []
    quiet = False
    for stage in _shell_stages(text) or []:
        name = stage[0]
        if name == "wc":
            quiet = False
            break
        if name in _LINE_KEEPING_STAGES or (name == "tr" and "-d" in stage):
            if not filters:
                targets += _feeding_files(stage)
            quiet = False
            continue
        if name not in ("grep", "rg"):
            return None
        parsed = _grep_stage_patterns(stage)
        if parsed is None:
            return None
        flags, patterns, files = parsed
        if not filters:
            targets += files
        # rg reads ``-L`` as "follow links", so only grep inverts on it.
        inverting = {"v", "files-without"} | ({"L"} if name == "grep" else set())
        regexes = [_probe_regex(p, flags, name == "rg") for p in patterns]
        if None in regexes:
            return None
        filters.append((bool(flags & inverting), regexes))
        quiet = "q" in flags
        if flags & ({"c", "l", "q"} | inverting - {"v"}):
            break  # a later stage reads a count or a name, not the lines
    if all(inverted for inverted, _ in filters):
        return None
    return filters, frozenset(targets), quiet


def _keeps(filters: list, line: str) -> bool:
    """True when every filter of a gate lets ``line`` through."""
    return all(
        any(regex.search(line) for regex in regexes) != inverted
        for inverted, regexes in filters
    )


def _spells_verdict(filters: list) -> bool:
    """True when the gate's own pattern writes PASS or FAIL."""
    return any(
        re.search("PASS|FAIL", regex.pattern, regex.flags & re.IGNORECASE)
        for inverted, regexes in filters
        if not inverted
        for regex in regexes
    )


def _probe_labels(filters: list) -> list:
    """The shared verdict labels plus the label words the gate's patterns hold."""
    labels = list(_VERDICT_LABELS)
    for inverted, regexes in filters:
        if inverted:
            continue
        for regex in regexes:
            text = regex.pattern.replace(r"\|", "\0")  # an escaped pipe is a table cell
            text = re.sub(r"\\s|\\ ", " ", _SPACE_CLASS_RE.sub(" ", text))
            text = re.sub(r"\\[A-Za-z]", "^", text).replace("\\", "")
            labels += [
                label
                for label in _PATTERN_LABEL_RE.findall(text)[:3]
                if label not in ("PASS", "FAIL") and len(label) <= 40
            ]
    return list(dict.fromkeys(labels))


def _verdict_shapes(labels: list) -> list:
    """``(prefix, suffix, label)`` for each way a report writes a verdict line,
    plus the bare value with no label."""
    shapes: list = []
    for label in labels:
        for name in dict.fromkeys((label, label.upper())):
            shapes += [
                (lead + form, "", label)
                for lead in ("", "## ", "- ")
                for form in (f"{name}: ", f"**{name}:** ", f"**{name}**: ")
            ]
            shapes.append((f"| {name} | ", " |", label))
            shapes.append((f"**{name}:** **", "**", label))
    shapes.append(("", "", None))
    return shapes


def _accepted_fail_probe(filters: list):
    """Return the ``(prefix, suffix, label)`` shapes whose PASS line and FAIL
    line the filters both keep, or None when there is none.

    A match must take in the start of the verdict value: a pattern that stops at
    the label, such as ``Verdict:`` or ``Status``, only asks whether the line
    exists. A pattern that keeps a neutral line reads any line. The bare value
    counts only for a pattern that writes PASS or FAIL."""

    def reads(line, value_at):
        return any(
            match.start() <= value_at < match.end()
            for inverted, regexes in filters
            if not inverted
            for regex in regexes
            for match in regex.finditer(line)
        )

    if any(_keeps(filters, probe) for probe in _NEUTRAL_PROBES):
        return None
    hits = []
    for prefix, suffix, label in _verdict_shapes(_probe_labels(filters)):
        if label is None and not _spells_verdict(filters):
            continue
        passing, failing = f"{prefix}PASS{suffix}", f"{prefix}FAIL{suffix}"
        if (
            _keeps(filters, passing)
            and _keeps(filters, failing)
            and (reads(passing, len(prefix)) or reads(failing, len(prefix)))
        ):
            hits.append((prefix, suffix, label))
    return hits or None


def _gate_polarity(note: str, quiet: bool):
    """True for a gate that expects a match, False for one that expects none,
    None when the note states neither. A quiet search states it as an exit
    status."""
    status = _EXIT_STATUS_RE.search(_expected_part(note)) if quiet else None
    if status:
        return {"0": True, "1": False}.get(status.group(1))
    if _is_presence_gate(note):
        return True
    return False if _is_absence_gate(note) else None


def _pinned_by_sibling(hits: list, targets: frozenset, siblings: list) -> bool:
    """True when another gate of the same file, over the same files, completes
    the verdict check. That is a gate expecting a match that keeps the PASS line
    and rejects the FAIL one, or a gate expecting none that keeps the FAIL one."""
    for wanted, filters, other_targets in siblings:
        if not targets or other_targets != targets:
            continue
        for prefix, suffix, _ in hits:
            failing = _keeps(filters, f"{prefix}FAIL{suffix}")
            if wanted and not failing and _keeps(filters, f"{prefix}PASS{suffix}"):
                return True
            if not wanted and failing:
                return True
    return False


def _names_verdict(criterion: str, labels: set) -> bool:
    """True when a criterion names a label the gate reads, or the word verdict."""
    words = "|".join(re.escape(label) for label in ("verdict", *sorted(labels)))
    return re.search(rf"\b(?:{words})s?\b", criterion, re.IGNORECASE) is not None


# The two values written as alternatives, such as ``PASS or FAIL``.
_VALUE_SEPARATOR = r"[`*]*(?:\s*,?\s+or\s+|\s*\\?[/|]\s*)[`*]*"
_BOTH_VALUES_RE = re.compile(
    rf"\bPASS\b{_VALUE_SEPARATOR}FAIL\b|\bFAIL\b{_VALUE_SEPARATOR}PASS\b"
)


def _offers_both_values(path: Path, labels: set) -> bool:
    """True when an unfenced criteria line of the file names the gate's verdict
    and offers PASS or FAIL. A search written on the line is not an offer."""
    for _, _, stripped, fenced, _ in _criteria_lines(path):
        if fenced or "WRONG" in stripped:
            continue
        prose = _INLINE_CODE_RE.sub(
            lambda span: " " if _looks_like_command(span[1].strip()) else span[0], stripped
        )
        prose = _NATIVE_CALL_ARGS_RE.sub(" ", prose)
        if _BOTH_VALUES_RE.search(prose) and _names_verdict(prose, labels):
            return True
    return False


# A file name as a criterion writes it. A ``{slot}`` or ``*`` stands for any text.
_NAMED_FILE_RE = re.compile(
    r"[\w*{}.-]*[\w*}]"
    r"\.(?:md|txt|json|jsonl|log|csv|yaml|yml|toml|xml|html|py|ts|tsx|js|sh|ps1|diff|patch)\b",
    re.IGNORECASE,
)


def _reads_named_file(criterion: str, targets: frozenset) -> bool:
    """True when a criterion names no file, or names one that the gate reads.
    Files are compared by name, and either side may hold a ``*``."""
    named = [
        re.sub(r"\{[^{}]*\}", "*", name).casefold()
        for name in _NAMED_FILE_RE.findall(criterion)
    ]
    read = [target.rsplit("/", 1)[-1].casefold() for target in targets]
    return not named or any(
        fnmatchcase(target, name) or fnmatchcase(name, target)
        for name in named
        for target in read
    )


def _plan_level_files(gate_path: Path, plan_root: Path) -> list:
    """The Sprint Plan files of the gate's ``Sprint-NN-*`` folder, then the plan
    root's Master Plan files. A ``-Part-N-`` file of either counts."""
    master, sprint = (suffix.removesuffix(".md") for suffix in _PLAN_LEVEL_SUFFIXES)
    found: list = []
    for folder in gate_path.parents:
        if _SPRINT_FOLDER_RE.match(folder.name):
            found = sorted(folder.glob(f"*-{sprint}*.md"))
            break
        if folder == plan_root:
            break
    return found + sorted(plan_root.glob(f"*-{master}*.md"))


def _check86_verdict_gate_accepts_fail(context: LintContext) -> list:
    """Check 86 -- a gate that expects a match and whose pattern accepts a FAIL
    verdict line as well as a PASS one, so it passes on a failing report.

    ERROR when a criterion of the gate's own file requires PASS, names no FAIL
    and names the verdict the gate reads. WARNING when such a criterion of its
    own file does not name it and the pattern writes PASS or FAIL, or when one
    that names it sits in the Sprint Plan or the Master Plan. A plan-level
    criterion that names files counts only when the gate reads one of them. The
    own file raises neither when it offers both values for that verdict. Silent
    otherwise, and when a sibling gate completes the check.
    """
    # (path, file, line, command, executed text, note, is a Before gate)
    gates: list = []
    lines: dict = {}
    for c in context.commands:
        exit_row = c.block == BLOCK_EXIT_CRITERION
        if c.is_placeholder or not (c.is_gate or exit_row):
            continue
        note = _note_for(c)
        if exit_row:
            # A prose row states its expectation beside the command span.
            if c.path not in lines:
                lines[c.path] = c.path.read_text(encoding="utf-8").split("\n")
            note = f"{note} {lines[c.path][c.line - 1].strip()}"
        gates.append(
            (c.path, c.file, c.line, c.command, c.executed_text, note, c.block == BLOCK_BEFORE)
        )
    for path in context.markdown_files():
        rel = _relative_name(path, context.plan_root)
        gates.extend(
            (path, rel, number, call, call, note, False)
            for _, number, call, note in _criteria_rows(path)
        )

    presence: list = []
    siblings: dict = {}
    for path, rel, number, command, text, note, before in gates:
        read = _read_gate(text)
        if read is None:
            continue
        filters, targets, quiet = read
        wanted = _gate_polarity(note, quiet)
        if wanted is None:
            continue
        if wanted:
            presence.append((path, rel, number, command, filters, targets))
        if not before:  # a Before gate reads the tree the work has not touched
            siblings.setdefault(path, []).append((wanted, filters, targets))

    findings = []
    for path, rel, number, command, filters, targets in presence:
        hits = _accepted_fail_probe(filters)
        if not hits or _pinned_by_sibling(hits, targets, siblings.get(path, [])):
            continue
        labels = {label for _, _, label in hits if label}
        # A file that offers both values for this verdict accepts the FAIL line.
        own = [] if _offers_both_values(path, labels) else _pass_only_criteria(path)
        named = next((line for line, text in own if _names_verdict(text, labels)), None)
        severity = SEVERITY_WARNING
        if named is not None:
            severity, where = SEVERITY_ERROR, f"line {named} of this file requires PASS"
        elif own and _spells_verdict(filters):
            where = f"line {own[0][0]} of this file requires PASS and names no verdict of this gate"
        else:
            found = next(
                (
                    (plan_file, line)
                    for plan_file in _plan_level_files(path, context.plan_root)
                    for line, text in _pass_only_criteria(plan_file)
                    if _names_verdict(text, labels) and _reads_named_file(text, targets)
                ),
                None,
            )
            if found is None:
                continue
            where = f"line {found[1]} of {_relative_name(found[0], context.plan_root)} requires PASS"
        prefix, suffix, _ = hits[0]
        findings.append(
            make_finding(
                check=86,
                severity=severity,
                file=rel,
                line=number,
                command=command,
                message=(
                    "This gate expects a match, and its pattern also matches the "
                    f"failing line {prefix + 'FAIL' + suffix!r}, so it passes on a "
                    f"failing report, while {where}. Pin the PASS value in the "
                    "pattern. See references/gate-anchor-outcome-set.md §10.7"
                ),
            )
        )
    return findings


def _check12_heading_counted_by_substring(context: LintContext) -> list:
    """Check 12 -- a heading counted by substring. A pattern that starts with
    the heading marker and no ``^`` also matches every prose line that quotes
    the heading, which the plan that defines the convention always does.
    """
    findings = []
    for command in context.commands:
        if command.is_placeholder or not command.is_gate:
            continue
        stage, _ = _first_grep_stage(command)
        if stage is None:
            continue
        pattern, _ = _grep_pattern_and_target(stage, context.plan_root)
        if pattern is None or not _HEADING_PATTERN_RE.match(pattern):
            continue
        findings.append(
            make_finding(
                check=12,
                severity=SEVERITY_WARNING,
                file=command.file,
                line=command.line,
                command=command.command,
                message=(
                    f"This pattern counts a Markdown heading by substring ({pattern!r}), "
                    "so every prose line that quotes the heading counts too. Anchor it "
                    "at the start of the line (`^## …`) and record both counts when "
                    "they differ"
                ),
            )
        )
    return findings


def _check13_bare_numeric_literal(context: LintContext) -> list:
    """Check 13 -- a pattern that is nothing but digits. It matches every
    longer number that contains it, and the near-multiples of one constant
    co-occur in exactly the files where the constant is searched for.
    """
    findings = []
    for command in context.commands:
        if command.is_placeholder or not command.is_gate:
            continue
        stage, _ = _first_grep_stage(command)
        if stage is None:
            continue
        pattern, _ = _grep_pattern_and_target(stage, context.plan_root)
        if pattern is None or not _BARE_DIGITS_RE.match(pattern):
            continue
        findings.append(
            make_finding(
                check=13,
                severity=SEVERITY_WARNING,
                file=command.file,
                line=command.line,
                command=command.command,
                message=(
                    f"This pattern is the bare number {pattern}, which also matches "
                    f"{pattern}0 and 1{pattern}. Guard the digit boundaries: "
                    f"`grep -E '(^|[^0-9]){pattern}([^0-9]|$)'`; `\\b` is not enough, "
                    "because a digit is a word character"
                ),
            )
        )
    return findings


def _is_context_flag(token: str) -> bool:
    return bool(_CONTEXT_FLAG_RE.match(token))


def _check14_context_window_counted(context: LintContext) -> list:
    """Check 14 -- a pipeline that counts the output of a ``grep -B/-A/-C``
    context window. The window emits the matching line as well as its
    neighbours, so a per-hit budget is off by the hit count, and a tag written
    on the same line as its call is invisible to a filter aimed at the
    neighbouring line.
    """
    findings = []
    for command in context.commands:
        if command.is_placeholder or not command.is_gate:
            continue
        argv = _static_argv(command.executed_text)
        if not argv:
            continue
        stages = _pipeline_stages(argv)
        if len(stages) < 2:
            continue
        window_at = None
        for index, stage in enumerate(stages):
            if stage[0] == "grep" and any(_is_context_flag(token) for token in stage[1:]):
                window_at = index
                break
        if window_at is None:
            continue
        counted = False
        for stage in stages[window_at + 1:]:
            if stage[0] == "grep" and _has_count_flag(stage):
                counted = True
            if stage[0] == "wc":
                counted = True
        if not counted:
            continue
        findings.append(
            make_finding(
                check=14,
                severity=SEVERITY_WARNING,
                file=command.file,
                line=command.line,
                command=command.command,
                message=(
                    "This pipeline counts the output of a grep context window. "
                    "The window emits the matching line as well as its neighbours, "
                    "so a per-hit budget is off by the hit count, and a tag on the "
                    "same line as its call is invisible to a filter aimed at the "
                    "neighbouring line. Count the shape on one line, or assert each "
                    "site by anchor"
                ),
            )
        )
    return findings


def _check15_anchored_aggregate_threshold(context: LintContext) -> list:
    """Check 15 -- an anchored aggregate count threshold: ``grep -c '^…'``
    against ``>= N`` with N of two or more. If the sibling tasks produce more
    than one format for the counted construct, the threshold is structurally
    unreachable, and the verifier either fails correct work or fudges to PASS.
    """
    findings = []
    for command in context.commands:
        if command.is_placeholder or not command.is_gate:
            continue
        if _INVARIANT_MARKER_RE.search(_note_for(command)):
            continue
        stage, stages = _first_grep_stage(command)
        if stage is None or stage[0] != "grep" or len(stages) != 1:
            continue
        if not _has_count_flag(stage):
            continue
        pattern, _ = _grep_pattern_and_target(stage, context.plan_root)
        if pattern is None or not pattern.startswith("^"):
            continue
        expectation = _parse_expectation(_note_for(command))
        if expectation is None or expectation.comparator not in (">=", ">") or expectation.value < 2:
            continue
        findings.append(
            make_finding(
                check=15,
                severity=SEVERITY_WARNING,
                file=command.file,
                line=command.line,
                command=command.command,
                message=(
                    "This gate ships an anchored aggregate count threshold "
                    f"({expectation.comparator}{expectation.value} over {pattern!r}) as "
                    "its verdict. If the sibling tasks produce more than one format "
                    "for the counted construct, the threshold is unreachable on "
                    "correct work. Enumerate the units and assert the property per "
                    "unit; derive any total from the per-unit results"
                ),
            )
        )
    return findings


def _pytest_path_arguments(stage: list):
    """Return the positional path arguments of a pytest stage, or None when the
    stage is not a pytest invocation."""
    if stage[0] == "pytest":
        rest = stage[1:]
    elif stage[0] in ("python", "python3", "py") and "-m" in stage:
        at = stage.index("-m")
        if at + 1 >= len(stage) or stage[at + 1] != "pytest":
            return None
        rest = stage[at + 2:]
    else:
        return None
    positional = []
    skip_next = False
    for token in rest:
        if skip_next:
            skip_next = False
            continue
        if token in _PYTEST_VALUE_FLAGS:
            skip_next = True
            continue
        if token.startswith("-"):
            continue
        positional.append(token)
    return positional


def _check16_unscoped_suite_gate(context: LintContext) -> list:
    """Check 16 -- a task file's Before or After gate that runs ``pytest`` with
    no path argument. The whole suite costs minutes per task and moves for
    reasons outside the task. A per-task gate names the task's own test files;
    a whole-suite baseline is measured once per plan with its tree identity
    recorded. A Master Plan or Sprint Plan is where that once-per-plan value
    belongs, so those files are exempt.
    """
    findings = []
    for command in context.commands:
        if command.block not in (BLOCK_BEFORE, BLOCK_AFTER):
            continue
        if command.is_placeholder or not command.is_gate:
            continue
        if command.file.endswith(_PLAN_LEVEL_SUFFIXES):
            continue
        argv = _static_argv(command.executed_text)
        if not argv:
            continue
        stages = _pipeline_stages(argv)
        if not stages:
            continue
        positional = _pytest_path_arguments(stages[0])
        if positional is None or positional:
            continue
        findings.append(
            make_finding(
                check=16,
                severity=SEVERITY_WARNING,
                file=command.file,
                line=command.line,
                command=command.command,
                message=(
                    "This per-task gate runs the whole test suite: the pytest "
                    "invocation carries no path argument, so the measurement costs "
                    "minutes and moves for reasons outside the task. Scope it to the "
                    "task's own test files, and measure any whole-suite baseline once "
                    "per plan with its tree identity recorded"
                ),
            )
        )
    return findings


@dataclass
class _EmptySet:
    """A gate that reads no file, and what a task would have to create for it to."""

    reads: list  # (path, admits, reads_folder) for each path the gate names
    slashed: list  # the --include and --exclude globs that hold a slash


def _call_reads(argv, result, base: Path):
    """The ``_EmptySet`` of a native tool call that read no file, else None."""
    if result and result.get("executed"):
        if not saw_no_file(result):
            return None
    elif argv[0] != "Grep" or grep_call_files(argv, base)[0] != []:
        return None
    if argv[0] == "Grep":
        scope = grep_call_scope(argv, base)
    else:
        params, _ = parse_glob_call(argv)
        scope = params and (
            (locate_relative_path(params["path"], base) or base) / params["path"],
            name_filter(params["regex"], params["anchored"]),
        )
    return _EmptySet([(scope[0], scope[1], None)], []) if scope else None


def _grep_reads(command: ExtractedCommand, base: Path, roots: list):
    """The ``_EmptySet`` of a shell ``grep`` stage that reads no file, else None.

    An operand that names nothing under ``base`` is looked for in the task's
    session folder, where its ``Outputs/`` paths start, and under the parents of
    ``base``: a gate with no stated folder runs from one of them.
    """
    result = command.result
    if result and result.get("executed") and result.get("returncode") == 0:
        return None
    staged = shell_stages(command.executed_text)
    # After "&&" or ";" the shell may stand in another folder.
    if staged is None or staged[1]:
        return None
    text = staged[0][0]
    stage = _static_argv(text)
    if not stage or stage[0] != "grep":
        return None
    scope = shell_grep_scope(stage, text=text)
    if scope is None:
        return None
    session = command.path.parent
    for folder in (base, session, *base.parents):
        count, missing = shell_grep_files(stage, folder, text=text)
        if count != 0:
            return None
        if not missing:
            break
    operands, recursive, admits = scope
    reads = []
    for operand, named in operands:
        for path in dict.fromkeys(root / operand for root in [base, session, *roots]):
            if path.is_dir():
                if recursive:
                    reads.append((path, admits, True))
            elif named or (recursive and not path.exists()):
                reads.append((path, admits, not path.exists()))
    slashed = [
        token for token in stage[1:]
        if token.startswith(("--include=", "--exclude=")) and "/" in token.partition("=")[2]
    ]
    return _EmptySet(reads, slashed)


def _plan_outputs(context: LintContext, is_task_file) -> list:
    """``(path, session folder)`` for each path a task of the plan writes."""
    outputs = []
    for path in context.markdown_files():
        if path.parent.name != "Outputs" and is_task_file(path):
            text = path.read_text(encoding="utf-8", errors="replace")
            outputs.extend((output, path.parent) for output in sorted(_producer_outputs(text)))
    return outputs


def _wildcard_names(output: str, read: Path, roots: list) -> bool:
    """True when the gate's operand is a wildcard that takes the output's name."""
    if not _OUTPUT_WILDCARD_RE.search(read.name):
        return False
    pattern = os.path.normcase(str(read)).replace("\\", "/")
    return any(
        fnmatchcase(os.path.normcase(str(root / output)).replace("\\", "/"), pattern)
        for root in roots
    )


def _check88_gate_file_set_empty(context: LintContext) -> list:
    """Check 88 -- a gate whose path or glob admits no file prints the same empty
    reading as a clean search, so that reading cannot fail. It counts the files a
    native ``Grep`` or ``Glob`` call read, the files a refused ``Grep`` call's
    ``path`` and ``glob`` admit, and the files a shell ``grep``'s first stage
    would read.

    Reads only task files in a session the Master Plan marks NOT STARTED or does
    not track (see ``_session_state_reader``), and stands down when execution is
    off. A gate is exempt when a task's ``**Output:**`` line names a file the gate
    would admit, because the task creates its subject.
    """
    if not context.execute:
        return []
    task_files: dict = {}

    def is_task_file(path: Path) -> bool:
        if path not in task_files:
            task_files[path] = _is_task_file(path)
        return task_files[path]

    may_compare = outputs = None
    findings = []
    for command in context.commands:
        if command.is_placeholder or not command.is_gate or not is_task_file(command.path):
            continue
        argv = _static_argv(command.executed_text)
        if not argv or argv[0] not in ("grep", *_NATIVE_TOOLS):
            continue
        if may_compare is None:
            may_compare = _session_state_reader()
        if not may_compare(command.path):
            continue
        base = context.base_of(command)
        roots = _output_roots(context, command, base)
        empty = (
            _call_reads(argv, command.result, base)
            if argv[0] in _NATIVE_TOOLS
            else _grep_reads(command, base, roots)
        )
        if empty is None:
            continue
        if outputs is None:
            outputs = _plan_outputs(context, is_task_file)
        if any(
            _output_covers(output, read, admits, roots, folder, reads_folder=is_folder)
            or _wildcard_names(output, read, roots)
            for output, folder in outputs
            for read, admits, is_folder in empty.reads
        ):
            continue
        slashed = "".join(
            f" The glob in {token} holds a '/', and grep matches it against a base name."
            for token in empty.slashed
        )
        findings.append(
            make_finding(
                check=88,
                severity=SEVERITY_WARNING,
                file=command.file,
                line=command.line,
                command=command.command,
                message=(
                    "This gate's path and glob admit no file it can read, so its empty "
                    f"reading cannot fail: a clean search prints the same.{slashed} Lead a "
                    "glob that holds a slash with '**/', set 'path' at the folder that holds "
                    "the files, or use a base-name glob "
                    "(references/gate-positive-and-mutation-controls.md section 1)"
                ),
            )
        )
    return findings


CHECK_REGISTRY.extend(
    [
        _check1_vacuous_after_gate,
        _check2_missing_pre_edit_baseline,
        _check3_bre_ere_and_line_count_absorption,
        _check4_self_matching_sweep,
        _check5_stale_ownership,
        _check6_substring_over_own_vocabulary,
        _check7_contradicted_before_baseline,
        _check66_stated_value_contradicts_measurement,
        _check67_gate_rejects_paste_ready_block,
        _check8_grep_tool_escaped_pipe_alternation,
        _check9_dollar_anchor_over_crlf_target,
        _check10_single_term_coverage_count,
        _check11_verdict_pattern_drops_emphasis,
        _check12_heading_counted_by_substring,
        _check13_bare_numeric_literal,
        _check14_context_window_counted,
        _check15_anchored_aggregate_threshold,
        _check16_unscoped_suite_gate,
        _check17_glob_folder_led_pattern_with_path,
        _check86_verdict_gate_accepts_fail,
        _check88_gate_file_set_empty,
    ]
)

from lint_gate_checks_commands import CHECKS as _COMMAND_CHECKS

CHECK_REGISTRY.extend(_COMMAND_CHECKS)

from lint_gate_checks_plan import CHECKS as _PLAN_CHECKS

CHECK_REGISTRY.extend(_PLAN_CHECKS)

from lint_gate_checks_verify import CHECKS as _VERIFY_CHECKS

CHECK_REGISTRY.extend(_VERIFY_CHECKS)

from lint_gate_checks_dispatch import CHECKS as _DISPATCH_CHECKS
from lint_gate_checks_dispatch import subject_line

CHECK_REGISTRY.extend(_DISPATCH_CHECKS)

from lint_gate_checks_measure import CHECKS as _MEASURE_CHECKS

CHECK_REGISTRY.extend(_MEASURE_CHECKS)

from lint_gate_checks_layers import CHECKS as _LAYER_CHECKS

CHECK_REGISTRY.extend(_LAYER_CHECKS)

from lint_gate_checks_ownset import CHECKS as _OWNSET_CHECKS

CHECK_REGISTRY.extend(_OWNSET_CHECKS)

from lint_gate_checks_aliases import CHECKS as _ALIAS_CHECKS

CHECK_REGISTRY.extend(_ALIAS_CHECKS)

from lint_gate_checks_census import CHECKS as _CENSUS_CHECKS

CHECK_REGISTRY.extend(_CENSUS_CHECKS)

from lint_gate_checks_destructive import CHECKS as _DESTRUCTIVE_CHECKS

CHECK_REGISTRY.extend(_DESTRUCTIVE_CHECKS)


# ---------------------------------------------------------------------------
# CLI
#
# Invocation:  python lint_verification_gates.py {plan_root} [--no-execute]
#                                                [--checks N[,N...]]
#
# ``--checks`` keeps only the named checks' findings, for the report lines, the
# per-check counts and the exit code. A refusal carries no check number, so it
# is dropped too. The coverage line still counts every gate.
#
# Exit codes distinguish the outcomes a caller must be able to tell apart
# without parsing output text:
#   0  no findings at all.
#   1  findings present, none at ERROR -- WARNING and UNCERTAIN advise only.
#   2  at least one finding at ERROR -- the caller should halt.
#   3  the linter itself crashed. The report is incomplete, so a caller must
#      not read it as a clean or advisory-only scan. The traceback is on stderr.
#   4  execution was on, gates exist, the executor ran none of them, and no
#      finding is at ERROR. The scan decided nothing about the gates.
#
# The first line of stdout is always a ``Coverage:`` line. It starts with
# ``Coverage: NOT CHECKED`` when gates exist and the executor ran none of them.
# Placeholder gates do not count there. The line ends with their number, and one
# ``[NOT RUN]`` entry after the findings names each of them.
# That case exits 4, unless a finding at ERROR exists: an ERROR still exits 2,
# because the caller should halt on it. The same helper feeds the line and the
# code, so the two cannot disagree.
#
# The second line of stdout is always the ``Dispatch subjects`` line. It counts
# what Checks 42-47 read, and ends ``-- nothing examined`` when they read no task
# or orchestration file. The third line is the ``Findings by check:`` line, or
# ``No findings.`` when there are none. Every finding follows the summary line.
# ---------------------------------------------------------------------------

EXIT_NO_FINDINGS = 0
EXIT_ADVISORY_ONLY = 1
EXIT_ERROR_PRESENT = 2
EXIT_INTERNAL_ERROR = 3
EXIT_NOT_CHECKED = 4


def _use_utf8_stdio() -> None:
    """Make stdout and stderr encode any character a plan file can hold.

    Findings echo command text lifted verbatim from plan files. A Windows
    console encodes with cp1252, and one character outside it raised
    UnicodeEncodeError part-way through the report. Streams without a
    ``reconfigure`` method (a test double, for instance) are left alone.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8")


_SEVERITY_ORDER = {SEVERITY_ERROR: 0, SEVERITY_WARNING: 1, SEVERITY_UNCERTAIN: 2}


def _findings_by_check(findings) -> str:
    """The ``Findings by check:`` line: one ``Check N SEVERITY count`` entry for
    each (check, severity) pair, ordered by check number with refusals last."""
    counts: dict = {}
    for finding in findings:
        key = (finding["check"], finding["severity"])
        counts[key] = counts.get(key, 0) + 1
    ordered = sorted(
        counts,
        key=lambda key: (key[0] is None, key[0] or 0, _SEVERITY_ORDER.get(key[1], len(_SEVERITY_ORDER)), key[1]),
    )
    entries = [
        f"{f'Check {check}' if check is not None else 'Refusal'} {severity} {counts[(check, severity)]}"
        for check, severity in ordered
    ]
    return "Findings by check: " + ", ".join(entries)


def _print_findings(findings) -> None:
    for finding in findings:
        check = finding["check"]
        label = f"Check {check}" if check is not None else "Refusal"
        print(f"[{finding['severity']}] {label}: {finding['file']}:{finding['line']} -- {finding['message']}")
        print(f"    {finding['command']}")


def _print_placeholder_gates(context: LintContext) -> None:
    """Name each gate the coverage line counts as a placeholder, so a reader can
    check it by hand. An entry is not a finding and moves no exit code."""
    for command in placeholder_gates(context):
        print(f"[NOT RUN] Placeholder gate: {command.file}:{command.line}")
        print(f"    {command.command}")


def _check_numbers(value: str) -> frozenset:
    """Read the ``--checks`` value. A number no registered check carries is
    rejected, because it would give a clean report over checks nobody asked for.
    Every check function is named ``_check{N}_...``."""
    known = {
        int(match.group(1))
        for check in CHECK_REGISTRY
        if (match := re.match(r"_check(\d+)_", check.__name__))
    }
    parts = [part.strip() for part in value.split(",")]
    if not all(part.isdecimal() and int(part) in known for part in parts):
        raise argparse.ArgumentTypeError(
            f"{value!r} is not a comma-separated list of check numbers this linter runs"
        )
    return frozenset(int(part) for part in parts)


def main() -> None:
    _use_utf8_stdio()
    try:
        _run_cli()
    except Exception:  # noqa: BLE001 -- any crash must exit with its own code
        # An uncaught exception would exit 1, the advisory-only code, and a
        # caller reading the partial report would see a scan that found little.
        traceback.print_exc()
        sys.exit(EXIT_INTERNAL_ERROR)


def _run_cli() -> None:
    parser = argparse.ArgumentParser(
        description="Lint a plan tree for verification gates that cannot "
        "answer the question they were written to answer."
    )
    parser.add_argument("plan_root", help="Path to the plan tree to lint")
    parser.add_argument(
        "--no-execute",
        action="store_true",
        help="Disable the read-only executor; only the static checks run",
    )
    parser.add_argument(
        "--checks",
        type=_check_numbers,
        metavar="N[,N...]",
        help="Report only the findings of these check numbers",
    )
    args = parser.parse_args()

    plan_root = Path(args.plan_root)
    if not plan_root.exists():
        print(f"Error: plan root not found at {plan_root}", file=sys.stderr)
        sys.exit(EXIT_ERROR_PRESENT)

    findings, context = _lint(plan_root, execute=not args.no_execute)
    if args.checks:
        findings = [finding for finding in findings if finding["check"] in args.checks]
    print(coverage_line(context))
    print(subject_line(context))

    if not findings:
        print("No findings.")
        _print_placeholder_gates(context)
        sys.exit(EXIT_NOT_CHECKED if none_ran(context) else EXIT_NO_FINDINGS)

    print(_findings_by_check(findings))
    _print_findings(findings)
    _print_placeholder_gates(context)

    if any(finding["severity"] == SEVERITY_ERROR for finding in findings):
        sys.exit(EXIT_ERROR_PRESENT)
    if none_ran(context):
        sys.exit(EXIT_NOT_CHECKED)
    sys.exit(EXIT_ADVISORY_ONLY)


if __name__ == "__main__":
    main()
