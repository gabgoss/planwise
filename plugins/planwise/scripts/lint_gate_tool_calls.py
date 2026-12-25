#!/usr/bin/env python3
"""Line matchers for native tool calls written inside plan markdown.

``lint_verification_gates`` reads markdown lines directly for the checks that
target a native ``Grep`` or ``Glob`` call, because such a call in a table row
never becomes an extracted command. This module holds the matchers for those
checks. It imports nothing from the linter, so the linter can import it
without a cycle, and a run of the linter as a script never loads a second copy
of itself.

Each matcher takes one line and returns the text of the first offending call,
or ``None``. A line containing the word WRONG is a counter-example, not a
gate, and no matcher fires on it.
"""

import re

# A native ``Grep`` tool call written as ``Grep  pattern='...'``. The value runs
# to the matching quote, so a quote of the other kind may sit inside it.
GREP_TOOL_CALL_RE = re.compile(r"\bGrep\b[^\n]*?\bpattern\s*=\s*(['\"])(.*?)\1")

# A native ``Glob`` tool call written as ``Glob  pattern='...'``, in the same
# shape as the ``Grep`` form above.
GLOB_TOOL_CALL_RE = re.compile(r"\bGlob\b[^\n]*?\bpattern\s*=\s*(['\"])(.*?)\1")

# A backslash-pipe with a word character directly on each side, such as
# ``a\|b``. It is an alternation wherever it sits. The ``(?<!\\\w)`` guard keeps
# a class escape such as ``\w\|`` from counting as a word character.
_WORD_ALTERNATION_RE = re.compile(r"(?<=\w)(?<!\\\w)\\\|(?=\w)")

# A backslash-pipe that reads as an alternation beside punctuation. The left
# side ends a branch: a word, a class escape, an escaped metacharacter, a ``$``
# anchor, a group or class end, a hyphen, a colon or a closing quote. The right
# side starts one: a word, a hyphen, a caret, a group or class, an opening
# quote or an escape. A pipe beside whitespace, ``^`` or an unescaped ``*`` is
# literal. So are ``"\|"`` and the pipes of a ``-\|-`` table separator.
ESCAPED_PIPE_ALTERNATION_RE = re.compile(
    r"""(?!(?<=")\\\|")"""
    r"""(?:(?<=\w)(?<!\\\w)|(?<=\\[bBdDsSwW()\[\].$*+?])|(?<=[$)\]])"""
    r"""|(?<=-)(?!\\\|-)|(?<=:)(?<!-:)|(?<=[\w)\]]"))"""
    r"""\\\|"""
    r"""(?=[\w\-^(\[]|"[\w\-]|\\[bBdDsSwW$(.\[*])"""
)

# An escape or a character class, neither of which holds a group or a branch.
_ESCAPE_OR_CLASS_RE = re.compile(r"\\.|\[\^?\]?(?:\\.|[^\]\\])*\]")

# A native ``Glob`` call. The text from one ``Glob`` word to the next (or the
# end of the line) is one call's argument span.
_GLOB_WORD_RE = re.compile(r"\bGlob\b")
_PATTERN_ARG_RE = re.compile(r"\bpattern\s*=\s*(['\"])(.*?)\1")
_PATH_ARG_RE = re.compile(r"\bpath\s*=\s*(['\"])(.*?)\1")

# A pattern that starts with one of these is not folder-led: a recursive or
# wildcard lead, a brace group, an absolute path, or a dot-relative path.
_NOT_FOLDER_LED_START = ("*", "{", "/", "\\", ".", "~")
_DRIVE_LETTER_RE = re.compile(r"^[A-Za-z]:")
_GLOB_METACHARACTERS = frozenset("*?[]{}")


# The finding message each matcher's check reports.
GREP_ALTERNATION_MESSAGE = (
    "This Grep tool pattern writes alternation as a backslash-pipe. "
    "The tool uses ripgrep syntax, where that matches a literal pipe, "
    "so the pattern matches nothing. Use a bare pipe outside a table "
    "cell, or split it into one Grep call per alternative"
)
GLOB_FOLDER_LED_MESSAGE = (
    "This Glob tool pattern starts with a folder segment while path is "
    "set. Inside a project the tool anchors a pattern that contains a "
    "slash at the project root and uses path only to filter the "
    "results, so the pattern matches nothing and an absence gate "
    "passes on any tree. Lead the pattern with **/, or name files "
    "only with path set to the folder itself"
)


def iter_tool_calls(paths, matcher):
    """Yield ``(path, line_number, call)`` for each line of each file in
    ``paths`` that ``matcher`` flags. A file that cannot be read is skipped."""
    for path in paths:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for number, line in enumerate(text.split("\n"), start=1):
            call = matcher(line)
            if call is not None:
                yield path, number, call


def _writes_alternation(pattern: str) -> bool:
    """True when a backslash-pipe in ``pattern`` was meant as alternation."""
    if _WORD_ALTERNATION_RE.search(pattern):
        return True
    bare = _ESCAPE_OR_CLASS_RE.sub(lambda match: " " * len(match.group(0)), pattern)
    if "|" in bare:
        # The author writes alternation as a bare pipe, so the escaped one is literal.
        return False
    table_row = pattern.startswith((r"\|", r"^\|"))
    for match in ESCAPED_PIPE_ALTERNATION_RE.finditer(pattern):
        before = bare[: match.start()]
        # In a table-row pattern, only a pipe inside a group is a branch.
        if not table_row or before.count("(") > before.count(")"):
            return True
    return False


def grep_alternation_call(line: str):
    """Return the first ``Grep`` call on ``line`` whose pattern writes
    alternation as a backslash-pipe, or ``None``."""
    if "WRONG" in line:
        return None
    for call in GREP_TOOL_CALL_RE.finditer(line):
        if _writes_alternation(call.group(2)):
            return call.group(0)
    return None


def _is_folder_led(pattern: str) -> bool:
    """True when the pattern's first segment is a literal folder name."""
    if "/" not in pattern or pattern.startswith(_NOT_FOLDER_LED_START):
        return False
    if _DRIVE_LETTER_RE.match(pattern):
        return False
    first_segment = pattern.split("/", 1)[0]
    return not any(char in _GLOB_METACHARACTERS for char in first_segment)


def glob_folder_led_call(line: str):
    """Return the first ``Glob`` call on ``line`` that sets ``path`` and writes
    a pattern starting with a literal folder segment, or ``None``."""
    if "WRONG" in line:
        return None
    starts = [match.start() for match in _GLOB_WORD_RE.finditer(line)]
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else len(line)
        span = line[start:end]
        pattern = _PATTERN_ARG_RE.search(span)
        if pattern is None or _PATH_ARG_RE.search(span) is None:
            continue
        if _is_folder_led(pattern.group(2)):
            return span.rstrip()
    return None
