#!/usr/bin/env python3
"""Substitute the shell variables a task file declares into its gate commands.

A task file often declares a value once, such as ``SRV=src`` in a fenced block,
and writes ``$SRV`` in its gates. The gate linter starts no shell, so without
this module it refuses every such gate.

The values come from the text of the gate's own task file and from nowhere
else. This module reads no environment variable, runs nothing and writes
nothing. A substituted command then meets the linter's metacharacter scan and
allowlist exactly as a command typed that way would.

Two functions:

``declared_variables(text, plugin_root="")``
    Returns ``{name: (value, None)}`` for each name with one static value, and
    ``{name: (None, reason)}`` for a name the file may bind in a way with no
    static value. A declaration is a whole line inside a shell fence (no info
    string, ``bash``, ``sh``, ``shell`` or ``zsh``): ``[export ]NAME=value``,
    with an optional ``# comment``. Any other line that may bind the name
    (a chained assignment, ``read``, ``unset``, ``source`` and the like) takes
    its value away, and so does a declaration inside a block that may not run.
    A wrong value reports a gate as checked, so a doubtful name is refused.

``substitute(command_text, variables)``
    Replaces ``$NAME`` and ``${NAME}`` outside single quotes. An undeclared
    name stays as written, so the linter's scan refuses it. Returns
    ``(command_text, None)``, or ``(None, reason)`` when the command reads a
    name with no static value.
"""

import re

# Characters that would change a command's meaning if an interpreter ever saw
# them. The linter refuses a command that carries one unquoted.
METACHARACTERS = frozenset("|&;<>()$`*?[]{}~!\n")

# A value is substituted as text, so it must read the same wherever it lands:
# no character that opens a quote, escapes, starts a comment or has a meaning
# to a shell.
_UNSAFE_IN_VALUE = METACHARACTERS | frozenset("'\"\\#")

_BLOCKQUOTE_RE = re.compile(r"^\s*>[ \t]?")
_FENCE_OPEN_RE = re.compile(r"(`{3,})([^`]*)$|(~{3,})(.*)$")
# The info strings whose lines a shell reads. A console fence holds output.
_SHELL_INFO = frozenset({"", "bash", "sh", "shell", "zsh"})
_DECLARATION_RE = re.compile(r"(?:export[ \t]+)?([A-Za-z_]\w*)=(.*)")
_VALUE_RE = re.compile(
    r"""(?:'(?P<single>[^']*)'|"(?P<double>[^"]*)"|(?P<bare>[^\s'";&|]*))(?P<rest>.*)"""
)
_END_OF_DECLARATION_RE = re.compile(r"(?:[ \t]+(?:#.*)?)?")
# One leading ``NAME=word`` of a line, a word holding any mix of quoted spans.
_PREFIX_RE = re.compile(
    r"""([A-Za-z_]\w*)=(?:'[^']*'|"[^"]*"|[^\s'";&|<>()])*(?:[ \t]+|$)"""
)
# A native tool row binds nothing.
_NATIVE_ROW_RE = re.compile(r"(?:Grep|Glob|Read)[ \t]+\w+=")
# ``NAME=``, ``NAME+=`` and ``NAME[0]=``, not the tail of a flag, a reference,
# a dotted name or a brace group.
_ASSIGNS_RE = re.compile(r"(?<![\w$.\-{])([A-Za-z_]\w*)(?:\[[^\]]*\])?\+?=")
_DEFAULT_ASSIGNS_RE = re.compile(r"\$\{([A-Za-z_]\w*):?=")
_STEP_RE = re.compile(r"(?:\+\+|--)[ \t]*([A-Za-z_]\w*)|(?<![\w$])([A-Za-z_]\w*)[ \t]*(?:\+\+|--)")
# Where a command word may start. A negation, a wrapper builtin or a
# redirection may stand in front of it.
_AT_COMMAND = (
    r"(?:^|[;&|({]|\b(?:then|do|else|while|if|until)\b)[ \t]*"
    r"(?:(?:!|time|builtin|command)[ \t]+|\d*[<>]+&?[ \t]*[^\s;&|<>]+[ \t]+)*"
)
# Commands whose word arguments name the variables they bind or remove.
_BINDER_RE = re.compile(
    _AT_COMMAND + r"(?:IFS=\S*[ \t]+)?(unset|read|mapfile|readarray|getopts|let)\b([^;&|<>]*)"
)
_PRINTF_RE = re.compile(_AT_COMMAND + r"printf[ \t]+-v[ \t]+([A-Za-z_]\w*)")
_LOOP_RE = re.compile(r"\b(?:for|select)[ \t]+([A-Za-z_]\w*)")
_WORD_RE = re.compile(r"(?<![\w$\-{])([A-Za-z_]\w*)")
# Commands that run text this module does not read. Activating a virtual
# environment is the one source line that is known to leave task names alone.
_SOURCES_RE = re.compile(_AT_COMMAND + r"""(source|eval|\.)[ \t]+(["']?)(\S*)""")
_ACTIVATE_RE = re.compile(r"""(?:^|[/\\])activate["']?$""")
_HEREDOC_RE = re.compile(r"""<<-?[ \t]*(["']?)([A-Za-z_]\w*)\1""")
_HEREDOC_MARK_RE = re.compile(r"(?<!<)<<(?!<)")
# Blocks whose body may run zero times or more than once.
_OPENER_RE = re.compile(_AT_COMMAND + r"(if|for|while|until|case|select)\b")
_CLOSER_RE = re.compile(r"(?:^|[;&|])[ \t]*(fi|done|esac)\b")
_BRACE_OPEN_RE = re.compile(r"(?<!\$)\{[ \t]*$")
_CLOSERS = {"if": "fi", "for": "done", "while": "done", "until": "done",
            "select": "done", "case": "esac", "{": "}"}
_PLUGIN_ROOT_TOKEN = "{plugin_root}"
# ``$$`` is matched first, so the second ``$`` never starts a reference.
_REFERENCE_RE = re.compile(r"\$\$|\$(?:\{([A-Za-z_]\w*)\}|([A-Za-z_]\w*))")


def _fenced_lines(text):
    """Yield ``(fence_number, line)`` for each line inside a shell fence.

    The blockquote marker and the indent are removed.
    """
    fence = ""
    shell = False
    number = 0
    for raw in text.split("\n"):
        line = _BLOCKQUOTE_RE.sub("", raw, count=1).strip()
        if not fence:
            opened = _FENCE_OPEN_RE.match(line)
            if opened:
                fence = opened.group(1) or opened.group(3)
                words = (opened.group(2) or opened.group(4) or "").split()
                shell = (words[0].lower() if words else "") in _SHELL_INFO
                number += 1
        elif line.startswith(fence) and not line.strip(fence[0]):
            fence = ""
        elif shell:
            yield number, line


def _split_comment(line, quote=""):
    """Return ``(code, masked, quote)``: the line without its comment, the same
    text with every quoted span blanked, and the quote still open at its end.
    ``quote`` is the one the line starts inside."""
    masked = []
    index = 0
    while index < len(line):
        char = line[index]
        if char == "\\" and quote != "'":
            masked.append("  ")
            index += 2
            continue
        if quote:
            masked.append(char if char == quote else " ")
            if char == quote:
                quote = ""
        elif char in "'\"":
            quote = char
            masked.append(char)
        elif char == "#" and (index == 0 or line[index - 1] in " \t;"):
            break
        else:
            masked.append(char)
        index += 1
    return line[:index], "".join(masked)[:index], quote


def _heredoc_delimiter(code, masked):
    """Return the delimiter of the heredoc a line starts, or ``""``.

    Only an unquoted ``<<`` starts one, and inside ``((`` it is a shift.
    """
    for mark in _HEREDOC_MARK_RE.finditer(masked):
        if "((" in masked[:mark.start()]:
            continue
        started = _HEREDOC_RE.match(code, mark.start())
        if started:
            return started.group(2)
    return ""


def _computed(name, value):
    how = "command substitution" if "$(" in value or "`" in value else "another expansion"
    return None, f"${name} is set by {how}, so it has no static value"


def _changed(name):
    return None, (
        f"a line of the task file changes or may change ${name} (an assignment on a longer line, "
        "a loop, read, unset or +=), so it has no static value"
    )


def _declaration(line, plugin_root):
    """Return ``(name, (value, reason))`` for a line that is one declaration, else None."""
    declaration = _DECLARATION_RE.fullmatch(line)
    if not declaration:
        return None
    name, after = declaration.groups()
    parts = _VALUE_RE.fullmatch(after)
    single, double, bare, rest = parts.group("single", "double", "bare", "rest")
    if not _END_OF_DECLARATION_RE.fullmatch(rest):
        return None

    value = next(part for part in (single, double, bare) if part is not None)
    if single is None and ("$" in value or "`" in value):
        return name, _computed(name, value)
    if not value:
        return name, (None, f"the declared value of ${name} is empty")
    if _UNSAFE_IN_VALUE.intersection(value.replace(_PLUGIN_ROOT_TOKEN, "")):
        return name, (None, (
            f"the declared value of ${name} holds a shell metacharacter, a quote, "
            "a backslash or '#'"
        ))
    if _PLUGIN_ROOT_TOKEN in value and plugin_root:
        if set('"$`\\').intersection(plugin_root):
            return name, (None, f"the plugin root in ${name} holds a character a shell expands")
        if bare is not None and any(char.isspace() for char in plugin_root):
            return name, (None, (
                f"the plugin root holds a space, so the unquoted declaration of ${name} splits"
            ))
        value = value.replace(_PLUGIN_ROOT_TOKEN, plugin_root)
    return name, (value, None)


def _computed_on_a_longer_line(line):
    """``(name, reason)`` for ``NAME=$(command words)``, else None."""
    declaration = _DECLARATION_RE.fullmatch(line)
    if not declaration:
        return None
    name, after = declaration.groups()
    if after.startswith(("$", "`", '"$', '"`')):
        return name, _computed(name, after)
    return None


def _rebinds(code):
    """Return the names a line that is not a plain declaration may bind.

    An environment prefix (``NAME=value command``) binds nothing: the value
    lasts for that command only.
    """
    rest = code
    prefix = []
    while True:
        matched = _PREFIX_RE.match(rest)
        if not matched:
            break
        prefix.append(matched.group(1))
        rest = rest[matched.end():]
    names = []
    if prefix and (not rest or not (rest[0].isalpha() or rest[0] in "./\"'$_")):
        names.extend(prefix)
    names.extend(_ASSIGNS_RE.findall(rest))
    names.extend(_DEFAULT_ASSIGNS_RE.findall(rest))
    for _command, arguments in _BINDER_RE.findall(rest):
        names.extend(_WORD_RE.findall(arguments))
    names.extend(_PRINTF_RE.findall(rest))
    names.extend(_LOOP_RE.findall(rest))
    if "((" in rest:
        names.extend(first or second for first, second in _STEP_RE.findall(rest))
    return names


def _runs_unread_text(code):
    """True when the line runs text that may set any name."""
    for command, _quote, operand in _SOURCES_RE.findall(code):
        if command == "eval" or not _ACTIVATE_RE.search(operand):
            return True
    return False


def _follow_blocks(masked, stack):
    """Push and pop the blocks a masked line opens and closes."""
    events = [(found.start(1), found.group(1), None) for found in _OPENER_RE.finditer(masked)]
    events += [(found.start(1), None, found.group(1)) for found in _CLOSER_RE.finditer(masked)]
    brace = _BRACE_OPEN_RE.search(masked)
    if brace:
        events.append((brace.start(), "{", None))
    if masked.startswith("}"):
        events.append((0, None, "}"))
    for _at, opener, closer in sorted(events, key=lambda event: event[0]):
        if opener is not None:
            stack.append(_CLOSERS[opener])
        elif stack and stack[-1] == closer:
            stack.pop()


def declared_variables(text, plugin_root=""):
    """Return ``{name: (value, reason)}`` for the names a task file binds.

    Exactly one of ``value`` and ``reason`` is None. A reason, once found,
    stays: a later plain declaration does not clear it.
    """
    variables: dict = {}

    def bind(name, binding):
        earlier = variables.get(name)
        if earlier is None or (earlier[1] is None and binding[1] is not None):
            variables[name] = binding
        elif earlier[1] is None and earlier[0] != binding[0]:
            variables[name] = (None, f"${name} is declared with two different values")

    fence = None
    heredoc = quote = ""
    continued = False
    blocks: list = []
    for number, line in _fenced_lines(text):
        if number != fence:
            fence, heredoc, quote, continued, blocks = number, "", "", False, []
        if heredoc:
            if line == heredoc:
                heredoc = ""
            continue
        # A line inside an open string, or after a trailing backslash, is part
        # of the line before it.
        joined = bool(quote) or continued
        code, masked, quote = _split_comment(line, quote)
        code = code.rstrip()
        continued = code.endswith("\\") and not code.endswith("\\\\")
        if not code or _NATIVE_ROW_RE.match(code):
            continue

        declared = _declaration(line, plugin_root)
        if declared is not None:
            name, binding = declared
            if (blocks or joined) and binding[1] is None:
                binding = (None, (
                    f"${name} is set inside a block that may not run, or on a line that "
                    "continues another, so it has no static value"
                ))
            bind(name, binding)
            continue

        computed = _computed_on_a_longer_line(code)
        if computed is not None:
            bind(*computed)
        for name in _rebinds(code):
            bind(name, _changed(name))
        if _runs_unread_text(code):
            for name in list(variables):
                bind(name, (None, (
                    f"a later source or eval line may change ${name}, so it has no static value"
                )))
        heredoc = _heredoc_delimiter(code, masked)
        _follow_blocks(masked, blocks)
    return variables


def substitute(command_text, variables):
    """Return ``(text, None)`` with the declared names replaced, else ``(None, reason)``.

    Quoting is honoured the way a shell honours it: nothing is replaced inside
    single quotes, and an escaped ``$`` stays literal. An expanded value is
    never read for quotes by a shell, so a value that holds one is substituted
    only inside double quotes.
    """
    out = []
    quote = ""
    index = 0
    length = len(command_text)
    while index < length:
        char = command_text[index]
        step = 1
        piece = char
        if quote == "'":
            if char == "'":
                quote = ""
        elif char == "\\":
            piece, step = command_text[index:index + 2], 2
        elif char == '"':
            quote = "" if quote else '"'
        elif char == "'" and not quote:
            quote = "'"
        elif char == "$":
            reference = _REFERENCE_RE.match(command_text, index)
            if reference:
                piece, step = reference.group(0), len(reference.group(0))
                name = reference.group(1) or reference.group(2)
                if name in variables:
                    piece, reason = variables[name]
                    if reason is not None:
                        return None, reason
                    if not quote and set("'\"#").intersection(piece):
                        return None, (
                            f"the value of ${name} holds a quote or '#', so it is read "
                            "only inside double quotes"
                        )
        out.append(piece)
        index += step
    return "".join(out), None
