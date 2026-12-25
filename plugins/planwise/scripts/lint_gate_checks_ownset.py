#!/usr/bin/env python3
"""Lint checks for a gate path wider than the task's own rows and for an empty-asserted
gate with no positive control, registered into the linter.

``lint_verification_gates`` imports ``CHECKS`` from this module and extends its
``CHECK_REGISTRY`` with it. This module imports nothing from the linter when it
loads, for the reason ``lint_gate_checks_commands`` states. The backlog item reader
imports the linter's comment-line helpers when it runs. The parsers come from that module, and
the Output reader and the finding builder from ``lint_gate_checks_plan``, so neither
has a second copy. Nothing here runs a command.
"""

import posixpath
import re
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

from lint_gate_checks_commands import (
    _INLINE_CODE_RE,
    _diff_parts,
    _git_subcommand,
    _grep_has,
    _is_absence_gate,
    _is_task_file,
    _norm,
    _pipelines,
    _success_criteria_code_spans,
    _tokens,
)
from lint_gate_checks_plan import (
    SEVERITY_UNCERTAIN,
    SEVERITY_WARNING,
    _finding,
    _lines,
    _output_paths,
)

# The expected-output line beside a command: an expectation word, a comparison, a note
# that opens with the expected reading itself (``# empty``, ``# 4``), a note that says
# ``asserted``, or a ``before:`` reading paired with an ``after`` one.
_ASSERTED_RE = re.compile(
    r"\bexpect|\bMUST\b|\binvariant\b|\bHALT\b|\ball checks passed\b|\bequals?\b|\bunchanged\b|[≥≤]|[<>]=?\s*\d"
    r"|^\W*(?:empty|clean|nothing|none|no output|\d+)\b|\basserted\b|\bbefore:.*\bafter\b",
    re.IGNORECASE,
)
_PRINTED_RE = re.compile(
    r"\b(?:never|not)\s+(?:asserted|a\s+gate)\b|\b(?:for\s+information|information\s+only)\b", re.IGNORECASE
)
# A criterion line that says its reading is printed, but not one that states the reading.
_CRITERION_PRINTED_RE = re.compile(r"\bprinted\b(?!\s+(?:nothing|none|no|empty|\d))", re.IGNORECASE)
# A note that opens with an empty reading as the expected one (``# empty before and
# after``). The worded and numeric forms come from ``_is_absence_gate``.
_OPENS_EMPTY_RE = re.compile(r"^\W*(?:empty|nothing|clean|no output|no lines?|0)\b(?!-)", re.IGNORECASE)

_SLOT_RE = re.compile(r"<[^<>|&;]*>|\{[^{}|&;]*\}")
_VARIABLE_RE = re.compile(r"\$(?:(\w+)|\{(\w+)(?::[^}]*)?\})")
_ASSIGNMENT_RE = re.compile(r"^([A-Za-z_]\w*)=(.*)$", re.DOTALL)
_UNRESOLVED_CHARS = frozenset("<>{}$")
_REDIRECTION_RE = re.compile(r"^(?:\d|&)?>{1,2}(.*)$")
_DRIVE_RE = re.compile(r"^/([A-Za-z])/")

_SECTION_RE = re.compile(r"^##[ \t]+(.+?)[ \t]*$")
_FENCE_RE = re.compile(r"^[ \t]*(?:```|~~~)")

_PYTHON_RE = re.compile(r"python[\d.]*(?:\.exe)?$")
_RUNNER_WORDS = frozenset({"-B", "-m", "-y", "npx", "uvx", "uv", "run"})
_LINTERS = frozenset({"ruff", "flake8", "pylint", "mypy", "black", "eslint"})
_LINTER_VALUE_OPTIONS = frozenset({
    "--config", "--config-file", "--rcfile", "-c", "--select", "--ignore", "--extend-select", "--extend-ignore",
    "--per-file-ignores", "--output-format", "--format", "--output-file", "-o", "--target-version", "--line-length",
    "--max-line-length", "--exclude", "--extend-exclude", "--cache-dir", "--stdin-filename", "--ext", "--rule",
    "--disable", "--enable",
})


@dataclass
class _Gate:
    """A gate read outside the linter's command blocks: an inline code span of a
    criteria section, or one line of a backlog item's Verification fence."""

    command: str
    path: Path
    file: str
    line: int
    comment: str = ""
    annotation: str = ""
    # A marker line written above this command, as the linter's commands hold it.
    above: str = ""

    @property
    def executed_text(self) -> str:
        """The command itself: these gates have no variables to substitute."""
        return self.command


def _is_asserted(command) -> bool:
    """True when the line beside the command states its expected output. A command with
    no such line, or one whose note says it is not asserted, prints a reading."""
    note = f"{command.comment} {command.annotation}".strip()
    return bool(_ASSERTED_RE.search(note)) and not _PRINTED_RE.search(note)


def _criterion_is_asserted(line: str) -> bool:
    """True for a criterion line: a criterion is a pass condition, so a gate span in it
    is asserted by its position, unless the line says the reading is printed. A line
    that states what was printed (``printed nothing``) still asserts it."""
    return not (_PRINTED_RE.search(line) or _CRITERION_PRINTED_RE.search(line))


def _criterion_gates(path: Path, file: str, number: int, line: str) -> list:
    """``(gate, asserted)`` pairs of one criterion line. A span of fewer than three
    words, such as `ruff check` or `mypy`, names a tool in prose and is no gate, as in
    Check 21."""
    asserted = _criterion_is_asserted(line)
    return [
        (_Gate(span, path, file, number), asserted)
        for span in _INLINE_CODE_RE.findall(line) if len(_words(span)) >= 3
    ]


def _words(text: str) -> list:
    """Command tokens, with a ``<two word slot>`` kept inside one token."""
    return _tokens(_SLOT_RE.sub(lambda m: re.sub(r"[\s'\"]+", "_", m.group()), text)) or []


def _assignments(commands) -> dict:
    """``{name: value}`` of each literal ``NAME=value`` word in one file's commands."""
    found: dict = {}
    for command in commands:
        for word in _words(command.command):
            match = _ASSIGNMENT_RE.match(word)
            if match and not _UNRESOLVED_CHARS & set(match.group(2)):
                found.setdefault(match.group(1), match.group(2))
    return found


def _linter_paths(stage):
    """The path arguments of a linter call, ``["."]`` when it names none. None when the
    stage calls no linter."""
    at = 0
    while at < len(stage) and (stage[at] in _RUNNER_WORDS or _PYTHON_RE.match(Path(stage[at]).name)):
        at += 1
    if at == len(stage) or stage[at] not in _LINTERS or "--version" in stage:
        return None
    rest = stage[at + 1:]
    if stage[at] == "ruff":
        if not rest or rest[0] not in ("check", "format"):
            return None
        rest = rest[1:]
    paths, skip = [], False
    for word in rest:
        if skip or word.startswith("-"):
            skip = not skip and word in _LINTER_VALUE_OPTIONS
            continue
        paths.append(word)
    return paths or ["."]


def _bare_stage(stage) -> list:
    """A stage without its leading ``{`` and ``NAME=value`` words and its redirections."""
    words, skip = [], False
    for word in stage:
        redirection = None if skip else _REDIRECTION_RE.match(word)
        if skip or redirection:
            skip = bool(redirection) and not redirection.group(1)
        elif words or (word != "{" and not _ASSIGNMENT_RE.match(word)):
            words.append(word)
    return words


def _later_stages(pipelines, at: int, index: int) -> list:
    """The stages that read the output of one stage: the rest of its pipeline, and the
    stages after the ``}`` that closes its ``{ ...; ...; }`` group. ``_pipelines`` splits
    a group on ``;``, so the group is read across pipelines."""
    later = list(pipelines[at][index + 1:])
    marks = [stages[0][0] for stages in pipelines[:at + 1] if stages[0][0] in ("{", "}")]
    if marks and marks[-1] == "{":
        closing = next((stages for stages in pipelines[at + 1:] if stages[0][0] == "}"), [])
        later.extend(closing[1:])
    return later


def _stage_paths(stage, later) -> tuple:
    """``(git -C directory, paths)`` that one stage reads: the pathspecs of ``git diff``
    and ``git status``, and the path arguments of a linter. A name listing that a later
    ``grep -v`` filters is the allowed-set test of gate-diff-baseline-pinning.md §8.5,
    so it gives no path."""
    stage = _bare_stage(stage)
    repo_dir, at = _git_subcommand(stage)
    if at is None:
        return None, (_linter_paths(stage) if stage else None) or []
    if stage[at] == "diff" and "--no-index" not in stage:
        paths = _diff_parts(stage)[2]
        listing = "--name-only" in stage or "--name-status" in stage
    elif stage[at] == "status":
        paths, listing = [word for word in stage[at + 1:] if not word.startswith("-")], True
    else:
        return None, []
    if listing and any(s[0] in ("grep", "egrep") and _grep_has(s, "v", "--invert-match") for s in later):
        return None, []
    return repo_dir, [path for path in paths if not path.startswith(":")]


def _holds(folder: str, path: str, floating: bool = False) -> bool:
    """True when ``path`` lies under ``folder``. ``floating`` marks a folder whose root is
    unknown, so it may start at any component of ``path``."""
    if "*" in folder:
        return fnmatchcase(path, f"*/{folder}" if floating else folder)
    return folder == "." or path.startswith(f"{folder}/") or (floating and f"/{folder}/" in f"/{path}")


def _owns(row: str, path: str, floating: bool) -> bool:
    """True when an own row names the gate path itself or a folder above it."""
    if "*" in path:
        path = path.split("*", 1)[0].rpartition("/")[0]
    return path == row or path.startswith(f"{row}/") or (floating and f"/{row}".endswith(f"/{path}"))


class _Tree:
    """Writes the paths of one plan from the root of the repository that holds it."""

    def __init__(self, plan_root: Path):
        above = [plan_root.resolve(), *plan_root.resolve().parents]
        self.roots = [base for base in above if (base / ".git").exists()] or above[:1]

    def place(self, path: str, folder: Path) -> str:
        """``path`` from the repository root. A session-relative path (``Outputs/`` or
        ``../``) is joined to ``folder``. An absolute path loses the nearest repository
        root above the plan that holds it, and stays absolute when none does."""
        path = _norm(path)
        if path.startswith(("Outputs/", "../")):
            path = (folder.resolve() / path).as_posix()
        path = posixpath.normpath(_DRIVE_RE.sub(lambda m: f"{m.group(1).upper()}:/", path))
        if Path(path).is_absolute():
            for root in self.roots:
                head = root.as_posix()
                if f"{path}/".casefold().startswith(f"{head}/".casefold()):
                    return path[len(head) + 1:] or "."
        return path

    def is_folder(self, path: str, written: str, rows) -> bool:
        """True for a path that can hold more than one file: ``.``, a glob, a path written
        with a closing slash, a folder on disk or above a row of the plan, and a path with
        no extension that does not exist."""
        if path == "." or "*" in path or written.endswith(("/", "\\")):
            return True
        target = self.roots[0] / path
        if target.exists():
            return target.is_dir()
        return any(_holds(path, row) for row in rows) or "." not in path.rsplit("/", 1)[-1]

    def resolve(self, written: str, repo_dir, names: dict, folder: Path) -> tuple:
        """``(forms, floating)`` of a gate path, with no form when a slot leaves no path to
        compare. A variable that the same file assigns is replaced. A leading slot names a
        root that the plan does not state, so it is dropped and the rest is floating. A path
        under a literal ``git -C`` directory has two forms, joined and as written, because an
        Output line may be written from either root."""
        def fill(text: str) -> str:
            return _VARIABLE_RE.sub(lambda m: names.get(m.group(1) or m.group(2), m.group()), text)

        path, base = _norm(fill(written)), fill(repo_dir or ".")
        floating = base.startswith("..") or bool(_UNRESOLVED_CHARS & set(base))
        head, _, tail = path.partition("/")
        if _UNRESOLVED_CHARS & set(head):
            path, floating = tail, True
        if not path.strip("/") or _UNRESOLVED_CHARS & set(path):
            return [], floating
        as_written = self.place(path, folder)
        if floating or base in (".", "./") or Path(path).is_absolute():
            return [as_written], floating
        joined = self.place(f"{base}/{path}", folder)
        return ([joined] if as_written == "." else [joined, as_written]), False


def _wider_paths(command, names: dict, tree: _Tree, rows: dict) -> tuple:
    """``({path: other tasks that write under it}, [path that was not compared])`` of one
    gate. ``rows`` maps each task file to its placed Output paths."""
    every = [row for owned in rows.values() for row in owned]
    wide: dict = {}
    unread: list = []
    pipelines = _pipelines(_words(command.executed_text))
    for at, stages in enumerate(pipelines):
        for index, stage in enumerate(stages):
            repo_dir, paths = _stage_paths(stage, _later_stages(pipelines, at, index))
            for written in paths:
                forms, floating = tree.resolve(written, repo_dir, names, command.path.parent)
                if not forms:
                    if "." not in written.rsplit("/", 1)[-1]:
                        unread.append(written)
                    continue
                if not tree.is_folder(forms[0], written, every):
                    continue
                if any(_owns(row, form, floating) for row in rows[command.path] for form in forms):
                    continue
                wide[written] = sorted(
                    task.stem for task, owned in rows.items()
                    if task != command.path and any(_holds(form, row, floating) for row in owned for form in forms)
                )
    return wide, list(dict.fromkeys(unread))


def _named(written: str, writers: list) -> str:
    if not writers:
        return repr(written)
    more = f" and {len(writers) - 3} more" if len(writers) > 3 else ""
    return f"{written!r} (also written by {', '.join(writers[:3])}{more})"


def _gate_findings(gates, path: Path, noun: str, own_set: str, tree: _Tree, rows: dict) -> list:
    """The findings of one task's or one item's gates. ``gates`` holds ``(gate, asserted)``
    pairs, where None means the gate's own note decides. ``rows`` maps ``path`` and every
    other writer to its placed own rows. ``noun`` is ``task`` or ``item`` and ``own_set``
    names where its own rows come from."""
    names = _assignments(gate for gate, _ in gates)
    findings = []
    for gate, asserted in gates:
        if not (_is_asserted(gate) if asserted is None else asserted):
            continue
        wide, unread = _wider_paths(gate, names, tree, rows)
        reports = []
        if wide:
            own = "does not name that folder" if rows[path] else "names no path this check can read"
            reports.append((SEVERITY_WARNING if rows[path] else SEVERITY_UNCERTAIN, (
                f"The gate of {noun} {path.stem} asserts on "
                f"{'; '.join(_named(written, writers) for written, writers in wide.items())}, and the {noun}'s "
                f"{own_set} {own}. Another writer's change there fails or passes this gate. Name the files "
                f"the {noun} reads or writes, and print the folder form with no expected output. A hit is a "
                "candidate"
            )))
        if unread:
            reports.append((SEVERITY_UNCERTAIN, (
                f"The gate of {noun} {path.stem} asserts on {', '.join(map(repr, unread))}, which names no path, "
                f"so it was not compared with the {noun}'s {own_set}. Write the literal paths"
            )))
        findings.extend(
            _finding(check=79, severity=severity, file=gate.file, line=gate.line,
                     command=gate.command, message=message)
            for severity, message in reports
        )
    return findings


def _check79_gate_path_wider_than_own_rows(context) -> list:
    """Check 79 -- an asserted gate of a task file reads a folder that the task's
    ``**Output:**`` line does not name (gate-diff-baseline-pinning.md §8.6, point 1).
    Another task or another session that writes in the folder then fails or passes the
    gate. Input: the ``--`` pathspecs of ``git diff``, the pathspecs of ``git status``
    and the path arguments of a linter (``_LINTERS``), in the commands the linter
    extracts and in each inline code span of a task's Success Criteria section. A command
    is asserted when the line beside it states an expected output, which includes a note
    that says ``asserted`` or pairs ``before:`` with ``after``. The same command with no
    such line prints a reading and is silent. A Success Criteria span is asserted by its
    position, because a criterion is a pass condition, unless its line says the reading
    is printed (``_criterion_is_asserted``). A span of fewer than three words names a
    tool in prose and is skipped, as Check 21 skips it.

    Each path is compared from the repository root. An absolute path, a variable that the
    file assigns, a path after a root slot (``<abs>/x/``) and a path under ``git -C`` are
    resolved first. One WARNING per gate names the task, the paths and the other tasks of
    the plan that write there, in any session. A hit is a candidate, because a folder that
    the task wholly owns is a correct path. UNCERTAIN when the Output line names no path
    this check can read, and when a slot leaves no path to compare.

    It cannot see a writer outside the plan, so it reports a folder with no known writer
    too. It does not read a ``git status`` or ``git diff`` with no pathspec (Check 21 and
    ``lint_layer_disjointness``), pathspec magic, a linter outside the list, or a path
    given to a linter option that the list of options lacks. ``item_findings`` runs the
    same comparison over a backlog item body.
    """
    tree = _Tree(Path(context.plan_root))
    rows = {
        path: [tree.place(row, path.parent) for row in _output_paths(_lines(path))]
        for path in context.markdown_files() if _is_task_file(path)
    }
    by_task: dict = {}
    for command in context.commands:
        if command.path in rows:
            by_task.setdefault(command.path, []).append((command, None))
    seen = set()
    for path, rel, number, line, _ in _success_criteria_code_spans(context):
        if path in rows and (path, number) not in seen:
            seen.add((path, number))
            by_task.setdefault(path, []).extend(_criterion_gates(path, rel, number, line))
    findings = []
    for path, gates in by_task.items():
        findings.extend(_gate_findings(gates, path, "task", "Output line", tree, rows))
    return findings


def _asserts_empty(command) -> bool:
    """True when the note beside the command expects an empty reading: the linter's
    absence rule (``expect empty``, ``MUST print nothing``, ``expect 0``), or a note
    that opens with the empty reading. A ``pre-edit:`` or ``before:`` reading is not
    the expectation, and a negated word (``non-empty``) is not empty."""
    note = f"{command.comment} {command.annotation}".strip()
    return _is_asserted(command) and (_is_absence_gate(note) or bool(_OPENS_EMPTY_RE.match(note)))


def _git_pathspecs(text: str) -> list:
    """``[(git -C directory, frozenset(paths))]`` of each ``git diff`` (not ``--no-index``)
    and ``git status`` stage of one command that names a pathspec. The paths are the
    written tokens, as ``_stage_paths`` reads them, so an allowed-set listing gives none."""
    found = []
    pipelines = _pipelines(_words(text))
    for at, stages in enumerate(pipelines):
        for index, stage in enumerate(stages):
            bare = _bare_stage(stage)
            sub = _git_subcommand(bare)[1]
            if sub is None or bare[sub] not in ("diff", "status"):
                continue
            repo_dir, paths = _stage_paths(stage, _later_stages(pipelines, at, index))
            if paths:
                found.append((repo_dir or ".", frozenset(paths)))
    return found


def _control_findings(commands, noun: str) -> list:
    """Check 80 over the commands of one task file or one backlog item: one WARNING per
    gate with an empty-asserted pathspec that no other command of the same file covers.
    A control is a ``git diff`` or ``git status`` under the same ``-C`` directory whose
    pathspec holds every gate path and at least one more, and whose own note does not
    assert an empty reading."""
    specs = [(command, _git_pathspecs(command.executed_text)) for command in commands]
    controls = [spec for command, found in specs if not _asserts_empty(command) for spec in found]
    findings = []
    for command, found in specs:
        if not found or not _asserts_empty(command):
            continue
        uncovered = [
            paths for repo_dir, paths in found
            if not any(other_dir == repo_dir and other > paths for other_dir, other in controls)
        ]
        if not uncovered:
            continue
        named = ", ".join(repr(path) for paths in uncovered for path in sorted(paths))
        findings.append(_finding(
            check=80, severity=SEVERITY_WARNING, file=command.file, line=command.line, command=command.command,
            message=(
                f"The gate of {noun} {command.path.stem} asserts an empty reading on {named}, and no command of "
                f"the {noun} names those paths plus one known-dirty path. An empty reading can also mean a wrong "
                "path. Add `git status --porcelain -- <the gate's paths> <a known-dirty path>` beside it as a "
                "control. A hit is a candidate"
            ),
        ))
    return findings


def _check80_empty_gate_without_positive_control(context) -> list:
    """Check 80 -- a task-file command asserts an empty ``git diff`` or ``git status``
    reading over a pathspec, and no other command of the same task file runs over the
    gate's paths plus one known-dirty path (gate-positive-and-mutation-controls.md §1).
    An empty reading over a mistyped or wrong path looks the same as a clean one, and
    only a control in the same command shape that prints the known-dirty path tells the
    two apart.

    Input: the commands the linter extracts from each task file. A gate is a command
    whose note expects an empty reading (``_asserts_empty``).
    A control is a ``git diff`` or ``git status`` stage of any command in the same task
    file, under the same ``-C`` directory as written, whose pathspec holds every gate
    path and at least one more, and whose own note does not assert an empty reading.
    Paths are compared as written tokens. One WARNING per gate names the task and the
    paths with no control. A hit is a candidate, because a control may take another
    shape.

    It cannot see a control in another file, a control of another shape (a planted
    edit, a ``git diff --stat`` over a scratch copy), a path spelled two ways, a gate
    with no pathspec (Check 21 owns it), an allowed-set listing that ``_stage_paths``
    drops, or a Success Criteria span. The linter's extractor reads each line of a task
    file's fence as one command, so a control continued with a trailing ``\\`` is cut at
    the backslash and the gate it covers is reported. A note is read on the line under
    its command, so a note written above it belongs to the command before, except an
    ``invariant:`` marker line.
    ``item_findings`` runs the same comparison over a backlog item body, where a
    ``\\``-continued line is joined first.
    """
    by_task: dict = {}
    for command in context.commands:
        if _is_task_file(command.path):
            by_task.setdefault(command.path, []).append(command)
    findings = []
    for commands in by_task.values():
        findings.extend(_control_findings(commands, "task"))
    return findings


def _comment_split(line: str) -> tuple:
    """``(command, comment)`` of one fence line. The comment starts at a ``#`` that
    follows whitespace outside quotes."""
    quote = None
    for at, char in enumerate(line):
        if quote:
            quote = None if char == quote else quote
        elif char in "'\"":
            quote = char
        elif char == "#" and at and line[at - 1].isspace():
            return line[:at].rstrip(), line[at:].strip()
    return line.rstrip(), ""


# A tag that names the tool of a gate line, as ``(native Grep)``. It is no argument.
_NATIVE_TAG_RE = re.compile(r"\s*\((native(?: (?:Grep|Glob))?)\)\s*$")
_BACKTICKED_RE = re.compile(r"(`+)(.+?)\1$")
# The same tag written between the tool's name and its first parameter.
_LEADING_TAG_RE = re.compile(r"^(Grep|Glob)\s+\((native(?: (?:Grep|Glob))?)\)(?=\s)")


def _arrow_split(text: str) -> tuple:
    """``(command, expected)`` at the first `` -> `` or `` → `` outside quotes,
    else ``(text, None)``."""
    quote = None
    for at, char in enumerate(text):
        if quote:
            quote = None if char == quote else quote
        elif char in "'\"":
            quote = char
        else:
            for arrow in (" -> ", " \u2192 "):
                if text.startswith(arrow, at):
                    return text[:at].rstrip(), text[at + len(arrow):].strip()
    return text, None


def _expectation(expected: str) -> str:
    """The text after an arrow, worded as the note an expectation reader reads."""
    if not expected:
        return ""
    return expected if expected.casefold().startswith("expect") else f"expect: {expected}"


def _untagged(command: str) -> tuple:
    """``(command, tags)``: the command without the backticks around it and without
    its native-tool tag, written before the first parameter or at the end."""
    tag = _NATIVE_TAG_RE.search(command)
    if tag:
        command = command[:tag.start()]
    backticked = _BACKTICKED_RE.match(command.strip())
    if backticked:
        command = backticked.group(2).strip()
    leading = _LEADING_TAG_RE.match(command)
    if leading:
        command = leading.group(1) + command[leading.end():]
    return command, [f"({found.group(group)})" for found, group in ((leading, 2), (tag, 1)) if found]


def _gate_line(line: str) -> tuple:
    """``(command, note)`` of one Verification fence line: ``{command} # {note}``
    or ``{command} -> {expected}``, where the command may stand in backticks and
    carry a native-tool tag."""
    command, comment = _comment_split(line)
    command, expected = _arrow_split(command)
    command, tags = _untagged(command)
    note = " ".join(part for part in (_expectation(expected or ""), comment, *tags) if part)
    return command, note if not note or note.startswith("#") else f"# {note}"


# The fields of a design file's block, and a check written inside one.
_DESIGN_FIELD_RE = re.compile(r"^([A-Z_]{4,}):\s*(.*)$")
_TICKS_RE = re.compile(r"`+")
# What makes a span a check: an arrow after it, with any remark in parentheses
# between the two.
_CHECK_ARROW_RE = re.compile(r"\s*((?:\([^()`]*\)\s*)*)(?:->|→)\s*")
# A "(criterion 2)" label before a design line's check.
_CHECK_LABEL_RE = re.compile(r"^(?:\([^()]*\)\s*)+")
_PROGRAM_NAME_RE = re.compile(r"(?:python[\d.]*|pytest|ruff|node)(?:\.exe)?$")


def is_command_word(word: str) -> bool:
    """True when ``word`` opens a command: a native tool, a program the plan
    linter runs, or ``python``, ``pytest``, ``ruff`` or ``node``."""
    # The linter imports this module, so its names are imported at call time.
    from lint_verification_gates import ALLOWED_EXECUTABLES

    return word in ("Grep", "Glob") or word in ALLOWED_EXECUTABLES or bool(_PROGRAM_NAME_RE.match(word))


def design_fields(text: str):
    """Yield ``(field, line number, value)`` for each line of a design file's
    block. A line that names no field continues the field above it, and a fence
    or a heading ends it."""
    field = None
    for number, raw in enumerate(text.split("\n"), start=1):
        line = raw.rstrip("\r")
        found = _DESIGN_FIELD_RE.match(line)
        if found:
            field, line = found.group(1), found.group(2)
        elif _FENCE_RE.match(line) or line.startswith("#"):
            field = None
        if field and line.strip():
            yield field, number, line.strip()


def design_cells(value: str) -> list:
    """The cells of a ``SUB_ITEMS`` line, split at each ``|`` outside backticks."""
    cells, start, quoted = [], 0, False
    for at, char in enumerate(value):
        if char == "`":
            quoted = not quoted
        elif char == "|" and not quoted:
            cells.append(value[start:at])
            start = at + 1
    return [cell.strip() for cell in [*cells, value[start:]]]


def _design_lines(text: str):
    """Yield ``(line number, field, value)`` for each line of a design file that may hold
    checks: a ``VERIFICATION`` line that is no ``user-run`` step, and the criteria
    cell of a ``SUB_ITEMS`` line."""
    for field, number, value in design_fields(text):
        if field == "SUB_ITEMS":
            cells = design_cells(value)
            yield number, field, cells[-2] if len(cells) > 1 else ""
        elif field == "VERIFICATION" and not value.startswith("user-run"):
            yield number, field, value


def _closing_run(value: str, start: int, length: int):
    """``(start, end)`` of the backtick run that closes the span opened before
    ``start``, or None. A run inside a quoted argument closes no span, as in
    ``grep 'a`b'``. With no other run to close it, the first run does."""
    runs = {run.start(): run.end() for run in _TICKS_RE.finditer(value, start) if len(run.group()) == length}
    quote = None
    for at in range(start, len(value)):
        if quote:
            quote = None if value[at] == quote else quote
        # A quote opens an argument. An apostrophe inside a word opens none.
        elif value[at] in "'\"" and (at == start or value[at - 1] in " \t=("):
            quote = value[at]
        elif at in runs:
            return at, runs[at]
    return next(iter(runs.items()), None)


def _code_spans(value: str):
    """Yield ``(start, end, content)`` of each code span of ``value``: a run of
    backticks closed by a run of the same length."""
    opening = _TICKS_RE.search(value)
    while opening:
        closing = _closing_run(value, opening.end(), len(opening.group()))
        end = opening.end()
        if closing:
            yield opening.start(), closing[1], value[opening.end():closing[0]]
            end = closing[1]
        opening = _TICKS_RE.search(value, end)


def _design_checks(value: str) -> list:
    """``(start, command, arrow)`` of each check written in ``value``. A span of
    one word that names a file or folder is no command."""
    checks = []
    for start, end, content in _code_spans(value):
        arrow = _CHECK_ARROW_RE.match(value, end)
        command = content.strip()
        path = len(command.split()) == 1 and ("/" in command or "." in command)
        if arrow and command and not path:
            checks.append((start, command, arrow))
    return checks


def _bare_check(value: str):
    """``(command, note)`` of a ``VERIFICATION`` line that writes its command with
    no backticks, then an arrow and the expected output. None otherwise."""
    value = _CHECK_LABEL_RE.sub("", value)
    if not is_command_word(next(iter(value.split()), "")):
        return None
    return _gate_line(value) if _arrow_split(_comment_split(value)[0])[1] is not None else None


def _line_checks(field: str, value: str) -> list:
    """``(command, note)`` of each check of one design line."""
    checks = _design_checks(value)
    if not checks:
        bare = _bare_check(value) if field == "VERIFICATION" else None
        return [bare] if bare else []
    found = []
    for (_, written, arrow), following in zip(checks, [*checks[1:], None]):
        expected = value[arrow.end():following[0] if following else len(value)]
        expected = expected.split("user-run")[0].strip().rstrip(";").strip()
        command, tags = _untagged(written)
        parts = (_expectation(expected), arrow.group(1).strip(), *tags)
        note = " ".join(part for part in parts if part)
        found.append((command, f"# {note}" if note else ""))
    return found


def design_gates(text: str, design_file: Path, file: str) -> list:
    """``(gate, None)`` pairs of a design file, as ``_item_gates`` gives them: each
    `` `{command}` -> {expected} `` of its ``VERIFICATION`` lines and of the
    criteria cell of each ``SUB_ITEMS`` line. A ``VERIFICATION`` line with no
    backticks is read when it opens with a command. A ``user-run`` step has none."""
    return [
        (_Gate(command, design_file, file, number, note), None)
        for number, field, value in _design_lines(text)
        for command, note in _line_checks(field, value)
    ]


def design_unread(text: str) -> list:
    """``(line number, value)`` of each line that holds an arrow and from which no
    check is read, so ``design_gates`` would drop it with no report."""
    return [
        (number, value) for number, field, value in _design_lines(text)
        if ("->" in value or "\u2192" in value) and "user-run" not in value and not _line_checks(field, value)
    ]


def _item_gates(body: str, item_file: Path, file: str) -> list:
    """``(gate, asserted)`` pairs of a backlog item body: each command of its
    ``## Verification`` fences, with its trailing comment or arrow (``_gate_line``) and
    the ``#`` line under it as the note, and each inline code span of its
    ``## Acceptance Criteria`` section,
    asserted by position. A criterion line containing WRONG is skipped.

    A command line that ends in ``\\`` continues on the next line: the lines are joined
    into one command that keeps the first line's number. A comment line of a fence goes
    to the command the linter's task-file reader gives it, so a note written above its
    command is attached to the command before it, except an ``invariant:`` marker."""
    # The linter imports this module, so its helpers are imported at call time.
    from lint_verification_gates import _attach_comment, _close_held, _take_held

    gates: list = []
    section, fence, previous = "", False, None
    held, held_at = "", 0
    marker = ""
    for number, raw in enumerate(body.split("\n"), start=1):
        line = raw.rstrip("\r")
        if held and not _FENCE_RE.match(line):
            line, number, held = f"{held} {line.strip()}", held_at, ""
        elif held:
            gates.append((_Gate(held, item_file, file, held_at), None))
            held = ""
        continued = line.rstrip().endswith("\\") and not line.lstrip().startswith("#")
        if fence and section.startswith("verification") and continued:
            held, held_at = line.rstrip()[:-1].rstrip(), number
            continue
        if _FENCE_RE.match(line):
            marker = _close_held(previous, marker)
            fence, previous = not fence, None
            continue
        heading = None if fence else _SECTION_RE.match(line)
        if heading:
            section, previous = heading.group(1).casefold(), None
            continue
        if section.startswith("verification"):
            stripped = line.strip()
            if fence and stripped.startswith(("->", "\u2192")):
                # An expected output written under its command.
                expected = stripped.removeprefix("->").removeprefix("\u2192").strip()
                marker = _attach_comment(previous, f"# {_expectation(expected)}", marker)
            elif fence and stripped.startswith("#"):
                marker = _attach_comment(previous, stripped, marker)
            elif fence and stripped:
                command, comment = _gate_line(stripped)
                previous = _Gate(command, item_file, file, number, comment)
                marker = _take_held(previous, marker)
                gates.append((previous, None))
            elif not fence:
                previous = None
        elif section.startswith("acceptance criteria") and "WRONG" not in line:
            gates.extend(_criterion_gates(item_file, file, number, line))
    return gates


def item_findings(body: str, rows, project_root, item_file) -> list:
    """Checks 79 and 80 over a backlog item body. Check 79: an asserted gate that reads a
    folder the item's ``## Files Touched`` table does not name. ``rows`` holds the
    table's paths from the project root, every role included, because a gate's pathspec
    is built from the read set as well as the write set. The gates come from the item's
    ``## Verification`` fences and its ``## Acceptance Criteria`` spans
    (``_item_gates``). No other writer is listed: a scan of every open item would cost a
    full backlog read on each call. Check 80: an empty-asserted ``git diff`` or
    ``git status`` line of the Verification fences with no positive control among them
    (``_control_findings``)."""
    root, item_file = Path(project_root), Path(item_file)
    tree = _Tree(root)
    try:
        file = item_file.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        file = item_file.name
    own = {item_file: [tree.place(row, item_file.parent) for row in rows]}
    gates = _item_gates(body, item_file, file)
    return (
        _gate_findings(gates, item_file, "item", "Files Touched table", tree, own)
        + _control_findings([gate for gate, asserted in gates if asserted is None], "item")
    )


CHECKS = [_check79_gate_path_wider_than_own_rows, _check80_empty_gate_without_positive_control]
