#!/usr/bin/env python3
"""Lint check for a gate path wider than the task's own rows, registered into the linter.

``lint_verification_gates`` imports ``CHECKS`` from this module and extends its
``CHECK_REGISTRY`` with it. This module imports nothing from the linter, for the
reason ``lint_gate_checks_commands`` states. The parsers come from that module, and
the Output reader and the finding builder from ``lint_gate_checks_plan``, so neither
has a second copy. Nothing here runs a command.
"""

import posixpath
import re
from fnmatch import fnmatchcase
from pathlib import Path

from lint_gate_checks_commands import (
    _diff_parts,
    _git_subcommand,
    _grep_has,
    _is_task_file,
    _norm,
    _pipelines,
    _tokens,
)
from lint_gate_checks_plan import (
    SEVERITY_UNCERTAIN,
    SEVERITY_WARNING,
    _finding,
    _lines,
    _output_paths,
)

# The expected-output line beside a command: an expectation word, a comparison, or a
# note that opens with the expected reading itself (``# empty``, ``# 4``).
_ASSERTED_RE = re.compile(
    r"\bexpect|\bMUST\b|\binvariant\b|\bHALT\b|\ball checks passed\b|\bequals?\b|\bunchanged\b|[≥≤]|[<>]=?\s*\d"
    r"|^\W*(?:empty|clean|nothing|none|no output|\d+)\b",
    re.IGNORECASE,
)
_PRINTED_RE = re.compile(
    r"\b(?:never|not)\s+(?:asserted|a\s+gate)\b|\b(?:for\s+information|information\s+only)\b", re.IGNORECASE
)

_SLOT_RE = re.compile(r"<[^<>|&;]*>|\{[^{}|&;]*\}")
_VARIABLE_RE = re.compile(r"\$(?:(\w+)|\{(\w+)(?::[^}]*)?\})")
_ASSIGNMENT_RE = re.compile(r"^([A-Za-z_]\w*)=(.*)$", re.DOTALL)
_UNRESOLVED_CHARS = frozenset("<>{}$")
_REDIRECTION_RE = re.compile(r"^(?:\d|&)?>{1,2}(.*)$")
_DRIVE_RE = re.compile(r"^/([A-Za-z])/")

_PYTHON_RE = re.compile(r"python[\d.]*(?:\.exe)?$")
_RUNNER_WORDS = frozenset({"-B", "-m", "-y", "npx", "uvx", "uv", "run"})
_LINTERS = frozenset({"ruff", "flake8", "pylint", "mypy", "black", "eslint"})
_LINTER_VALUE_OPTIONS = frozenset({
    "--config", "--config-file", "--rcfile", "-c", "--select", "--ignore", "--extend-select", "--extend-ignore",
    "--per-file-ignores", "--output-format", "--format", "--output-file", "-o", "--target-version", "--line-length",
    "--max-line-length", "--exclude", "--extend-exclude", "--cache-dir", "--stdin-filename", "--ext", "--rule",
    "--disable", "--enable",
})


def _is_asserted(command) -> bool:
    """True when the line beside the command states its expected output. A command with
    no such line, or one whose note says it is not asserted, prints a reading."""
    note = f"{command.comment} {command.annotation}".strip()
    return bool(_ASSERTED_RE.search(note)) and not _PRINTED_RE.search(note)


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
    pipelines = _pipelines(_words(command.command))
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


def _check79_gate_path_wider_than_own_rows(context) -> list:
    """Check 79 -- an asserted gate of a task file reads a folder that the task's
    ``**Output:**`` line does not name (gate-diff-baseline-pinning.md §8.6, point 1).
    Another task or another session that writes in the folder then fails or passes the
    gate. Input: the ``--`` pathspecs of ``git diff``, the pathspecs of ``git status``
    and the path arguments of a linter (``_LINTERS``), in the commands the linter
    extracts. A gate is asserted when the line beside it states an expected output. The
    same command with no such line prints a reading and is silent.

    Each path is compared from the repository root. An absolute path, a variable that the
    file assigns, a path after a root slot (``<abs>/x/``) and a path under ``git -C`` are
    resolved first. One WARNING per gate names the task, the paths and the other tasks of
    the plan that write there, in any session. A hit is a candidate, because a folder that
    the task wholly owns is a correct path. UNCERTAIN when the Output line names no path
    this check can read, and when a slot leaves no path to compare.

    It cannot see a writer outside the plan, so it reports a folder with no known writer
    too. It does not read a Success Criteria span, a ``git status`` or ``git diff`` with no
    pathspec (Check 21 and ``lint_layer_disjointness``), pathspec magic, a linter outside
    the list, or a path given to a linter option that the list of options lacks.
    """
    tree = _Tree(Path(context.plan_root))
    rows = {
        path: [tree.place(row, path.parent) for row in _output_paths(_lines(path))]
        for path in context.markdown_files() if _is_task_file(path)
    }
    by_task: dict = {}
    for command in context.commands:
        if command.path in rows:
            by_task.setdefault(command.path, []).append(command)
    findings = []
    for path, commands in by_task.items():
        names = _assignments(commands)
        for command in commands:
            if not _is_asserted(command):
                continue
            wide, unread = _wider_paths(command, names, tree, rows)
            reports = []
            if wide:
                own = "does not name that folder" if rows[path] else "names no path this check can read"
                reports.append((SEVERITY_WARNING if rows[path] else SEVERITY_UNCERTAIN, (
                    f"The gate of task {path.stem} asserts on "
                    f"{'; '.join(_named(written, writers) for written, writers in wide.items())}, and the task's "
                    f"Output line {own}. Another writer's change there fails or passes this gate. Name the files "
                    "the task reads or writes, and print the folder form with no expected output. A hit is a "
                    "candidate"
                )))
            if unread:
                reports.append((SEVERITY_UNCERTAIN, (
                    f"The gate of task {path.stem} asserts on {', '.join(map(repr, unread))}, which names no path, "
                    "so it was not compared with the task's Output line. Write the literal paths"
                )))
            findings.extend(
                _finding(check=79, severity=severity, file=command.file, line=command.line,
                         command=command.command, message=message)
                for severity, message in reports
            )
    return findings


CHECKS = [_check79_gate_path_wider_than_own_rows]
