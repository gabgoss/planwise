#!/usr/bin/env python3
"""The checks of the gate linter that a session with a fields copy leaves out, and what the linter and the build say of them.

`lint_verification_gates.py` runs each check over the whole plan and gives its findings to `leave_out`. The check functions
stay as they are, so a caller can still run one of them over a text of its own. This script imports nothing from the linter
at the top, because the linter imports it.

* `LEFT_OUT` maps the number of a check to the field of a task from which the build writes, or later runs, its subject.
* `leave_out(context, findings)` returns the findings without the hits of these checks in a session folder with a fields
  copy of version 2. A hit in another file, a hit that names no file and a refusal stay. The context keeps the number of
  such sessions for `left_out_line`.
* `left_out_line(context)` returns the head line of the report, or an empty text when nothing was left out.
* `typed_folders(context)` returns the set of the session folders with a usable fields copy, and `session_counts(context)`
  the pair (sessions with one, all sessions). A session is a folder with an Orchestration file or with such a copy.
* `lint_findings(out)`, `finding_line(finding)` and `gate_dependencies(out, findings=None)` serve the lint gates of
  `plan_build.py`: the findings of one lint run, the line of a finding, and `(status, figures, details)` of that gate.
* `basic_grouping(pattern)` says whether a basic grep pattern holds a round bracket or an escaped bar that its author may
  have meant as syntax. A character in a bracket expression such as `[(]` is a literal and does not count.
* `is_brace_group(masked, at)` says whether a shell group such as `{ grep -c x a.md; }` starts at a place of a command.

What it cannot see: a broken copy counts as no copy, so its session keeps each check. A session without a copy and without an
Orchestration file is not counted as a session. A command in a free text of a typed session, which no check of the
task holds, gets no hit of Checks 3 and 24 either, and the entry `loose-command` of `plan_checks.py` reports it.
"""

import os
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from plan_files import files_below

# Four reasons stand behind the numbers. The build writes the text that the check reads: 32, 44, 54, 56 and 60. An entry of
# the list of checks calls the check on the authored text alone: 35, 42 and 43. And 3 and 24 guess from its text whether a
# pattern works, which a run of the command on `passes_on` and `fails_on` or on the tree of today shows. A check of another
# kind of guess stays, because a run can pass although its fault stands.
_COMMAND = "criteria[].checks[].command"
_READ = "steps[].reads[].path"
LEFT_OUT = {
    3: _COMMAND,
    24: _COMMAND,
    32: "outputs[].path",
    35: "criteria[].checks[].expect",
    42: "steps[].text",
    43: "outputs[].path",
    44: _READ,
    54: _READ,
    56: "steps[].covers",
    60: _READ,
}

_ORCHESTRATION = "*-Orchestration.md"


def _folded(path) -> str:
    """One spelling of a path, as the file system compares it."""
    return os.path.normcase(os.path.normpath(path))


# ---------------------------------------------------------------- the sessions and the filter

def typed_folders(context) -> set:
    """The folders of the plan that hold a usable fields copy of version 2."""
    from typed_surfaces import copy_of
    return {folder for folder in {path.parent for path in context.markdown_files()} if copy_of(context, folder) is not None}


def session_counts(context) -> tuple:
    """``(sessions with a usable fields copy, all sessions)`` of the plan. A file below ``Outputs`` or of a second plan makes no session."""
    root, typed = Path(context.plan_root), typed_folders(context)
    folders = {path.parent for path in files_below(root, _ORCHESTRATION, outputs=True) if "Outputs" not in path.relative_to(root).parts}
    return len(typed), len(folders | typed)


def leave_out(context, findings) -> list:
    """The findings without the hits of ``LEFT_OUT`` in a session with a fields copy."""
    root, typed = Path(context.plan_root), typed_folders(context)
    vars(context)["_typed_sessions"] = len(typed)
    folders = {_folded(folder) for folder in typed}

    def lies_in_one(file) -> bool:
        if not folders or not isinstance(file, str) or not file:
            return False
        path = Path(_folded(root / file.replace("\\", "/")))
        return any(str(folder) in folders for folder in path.parents)

    return [finding for finding in findings if finding["check"] not in LEFT_OUT or not lies_in_one(finding["file"])]


def left_out_line(context) -> str:
    """The head line of the report. After ``--checks`` it counts the named checks only, by ``only_checks`` of the context."""
    kept = vars(context)
    sessions, only = kept.get("_typed_sessions", 0), kept.get("only_checks")
    checks = len(LEFT_OUT if not only else [number for number in LEFT_OUT if number in only])
    return f"Left out: {checks} checks for {sessions} sessions with typed fields." if checks and sessions else ""


# ---------------------------------------------------------------- the lint gates of the build

def lint_findings(out):
    """The findings of one lint run over the built tree. The pre-edit and dependencies gates read it."""
    import contextlib
    import io

    import lint_verification_gates as lint

    with contextlib.redirect_stdout(io.StringIO()):
        return lint.lint_plan(Path(out).resolve())


def finding_line(finding):
    return f"{finding['file']}:{finding['line']}: Check {finding['check']} {finding['severity']}: {finding['message']}"


def gate_dependencies(out, *, findings=None):
    """Lint Checks 58 and 60: a task that reads another task's file and does not declare it.

    Only a Check 60 ERROR is a finding. Check 58 and the Check 60 WARNINGs advise, so they are counted and not listed. The
    build computes the dependencies of a session with a fields copy, so Check 60 is left out there. The figure `left_out`
    counts these sessions. The status is `left_out` when each session is one and nothing else was found.
    """
    import lint_verification_gates as lint

    found = [f for f in (lint_findings(out) if findings is None else findings) if f["check"] in (58, 60)]
    errors = [f for f in found if f["check"] == 60 and f["severity"] == lint.SEVERITY_ERROR]
    typed, sessions = session_counts(lint.LintContext(plan_root=Path(out).resolve(), execute=False))
    figures = f"error={len(errors)} warning={len(found) - len(errors)}" + (f" left_out={typed}" if typed else "")
    status = "finding" if errors else "left_out" if typed and typed == sessions else "ok"
    return status, figures, [finding_line(f) for f in errors]


# ---------------------------------------------------------------- a basic pattern and a group in braces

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


def _bracket_end(pattern: str, start: int) -> int:
    """The place behind the bracket expression that starts at ``start``, or -1 when nothing closes it. A backslash in one is
    a literal, a ``]`` at its front too, and a class such as ``[:space:]`` closes for itself."""
    at = start + 1
    at += pattern[at:at + 1] == "^"
    at += pattern[at:at + 1] == "]"
    while at < len(pattern):
        if pattern[at] == "]":
            return at + 1
        close = pattern.find(f"{pattern[at + 1]}]", at + 2) if re.match(r"\[[:.=]", pattern[at:at + 2]) else -1
        at = close + 2 if close >= 0 else at + 1
    return -1


def basic_grouping(pattern: str) -> bool:
    """True when a basic pattern holds ``(``, ``)`` or ``\\|`` outside its bracket expressions."""
    rest, at = "", 0
    while at < len(pattern):
        end = _bracket_end(pattern, at) if pattern[at] == "[" else -1
        step = 2 if pattern[at] == "\\" else 1
        if end < 0:
            rest += pattern[at:at + step]
        at = end if end >= 0 else at + step
    return "(" in rest or ")" in rest or "\\|" in rest


_BRACE_GROUP_RE = re.compile(r"\{\s[^{}]*(?:;|[^&]&)\s*\}")


def is_brace_group(masked: str, at: int) -> bool:
    """True when a group of commands starts at ``at``. ``masked`` is the command with its quoted text blanked, so a brace in
    quotes closes nothing. The caller still looks for a slot inside the group."""
    return bool(_BRACE_GROUP_RE.match(masked, at))
