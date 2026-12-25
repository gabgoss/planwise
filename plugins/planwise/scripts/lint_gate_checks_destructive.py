#!/usr/bin/env python3
"""Lint check for a session that works to the destructive-change requirements and plans no
adversarial review, registered into the linter.

``lint_verification_gates`` imports ``CHECKS`` from this module and extends its
``CHECK_REGISTRY`` with it. This module imports nothing from the linter, for the reason
``lint_gate_checks_commands`` states. The finding builder and the file reader come from
``lint_gate_checks_plan`` and the fence walk from ``lint_gate_checks_verify``, so neither has a
second copy. Nothing here runs a command.
"""

import re

from lint_gate_checks_commands import _is_task_file
from lint_gate_checks_layers import _outside_comments
from lint_gate_checks_plan import (
    SEVERITY_WARNING,
    _cells,
    _finding,
    _lines,
    _rel,
    _unquote,
)
from lint_gate_checks_verify import _fence_marked

_REFERENCE = "destructive-change-requirements.md"
_ULTRA_RE = re.compile(r"/code-review[ \t]+ultra\b")
_SPRINT_RE = re.compile(r"Sprint-([0-9]+)(?![0-9])")
_SESSION_RE = re.compile(r"Session-([0-9]+)(?![0-9])")
_ORCHESTRATION_SUFFIX = "-Orchestration.md"
_HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(.+)$")
_GATE_TITLE = "user-action gate"
_GATE_COLUMN = "hands the user"
# The two halves of one plan, in the order they run.
_HALVES = ("meta-", "exec-")


def _place(folder, root):
    """``(plan folders, (half, sprint, session))`` of a session folder, so two sessions of one
    plan compare by their numbers. None when no folder of its path is a ``Session-NN`` folder."""
    parts = folder.relative_to(root).parts
    sprint, sprint_at, session, session_at = 0, None, None, None
    for at, part in enumerate(parts):
        in_sprint, in_session = _SPRINT_RE.match(part), _SESSION_RE.match(part)
        if in_sprint:
            sprint, sprint_at = int(in_sprint.group(1)), at
        elif in_session:
            session, session_at = int(in_session.group(1)), at
    if session is None:
        return None
    plan = parts[:session_at if sprint_at is None else sprint_at]
    half = 0
    if plan and plan[-1].lower().startswith(_HALVES):
        half = _HALVES.index(plan[-1][:5].lower())
        # A tuple part, so the halves of one plan never meet a plain folder of the same name.
        plan = plan[:-1] + (("half of", plan[-1][5:]),)
    return plan, (half, sprint, session)


def _content(lines):
    """``(number, line)`` of each line that holds text outside a fence and an HTML comment."""
    return _outside_comments([(number, line) for number, line, fenced in _fence_marked(lines) if not fenced])


def _gate_names_review(lines):
    """True when a ``Hands the User`` cell of a ``User-Action Gate`` table names
    ``/code-review ultra``. A table inside a callout reads too."""
    level, column, last = 0, None, 0
    for number, line in _content(lines):
        if number != last + 1:  # a dropped line ends a table
            column = None
        last = number
        heading = _HEADING_RE.match(line)
        if heading:
            if level and len(heading.group(1)) <= level:
                level = 0
            if not level and heading.group(2).casefold().startswith(_GATE_TITLE):
                level = len(heading.group(1))
        row = _unquote(line)
        if not level or not row.startswith("|"):
            column = None
            continue
        cells = _cells(row)
        if column is None:  # the header row
            titles = [cell.strip("*_` ").casefold() for cell in cells]
            column = next((at for at, title in enumerate(titles) if title.startswith(_GATE_COLUMN)), -1)
        elif 0 <= column < len(cells) and _ULTRA_RE.search(cells[column]):
            return True
    return False


def _first_citation(lines):
    """``(number, line)`` of the first content line that names the reference, else None."""
    return next(((number, line) for number, line in _content(lines) if _REFERENCE in line), None)


def _sessions(context):
    """``{session folder: [first citation or None, gates the review]}`` over the task files and
    Orchestrations of the plan tree. A citation is ``(path, number, line)`` from a task file."""
    sessions = {}
    for path in context.markdown_files():
        if path.name.endswith(_ORCHESTRATION_SUFFIX):
            if _gate_names_review(_lines(path)):
                sessions.setdefault(path.parent, [None, False])[1] = True
        elif _is_task_file(path):
            session = sessions.setdefault(path.parent, [None, False])
            found = None if session[0] else _first_citation(_lines(path))
            if found:
                session[0] = (path, *found)
    return sessions


def _check94_destructive_session_without_review_task(context) -> list:
    """Check 94 -- a session cites destructive-change-requirements.md and plans no
    ``/code-review ultra`` review (that file's §10.13, Reviewer Check 144). One WARNING for each
    such session, on the first line of its task files that names the file outside a fence and a
    comment.

    The session is silent when a ``User-Action Gate`` row of its Orchestration names
    ``/code-review ultra`` under Hands the User, or when such a row of a later session of the
    same plan does, because the layer may sit in the session that owns the first live
    execution. That cell is the mark, because a task line can quote the command without planning the review. An earlier
    session's row does not count. A later session is one with a higher ``Sprint-NN`` and
    ``Session-NN`` folder number, and every ``Exec-`` session is later than every ``Meta-`` one.
    Outside a ``Session-NN`` folder only the same folder counts.

    It cannot see the layer's order, its three tasks or its price, which paths a later review
    covers, or a destructive task that cites no reference. A session that cites the file and
    adds no destructive branch is a false candidate, and so is a lint of one session or sprint
    folder whose review sits outside it.
    """
    root = context.plan_root
    sessions = _sessions(context)
    reviewed = [_place(folder, root) for folder, (_, review) in sessions.items() if review]
    findings = []
    for folder, (citation, review) in sessions.items():
        if citation is None or review:
            continue
        place = _place(folder, root)
        if place and any(other and other[0] == place[0] and other[1] > place[1] for other in reviewed):
            continue
        path, number, line = citation
        findings.append(_finding(
            check=94, severity=SEVERITY_WARNING, file=_rel(path, root), line=number, command=line.strip(),
            message=(
                "This session cites destructive-change-requirements.md, and no User-Action Gate row "
                "of it, or of a later session of the plan, names /code-review ultra under Hands the User. A "
                "task that adds or widens a delete, overwrite, migrate, prune or sweep branch needs the "
                "three tasks of references/destructive-change-requirements.md §10.13. Schedule them, or "
                "confirm that no task of this session adds or widens such a branch"
            ),
        ))
    return findings


CHECKS = [_check94_destructive_session_without_review_task]
