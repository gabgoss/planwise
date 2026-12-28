#!/usr/bin/env python3
"""Run the verification gates of a backlog item or a design file on the unedited
tree, and report each gate that cannot do its work.

A gate is a command of an item's ``## Verification`` fences or ``## Acceptance
Criteria`` spans, or a check of a design file's ``VERIFICATION`` and
``SUB_ITEMS`` lines. The plan linter's read-only executor runs it from the
project root. Four readings are reported as a WARNING:

(a) the gate reads no file, so its empty reading cannot fail;
(b) a path the gate names does not exist, and the work does not write it;
(c) an expect-zero gate reads nothing, or reads a file the work creates, and no
    control of its note runs and reads the stated value above 0;
(d) the note states a pre-edit count that the gate does not read now.

The work writes each path of the item's ``## Files Touched`` rows other than a
READ row, and each backticked path of its numbered ``## Resolution`` lines. A
design file writes the paths of its ``STEPS`` lines and ``SUB_ITEMS`` summaries.
What an open blocker writes counts too.

No gate is read from a design line that holds an arrow and no check in the
``{command}`` -> form. That is a WARNING when the line opens with a command, and
an INFO line when it tells a step in prose.

Command line: ``lint_item_gates.py --config FILE`` with one of ``--id N``,
``--design FILE`` or ``--open``. With ``--id`` or ``--design`` it prints one
``READS`` line for each gate that reads a number, which is the gate's pre-edit
value. It exits 0 with no WARNING, 1 with one, 2 when the config or the input
file cannot be read, and 3 on an internal error.
"""

import argparse
import os
import re
import sys
import traceback
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from glob import glob
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import lint_verification_gates as linter
from config_loader import load_config
from constants import OPEN_STATUSES
from frontmatter_parser import parse_frontmatter_map, split_frontmatter_block
from lint_gate_checks_ownset import (
    _asserts_empty,
    _item_gates,
    design_cells,
    design_fields,
    design_gates,
    design_unread,
    is_command_word,
)
from lint_gate_grep_tool import shell_grep_files, shell_grep_scope
from lint_gate_notes import (
    count_like_unread,
    parse_control,
    run_control,
    shell_stages,
    stated_pre_edit,
)
from markdown_parser import normalize_id
from parse_backlog import ITEM_FILE_PREFIXES, find_item_file, open_blocker_map
from scoped_rules import _table_destinations, example_lines

_NATIVE = ("Grep", "Glob")
_PROGRAM_RE = re.compile(r"(?:python[\d.]*|pytest|ruff|node)(?:\.exe)?$")
_PYTHON_RE = re.compile(r"python[\d.]*(?:\.exe)?$")
# Options whose value is no file that must exist: a module, a range or a ref, a
# file the command writes, or prose and search text by the option's name.
_NO_PATH_VALUE = frozenset({
    "-m", "--range", "--out", "--output", "-o", "--write", "--diff", "--base",
    "-k", "--reason", "--message", "--title", "--note", "--summary", "--description",
    "--decision", "--extra", "--label", "--query", "--pattern",
})
_ESCAPED_BRACE_RE = re.compile(r"\\[{}]")
_REDIRECT_RE = re.compile(r"^(?:\d*|&)(>{1,2}|<)(.*)$")
# A word that holds one of these is a pattern or an expansion, not a path.
_NOT_A_PATH_RE = re.compile(r"[|^$();{}<>]|://")
_REVISION_RANGE_RE = re.compile(r"(?<![/.])\.\.\.?(?![/.])")
_REMOTE_REF_RE = re.compile(r"^(?:origin|upstream|refs)/")
_EXTENSION_RE = re.compile(r"\.[A-Za-z][A-Za-z0-9]{0,8}$")
# A note that expects a failure names a missing path on purpose. A search exits
# 1 when nothing matches and "not found" may name the searched text, so a search
# gate takes only exit 2 or above, "no such file", or the path's own name said to
# be gone (``_names_as_gone``).
_SEARCH_FAILURE_RE = re.compile(r"(?i)\bexit(?:\s+code)?\s*:?\s*(?:[2-9]|[1-9]\d)|no such file")
_PROGRAM_FAILURE_RE = re.compile(
    r"(?i)\bexit(?:\s+code)?\s*:?\s*[1-9]|no such file|does not exist|not found"
)
_SPAN_RE = re.compile(r"`([^`\n]+)`")
_STEP_LINE_RE = re.compile(r"^\s*\d+[.)]\s")
_SUMMARY_PATH_RE = re.compile(r"\(\d+\)\s+`?([^\s`]+)`?\s+--")
_HEADING_RE = re.compile(r"^##[ \t]+(.+?)[ \t]*$")
# The first word of a design line, past a "(label)" and any backticks.
_FIRST_WORD_RE = re.compile(r"\s*(?:\([^()]*\)\s*)?`*([^\s`]*)")


# ---------------------------------------------------------------------------
# What the work writes
# ---------------------------------------------------------------------------

def _written_path(token: str, root: Path):
    """A backticked span as a path under the project root, or None for a span that
    names no file or folder."""
    token = token.strip().replace("\\", "/")
    token = re.sub(r":\d+(?:-\d+)?$", "", token).rstrip(".,;")
    if not token or any(char.isspace() for char in token) or _NOT_A_PATH_RE.search(token):
        return None
    if "/" not in token and not _EXTENSION_RE.search(token):
        return None
    prefix = root.as_posix() + "/"
    if token.lower().startswith(prefix.lower()):
        token = token[len(prefix):]
    while token.startswith("./"):
        token = token[2:]
    return token or None


def _item_writes(body: str, root: Path) -> set:
    """The paths an item's Files Touched rows and Resolution steps name, without those of a fenced example."""
    writes = {row.path for row in _table_destinations(body, root) if row.role != "READ"}
    section = ""
    lines = body.split("\n")
    quoted = example_lines(lines)
    for index, line in enumerate(lines):
        if index in quoted:
            continue
        heading = _HEADING_RE.match(line.rstrip("\r"))
        if heading:
            section = heading.group(1).casefold()
        elif section.startswith("resolution") and _STEP_LINE_RE.match(line):
            writes.update(_written_path(span, root) for span in _SPAN_RE.findall(line))
    writes.discard(None)
    return writes


def _design_writes(text: str, root: Path) -> set:
    """The paths a design file's STEPS lines and SUB_ITEMS summaries name."""
    spans = []
    for name, _, value in design_fields(text):
        if name == "STEPS":
            spans.extend(_SPAN_RE.findall(value))
        elif name == "SUB_ITEMS":
            cells = design_cells(value)
            if len(cells) > 1:
                spans.extend(_SPAN_RE.findall(cells[1]))
                spans.extend(_SUMMARY_PATH_RE.findall(cells[1]))
    writes = {_written_path(span, root) for span in spans}
    writes.discard(None)
    return writes


def _is_written(path: str, writes: set, root: Path) -> bool:
    """True when the work writes ``path``, a file under it, or a folder above it
    that a path ending in ``/`` names."""
    wanted = (_written_path(path, root) or path.replace("\\", "/")).rstrip("/")
    for write in writes:
        name = write.rstrip("/")
        if name == wanted or name.startswith(wanted + "/"):
            return True
        if write.endswith("/") and wanted.startswith(write):
            return True
        if any(char in wanted for char in "*?[") and fnmatchcase(name, wanted):
            return True
    return False


def _admits_a_write(target: Path, admits, writes: set, root: Path) -> bool:
    """True when the work writes a file under ``target`` that the gate would read."""
    target = Path(os.path.abspath(target))
    for write in writes:
        full = Path(os.path.abspath(root / write))
        if full == target:
            return True
        if target in full.parents and admits(full.relative_to(target).as_posix()):
            return True
    return False


# ---------------------------------------------------------------------------
# The paths a gate names
# ---------------------------------------------------------------------------

def _names_as_gone(path: str, note: str) -> bool:
    """True when the note says that the file or folder of ``path`` is not there."""
    name = re.escape(path.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1])
    said = rf"(?<![\w.-]){name}[`'\"]?\s+(?:is\s+)?(?:not found|(?:does not|doesn't) exist)"
    return bool(re.search(said, note, re.IGNORECASE))


def _without_redirections(argv: list) -> list:
    words, skip = [], False
    for word in argv:
        if skip:
            skip = False
            continue
        found = _REDIRECT_RE.match(word)
        if found is None:
            words.append(word)
        else:
            skip = not found.group(2)
    return words


def _path_arguments(argv: list):
    """Yield each word of a ``python``, ``pytest``, ``ruff`` or ``node`` stage
    that is shaped like a file or folder that must exist."""
    python = bool(_PYTHON_RE.match(argv[0]))
    discover = python and "unittest" in argv and "discover" in argv
    script_seen = skip = False
    for word in _without_redirections(argv)[1:]:
        if skip:
            skip = False
            continue
        if python and word == "-c" and not script_seen:
            return  # the code follows, and its arguments are its own
        # ruff's "--diff" takes no value. unittest's "-p" takes a file pattern.
        if (word in _NO_PATH_VALUE and (python or word != "--diff")) or (discover and word == "-p"):
            skip = True
            script_seen = script_seen or word == "-m"
            continue
        if word.startswith("-"):
            continue
        script_seen = True
        word = word.split("::", 1)[0]
        if _NOT_A_PATH_RE.search(word) or _REVISION_RANGE_RE.search(word) or _REMOTE_REF_RE.match(word):
            continue
        if "/" in word or "\\" in word or _EXTENSION_RE.search(word):
            yield word


def _exists(path: str, root: Path) -> bool:
    expanded = os.path.expanduser(path)
    drive = re.match(r"^/([A-Za-z])(?=/)", expanded)
    if os.name == "nt" and expanded.startswith("/"):
        if drive is None:
            return True  # a Git Bash mount point, which nothing here can follow
        expanded = drive.group(1) + ":" + expanded[2:]
    full = root / expanded
    try:
        if full.exists():
            return True
    except OSError:
        return True
    return any(char in expanded for char in "*?[") and bool(glob(str(full), recursive=True))


# ---------------------------------------------------------------------------
# One gate
# ---------------------------------------------------------------------------

@dataclass
class _Run:
    """What one report knows while it reads its gates."""

    root: Path
    writes: set
    findings: list = field(default_factory=list)
    # The caller's list for what each gate reads, or None.
    readings: list = None
    coverage: dict = field(
        default_factory=lambda: dict.fromkeys(("gates", "runnable", "ran", "refused", "placeholders"), 0)
    )

    def command_of(self, gate, text: str):
        # A control's own command may name the plugin root too.
        return linter.ExtractedCommand(
            file=gate.file, path=gate.path, line=gate.line, block=linter.BLOCK_AFTER,
            command=text.replace(linter._PLUGIN_ROOT_TOKEN, linter._PLUGIN_ROOT),
            comment=gate.comment, annotation=gate.annotation,
        )

    def execute(self, gate, text: str, base: Path):
        return linter.execute_command(self.command_of(gate, text), plan_root=base)

    def measure(self, gate, text: str, result):
        """The number a result prints, or None. A ``grep`` that failed printed none."""
        if text.split(None, 1)[:1] == ["grep"] and (result or {}).get("returncode", 0) > 1:
            return None
        command = self.command_of(gate, text)
        command.result = result
        return linter._measured_value(command)

    def add(self, gate, reading: str, severity: str, message: str):
        self.findings.append({
            "reading": reading, "severity": severity, "file": gate.file, "line": gate.line,
            "command": gate.command, "message": message,
        })


def _named_paths(gate, argv, text: str, run: _Run):
    """``(targets, missing)``: the paths a search gate reads, and each path the
    gate names that does not exist, with the note that would expect it."""
    if argv and argv[0] in _NATIVE:
        path = next((word[5:] for word in argv[1:] if word.startswith("path=")), "")
        if not path:
            return [], {}
        return [path], {} if _exists(path, run.root) else {path: _SEARCH_FAILURE_RE}
    staged = shell_stages(gate.command)
    if staged is None:
        return [], {}
    stages = [(stage, linter._static_argv(stage) or []) for stage in staged[0]]
    # After "cd" a relative path starts somewhere else.
    if any(words[:1] in (["cd"], ["pushd"]) for _, words in stages):
        return [], {}
    targets, missing = [], {}
    for stage, words in stages:
        if not words:
            continue
        if words[0] == "grep":
            executed = stage.replace(linter._PLUGIN_ROOT_TOKEN, linter._PLUGIN_ROOT)
            words = linter._static_argv(executed) or []
            scope = shell_grep_scope(words, text=executed)
            if scope:
                targets.extend(operand for operand, _ in scope[0])
            for path in shell_grep_files(words, run.root, text=executed)[1]:
                missing.setdefault(path, _SEARCH_FAILURE_RE)
        elif _PROGRAM_RE.match(words[0]):
            for word in _path_arguments(words):
                if not _exists(word, run.root):
                    missing.setdefault(word, _PROGRAM_FAILURE_RE)
    return targets, missing


def _reads_no_file(gate, argv, text: str, result, run: _Run) -> bool:
    """True when the gate reads no file, and the work creates none it would read."""
    if argv and argv[0] in _NATIVE:
        empty = linter._call_reads(argv, result, run.root)
        return empty is not None and not any(
            _admits_a_write(target, admits, run.writes, run.root)
            for target, admits, _ in empty.reads
        )
    staged = shell_stages(text)
    if staged is None:
        return False
    for stage in staged[0]:
        words = linter._static_argv(stage)
        if not words or words[0] != "grep":
            continue
        scope = shell_grep_scope(words, text=stage)
        if scope is None or shell_grep_files(words, run.root, text=stage) != (0, []):
            continue
        operands, recursive, admits = scope
        if not any(
            (named or recursive) and _admits_a_write(run.root / operand, admits, run.writes, run.root)
            for operand, named in operands
        ):
            return True
    return False


def _control_failure(gate, note: str, run: _Run):
    """Why the note's control shows nothing, or None when it shows that the gate
    can see a match."""
    control = parse_control(note)
    if control is None:
        return "it has no control"
    if control.form == "bare":
        return "its control is not runnable"
    value, reason = run_control(
        gate.command.replace(linter._PLUGIN_ROOT_TOKEN, linter._PLUGIN_ROOT), control, run.root,
        lambda text, base: run.execute(gate, text, base),
        lambda text, result: run.measure(gate, text, result),
    )
    if value is None:
        return f"its control does not run: {reason}"
    if value == 0:
        return "its control reads 0"
    if value != control.value and not (control.at_least and value > control.value):
        return f"its control reads {value}, not the stated {control.value}"
    return None


def _check_gate(gate, run: _Run) -> None:
    run.coverage["gates"] += 1
    note = f"{gate.comment} {gate.annotation}".strip()
    text = gate.command.replace(linter._PLUGIN_ROOT_TOKEN, linter._PLUGIN_ROOT)
    argv = linter._static_argv(text) or []
    first = next(iter(text.split()), "")
    # "\{" in a search pattern is a literal brace, not a template slot.
    placeholder = linter._holds_slot(_ESCAPED_BRACE_RE.sub("", text))
    runnable = not placeholder and (first in _NATIVE or first in linter.ALLOWED_EXECUTABLES)

    result = value = None
    if placeholder:
        run.coverage["placeholders"] += 1
    if runnable:
        run.coverage["runnable"] += 1
        result = run.execute(gate, text, run.root)
        if result.get("executed"):
            run.coverage["ran"] += 1
            value = run.measure(gate, text, result)
            if run.readings is not None and value is not None:
                run.readings.append(
                    {"file": gate.file, "line": gate.line, "value": value, "command": gate.command}
                )
        else:
            run.coverage["refused"] += 1

    targets, missing = ([], {}) if placeholder else _named_paths(gate, argv, text, run)
    absent = [
        path for path, expected in missing.items()
        if not expected.search(note) and not _names_as_gone(path, note)
        and not _is_written(path, run.writes, run.root)
    ]
    found = False
    if absent:
        found = True
        named = ", ".join(
            f"the absolute path {path!r}" if os.path.isabs(os.path.expanduser(path)) else repr(path)
            for path in absent
        )
        run.add(gate, "b", linter.SEVERITY_WARNING,
                f"{named} does not exist, and the work writes no such file")
    elif runnable and not missing and _reads_no_file(gate, argv, text, result, run):
        found = True
        run.add(gate, "a", linter.SEVERITY_WARNING,
                "the gate's path and glob admit no file it can read, so its empty reading cannot fail")

    created = any(
        _is_written(path, run.writes, run.root) and not _exists(path, run.root) for path in targets
    )
    marked = linter._INVARIANT_MARKER_RE.search(f"{note} {gate.above}")
    if runnable and _asserts_empty(gate) and not marked and (value == 0 or created):
        why = _control_failure(gate, note, run)
        if why:
            found = True
            reading = "its file does not exist yet" if created else "it reads nothing now"
            run.add(gate, "c", linter.SEVERITY_WARNING,
                    f"the gate expects an empty reading, {reading}, and {why}, so nothing shows "
                    "that it can fail")

    stated, _ = stated_pre_edit(note)
    if stated is not None and value is not None and stated != value:
        found = True
        run.add(gate, "d", linter.SEVERITY_WARNING,
                f"the note states {stated} before the edit, and the gate reads {value} now")

    if count_like_unread(note):
        run.add(gate, "note", "INFO", "the note seems to state a count that no spelling reads")
    if runnable and not result.get("executed") and not found and not created:
        run.add(gate, "refused", linter.SEVERITY_UNCERTAIN, result.get("reason", "the gate was not run"))


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------

def _relative(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _report(gates, root: Path, writes: set, blockers, readings) -> tuple:
    for blocker in blockers:
        writes |= _item_writes(Path(blocker).read_text(encoding="utf-8", errors="replace"), root)
    run = _Run(root, writes, readings=readings)
    for gate, _ in gates:
        _check_gate(gate, run)
    return run.findings, run.coverage


def item_gate_report(body: str, project_root, item_file, blockers=(), readings=None) -> tuple:
    """``(findings, coverage)`` of one backlog item. ``blockers`` holds the files of
    the open items that block it, directly or through another blocker. A list given
    as ``readings`` takes the number that each gate reads."""
    root, item_file = Path(project_root), Path(item_file)
    gates = _item_gates(body, item_file, _relative(item_file, root))
    return _report(gates, root, _item_writes(body, root), blockers, readings)


def design_gate_report(text: str, project_root, design_file, blockers=(), readings=None) -> tuple:
    """``(findings, coverage)`` of one design file, as ``item_gate_report`` gives."""
    root, design_file = Path(project_root), Path(design_file)
    file = _relative(design_file, root)
    findings, coverage = _report(
        design_gates(text, design_file, file), root, _design_writes(text, root), blockers, readings
    )
    return findings + [_unread_finding(file, line, value) for line, value in design_unread(text)], coverage


def _unread_finding(file: str, line: int, value: str) -> dict:
    """A line that opens with a command lost its check, which is a WARNING. A step
    told in prose holds no command to lose."""
    command = is_command_word(_FIRST_WORD_RE.match(value).group(1))
    return {
        "reading": "form", "severity": linter.SEVERITY_WARNING if command else "INFO",
        "file": file, "line": line, "command": value if len(value) <= 120 else value[:117] + "...",
        "message": "no check is read from this line; write it as `{command}` -> {expected}",
    }


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def _blocker_files(item_id: str, blocked: dict, config: dict) -> list:
    """The files of the open items that block ``item_id``, through every level."""
    seen, pending = set(), [normalize_id(item_id)]
    while pending:
        for blocker in blocked.get(pending.pop(), []):
            if blocker not in seen:
                seen.add(blocker)
                pending.append(blocker)
    files = (find_item_file(blocker, config) for blocker in sorted(seen))
    return [path for path in files if path is not None]


def _file_id(path: Path):
    """The item id an item file or a design file names itself by, or None."""
    found = re.match(r"(?:[A-Za-z]+-)?(\d+)", path.name)
    return found.group(1) if found else None


def _status(text: str) -> str:
    split = split_frontmatter_block(text)
    front = (parse_frontmatter_map(split[0]) or {}) if split else {}
    return front.get("status", "").strip().strip("'\"")


def _inputs(args, config: dict) -> list:
    """``(path, text, is_design)`` for each file the arguments name."""
    if args.design:
        path = Path(args.design)
        return [(path, path.read_text(encoding="utf-8"), True)]
    if args.id:
        path = find_item_file(args.id, config)
        if path is None:
            raise FileNotFoundError(f"no item file for id {args.id}")
        return [(path, path.read_text(encoding="utf-8"), False)]
    found = sorted(
        path for prefix in ITEM_FILE_PREFIXES for path in config["_backlog_dir"].glob(f"{prefix}-*.md")
    )
    texts = [(path, path.read_text(encoding="utf-8", errors="replace"), False) for path in found]
    return [entry for entry in texts if _status(entry[1]) in OPEN_STATUSES]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Run the verification gates of a backlog item or a design file.")
    parser.add_argument("--config", required=True, metavar="FILE", help="the project's config.yaml")
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--id", metavar="N", help="one backlog item")
    which.add_argument("--design", metavar="FILE", help="one design file")
    which.add_argument("--open", action="store_true", help="every open item of the backlog folder")
    args = parser.parse_args(argv)
    linter._use_utf8_stdio()
    try:
        config_path = Path(args.config)
        if not config_path.is_file():
            raise FileNotFoundError(f"no config file {args.config}")
        config = load_config(config_path=config_path.resolve())
        inputs = _inputs(args, config)
    except (OSError, ValueError, KeyError) as exc:
        print(f"cannot read the input: {exc}", file=sys.stderr)
        return 2

    root = Path(config["_project_root"])
    try:
        blocked = open_blocker_map(config)
        warned = False
        for path, text, is_design in inputs:
            item_id = _file_id(path)
            blockers = _blocker_files(item_id, blocked, config) if item_id else []
            report = design_gate_report if is_design else item_gate_report
            readings = None if args.open else []
            findings, coverage = report(text, root, path.resolve(), blockers, readings)
            print(
                f"item gates: checked {coverage['ran']} of {coverage['runnable']} runnable gates "
                f"({coverage['gates']} in all); {coverage['refused']} refused; "
                f"{coverage['placeholders']} placeholders; {len(findings)} findings"
                f" -- {_relative(path, root)}"
            )
            for read in readings or []:
                print(f"READS {read['file']}:{read['line']} {read['value']} [{read['command']}]")
            for found in findings:
                print(
                    f"{found['severity']} {found['file']}:{found['line']} {found['message']} "
                    f"[{found['command']}]"
                )
                warned = warned or found["severity"] == linter.SEVERITY_WARNING
    except Exception:  # noqa: BLE001 -- a broken run must exit 3, never read as clean
        traceback.print_exc()
        return 3
    return 1 if warned else 0


if __name__ == "__main__":
    sys.exit(main())
