#!/usr/bin/env python3
"""Lint checks that read one task file's gate commands, registered into the linter.

``lint_verification_gates`` imports ``CHECKS`` from this module and extends its
``CHECK_REGISTRY`` with it. This module imports nothing from the linter: the
linter runs as ``__main__`` when invoked as a script, so importing it here would
load a second copy that imports this module half-initialised. Each check
therefore takes the lint context duck-typed -- it reads only ``commands``,
``execute``, ``plan_root`` and ``markdown_files()`` -- and builds its finding
with the same six keys the linter's ``make_finding`` writes. The severity
strings equal the linter's ``SEVERITY_*`` constants. A test pins both
agreements, so a change on either side shows up.

Checks 39 to 41 and Check 78 read the command text alone. Check 40 also reads the task
file that holds the command, to count the test names it lists. Check 83 reads each
task file's lines, as Check 25 does, for an identifier exemption declared with no
count clause.

Every check here is static except Check 18, which in execute mode asks git
whether a gated path is tracked. That query has a fixed argument vector:
``git -c core.fsmonitor=false ls-files --error-unmatch -- <path>``. It reads
the index and writes nothing. Plan text supplies only the path and the
repository directory, never the executable or the subcommand. A ``-C``
directory outside every repository that holds the plan root is reported, not
queried.
"""

import fnmatch
import re
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path

from lint_gate_grep_tool import locate_relative_path
from lint_gate_tool_calls import iter_tool_calls

SEVERITY_ERROR = "ERROR"
SEVERITY_WARNING = "WARNING"
SEVERITY_UNCERTAIN = "UNCERTAIN"

# The stated-expectation reader lives here, in a module every check module may
# import, so the linter and the check modules read a gate's expected output by
# one rule. The linter imports these names back.

# A worded expectation of an empty result: ``expect empty``, ``MUST print
# nothing``, ``expect No files found``. A negated or qualified word is not one:
# ``non-empty``, ``not empty``, ``MUST NOT be empty``, ``nothing else``,
# ``nothing but``. A ``not``, ``non`` or ``never`` anywhere between the keyword
# and the empty word negates it, not only one directly before it.
_EMPTY_EXPECT_RE = re.compile(
    r"(?i)\b(?:expect|MUST)\b(?:(?!\b(?:not|non|never)\b)[^\n]){0,20}?"
    r"(?:\b(?:empty|nothing|no output|zero lines|zero matches)\b(?!-|\s+(?:else|but|more|other)\b)"
    r"|No (?:files|matches) found)"
)
# Any worded expectation, negated or qualified forms included: ``expect
# non-empty`` and ``MUST print X and nothing else`` state an expectation too.
# The linter reads it to decide whether a note states one at all, and only the
# narrow form above decides that a gate expects an empty result.
_WORDED_EXPECT_RE = re.compile(
    r"(?i)\b(?:expect|MUST)\b[^\n]{0,20}?"
    r"(?:\b(?:empty|nothing|no output|zero lines|zero matches)\b|No (?:files|matches) found)"
)
# ``expect 0``, ``expect >=1`` and the colon form ``expect: 0`` / ``expect: >= 1``.
_EXPECT_KEYWORD_RE = re.compile(
    r"expect\s*:?\s*(>=|<=|==|>|<|≥|≤)?\s*(\d+)", re.IGNORECASE
)
# ``MUST be 0`` and ``MUST be >= 1``. The upper-case word is the signal, so prose
# that says "must be" in passing is not read as an expectation.
_MUST_BE_RE = re.compile(r"\bMUST\s+be\s*(>=|<=|==|>|<|≥|≤)?\s*(\d+)")
_BARE_COMPARATOR_RE = re.compile(r"(?<![\w.])(>=|<=|≥|≤)\s*(\d+)")
_BARE_NUMBER_ONLY_RE = re.compile(r"^#?\s*(\d+)\s*$")


@dataclass
class _Expectation:
    """A parsed ``{comparator}{value}`` reading lifted out of a gate's own
    comment or annotation text."""

    comparator: str | None
    value: int

    def satisfies(self, measured: int) -> bool:
        if self.comparator in (None, "=="):
            return measured == self.value
        if self.comparator == ">=":
            return measured >= self.value
        if self.comparator == "<=":
            return measured <= self.value
        if self.comparator == ">":
            return measured > self.value
        if self.comparator == "<":
            return measured < self.value
        return False


def _normalize_comparator(token: str | None) -> str | None:
    return {"≥": ">=", "≤": "<="}.get(token, token)


def _parse_expectation(note: str):
    """Read a stated expectation out of a gate's own comment/annotation text.

    Tries the keyworded form first (``expect >=1``, ``expect 0``, ``expect: 0``),
    then ``MUST be N`` (``MUST be >= N``), then the bare comparator form some
    authors write without a keyword (``>=2``). A gate stating no expectation at
    all -- prose only -- returns None, and a caller must treat that as "nothing
    to evaluate", not as zero.
    """
    match = _EXPECT_KEYWORD_RE.search(note)
    if not match:
        match = _MUST_BE_RE.search(note)
    if not match:
        match = _BARE_COMPARATOR_RE.search(note)
    if not match:
        # A trailing-comment gate can be terse enough to state only the bare
        # number and nothing else -- no "expect" keyword, no comparator
        # symbol. Treat a comment/annotation pair that reduces (once the
        # leading '#' and surrounding whitespace are stripped) to nothing
        # but digits as an implicit equality expectation. Anything with
        # additional words does not match this, so it cannot mask an
        # unparseable gate as a false zero.
        bare = _BARE_NUMBER_ONLY_RE.match(note.strip())
        if not bare:
            return None
        return _Expectation(None, int(bare.group(1)))
    comparator, value = match.group(1), match.group(2)
    return _Expectation(_normalize_comparator(comparator), int(value))


def _is_absence_gate(note: str) -> bool:
    """True when a note expects an empty result: a zero with no comparator or
    ``==``, or a worded expectation such as ``expect empty``."""
    expectation = _parse_expectation(note)
    if expectation is not None and expectation.value == 0 and expectation.comparator in (None, "=="):
        return True
    return bool(_EMPTY_EXPECT_RE.search(note))

_GIT_TIMEOUT_SECONDS = 30

# Separators that end one pipeline and start the next on the same line.
_CHAIN_TOKENS = frozenset({"&&", "||", ";"})

# Separators that end one stage of a pipeline and start the next.
_PIPE_TOKENS = frozenset({"|", "|&"})

# Control operators split out of a word even when no space surrounds them,
# longest first so ``&&`` is not read as two ``&``. A lone ``&`` is not here,
# so ``2>&1`` and ``&>file`` keep their tokens.
_OPERATORS = ("&&", "||", "|&", ";", "|")

# A private-use character that wraps a marked operator until shlex splits it.
_OPERATOR_MARK = ""

# git global options that take the next token as their value.
_GIT_VALUE_OPTIONS = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace"})

# git diff options that make it report a measurable property of the change.
_DIFF_STAT_OPTIONS = ("--numstat", "--stat", "--shortstat", "--dirstat")

# A grep context flag: -B1, -A2, -C1, a combined -nB1, or the long forms.
_CONTEXT_FLAG_RE = re.compile(r"^-[a-zA-Z]*[ABC]\d*$|^--(before-context|after-context|context)(=\d+)?$")

# A diff operand that names a recorded base: any operand holding upper-case
# ``BASE`` (a ``$..._BASE`` variable or a ``<BASE_SHA>`` slot), a literal commit
# id of seven or more hex digits, or a lower-case base slot (``<base-sha>``,
# ``{base_sha}``, ``$base_sha``, ``${base:?unset}``). In the slot, ``base`` is a
# whole name segment: the whole name, or the tail after ``_`` or ``-``, with an
# optional ``sha`` or ``commit`` suffix. A bare word such as ``rebase-topic`` names
# a ref, and a name such as ``$rebase`` or ``<database>`` is no base. Both stay flagged.
_BASE_OPERAND_RE = re.compile(
    r"BASE|^[0-9a-f]{7,40}(\.\.\.?\S*)?$"
    r"|(?i:^(?:"
    r"<(?:[\w-]*[_-])?base(?:[_-](?:sha|commit))?>"
    r"|\{(?:[\w-]*[_-])?base(?:[_-](?:sha|commit))?\}"
    r"|\$\{(?:\w*_)?base(?:_(?:sha|commit))?(?::[^}\s]*)?\}"
    r"|\$(?:\w*_)?base(?:_(?:sha|commit))?"
    r")(\.\.\.?\S*)?$)"
)
_HEAD_OPERAND_RE = re.compile(r"\bHEAD\b")

# A grep pattern that filters out comment lines: a comment marker inside it.
_COMMENT_MARKER_RE = re.compile(r"#|//")
_COMMENT_ONLY_NOTE_RE = re.compile(r"comment[- ]only|no[- ]logic|logic[- ]identical", re.IGNORECASE)

# A grep pattern that is a bare added-line anchor and nothing more: ``^+``,
# ``^\+``, ``^+++``, ``^\+\+\+`` or ``^\+[^+]``. A pattern with a token after the
# anchor, such as ``^\+.*LEAK-[0-9]``, asks whether something appears.
_ADDED_LINE_ANCHOR_RE = re.compile(r"^\^(\\?\+)+(\[\^\\?\+\])?$")
# The ``+++ b/<file>`` header anchor: one header per file. A grep that keeps it
# counts files, and only a ``grep -v`` of it helps an added-line count.
_HEADER_ANCHOR_RE = re.compile(r"^\^(\\?\+){3}$")

# git diff options whose output carries per-file line counts.
_LINE_STAT_OPTIONS = ("--numstat", "--stat", "--shortstat")

# A ``$( ... )`` command substitution with no nested parenthesis.
_SUBSTITUTION_RE = re.compile(r"\$\(([^()]*)\)")
_ASSIGNED_SUBSTITUTION_RE = re.compile(r"\b([A-Za-z_]\w*)=\$\(([^()]*)\)")
_COMPARATOR_RE = re.compile(r"\s-(ge|gt|le|lt|eq|ne)\s|>=|<=|\s/\s")

# Tolerance language, and the numeric band that makes it safe.
_TOLERANCE_WORD_RE = re.compile(r"\b(approximate(?:ly)?|close enough|within tolerance)\b", re.IGNORECASE)
_NUMERIC_BAND_RE = re.compile(
    r"±\s*\d|\+/-\s*\d|\d\s*%|\bwithin\s+±?\s*\d|tolerance\s*(?:of|:|=|is)?\s*±?\s*\d"
    r"|(?:<=|>=|≤|≥)\s*\d|\d+(?:\.\d+)?\s*(?:to|–)\s*\d"
)
_QUOTE_CHARS = "\"'`“”‘’"

# pytest short options whose value is the rest of the cluster or the next token.
_PYTEST_VALUE_LETTERS = "kmcopW"

# A pytest selector pinned to a pass count: ``# 7 passed`` or ``7 passed`` in the
# trailing comment or the adjacent annotation line.
_PASSED_COUNT_RE = re.compile(r"\b(\d+)\s+passed\b")

# A test function name listed in a task file. The lookaheads keep ``test_x.py``
# (a file name) out and stop the match at the end of the identifier.
_TEST_NAME_RE = re.compile(r"(?<![A-Za-z0-9_])test_[A-Za-z0-9_]+(?![A-Za-z0-9_])(?!\.py)")
_SIMPLE_SELECTOR_RE = re.compile(r"[A-Za-z0-9_]+")

# ``from module import *`` and a private name that follows it.
_STAR_IMPORT_RE = re.compile(r"\bfrom\s+[\w.]+\s+import\s+\*")
_PRIVATE_NAME_RE = re.compile(r"(?<![\w.'\"])_(?!_)[A-Za-z0-9]\w*")

_SUCCESS_CRITERIA_HEADING_RE = re.compile(r"^#{1,6}\s+Success Criteria\b", re.IGNORECASE)
_HEADING_RE = re.compile(r"^#{1,6}\s")
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_FENCE_MARKER_RE = re.compile(r"^(`{3,}|~{3,})")

# Check 83: a declared identifier exemption with no count clause. The sweep
# script is named by its file name; its zone value is quoted or bare, after a
# space or an equals sign. A bare value stops at a shell operator and at the
# backtick or parenthesis that closes a code span around the command, and
# sheds trailing sentence punctuation. A zone states its count as
# ``=<family>:<n>``.
_LEAK_SCRIPT = "check_identifier_leaks.py"
_EXEMPT_VALUE_RE = re.compile(r"(?<!\S)--exempt(?:=|\s+)(?:\"([^\"]*)\"|'([^']*)'|([^\s;|&`)]+))")
_VALUE_TRAILING_PUNCTUATION = ".,:"
_ZONE_COUNT_RE = re.compile(r"=[^=\s]+:[0-9]+$")
_DIFF_MODE_RE = re.compile(r"(?<!\S)--diff(?:=|\s)")
# A native Grep call starts at the word Grep. A line that starts with an
# argument (``glob='...'``) continues the call on the line above.
_GREP_CALL_START_RE = re.compile(r"\bGrep\b(?=\s+[-\w]+\s*=)")
_GREP_ARG_RE = re.compile(r"(?<![\w-])(pattern|path|glob|output_mode)\s*=\s*(['\"])(.*?)\2")
_CONTINUATION_RE = re.compile(r"^[>\s]*[-\w]+=\S")
_PYTHON_WORD_RE = re.compile(r"\bpython[0-9.]*(?:\.exe)?\b", re.IGNORECASE)
_EXEMPTION_MARKER_RE = re.compile(r"not an exemption:\s*\S", re.IGNORECASE)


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


class _Operator(str):
    """A control operator found outside quotes. A quoted ``&&`` or ``;`` stays
    a plain ``str``, so a splitter tests the type, never equality alone."""

    __slots__ = ()


def _is_operator(token, operator: str) -> bool:
    return isinstance(token, _Operator) and token == operator


def _mark_operators(text: str) -> str:
    """Pad every control operator that sits outside quotes with spaces and wrap
    it in ``_OPERATOR_MARK``, so shlex returns it as a token of its own. A
    backslash outside single quotes escapes the next character, and a ``|``
    right after ``>`` is the ``>|`` redirection, not a pipe."""
    out = []
    quote = None
    index = 0
    while index < len(text):
        char = text[index]
        if quote == "'":
            quote = None if char == "'" else quote
            out.append(char)
            index += 1
            continue
        if char == "\\":
            out.append(text[index:index + 2])
            index += 2
            continue
        if quote == '"' or char in "'\"":
            if quote is None:
                quote = char
            elif char == '"':
                quote = None
            out.append(char)
            index += 1
            continue
        operator = next((op for op in _OPERATORS if text.startswith(op, index)), None)
        if operator is None or (operator[0] == "|" and index and text[index - 1] == ">"):
            out.append(char)
            index += 1
            continue
        out.append(f" {_OPERATOR_MARK}{operator}{_OPERATOR_MARK} ")
        index += len(operator)
    return "".join(out)


def _tokens(text: str):
    """Tokenise command text for inspection, never for execution. A trailing
    line-continuation backslash is dropped first. A control operator outside
    quotes comes back as an ``_Operator`` even when glued to a word, and a
    quoted one stays a plain word. Returns None when the text does not
    tokenise."""
    text = text.rstrip().removesuffix("\\")
    try:
        words = shlex.split(_mark_operators(text), posix=True)
    except ValueError:
        return None
    return [
        _Operator(word[1:-1]) if len(word) > 2 and word[0] == word[-1] == _OPERATOR_MARK else word
        for word in words
    ]


def _pipelines(tokens) -> list:
    """Split tokens on ``&&``, ``||`` and ``;`` into pipelines, and each
    pipeline on ``|`` or ``|&`` into stages. Only an ``_Operator`` splits, so
    a quoted operator stays in its stage. Empty stages are dropped."""
    pipelines: list = []
    stages: list = []
    current: list = []
    for token in tokens:
        if isinstance(token, _Operator):
            if current:
                stages.append(current)
            current = []
            if token in _CHAIN_TOKENS:
                if stages:
                    pipelines.append(stages)
                stages = []
        else:
            current.append(token)
    if current:
        stages.append(current)
    if stages:
        pipelines.append(stages)
    return pipelines


def _command_pipelines(command, *, executed: bool = False) -> list:
    """The pipelines of one command. ``executed`` reads the text with the task
    file's variables substituted, for a check that opens the gate's target."""
    tokens = _tokens(command.executed_text if executed else command.command)
    return _pipelines(tokens) if tokens else []


def _short_flags(stage) -> str:
    """The letters of every short-option cluster in a stage, before ``--``."""
    letters = []
    for token in stage[1:]:
        if token == "--":
            break
        if token.startswith("-") and not token.startswith("--"):
            letters.append(token[1:])
    return "".join(letters)


def _grep_has(stage, short: str, long: str) -> bool:
    return long in stage[1:] or short in _short_flags(stage)


def _is_count_stage(stage) -> bool:
    if stage[0] == "wc":
        return True
    return stage[0] == "grep" and _grep_has(stage, "c", "--count")


def _grep_pattern_and_target(stage):
    """Return ``(pattern, target)`` of a grep stage. A pattern given with
    ``-e`` is honoured. The target is None when no file follows the pattern."""
    positionals = []
    pattern = None
    skip = False
    for index, token in enumerate(stage[1:], start=1):
        if skip:
            skip = False
            continue
        if token in ("-e", "--regexp") and index + 1 < len(stage):
            pattern = stage[index + 1]
            skip = True
            continue
        if token in ("-A", "-B", "-C", "-m", "-f") and index + 1 < len(stage):
            skip = True
            continue
        if token.startswith("-") and token != "-":
            continue
        positionals.append(token)
    if pattern is None:
        if not positionals:
            return None, None
        pattern, positionals = positionals[0], positionals[1:]
    return pattern, (positionals[-1] if positionals else None)


def _git_subcommand(stage):
    """Return ``(repo_dir, index)`` for a git stage: the ``-C`` directory (or
    None) and the index of the subcommand token. ``(None, None)`` when the
    stage is not git or names no subcommand. A leading ``{`` group token is
    skipped, so the first command of a ``{ ...; ...; } | sort -u`` group is
    still inspected; the index stays relative to the whole stage."""
    start = 1 if stage and stage[0] == "{" else 0
    if len(stage) <= start or stage[start] != "git":
        return None, None
    repo_dir = None
    index = start + 1
    while index < len(stage):
        token = stage[index]
        if token in _GIT_VALUE_OPTIONS:
            if token == "-C" and index + 1 < len(stage):
                repo_dir = stage[index + 1]
            index += 2
            continue
        if token.startswith("-"):
            index += 1
            continue
        return repo_dir, index
    return None, None


def _diff_parts(stage):
    """For a ``git diff`` stage, return ``(repo_dir, operands, paths, scoped)``:
    the revision operands before ``--``, the paths after it, and whether a
    ``--`` path scope is present. None when the stage is not ``git diff``."""
    repo_dir, at = _git_subcommand(stage)
    if at is None or stage[at] != "diff":
        return None
    rest = stage[at + 1:]
    if "--" in rest:
        cut = rest.index("--")
        head, paths, scoped = rest[:cut], rest[cut + 1:], True
    else:
        head, paths, scoped = rest, [], False
    operands = [token for token in head if not token.startswith("-")]
    return repo_dir, operands, paths, scoped


def _added_paths(command) -> set:
    """Paths a ``git add`` (intent-to-add or plain) in this command registers."""
    registered: set = set()
    for stages in _command_pipelines(command):
        for stage in stages:
            _, at = _git_subcommand(stage)
            if at is None or stage[at] != "add":
                continue
            for token in stage[at + 1:]:
                if not token.startswith("-"):
                    registered.add(_norm(token))
    return registered


def _intent_to_add_paths(command) -> set:
    """Paths a ``git add -N`` / ``--intent-to-add`` in this command registers."""
    registered: set = set()
    for stages in _command_pipelines(command):
        for stage in stages:
            _, at = _git_subcommand(stage)
            if at is None or stage[at] != "add":
                continue
            args = stage[at + 1:]
            flags = "".join(t[1:] for t in args if t.startswith("-") and not t.startswith("--"))
            if "N" not in flags and "--intent-to-add" not in args:
                continue
            registered.update(_norm(t) for t in args if not t.startswith("-"))
    return registered


def _norm(path: str) -> str:
    return path.replace("\\", "/").removeprefix("./")


def _commands_by_file(context) -> dict:
    grouped: dict = {}
    for command in context.commands:
        grouped.setdefault(command.file, []).append(command)
    for commands in grouped.values():
        commands.sort(key=lambda c: c.line)
    return grouped


def _is_diff_property(stages, diff_index: int, stage) -> bool:
    if any(option in stage for option in _DIFF_STAT_OPTIONS):
        return True
    return any(_is_count_stage(later) for later in stages[diff_index + 1:])


# A pathspec token that is not one literal path: an expansion, a template
# slot, a glob, or pathspec magic. The character set is the one Check 28
# skips (``_PLACEHOLDER_CHARS`` in ``lint_gate_checks_plan``, which imports
# this module, so it cannot be imported here), plus ``[`` for a glob class.
_UNCHECKABLE_PATH_CHARS = frozenset("<>{}$*?[")


def _checkable_path(token: str) -> bool:
    """True when ``token`` names one literal path that git can be asked about.
    A bare ``.`` and any ``:``-led pathspec magic are skipped, as Check 28
    skips them."""
    if token == "." or token.startswith(":"):
        return False
    return not any(char in _UNCHECKABLE_PATH_CHARS for char in token)


def _resolve_repo(repo_dir, plan_root: Path):
    candidate = Path(repo_dir)
    if candidate.is_absolute():
        return candidate if candidate.is_dir() else None
    for base in (plan_root, *plan_root.parents):
        if (base / candidate).is_dir():
            return base / candidate
    return None


def _inside_plan_repository(repo: Path, plan_root: Path) -> bool:
    """True when ``repo`` lies inside the work tree of the repository that
    holds the plan root. That work tree is the nearest of the plan root and
    its parents that has a ``.git`` file or folder, so a repository nested
    under it qualifies and a superproject above it, such as the main checkout
    above a linked worktree, does not. Read from the file system, so no git
    process runs to decide it."""
    plan_root = plan_root.resolve()
    repo = repo.resolve()
    for root in (plan_root, *plan_root.parents):
        if (root / ".git").exists():
            return repo.is_relative_to(root)
    return False


def _git_tracks(repo: Path, path: str):
    """True when git's index holds ``path`` (exit 0), False when git reports
    it untracked (exit 1), and None when git could not be asked: any other
    exit, such as 128 for a directory outside a repository."""
    argv = ["git", "-c", "core.fsmonitor=false", "-C", str(repo),
            "ls-files", "--error-unmatch", "--", path]
    try:
        completed = subprocess.run(
            argv, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=_GIT_TIMEOUT_SECONDS, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return {0: True, 1: False}.get(completed.returncode)


def _check18_diff_property_gate_over_untracked_path(context) -> list:
    """Check 18 -- a diff-property gate names a path git does not track
    (gate-baseline-independence.md §1). A ``git diff -- <path>`` whose output
    is counted, or which reports ``--numstat``/``--stat``, measures nothing
    for an untracked path: git has no index entry to compare against, so the
    gate prints zero whether or not the edit happened. In execute mode each
    path is checked with ``git ls-files --error-unmatch``: ERROR when git
    reports it untracked, UNCERTAIN when git could not be asked or the path
    does not resolve. A ``-C`` directory outside the work tree of the
    nearest repository that holds the plan root is UNCERTAIN, and git is not
    run there. With execution off the tracking state is unknown, so the
    gate is UNCERTAIN. A path that an earlier ``git add`` in the same file
    registers is exempt. A token that is not one literal path -- an expansion,
    a template slot, a glob, ``.`` or pathspec magic -- is not checked.
    """
    findings = []
    for commands in _commands_by_file(context).values():
        registered: set = set()
        for command in commands:
            if command.is_placeholder:
                continue
            gate = command.is_gate
            for stages in _command_pipelines(command, executed=True):
                for index, stage in enumerate(stages):
                    parts = _diff_parts(stage)
                    if parts is None or not gate or "--no-index" in stage:
                        continue
                    repo_dir, _, paths, _ = parts
                    if not paths or not _is_diff_property(stages, index, stage):
                        continue
                    pending = [p for p in paths if _checkable_path(p) and _norm(p) not in registered]
                    findings.extend(_tracking_findings(context, command, repo_dir, pending))
            registered |= _added_paths(command)
    return findings


def _tracking_findings(context, command, repo_dir, paths) -> list:
    if not paths:
        return []

    def make(severity, message):
        return _finding(check=18, severity=severity, file=command.file, line=command.line,
                        command=command.command, message=message)

    if not context.execute:
        return [make(SEVERITY_UNCERTAIN, (
            "This gate asserts a property of a diff over named paths, and execution is "
            "off, so nothing checked that git tracks them. An untracked path has no "
            "index entry and the gate prints zero whatever was edited. Confirm each "
            "path with git ls-files --error-unmatch"
        ))]
    plan_root = Path(context.plan_root)
    repo = None
    if repo_dir is not None:
        repo = _resolve_repo(repo_dir, plan_root)
        if repo is None:
            return [make(SEVERITY_UNCERTAIN, (
                f"The gate's repository directory {repo_dir!r} does not resolve from the "
                "plan root or any parent, so the tracking state of its paths was not checked"
            ))]
        if not _inside_plan_repository(repo, plan_root):
            return [make(SEVERITY_UNCERTAIN, (
                f"The gate's repository directory {repo_dir!r} does not resolve inside the "
                "plan's repository, so git was not run there and the tracking state of "
                "its paths was not checked"
            ))]
    findings = []
    for path in paths:
        base = repo if repo is not None else locate_relative_path(path, plan_root)
        if base is None:
            findings.append(make(SEVERITY_UNCERTAIN, (
                f"The path {path!r} does not exist under the plan root or any parent, "
                "so whether git tracks it was not checked"
            )))
            continue
        tracked = _git_tracks(base, path)
        if tracked is None:
            findings.append(make(SEVERITY_UNCERTAIN, (
                f"git could not be asked whether {path!r} is tracked, so this "
                "diff-property gate was not checked"
            )))
        elif not tracked:
            findings.append(make(SEVERITY_ERROR, (
                f"This gate asserts a property of a diff over {path!r}, which git does "
                "not track. git diff has no index entry to compare against, so the gate "
                "prints zero whether or not the edit happened. Snapshot a baseline "
                "before the first edit and diff against it"
            )))
    return findings


def _comment_filter_after(stages, diff_index: int) -> bool:
    for later in stages[diff_index + 1:]:
        if later[0] != "grep" or not _grep_has(later, "v", "--invert-match"):
            continue
        pattern, _ = _grep_pattern_and_target(later)
        if pattern and _COMMENT_MARKER_RE.search(pattern):
            return True
    return False


def _has_option(stage, options) -> bool:
    """True when the stage holds one of ``options``, bare or as ``--opt=value``."""
    return any(token == option or token.startswith(option + "=") for token in stage for option in options)


def _added_line_count_after(stages, diff_index: int, stage) -> bool:
    """True when the diff stage measures how many lines were added.

    Two shapes qualify. A ``--numstat``, ``--stat`` or ``--shortstat`` diff
    whose listing no later ``grep`` or ``wc`` reads: those stages find or
    count files in the listing, not lines. Or a plain diff piped into a count
    stage, where every later stage is ``wc`` or a ``grep`` whose pattern is a
    bare added-line anchor, and at least one such grep is present. A grep
    with any other pattern makes the count a presence gate, and a count with
    no anchor counts every diff line. So a file count over ``--name-only``
    or ``--name-status`` never qualifies, and ``--dirstat``, which reports
    directory shares, is not a line stat."""
    later = stages[diff_index + 1:]
    if _has_option(stage, _LINE_STAT_OPTIONS):
        return not any(next_stage[0] in ("grep", "wc") for next_stage in later)
    if not any(_is_count_stage(next_stage) for next_stage in later):
        return False
    anchored = False
    for next_stage in later:
        if next_stage[0] == "wc":
            continue
        if next_stage[0] != "grep":
            return False
        pattern, _ = _grep_pattern_and_target(next_stage)
        if not pattern or not _ADDED_LINE_ANCHOR_RE.match(pattern):
            return False
        if _HEADER_ANCHOR_RE.match(pattern):
            # Keeping the ``+++`` headers counts files; dropping them leaves the count as it was.
            if not _grep_has(next_stage, "v", "--invert-match"):
                return False
            continue
        anchored = True
    return anchored


# A gate note that says the task creates the counted file.
_NEW_FILE_NOTE_RE = re.compile(r"\bnew file\b", re.IGNORECASE)


def _check19_intent_to_add_before_diff_property(context) -> list:
    """Check 19 -- ``git add -N <path>`` precedes a comment-only, no-logic or
    added-line-count assertion on the same path (gate-baseline-independence.md
    §2). Intent-to-add records the path against an empty blob, so every
    pre-existing line of the file shows as an addition. A comment-only
    assertion then fails correct work, naming lines the task never touched,
    and an added-line count measures the file, not the edit.

    A comment-only assertion is a ``git diff`` over the path whose pipeline
    drops comment lines with ``grep -v``, or whose note says comment-only or
    no-logic. An added-line count is a ``git diff`` with ``--numstat``,
    ``--stat`` or ``--shortstat`` whose listing no ``grep`` or ``wc`` reads, or
    a diff piped into a count (``grep -c`` or ``wc``) through at least one grep
    whose pattern, like every other grep in the pipeline, is a bare added-line
    anchor such as ``^+`` or ``^\\+[^+]``. It fires whatever value the gate
    expects. A count whose grep names a token, such as ``^\\+.*LEAK-[0-9]``,
    asks whether the token appears, and stays silent. So does a file count
    over ``--name-only``, ``--name-status`` or a stat listing, the identifier
    battery's own form, for which intent-to-add is the right repair. So does
    an added-line count whose note says ``new file``: for a file the task
    creates, every line is the task's addition. ERROR.
    """
    findings = []
    for file, commands in _commands_by_file(context).items():
        intent: set = set()
        for command in commands:
            if command.is_placeholder:
                continue
            note = f"{command.comment} {command.annotation}"
            for stages in _command_pipelines(command):
                for index, stage in enumerate(stages):
                    parts = _diff_parts(stage)
                    if parts is None:
                        continue
                    hit = sorted(_norm(p) for p in parts[2] if _norm(p) in intent)
                    if not hit:
                        continue
                    if _comment_filter_after(stages, index) or _COMMENT_ONLY_NOTE_RE.search(note):
                        message = (
                            f"An earlier git add -N registers {', '.join(hit)} against an "
                            "empty blob, so this comment-only or no-logic assertion reads "
                            "every pre-existing line as an addition and fails correct work. "
                            "Diff against a baseline copy taken before the first edit"
                        )
                    elif _added_line_count_after(stages, index, stage):
                        if _NEW_FILE_NOTE_RE.search(note):
                            continue
                        message = (
                            f"An earlier git add -N registers {', '.join(hit)} against an "
                            "empty blob, so this added-line count reads every pre-existing "
                            "line of the file as an addition and measures the file, not the "
                            "edit. Diff against a baseline copy taken before the first edit. "
                            "If the task creates the file, every line is its addition: say "
                            "new file in the gate's note"
                        )
                    else:
                        continue
                    findings.append(_finding(
                        check=19, severity=SEVERITY_ERROR, file=file, line=command.line,
                        command=command.command, message=message,
                    ))
            intent |= _intent_to_add_paths(command)
    return findings


def _check20_count_grep_chained_with_and(context) -> list:
    """Check 20 -- a gate line chains a ``grep -c`` to a second command with
    ``&&`` (gate-baseline-independence.md §5). grep exits non-zero when it
    counts zero, so the chain stops on the clean case, the one the gate exists
    to confirm, and the later check never runs. WARNING.
    """
    findings = []
    for command in context.commands:
        if command.is_placeholder:
            continue
        tokens = _tokens(command.command)
        if not tokens or not any(_is_operator(token, "&&") for token in tokens):
            continue
        segment: list = []
        for token in tokens:
            if _is_operator(token, "&&"):
                stages = _pipelines(segment)
                last = stages[-1][-1] if stages and stages[-1] else None
                if last and last[0] == "grep" and _grep_has(last, "c", "--count"):
                    findings.append(_finding(
                        check=20, severity=SEVERITY_WARNING, file=command.file,
                        line=command.line, command=command.command,
                        message=(
                            "This gate chains a grep -c to a second command with &&. "
                            "grep exits non-zero on a count of zero, so the clean case "
                            "stops the chain and the second check never runs. Run each "
                            "counted check as its own command"
                        ),
                    ))
                    break
                segment = []
            else:
                segment.append(token)
    return findings


def _has_untracked_union(tokens) -> bool:
    """True when the command carries a ``git ls-files`` stage with ``--others``
    or ``-o``, the half of the union form that lists never-staged files."""
    for stages in _pipelines(tokens):
        for stage in stages:
            _, at = _git_subcommand(stage)
            if at is None or stage[at] != "ls-files":
                continue
            args = stage[at + 1:]
            if "--others" in args or any(
                t.startswith("-") and not t.startswith("--") and "o" in t[1:] for t in args
            ):
                return True
    return False


def _diff_defects(stages, union=False) -> list:
    """The baseline defects of every ``git diff`` stage in one pipeline.
    ``union`` says the whole command also lists untracked files."""
    defects = []
    for index, stage in enumerate(stages):
        parts = _diff_parts(stage)
        if parts is None or "--no-index" in stage:
            continue
        _, operands, _, scoped = parts
        if any(_BASE_OPERAND_RE.search(op) for op in operands):
            pass
        elif any(_HEAD_OPERAND_RE.search(op) for op in operands):
            defects.append("`HEAD` as the operand")
        else:
            defects.append("no recorded base operand")
        if not scoped:
            filtered = any(later[0] == "grep" for later in stages[index + 1:])
            defects.append("an output filter instead of a `--` path scope" if filtered
                           else "no `--` path scope")
        if "--name-only" in stage and not union:
            defects.append("a `--name-only` listing with no `git ls-files --others` union")
    return defects


def _success_criteria_code_spans(context):
    """Yield ``(path, file, number, line, span)`` for each inline code span in a
    Success Criteria section. ``file`` is the path from the plan root and ``line``
    the whole source line. A line containing WRONG is skipped."""
    root = Path(context.plan_root)
    for path in context.markdown_files():
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        try:
            rel = path.relative_to(root).as_posix()
        except ValueError:
            rel = path.name
        inside = False
        for number, raw in enumerate(text.split("\n"), start=1):
            line = raw.rstrip("\r")
            stripped = line.lstrip("> ").strip()
            if _HEADING_RE.match(stripped):
                inside = bool(_SUCCESS_CRITERIA_HEADING_RE.match(stripped))
                continue
            if not inside or "WRONG" in line:
                continue
            for span in _INLINE_CODE_RE.findall(line):
                yield path, rel, number, line, span


def _success_criteria_spans(context):
    """Yield ``(file, line, span)`` for each inline-code ``git … diff`` command
    in a Success Criteria section. A bare two-word mention is prose, not a
    command, and is skipped, as is any line containing WRONG."""
    for _, rel, number, _, span in _success_criteria_code_spans(context):
        tokens = _tokens(span)
        if tokens and tokens[0] == "git" and "diff" in tokens and len(tokens) >= 3:
            yield rel, number, span


def _check21_diff_gate_not_baseline_pinned(context) -> list:
    """Check 21 -- a ``git diff`` in Verification Commands or Success Criteria
    that is not pinned to a recorded base (gate-diff-baseline-pinning.md §8.2,
    §8.3 and §8.5; Reviewer Check 077 steps a and b). The diff must name a
    ``$..._BASE`` operand, a lower-case base placeholder such as ``<base-sha>``
    or ``{base_sha}``, or a literal commit id, and scope its paths with
    ``--``. ``HEAD`` moves with every commit, and a downstream grep only hides
    what git already read from the whole working tree. A ``--name-only``
    listing must also carry a ``git ls-files --others`` union, because
    ``git diff <commit>`` lists tracked paths only and never shows a
    never-staged new file (§8.5). The union is waived when an earlier command
    in the same file runs ``git add``, which registers the path. ERROR.
    """
    findings = []
    added_by_file: dict = {}
    candidates = [(c.file, c.line, c.command, c) for c in context.commands]
    candidates.extend((file, line, span, None) for file, line, span in _success_criteria_spans(context))
    for file, line, text, command in candidates:
        waived = bool(added_by_file.get(file))
        if command is not None and not command.is_placeholder:
            added_by_file.setdefault(file, set()).update(_added_paths(command))
        if "WRONG" in text:
            continue
        tokens = _tokens(text)
        if not tokens or "git" not in tokens:
            continue
        union = waived or _has_untracked_union(tokens)
        defects = []
        for stages in _pipelines(tokens):
            defects.extend(_diff_defects(stages, union))
        if not defects:
            continue
        defects = list(dict.fromkeys(defects))
        fix = (
            "Pin a recorded base before the first edit and write git diff <recorded SHA> -- <paths>, "
            "or set $BASE in the same command"
        )
        if any("ls-files" in defect for defect in defects):
            fix += (
                ", then join `git ls-files --others --exclude-standard -- <paths>` "
                "so a never-staged new file appears"
            )
        reads = (
            "git diff <commit> lists tracked paths only, so a never-staged new file "
            "never appears and the gate reads empty. "
            if all("ls-files" in defect for defect in defects)
            else "It reads the whole working tree, so other writers' work fails or "
            "passes the gate. "
        )
        findings.append(_finding(
            check=21, severity=SEVERITY_ERROR, file=file, line=line, command=text,
            message=f"This git diff gate has {'; '.join(defects)}. {reads}{fix}",
        ))
    return findings


def _list_reads(stages) -> list:
    """Path lists a pipeline feeds to a command: ``xargs -a <list>`` /
    ``--arg-file`` and ``--pathspec-from-file``."""
    lists = []
    for stage in stages:
        for index, token in enumerate(stage):
            following = stage[index + 1] if index + 1 < len(stage) else None
            if stage[0] == "xargs" and token.startswith("-") and not token.startswith("--"):
                if token.endswith("a") and following:
                    lists.append(following)
                elif "a" in token[1:]:
                    lists.append(token[token.index("a", 1) + 1:])
            elif token in ("--arg-file", "--pathspec-from-file") and following:
                lists.append(following)
            elif token.startswith(("--arg-file=", "--pathspec-from-file=")):
                lists.append(token.split("=", 1)[1])
    return [_norm(name) for name in lists if name]


def _counts_list(stages, name: str) -> bool:
    """True when this pipeline counts ``name``: it reads the list and ends in a
    count, or a counting stage names the list directly."""
    if name in _list_reads(stages) and any(_is_count_stage(s) for s in stages):
        return True
    return any(_is_count_stage(s) and name in (_norm(t) for t in s[1:]) for s in stages)


def _git_part(stage):
    """The git command of a stage, with an ``xargs`` prefix and its options
    dropped. A stage that runs no git through xargs is returned unchanged."""
    if stage and stage[0] == "xargs" and "git" in stage[1:]:
        return stage[stage.index("git", 1):]
    return stage


def _is_working_tree_diff(stage) -> bool:
    """True for a ``git diff`` stage with no recorded base: no revision
    operand, or ``HEAD`` alone. It compares the working tree or the index, so
    its output lists changed files only. A diff against a base also lists the
    files committed since the base, which a later status no longer shows."""
    parts = _diff_parts(_git_part(stage))
    return parts is not None and all(operand == "HEAD" for operand in parts[1])


def _is_short_status(stage) -> bool:
    """True for a ``git status`` stage in a short form, ``--porcelain``,
    ``--short`` or ``-s``: it prints one line per changed file and nothing on
    a clean list."""
    git = _git_part(stage)
    _, at = _git_subcommand(git)
    if at is None or git[at] != "status":
        return False
    rest = git[at:]
    long_form = any(t in ("--porcelain", "--short") or t.startswith("--porcelain=") for t in rest[1:])
    return long_form or "s" in _short_flags(rest)


# git steps after which a changed file may no longer show in the status: a
# commit records it, and a stash, checkout, restore or reset discards it.
_STATUS_CLEARING_SUBCOMMANDS = frozenset({"commit", "stash", "checkout", "restore", "reset"})


def _clears_status(stages) -> bool:
    """True when a stage of this pipeline runs a git step that can empty the
    status of a changed file. ``git stash list`` and ``git stash show`` read
    the stash and change nothing."""
    for stage in stages:
        git = _git_part(stage)
        _, at = _git_subcommand(git)
        if at is None or git[at] not in _STATUS_CLEARING_SUBCOMMANDS:
            continue
        following = git[at + 1] if at + 1 < len(git) else None
        if git[at] == "stash" and following in ("list", "show"):
            continue
        return True
    return False


def _check22_path_list_read_before_counted(context) -> list:
    """Check 22 -- a gate reads a path list through ``xargs -a <list>`` or
    ``--pathspec-from-file=<list>`` and no earlier gate counts that list
    (gate-generated-input-integrity.md §16). A list whose lines end in a
    carriage return matches no file, and git prints nothing for an unmatched
    pathspec, so every "must print nothing" gate that reads it passes. A
    reader that itself ends in a count is the count gate. WARNING.

    Second form: the count over a list is a working-tree ``git diff`` count
    (``--numstat``, ``--name-only`` or any other diff with no recorded base)
    that expects more than 0, and a later short ``git status`` gate over the
    same list expects an empty result, with no ``git commit``, ``stash``,
    ``checkout``, ``restore`` or ``reset`` between them. A diff count lists
    changed files only:
    it prints 0 on a sound list of unchanged files, and above 0 it means the
    status lists those files, so the two gates cannot both pass. The fix is a
    ``git ls-files -c -o --exclude-standard`` count, which holds before and
    after the edits. WARNING.
    """
    findings = []
    for file, commands in _commands_by_file(context).items():
        counted: set = set()
        changed_counts: dict = {}
        for command in commands:
            if command.is_placeholder:
                continue
            note = f"{command.comment} {command.annotation}"
            for stages in _command_pipelines(command):
                for name in _list_reads(stages):
                    if (
                        name in changed_counts
                        and any(_is_short_status(s) for s in stages)
                        and _is_absence_gate(note)
                    ):
                        findings.append(_finding(
                            check=22, severity=SEVERITY_WARNING, file=file, line=command.line,
                            command=command.command,
                            message=(
                                f"This gate expects an empty git status over the path list {name!r}, "
                                f"and line {changed_counts[name]} counts that list with a git diff. "
                                "A diff count lists changed files only: it prints 0 on a sound list "
                                "of unchanged files, and above 0 it means this status lists those "
                                "files, so the two gates cannot both pass. Count the list with "
                                "`git ls-files -c -o --exclude-standard -- | wc -l`, which holds "
                                "before and after the edits"
                            ),
                        ))
                    if _counts_list(stages, name):
                        counted.add(name)
                        if any(_is_working_tree_diff(s) for s in stages) and not _is_absence_gate(note):
                            changed_counts.setdefault(name, command.line)
                        continue
                    if name in counted:
                        continue
                    findings.append(_finding(
                        check=22, severity=SEVERITY_WARNING, file=file, line=command.line,
                        command=command.command,
                        message=(
                            f"This gate reads the path list {name!r}, and no earlier gate "
                            "counts it. A list whose paths fail to match makes git print "
                            "nothing, which passes an empty-output gate. Count the list first"
                        ),
                    ))
                for stage in stages:
                    if _is_count_stage(stage):
                        counted.update(_norm(t) for t in stage[1:] if not t.startswith("-"))
                if _clears_status(stages):
                    changed_counts.clear()
    return findings


def _grep_count_calls(text: str):
    """Yield ``(stages, enclosing_var)`` for the command text itself and for
    each ``$( … )`` substitution inside it, with the variable it is assigned
    to when there is one."""
    assigned = {m.group(2): m.group(1) for m in _ASSIGNED_SUBSTITUTION_RE.finditer(text)}
    for inner in _SUBSTITUTION_RE.findall(text):
        tokens = _tokens(inner)
        if tokens:
            for stages in _pipelines(tokens):
                yield stages, assigned.get(inner)
    if not _SUBSTITUTION_RE.search(text):
        tokens = _tokens(text)
        if tokens:
            for stages in _pipelines(tokens):
                yield stages, None


def _proximity_targets(commands) -> set:
    """Targets of every proximity pipeline: a grep context window piped to a count."""
    targets: set = set()
    for command in commands:
        for stages, _ in _grep_count_calls(command.command):
            first = stages[0]
            if first[0] != "grep" or not any(_CONTEXT_FLAG_RE.match(t) for t in first[1:]):
                continue
            if any(_is_count_stage(s) for s in stages[1:]):
                _, target = _grep_pattern_and_target(first)
                if target:
                    targets.add(_norm(target))
    return targets


def _check23_keyword_count_coverage_denominator(context) -> list:
    """Check 23 -- ``grep -c '{keyword}'`` over a ``.md`` file is the
    denominator of a coverage ratio (gate-heuristic-verifier-patterns.md §4;
    Reviewer Check 059 detection step 2). A keyword count over prose counts
    descriptions, table rows and fenced examples as well as real instances, so
    the ratio is structurally short. The count is a denominator when it is
    assigned to a variable another gate compares, or when a proximity pipeline
    counts tags over the same file. A note that merely says "coverage" is not
    read, because a note denying the ratio ("a count, not a coverage
    threshold") carries the same word. ERROR, the severity of the source check.
    """
    findings = []
    for file, commands in _commands_by_file(context).items():
        proximity = _proximity_targets(commands)
        texts = [c.command for c in commands]
        for command in commands:
            if command.is_placeholder:
                continue
            for stages, variable in _grep_count_calls(command.command):
                if len(stages) != 1:
                    continue
                stage = stages[0]
                if stage[0] != "grep" or not _grep_has(stage, "c", "--count"):
                    continue
                if any(_CONTEXT_FLAG_RE.match(t) for t in stage[1:]):
                    continue
                _, target = _grep_pattern_and_target(stage)
                if not target or not target.endswith(".md"):
                    continue
                compared = variable is not None and any(
                    re.search(r"\$\{?" + re.escape(variable) + r"\b", t) and _COMPARATOR_RE.search(t)
                    for t in texts
                )
                if not (compared or _norm(target) in proximity):
                    continue
                findings.append(_finding(
                    check=23, severity=SEVERITY_ERROR, file=file, line=command.line,
                    command=command.command,
                    message=(
                        f"This keyword count over {target} is the denominator of a coverage "
                        "ratio. It counts prose, table rows and fenced examples that mention "
                        "the keyword, so the ratio is short on correct work. Enumerate the "
                        "real sites, or treat the ratio as an investigate signal"
                    ),
                ))
                break
    return findings


def _grep_digit_escape_as_letter(pattern: str) -> str:
    """Rewrite ``\\d`` and ``\\D`` the way grep reads them without ``-P``.

    grep's basic and extended syntax have no digit class. GNU grep reads
    ``\\d`` as the letter ``d`` and ``\\D`` as the letter ``D``, where Python
    reads a digit and a non-digit. A gate written ``grep -c '\\d'`` therefore
    counts lines that hold a ``d``. The rewrite covers the escape outside a
    bracket expression only, and leaves an escaped backslash alone.
    """
    out = []
    index = 0
    inside = False
    length = len(pattern)
    while index < length:
        char = pattern[index]
        if char == "\\" and index + 1 < length:
            nxt = pattern[index + 1]
            if not inside and nxt in "dD":
                out.append(nxt)
            else:
                out.append(char)
                out.append(nxt)
            index += 2
            continue
        if char == "[":
            inside = True
        elif char == "]":
            inside = False
        out.append(char)
        index += 1
    return "".join(out)


def _check24_basic_grep_escaped_plus_header_filter(context) -> list:
    """Check 24 -- a basic-syntax grep (no ``-E``, ``-F`` or ``-P``) whose
    pattern carries ``\\+\\+``, the shape of a diff header filter
    (gate-predicate-discrimination.md §6). In basic syntax ``\\+`` repeats the
    item before it rather than matching a plus, so ``grep -v '^\\+\\+\\+'``
    deletes every added line and each later stage reads an empty stream.
    WARNING.
    """
    findings = []
    for command in context.commands:
        if command.is_placeholder:
            continue
        for stages in _command_pipelines(command):
            for stage in stages:
                if stage[0] != "grep":
                    continue
                flags = _short_flags(stage)
                long_flags = set(stage[1:])
                if any(f in flags for f in "EFP") or long_flags & {
                    "--extended-regexp", "--fixed-strings", "--perl-regexp"
                }:
                    continue
                pattern, _ = _grep_pattern_and_target(stage)
                if not pattern or "\\+\\+" not in pattern:
                    continue
                findings.append(_finding(
                    check=24, severity=SEVERITY_WARNING, file=command.file,
                    line=command.line, command=command.command,
                    message=(
                        f"The basic-syntax pattern {pattern!r} carries \\+, which repeats "
                        "the item before it instead of matching a plus, so a header filter "
                        "built on it removes every added line. Use grep -Ev '^\\+\\+\\+' "
                        "or grep -v '^+++'"
                    ),
                ))
                break
    return findings


def _check78_grep_digit_escape_without_perl(context) -> list:
    """Check 78 -- a ``grep`` or ``egrep`` stage whose pattern holds ``\\d`` or
    ``\\D`` outside a bracket expression, with neither ``-P`` nor ``-F``
    (gate-command-semantics.md §10.9). grep's basic and extended syntax have no
    digit class, so grep reads ``\\d`` as the letter ``d`` and the gate counts
    lines that hold a ``d``. The message names ``[0-9]`` and ``-P`` as the two
    repairs. WARNING, once per pipeline.
    """
    findings = []
    for command in context.commands:
        if command.is_placeholder:
            continue
        for stages in _command_pipelines(command):
            for stage in stages:
                if stage[0] not in ("grep", "egrep"):
                    continue
                flags = _short_flags(stage)
                long_flags = set(stage[1:])
                if any(f in flags for f in "FP") or long_flags & {
                    "--fixed-strings", "--perl-regexp"
                }:
                    continue
                pattern, _ = _grep_pattern_and_target(stage)
                if not pattern or _grep_digit_escape_as_letter(pattern) == pattern:
                    continue
                findings.append(_finding(
                    check=78, severity=SEVERITY_WARNING, file=command.file,
                    line=command.line, command=command.command,
                    message=(
                        f"The pattern {pattern!r} writes \\d or \\D outside a bracket "
                        "expression, and this grep has neither -P nor -F. Without -P, grep "
                        "reads \\d as the letter d, so the gate counts lines that hold a d. "
                        "Write [0-9] for a digit, or add -P"
                    ),
                ))
                break
    return findings


def _is_task_file(path: Path) -> bool:
    """True when the file's first heading starts ``# Task:``. A leading ``---``
    frontmatter block and every fenced block are skipped, so a ``# note``
    comment inside either is not read as the heading. A fence closes only on a
    bare marker of its own character, at least as long as the opener."""
    in_frontmatter = False
    fence = None
    try:
        with path.open(encoding="utf-8") as handle:
            for number, raw in enumerate(handle):
                line = raw.strip()
                if number == 0 and line == "---":
                    in_frontmatter = True
                    continue
                if in_frontmatter:
                    in_frontmatter = line != "---"
                    continue
                marker = _FENCE_MARKER_RE.match(line)
                if fence is not None:
                    if marker and line == marker.group(1) and line[0] == fence[0] and len(line) >= len(fence):
                        fence = None
                    continue
                if marker:
                    fence = marker.group(1)
                    continue
                if line.startswith("# "):
                    return line.startswith("# Task:")
    except (OSError, UnicodeDecodeError):
        return False
    return False


def _tolerance_call(line: str):
    """Return the tolerance phrase on ``line`` that has no numeric band, or
    None. A phrase wrapped in quotes or backticks is a mention, not a use."""
    if "WRONG" in line:
        return None
    if _NUMERIC_BAND_RE.search(line):
        return None
    for match in _TOLERANCE_WORD_RE.finditer(line):
        before = line[match.start() - 1] if match.start() else ""
        after = line[match.end()] if match.end() < len(line) else ""
        if before and after and before in _QUOTE_CHARS and after in _QUOTE_CHARS:
            continue
        return match.group(0)
    return None


def _check25_tolerance_word_without_numeric_band(context) -> list:
    """Check 25 -- task-file text says "approximate", "close enough" or
    "within tolerance" with no numeric band on the same line
    (gate-verdict-contract-and-adjudication.md §5; Reviewer Check 060
    detection step 4). Without a band the verifier decides the tolerance
    itself, which is the opening for a PASS on a contradicted comparator.
    Task files are the markdown files whose first heading starts ``# Task:``.
    WARNING.
    """
    root = Path(context.plan_root)
    files = [p for p in context.markdown_files() if _is_task_file(p)]
    findings = []
    for path, number, phrase in iter_tool_calls(files, _tolerance_call):
        try:
            rel = path.relative_to(root).as_posix()
        except ValueError:
            rel = path.name
        findings.append(_finding(
            check=25, severity=SEVERITY_WARNING, file=rel, line=number, command=phrase,
            message=(
                f"The spec says {phrase!r} with no numeric band on the line, so the "
                "verifier sets the tolerance itself. State the band (for example "
                "within 2%, or ±3) or require an exact comparison"
            ),
        ))
    return findings


def _logical_lines(text: str) -> list:
    """Return ``(first line number, text)`` for each logical line of a file.
    A line that ends in a backslash joins the next line. A line that starts
    with an argument such as ``glob='...'`` joins a native Grep call above it."""
    lines: list = []
    for number, raw in enumerate(text.split("\n"), start=1):
        line = raw.rstrip("\r")
        if lines:
            start, previous = lines[-1]
            if previous.rstrip().endswith("\\") or (
                _GREP_CALL_START_RE.search(previous) and _CONTINUATION_RE.match(line)
            ):
                lines[-1] = (start, previous.rstrip().rstrip("\\") + " " + line.lstrip("> \t"))
                continue
        lines.append((number, line))
    return lines


def _grep_calls(text: str):
    """Yield the argument dict of each native Grep call on a logical line. A
    call runs from its ``Grep`` word to the next call, and has a pattern."""
    starts = [m.start() for m in _GREP_CALL_START_RE.finditer(text)]
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else len(text)
        args: dict = {}
        for match in _GREP_ARG_RE.finditer(text[start:end]):
            args.setdefault(match.group(1), match.group(3))
        if "pattern" in args:
            yield args


def _uncounted_zones(text: str) -> list:
    """The ``--exempt`` zones of each sweep-script run on the line that state
    no ``=<family>:<n>`` count. A run with ``--diff`` is skipped: the script
    refuses a zone count in diff mode."""
    first = text.find(_LEAK_SCRIPT)
    if first < 0 or not _PYTHON_WORD_RE.search(text[:first]):
        return []
    zones = []
    for segment in text[first:].split(_LEAK_SCRIPT)[1:]:
        if _DIFF_MODE_RE.search(segment):
            continue
        for match in _EXEMPT_VALUE_RE.finditer(segment):
            value = next(group for group in match.groups() if group is not None)
            if match.group(3) is not None:
                value = value.rstrip(_VALUE_TRAILING_PUNCTUATION)
            if not _ZONE_COUNT_RE.search(value):
                zones.append(value)
    return zones


_BRACE_RE = re.compile(r"\{([^{}]*)\}")


def _brace_alternatives(glob_body: str) -> list:
    """The glob with each ``{a,b}`` group expanded, as the native Grep ``glob``
    argument expands it. ``fnmatch`` has no brace syntax, so each alternative
    is matched on its own."""
    match = _BRACE_RE.search(glob_body)
    if match is None:
        return [glob_body]
    head, tail = glob_body[:match.start()], glob_body[match.end():]
    return [
        expanded
        for option in match.group(1).split(",")
        for expanded in _brace_alternatives(head + option + tail)
    ]


def _exclusion_covered(glob_body: str, count_paths: list) -> bool:
    """True when every zone of the excluded glob holds a count row's path. A
    ``{a,b}`` group is two zones, and each needs its own count. Backslashes
    read as ``/``, ``**`` as ``*``, and a body that does not start with ``*``
    or ``/`` matches at any depth. A path that names a directory matches the
    zone through a child of it."""
    return all(_zone_covered(zone, count_paths) for zone in _brace_alternatives(glob_body))


def _zone_covered(glob_body: str, count_paths: list) -> bool:
    body = glob_body.replace("\\", "/").replace("**", "*")
    bodies = [body] if body.startswith(("*", "/")) else [body, "*/" + body]
    for raw in count_paths:
        path = raw.replace("\\", "/").rstrip("/")
        for candidate in bodies:
            if fnmatch.fnmatchcase(path, candidate) or fnmatch.fnmatchcase(path + "/x", candidate):
                return True
    return False


def _check83_exemption_without_count_clause(context) -> list:
    """Check 83 -- a task-file gate row declares an identifier exemption with
    no count clause (references/artifact-self-containment.md, section
    "7. Exemptions", the two-clause constraint). An exclusion alone passes on a
    tree where the exempt literal was deleted or its path mistyped, so the
    exempt set needs a stated count too. Two forms are read:

    1. A ``check_identifier_leaks.py`` run without ``--diff`` whose
       ``--exempt`` zone does not end in ``=<family>:<n>``. One finding per
       line, naming each such zone.
    2. A native ``Grep`` call whose ``glob`` starts with ``!``, where the same
       task file holds no count row over the excluded path. A count row is a
       Grep call with ``output_mode='count'``, a path, and no negated glob.

    A row whose own text says ``not an exemption:`` and a reason waives form 2
    only: an ``--exempt`` zone of the sweep script is an identifier exemption
    by definition. A line holding WRONG is a counter-example and is skipped.
    Task files are the files whose first heading starts ``# Task:``. ERROR.
    """
    root = Path(context.plan_root)
    findings = []
    for path in context.markdown_files():
        if not _is_task_file(path):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        try:
            rel = path.relative_to(root).as_posix()
        except ValueError:
            rel = path.name
        rows = [(n, line) for n, line in _logical_lines(text) if "WRONG" not in line]
        count_paths = [
            args["path"]
            for _, line in rows
            for args in _grep_calls(line)
            if args.get("output_mode") == "count" and "path" in args
            and not args.get("glob", "").startswith("!")
        ]
        for number, line in rows:
            zones = _uncounted_zones(line)
            if zones:
                findings.append(_finding(
                    check=83, severity=SEVERITY_ERROR, file=rel, line=number,
                    command=line.strip(),
                    message=(
                        f"This sweep run exempts {', '.join(zones)} with no stated count. "
                        "An exemption alone passes when the exempt literal is deleted or "
                        "the zone path is mistyped. Write each zone as "
                        "<zone>=<family>:<n>, with n the hit lines the zone must hold"
                    ),
                ))
            if _EXEMPTION_MARKER_RE.search(line):
                continue
            for args in _grep_calls(line):
                glob = args.get("glob", "")
                if not glob.startswith("!") or _exclusion_covered(glob[1:], count_paths):
                    continue
                findings.append(_finding(
                    check=83, severity=SEVERITY_ERROR, file=rel, line=number,
                    command=line.strip(),
                    message=(
                        f"This Grep row excludes {glob!r}, and no row in this task file "
                        "counts the excluded path with output_mode='count'. An exclusion "
                        "alone passes when the exempt literal is deleted or the glob is "
                        "mistyped. Add a count row over the excluded path with its expected "
                        "number, or mark a row whose exclusion is no identifier exemption "
                        "with '# not an exemption: <reason>'"
                    ),
                ))
    return findings


def _pytest_args(stage):
    """The arguments after ``pytest`` in a stage, or None when the stage does
    not run pytest. ``python -m pytest``, ``uv run pytest`` and a path-prefixed
    ``pytest`` all count."""
    for index, token in enumerate(stage[:6]):
        if token.replace("\\", "/").rsplit("/", 1)[-1] in ("pytest", "py.test"):
            return stage[index + 1:]
    return None


def _pytest_selector_and_verbosity(args):
    """Walk pytest arguments once. Return ``(selector, quiet, verbose)``: the
    ``-k`` expression (or None) and how many ``-q`` and ``-v`` flags appear.
    A value-taking letter ends its cluster, so ``-kq`` is the selector ``q``."""
    selector = None
    quiet = verbose = 0
    index = 0
    while index < len(args):
        token = args[index]
        index += 1
        if token == "--":
            break
        if token in ("--quiet", "--verbose"):
            quiet += token == "--quiet"
            verbose += token == "--verbose"
            continue
        if token.startswith("--") or not re.fullmatch(r"-[A-Za-z].*", token):
            continue
        for position, letter in enumerate(token[1:], start=1):
            if letter not in _PYTEST_VALUE_LETTERS:
                quiet += letter == "q"
                verbose += letter == "v"
                continue
            value = token[position + 1:]
            if not value and index < len(args):
                value = args[index]
                index += 1
            if letter == "k":
                selector = value or None
            break
    return selector, quiet, verbose


def _check39_pytest_quiet_with_verbose(context) -> list:
    """Check 39 -- one pytest command carries both ``-q`` and ``-v``
    (gate-command-semantics.md §10.9). The two flags move one shared verbosity
    counter, so ``-q -v`` reads as the default level and a grep for ``PASSED``
    over its output counts 0 on a passing test. WARNING.
    """
    findings = []
    for command in context.commands:
        if command.is_placeholder:
            continue
        for stages in _command_pipelines(command):
            hit = False
            for stage in stages:
                args = _pytest_args(stage)
                if args is None:
                    continue
                _, quiet, verbose = _pytest_selector_and_verbosity(args)
                if quiet and verbose:
                    findings.append(_finding(
                        check=39, severity=SEVERITY_WARNING, file=command.file,
                        line=command.line, command=command.command,
                        message=(
                            "This pytest command carries both -q and -v. They move one "
                            "shared verbosity counter and cancel, so a count of PASSED "
                            "lines reads 0 on a passing test. Use -v alone, or read the "
                            "summary line, and prove the anchor on a passing run and on "
                            "a forced failure"
                        ),
                    ))
                    hit = True
                    break
            if hit:
                break
    return findings


def _listed_test_names(path) -> set:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return set()
    return {name for name in _TEST_NAME_RE.findall(text) if not name.endswith("_")}


def _check40_selector_paired_with_pass_count(context) -> list:
    """Check 40 -- a pytest ``-k`` selector gated on ``N passed``
    (gate-command-semantics.md §10.9). The selector keeps only the tests whose
    name holds the token, so a module-level count of N fails on a correct
    module when fewer names match. WARNING when N equals the number of test
    names the task file lists that hold the token. ERROR when N equals the
    number of names the file lists but fewer hold the token, the signature of
    a module-level count copied onto a selector. UNCERTAIN otherwise: the
    selector is not one plain token, the file lists no names, no listed name
    holds the token (a class or module selector), or the list may be partial.
    """
    findings = []
    for command in context.commands:
        if command.is_placeholder:
            continue
        stated = _PASSED_COUNT_RE.search(f"{command.comment} {command.annotation}")
        if not stated:
            continue
        selector = None
        for stages in _command_pipelines(command):
            for stage in stages:
                args = _pytest_args(stage)
                if args is not None:
                    selector, _, _ = _pytest_selector_and_verbosity(args)
                    if selector is not None:
                        break
            if selector is not None:
                break
        if selector is None:
            continue
        expected = int(stated.group(1))
        names = _listed_test_names(command.path)
        if not _SIMPLE_SELECTOR_RE.fullmatch(selector) or not names:
            severity = SEVERITY_UNCERTAIN
            detail = (
                "The selector is not one plain token, so the check cannot count the "
                "matching names." if names else
                "The task file lists no test names, so the check cannot count the "
                "matching names."
            )
        else:
            matched = sum(1 for name in names if selector.lower() in name.lower())
            if matched == expected:
                severity = SEVERITY_WARNING
                detail = (
                    f"The count {expected} equals the {matched} listed names that hold "
                    f"{selector!r}, so it holds only while no name is renamed or replaced."
                )
            elif matched and len(names) == expected:
                severity = SEVERITY_ERROR
                detail = (
                    f"The count {expected} is the number of listed test names, but only "
                    f"{matched} of them hold {selector!r}. A correct module prints "
                    f"{matched} passed and {len(names) - matched} deselected."
                )
            else:
                severity = SEVERITY_UNCERTAIN
                detail = (
                    f"The task file lists {len(names)} test names and {matched} hold "
                    f"{selector!r}. The check cannot tell whether {expected} is right, "
                    "because the list may be partial or the selector may name a class "
                    "or a module."
                )
        findings.append(_finding(
            check=40, severity=severity, file=command.file, line=command.line,
            command=command.command,
            message=(
                f"A -k {selector!r} selector is gated on '{expected} passed'. {detail} "
                "Gate on the whole module and state module-level counts. Prefix each "
                "test name with its half, so two tasks cannot define one name twice"
            ),
        ))
    return findings


def _check41_star_import_then_private_name(context) -> list:
    """Check 41 -- a command line imports with ``from X import *`` and then
    uses a name that starts with one underscore (gate-command-semantics.md
    §10.9). A star import never binds underscore names, so the smoke raises
    NameError on a correct module. An explicit import of the name, or an
    assignment to it, clears the finding. ERROR. The check reads one command
    line, not a following line of the same block.
    """
    findings = []
    for command in context.commands:
        if command.is_placeholder:
            continue
        star = _STAR_IMPORT_RE.search(command.command)
        if not star:
            continue
        tail = command.command[star.end():]
        unbound = []
        for match in _PRIVATE_NAME_RE.finditer(tail):
            name = match.group(0)
            explicit = re.search(rf"\bimport\b[^;\n]*(?<![\w]){name}\b", command.command[:star.start()] + tail)
            assigned = re.search(rf"(?<![\w.]){name}\s*=(?!=)", command.command)
            if not explicit and not assigned and name not in unbound:
                unbound.append(name)
        if unbound:
            findings.append(_finding(
                check=41, severity=SEVERITY_ERROR, file=command.file,
                line=command.line, command=command.command,
                message=(
                    f"This command runs 'import *' and then uses {', '.join(unbound)}. "
                    "A star import never binds a name that starts with an underscore, "
                    "so the smoke raises NameError on a correct module. Import every "
                    "asserted name explicitly"
                ),
            ))
    return findings


CHECKS = [
    _check18_diff_property_gate_over_untracked_path,
    _check19_intent_to_add_before_diff_property,
    _check20_count_grep_chained_with_and,
    _check21_diff_gate_not_baseline_pinned,
    _check22_path_list_read_before_counted,
    _check23_keyword_count_coverage_denominator,
    _check24_basic_grep_escaped_plus_header_filter,
    _check25_tolerance_word_without_numeric_band,
    _check39_pytest_quiet_with_verbose,
    _check40_selector_paired_with_pass_count,
    _check41_star_import_then_private_name,
    _check78_grep_digit_escape_without_perl,
    _check83_exemption_without_count_clause,
]
