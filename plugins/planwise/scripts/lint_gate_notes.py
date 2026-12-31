#!/usr/bin/env python3
"""The grammar of a verification gate's note: its control and its stated pre-edit count.

A gate's note is the ``#`` text beside its command. It holds two facts that a
script can check.

A **control** is one more run of the gate on a subject that holds a match, which
shows that the gate can see one. Three forms are runnable:

``control (pattern='…' path='…' glob='…'): {n}``
    ``override``. The gate runs again with those parameters replaced, any of the
    three. On a ``grep`` stage the pattern and the file operands are replaced.
``control: `{command}` -> {n}``
    ``call``. The command runs as written. A ``Grep`` or ``Glob`` call needs no
    backticks.
``control (sample '{line}' in '{path}'): {n}``
    ``sample``. The gate runs again over a scratch copy of the file with the line
    appended. ``in '{path}'`` is optional when the gate names one file.

Any other ``control: {n}`` or ``control (…): {n}`` is ``bare``: it records a
value that nobody can rerun. ``at least {n}`` and ``{n} or more`` state a floor.
A number may hold thousands separators, and ``3rd`` is no number.

A **stated pre-edit count** is the value the gate read before the work. It is
read from the spellings in ``_SPELLINGS``, and never from a control clause, a
date, a floor (``at least``, ``or more``, ``>=``), a fraction, or a number that
names a line, a step, a task, a section, a rule or an exit code.

``parse_control(note)``
    The control of a note, or None. A runnable form wins over a bare one.
``run_control(gate_text, control, base, execute, measure)``
    Runs the control through the caller's executor and returns
    ``(value, reason)``. Exactly one of the two is None.
``control_status(control, value)``
    ``refused``, ``zero``, ``ok`` or ``mismatch`` for the value a run read.
``stated_pre_edit(note)``
    ``(value, spelling)``, ``(None, "deferral")`` or ``(None, None)``.
``expected_part(note)``
    The note without the parts that a generated comment has behind its expected value.
``count_like_unread(note)``
    True when a note seems to state a count that no spelling reads.
``shell_stages(text)``
    ``(stage texts, chained)`` of a command line, or None on an open quote.

Command line: ``lint_gate_notes.py --controls FILE [--base DIR]`` runs every
control of a task file or a backlog item and prints one line for each. It exits
0 when every line reads ``ok``, 1 otherwise or when the file holds no control,
and 2 when the file cannot be read.

The module imports no linter module at load, because the linters import it.
"""

import argparse
import re
import shlex
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

# The name every scratch folder of a sample control starts with.
RUN_PREFIX = "planwise-control-"

# A deferral phrase where the measured value belongs records no measurement. It
# is matched at the start of the text after the ``pre-edit`` token.
DEFERRAL_RE = re.compile(
    r"\s*(?:measure[ds]?\s+(?:at|during)\s+(?:execution|run[\s-]?time)"
    r"|(?:at|during)\s+(?:execution|run[\s-]?time)"
    r"|not\s+measured\b|unknown\s+until\b"
    r"|(?:recorded|measured)\s+at\s+(?:dispatch|run(?:[\s-]?time)?)\b"
    r"|tbd\b|todo\b|to\s+be\s+(?:measured|determined))",
    re.IGNORECASE,
)

# The parts that `render_checks.py` puts behind the expected value of a generated comment. They describe the gate, and a number in them is no expected value.
_BEHIND_EXPECTED_RE = re.compile(
    r"(?P<front>\b(?:(?i:expect)|MUST)\b[^\r\n]*?); (?:fails on |(?:base|exempt|repeats|record_rule|tool|reads|when|record|folder|shell): |before: the runner )[^\r\n]*"
)


def expected_part(note):
    """The note up to the parts behind its expected value. A note without such a part stays whole."""
    return _BEHIND_EXPECTED_RE.sub(lambda found: found["front"], note)


@dataclass(frozen=True)
class Control:
    """One control clause. ``params`` belongs to an override, ``command`` to a
    call, and ``sample`` and ``target`` to a sample."""

    form: str
    value: int
    at_least: bool = False
    params: dict = field(default_factory=dict)
    command: str = ""
    sample: str = ""
    target: str | None = None


# ---------------------------------------------------------------------------
# Control clauses
# ---------------------------------------------------------------------------

_QUOTED = r"""'[^']*'|"(?:\\.|[^"\\])*\""""
_THOUSANDS = r"\d{1,3}(?:,\d{3})+"
_COUNT = (
    rf"(?P<atleast>(?i:at\s+least)\s+)?(?P<n>{_THOUSANDS}|\d+)(?!\w|[-.]\d)"
    r"(?P<ormore>\s+(?i:or\s+more)\b)?"
)
# A parenthesised note between the word and its colon, one level of nesting deep.
_NOTE_PART = (
    rf"(?:\s*\((?:{_QUOTED}|\((?:{_QUOTED}|[^()'\"])*\)|[^()'\"])*\))?"
)
_PARAM = rf"(?:pattern|path|glob)=(?:{_QUOTED})"
_PARAM_RE = re.compile(rf"(pattern|path|glob)=({_QUOTED})")
_FORMS = (
    ("override", re.compile(
        rf"(?i:control)\s*\(\s*(?P<params>{_PARAM}(?:[\s,]+{_PARAM})*)\s*\)\s*:\s*{_COUNT}"
    )),
    ("sample", re.compile(
        r"(?i:control)\s*\(\s*sample\s+(?P<q>['\"])(?P<line>.*?)(?P=q)"
        r"(?:\s+in\s+(?P<p>['\"])(?P<path>.*?)(?P=p))?\s*\)\s*:\s*" + _COUNT
    )),
    ("call", re.compile(
        rf"(?i:control){_NOTE_PART}\s*:\s*(?P<tick>`+)(?P<command>.+?)(?P=tick)"
        rf"\s*(?:->|→)\s*{_COUNT}"
    )),
    ("call", re.compile(
        rf"(?i:control){_NOTE_PART}\s*:\s*"
        rf"(?P<command>(?:Grep|Glob)(?:\s+-?\w+=(?:{_QUOTED}|[^\s'\"]+))+)"
        rf"\s*(?:->|→)\s*{_COUNT}"
    )),
    ("bare", re.compile(rf"(?i:control){_NOTE_PART}\s*:\s*{_COUNT}")),
)
# The word, followed within its clause by the colon or the parenthesis of a control.
_CONTROL_WORD_RE = re.compile(r"(?i)\bcontrol\b(?=[^;.:()]{0,80}[:(])")
# Where a control clause ends, outside quotes and parentheses.
_BOUNDARY_RE = re.compile(r";|→|->|—| -- |,\s*(?=pre-edit\b)")
# A clause that already states its value also ends before a new comment, a new
# sentence, or a parenthesis that opens with a pre-edit count.
_STATED_BOUNDARY_RE = re.compile(
    r"#|\.(?=\s|$)|\s\((?=\s*(?:pre-edit\b|\d+\s+before\b))", re.IGNORECASE
)


def _segment_end(note, index, stated):
    """The index where the clause that runs on at ``index`` ends: a boundary, the
    parenthesis that closes an enclosing group, or the end of the note. ``stated``
    says that the clause already gave its value."""
    depth = 0
    while index < len(note):
        char = note[index]
        # An apostrophe inside a word opens no quoted span.
        if char == "`" or (char in "'\"" and not note[index - 1:index].isalnum()):
            close = note.find(char, index + 1)
            if close > 0:
                index = close + 1
                continue
        if stated and not depth and _STATED_BOUNDARY_RE.match(note, index):
            return index
        if char == "(":
            depth += 1
        elif char == ")":
            if not depth:
                return index
            depth -= 1
        elif not depth and _BOUNDARY_RE.match(note, index):
            return index
        index += 1
    return index


def _control_of(form, found):
    value = int(found.group("n").replace(",", ""))
    at_least = bool(found.group("atleast") or found.group("ormore"))
    if form == "override":
        params = {
            name: shlex.split(quoted)[0]
            for name, quoted in _PARAM_RE.findall(found.group("params"))
        }
        return Control(form, value, at_least, params=params)
    if form == "sample":
        return Control(
            form, value, at_least, sample=found.group("line"), target=found.group("path") or None
        )
    if form == "call":
        return Control(form, value, at_least, command=found.group("command").strip())
    return Control(form, value, at_least)


def _control_clauses(note):
    """Yield ``(control, start, end)`` for each control clause. ``control`` is None
    for a clause in words that state no value."""
    end = 0
    for word in _CONTROL_WORD_RE.finditer(note):
        if word.start() < end:
            continue
        control, after = None, word.end()
        for form, pattern in _FORMS:
            found = pattern.match(note, word.start())
            if found:
                control, after = _control_of(form, found), found.end()
                break
        end = _segment_end(note, after, control is not None)
        yield control, word.start(), end


def parse_control(note):
    """Return the control of a gate note, or None."""
    controls = [control for control, _, _ in _control_clauses(note) if control]
    runnable = [control for control in controls if control.form != "bare"]
    return next(iter(runnable or controls), None)


# ---------------------------------------------------------------------------
# The stated pre-edit count
# ---------------------------------------------------------------------------

# A number that is no part of a date, a version, an id, a fraction or a longer
# number, and that states no floor. The ">" of an arrow states none.
_NUMBER = (
    r"(?<![-.\w~/<≥≤])(?<![<≥≤] )(?<![<>]=)(?<![<>]= )(?<![^-]>)(?<![^-]> )"
    r"(?<!\d,)(?<!at least )\d+(?![\w/]|[-.,]\d)(?!\s+or\s+more\b)"
)
# A tool's own words for an empty result read 0 anywhere. A bare "nothing" or
# "empty" reads 0 only where its clause ends, because prose uses both words.
_EMPTY = (
    r"(?<![-\w])(?<!not )(?:No matches(?: found)?|No files found"
    r"|(?:nothing|empty)(?=`?\s*(?:$|[.;,)#(\]]|→|->|—|--|(?:before|today|at\s+filing"
    r"|printed|output|expect)\b|on\s+\d{4}-)))(?![-\w])"
)
_READING = rf"(?P<reading>{_NUMBER}|{_EMPTY})"
_DATE = r"\d{4}-\d\d-\d\d"
_PRE_EDIT = rf"pre-edit(?:\s*\([^)]*\))?(?:\s+{_DATE})?:?"
_PRE_EDIT_TOKEN_RE = re.compile(_PRE_EDIT, re.IGNORECASE)

# The spellings of a stated count, in the order they are tried.
_SPELLINGS = tuple(
    (name, re.compile(pattern, re.IGNORECASE))
    for name, pattern in (
        ("pre-edit", rf"{_PRE_EDIT}(?:(?<=:)\s*|\s+)`?{_READING}"),
        ("parenthesised before", rf"\(\s*{_READING}\s+before\b"),
        ("before the edit", rf"{_READING}\s+before\s+the\s+(?:edit|change|fix|close)\b"),
        ("before colon", rf"{_READING}\s+before\s*:"),
        ("before label", rf"\bbefore(?:\s+the\s+edit)?\s*:\s*{_READING}"),
        ("today", rf"{_READING}\s+(?:today|at\s+filing)\b"),
        ("today label", rf"\btoday(?:\s*:\s*|\s+){_READING}"),
        ("baseline", rf"\bbaseline(?:\s*:\s*|\s+){_READING}"),
        ("on date", rf"{_READING}\s+on\s+{_DATE}"),
    )
)

# A number that names a line, a step, a rule or an exit code counts nothing. A
# plural name takes a list of numbers, and a singular one a range.
_LABEL_REFERENCE_RE = re.compile(
    r"(?i)\b(?P<label>lines|steps|criteria|checks|sections|rules|tasks|items|phases|builds)"
    r"\s+\d+(?:\s*(?:,|and|to|-)\s*\d+)*"
    r"|(?:\b(?P<single>line|step|criterion|check|section|rule|task|item|phase|build|exit(?:\s+code)?)\s+"
    r"|§\s*)\d+(?:\.\d+)*(?:\s*(?:to|-)\s*\d+)?"
)
_COUNT_WORD_RE = re.compile(r"(?i)\b(?:pre-edit|before|today|baseline|measured|at\s+filing|currently)\b")
_ANY_NUMBER_RE = re.compile(rf"{_NUMBER}|(?<![-.\w~/]){_THOUSANDS}(?!\w)")


def _reading_text(note):
    """The note without its control clauses and its numbered references."""
    kept, at = [], 0
    for _, start, end in _control_clauses(note):
        kept.append(note[at:start])
        at = end
    kept.append(note[at:])
    return _LABEL_REFERENCE_RE.sub(
        lambda found: found.group("label") or found.group("single") or "", " ".join(kept)
    )


def stated_pre_edit(note):
    """Return ``(value, spelling)`` for the pre-edit count a note states, else
    ``(None, "deferral")`` or ``(None, None)``."""
    text = _reading_text(note)
    token = _PRE_EDIT_TOKEN_RE.search(text)
    if token and DEFERRAL_RE.match(text, token.end()):
        return None, "deferral"
    for spelling, pattern in _SPELLINGS:
        found = pattern.search(text)
        if found:
            reading = found.group("reading")
            return int(reading) if reading.isdigit() else 0, spelling
    return None, None


def count_like_unread(note):
    """True when a note holds a counting word beside a number, and no spelling
    reads a count from it."""
    if stated_pre_edit(note)[1] is not None:
        return False
    text = _reading_text(note)
    return bool(_COUNT_WORD_RE.search(text) and _ANY_NUMBER_RE.search(text))


# ---------------------------------------------------------------------------
# Running a control
# ---------------------------------------------------------------------------

_REDIRECT_RE = re.compile(r"(?:\d*|&)(>{1,2}|<)(.*)", re.DOTALL)
_NATIVE = ("Grep", "Glob")


@dataclass
class _Word:
    """One word of a gate's text and where it stands in it."""

    start: int
    end: int
    value: str
    kind: str = "word"


def _split(text):
    """Split gate text into words, stage operators and redirections, each with
    its place. A ``Grep`` or ``Glob`` call has words only, because the tool reads
    ``|``, ``;``, ``&`` and ``>`` as data. Raises ValueError on an unterminated
    quote."""
    native = text.split(None, 1)[:1] in ([name] for name in _NATIVE)
    operators, redirect = ("", None) if native else ("|;&", _REDIRECT_RE)
    words = []
    index, length = 0, len(text)
    while index < length:
        char = text[index]
        if char.isspace():
            index += 1
            continue
        if char in operators and not text.startswith("&>", index):
            end = index + 2 if text[index:index + 2] in ("||", "&&") else index + 1
            words.append(_Word(index, end, text[index:end], "operator"))
            index = end
            continue
        end, quote = index, ""
        while end < length:
            char = text[end]
            if quote:
                if char == "\\" and quote == '"':
                    end += 1
                elif char == quote:
                    quote = ""
            elif char in "'\"":
                quote = char
            elif char == "\\":
                end += 1
            elif char.isspace() or (char in operators and (
                char != "&" or (end > index and text[end - 1] != ">")
            )):
                break
            end += 1
        if quote:
            raise ValueError("an unterminated quote")
        end = min(end, length)
        raw = text[index:end]
        if redirect and redirect.fullmatch(raw):
            words.append(_Word(index, end, raw, "redirect"))
        else:
            words.append(_Word(index, end, shlex.split(raw)[0]))
        index = end
    return words


def _grep_stage(words):
    """The words of the first stage that runs ``grep``, or None."""
    stage = []
    for word in [*words, _Word(0, 0, "", "operator")]:
        if word.kind != "operator":
            stage.append(word)
            continue
        if stage and stage[0].value == "grep":
            return stage
        stage = []
    return None


def _arguments(stage):
    """A stage's argument words: every redirection and its target are left out."""
    arguments, skip = [], False
    for word in stage[1:]:
        if skip:
            skip = False
        elif word.kind == "redirect":
            # A bare ">" or "<" takes the next word as its target.
            skip = not _REDIRECT_RE.fullmatch(word.value).group(2)
        else:
            arguments.append(word)
    return arguments


def _grep_words(stage):
    """``(arguments, patterns, files)`` of a ``grep`` stage."""
    from lint_gate_grep_tool import shell_grep_words

    arguments = _arguments(stage)
    patterns, files = shell_grep_words([word.value for word in arguments])
    return arguments, patterns, [arguments[at] for at, _ in files]


def _edited(text, edits):
    """``text`` with each ``(start, end, new)`` span replaced."""
    pieces, at = [], 0
    for start, end, new in sorted(edits, key=lambda edit: edit[0]):
        pieces += [text[at:start], new]
        at = end
    return "".join(pieces) + text[at:]


def _file_edits(text, stage, arguments, files, path):
    """The edits that leave ``path`` as the one file operand of a ``grep`` stage."""
    new = shlex.quote(path)
    if not files:
        at = (arguments[-1] if arguments else stage[0]).end
        return [(at, at, " " + new)]
    edits = [(files[0].start, files[0].end, new)]
    for word in files[1:]:
        start = word.start
        while start and text[start - 1].isspace():
            start -= 1
        edits.append((start, word.end, ""))
    return edits


def _overridden(gate_text, params):
    """Return ``(command, None)`` for the gate with ``params`` replaced, else
    ``(None, reason)``."""
    try:
        words = _split(gate_text)
    except ValueError:
        return None, "the gate does not split into words"
    edits = []
    if words and words[0].value in _NATIVE:
        if words[0].value == "Glob" and "glob" in params:
            return None, "a Glob call takes no glob parameter"
        for name, value in params.items():
            new = f"{name}={shlex.quote(value)}"
            old = next((w for w in words[1:] if w.value.partition("=")[0] == name), None)
            if old is None:
                edits.append((len(gate_text), len(gate_text), " " + new))
            else:
                edits.append((old.start, old.end, new))
        return _edited(gate_text, edits), None

    stage = _grep_stage(words)
    if stage is None:
        return None, "an override needs a Grep, Glob or grep gate"
    if "glob" in params:
        return None, "a grep stage takes no glob override"
    arguments, patterns, files = _grep_words(stage)
    if "pattern" in params:
        if len(patterns) != 1 or patterns[0] is None:
            return None, "the grep stage does not hold one pattern to replace"
        at, prefix = patterns[0]
        word = arguments[at]
        new = shlex.quote(prefix + params["pattern"])
        literal = any(argument.value == "--" for argument in arguments[:at])
        if not prefix and params["pattern"].startswith("-") and not literal:
            new = f"-e {new}"
        edits.append((word.start, word.end, new))
    if "path" in params:
        edits += _file_edits(gate_text, stage, arguments, files, params["path"])
    return _edited(gate_text, edits), None


def _gate_target(gate_text):
    """Return ``(searches_folders, target, None)`` for a search gate: whether it
    reads the files under a folder it names, and the one file or folder it names,
    with None when it names none or several. Else ``(False, None, reason)``."""
    try:
        words = _split(gate_text)
    except ValueError:
        return False, None, "the gate does not split into words"
    if words and words[0].value == "Grep":
        named = [w.value.partition("=")[2] for w in words[1:] if w.value.startswith("path=")]
        return True, (named[0] if named else None) or None, None
    stage = _grep_stage(words)
    if stage is None:
        return False, None, "a sample needs a Grep or grep gate"
    from lint_gate_grep_tool import shell_grep_recurses

    arguments, _, files = _grep_words(stage)
    recurses = shell_grep_recurses([word.value for word in arguments])
    return recurses, files[0].value if len(files) == 1 else None, None


def shell_stages(text):
    """``(stages, chained)``: the text of each command of a command line, split at
    every unquoted operator, and whether an operator other than a single ``|``
    joins two of them. None when a quote stays open."""
    try:
        words = _split(text)
    except ValueError:
        return None
    stages, stage, chained = [], [], False
    for word in [*words, _Word(0, 0, "", "operator")]:
        if word.kind != "operator":
            stage.append(word)
            continue
        chained = chained or word.value not in ("", "|")
        if stage:
            stages.append(text[stage[0].start:stage[-1].end])
        stage = []
    return stages, chained


def _leaves_base(path):
    """True when a path is absolute, or climbs out of the folder it starts in."""
    return bool(re.match(r"[/\\~]|[A-Za-z]:", path)) or ".." in re.split(r"[/\\]", path)


# ``-q`` alone or in a flag cluster, before any letter that takes an argument.
_QUIET_RE = re.compile(r"-[^-efmABCdD]*q.*|--quiet|--silent")


def _reading(command_text, base, execute, measure):
    result = execute(command_text, base)
    if not result or not result.get("executed"):
        return None, (result or {}).get("reason") or "the command was not run"
    program = command_text.split(None, 1)[:1]
    code = result.get("returncode", 0)
    # Exit 2 is an error of grep itself, and a failed ls saw nothing, so
    # neither output is a count.
    if (program == ["grep"] and code > 1) or (program == ["ls"] and code != 0):
        return None, (result.get("stderr") or "").strip() or f"{program[0]} exited with an error"
    if program == ["grep"] and any(_QUIET_RE.fullmatch(word) for word in command_text.split()):
        return None, "a quiet grep prints no number to read"
    value = measure(command_text, result)
    if value is None:
        return None, "the run prints no number to read"
    return value, None


def _run_sample(gate_text, control, base, execute, measure):
    """Run the gate over a scratch copy of its file with the sample line appended."""
    searches_folders, searched, reason = _gate_target(gate_text)
    native = gate_text.split(None, 1)[:1] == ["Grep"]
    if reason is not None:
        return None, reason
    name = control.target or searched
    needs_name = "the gate names no one file, so the sample needs in '{path}'"
    if name is None:
        return None, needs_name
    if _leaves_base(name) or (searched is not None and _leaves_base(searched)):
        return None, "an absolute path, or one with '..', is not copied to a run folder"
    if re.search(r"[*?\[{$]", name):
        return None, "a sample needs one literal file name, not a wildcard or an expansion"

    source_root = base
    if native:
        from lint_gate_grep_tool import locate_relative_path

        source_root = locate_relative_path(Path(searched or "."), base) or base

    folder = None
    if control.target is None:
        if (source_root / name).is_dir():
            return None, needs_name
    elif searches_folders:
        top = PurePosixPath((searched or ".").replace("\\", "/"))
        if top in PurePosixPath(name.replace("\\", "/")).parents:
            folder = top
        elif (source_root / top).is_dir():
            return None, "the sample's file lies outside the folder the gate searches"

    root = Path(tempfile.mkdtemp(prefix=RUN_PREFIX))
    try:
        copy = root / name
        try:
            copy.parent.mkdir(parents=True, exist_ok=True)
            source = source_root / name
            data = source.read_bytes() if source.is_file() else b""
            ending = b"\r\n" if b"\r\n" in data else b"\n"
            if data and not data.endswith(b"\n"):
                data += ending
            copy.write_bytes(data + control.sample.encode("utf-8") + ending)
        except OSError as exc:
            return None, f"the sample copy could not be made ({exc.strerror or exc})"
        # A folder gate keeps its folder, so that its glob still selects.
        rebased = copy if folder is None else root / folder
        command, reason = _overridden(gate_text, {"path": rebased.as_posix()})
        if reason is not None:
            return None, reason
        return _reading(command, base, execute, measure)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def run_control(gate_text, control, base, execute, measure):
    """Run a gate's control and return ``(value, reason)``; exactly one is None.

    ``gate_text`` is the gate's command without its note, and ``base`` the folder
    it runs from. ``execute(command_text, base)`` returns a result with an
    ``executed`` key, and ``measure(command_text, result)`` the number that
    result prints, or None.
    """
    base = Path(base)
    if control is None or control.form == "bare":
        return None, "the control is not runnable"
    if control.form == "sample":
        return _run_sample(gate_text, control, base, execute, measure)
    command = control.command
    if control.form == "override":
        command, reason = _overridden(gate_text, control.params)
        if reason is not None:
            return None, reason
    return _reading(command, base, execute, measure)


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def _in_backlog(path):
    """True when ``path`` lies under its project's backlog folder."""
    from config_loader import find_config_upward, load_config

    config_path = find_config_upward(path.resolve().parent)
    if config_path is None:
        return False
    backlog = load_config(config_path=config_path).get("_backlog_dir")
    return backlog is not None and path.resolve().is_relative_to(Path(backlog).resolve())


def _gates(path, linter):
    """``(line, command, note)`` of each gate of a task file or a backlog item."""
    if _in_backlog(path):
        from lint_gate_checks_ownset import _item_gates

        body = path.read_text(encoding="utf-8")
        return [
            (gate.line, gate.command, f"{gate.comment} {gate.annotation}")
            for gate, _ in _item_gates(body, path, path.as_posix())
        ]
    return [
        (gate.line, gate.executed_text, f"{gate.comment} {gate.annotation}")
        for gate in linter.extract_file_commands(path, path.parent)
    ]


def control_status(control, value):
    """What a run's ``value`` says about ``control``, None being a run that did not happen."""
    if value is None:
        return "refused"
    if value == 0:
        return "zero"
    if value == control.value or (control.at_least and value > control.value):
        return "ok"
    return "mismatch"


def _report(path, base):
    """Print one line for each control of ``path``; return the exit code."""
    import lint_verification_gates as linter

    linter._use_utf8_stdio()
    try:
        gates = _gates(path, linter)
        # The item-gate report substitutes no variable, so an item gets none here.
        in_backlog = _in_backlog(path)
    except Exception as exc:  # noqa: BLE001 -- a broken config or file must print and exit 2
        print(f"cannot read {path.as_posix()}: {exc}", file=sys.stderr)
        return 2

    def command_of(line, text):
        return linter.ExtractedCommand(
            file=path.name, path=path, line=line, block=linter.BLOCK_AFTER,
            command=text.replace(linter._PLUGIN_ROOT_TOKEN, linter._PLUGIN_ROOT),
        )

    statuses = []
    for line, text, note in gates:
        control = parse_control(note)
        if control is None:
            continue

        def execute(command_text, where, line=line):
            command = command_of(line, command_text)
            # A task's control reads the variables its file declares, as its gate does.
            if not in_backlog:
                linter._substitute_variables([command], path.read_text(encoding="utf-8"))
            return linter.execute_command(command, plan_root=where)

        def measure(command_text, result, line=line):
            command = command_of(line, command_text)
            command.result = result
            return linter._measured_value(command)

        value, reason = None, None
        if control.form == "bare":
            status = "not runnable"
        else:
            value, reason = run_control(text, control, base, execute, measure)
            status = control_status(control, value)
        read = "-" if value is None else value
        detail = f": {reason}" if reason else ""
        print(f"{status} {path.as_posix()}:{line} stated {control.value} read {read}{detail}")
        statuses.append(status)
    if not statuses:
        print(f"no control found in {path.as_posix()}", file=sys.stderr)
    return 0 if statuses and all(status == "ok" for status in statuses) else 1


def main():
    parser = argparse.ArgumentParser(description="Run the controls of a file's verification gates.")
    parser.add_argument("--controls", required=True, metavar="FILE", help="a task file or a backlog item")
    parser.add_argument("--base", default=".", metavar="DIR", help="the folder the gates run from")
    args = parser.parse_args()
    path = Path(args.controls)
    if not path.is_file():
        print(f"cannot read {path.as_posix()}: no such file", file=sys.stderr)
        return 2
    return _report(path, Path(args.base).resolve())


if __name__ == "__main__":
    sys.exit(main())
