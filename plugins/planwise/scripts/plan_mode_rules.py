#!/usr/bin/env python3
"""Compute the mode of a session and the reason for it: the rule `session modes` of `DERIVE`, and the rules `modes` and `blind_tasks` of `RULES`.

A session is DELEGATED when a trigger holds, and DIRECT otherwise. The triggers are those of `references/session-plan-requirements.md`, section
"Execution Strategy": two or more Opus tasks, a plan of the kind Meta, a task whose context load is over the limit of `lint_plan_strategy.py`, and a task that uses an
output or a value of an earlier task of the session, and not only in a check. A task with `runs_in` fires only the trigger of the Meta plan, because no runner gets it.
The context load is the estimate without its addend `work`, which is an allowance for turns.

* `session_modes` writes the mode that nobody typed, and each trigger that holds as `mode_reason`. It prices the tasks only when no other trigger holds.
* `modes` refuses a typed mode that differs from the computed one and has no `mode_reason`. A session whose tasks have all started keeps its mode,
  and no missing trigger counts while this session or an earlier one has no fields yet.
* `blind_tasks` refuses a task with both `blind_to` and `runs_in`. The words `-` and `none` in `blind_to` withhold nothing.

What it cannot see: a task that uses an earlier one only by the words of a step or by a typed `depends_on`.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import re

from plan_edges import causes_of
from plan_fields import lacks_fields
from plan_sizes import keep_sizes


def _sessions_of(tasks):
    """(the path of a session, its rows of the walk) for each session with a task of version 2."""
    found = {}
    for kind, where, up in tasks:
        if kind == "task":
            found.setdefault(id(up["session"]), (where.rpartition(".")[0], []))[1].append(up)
    return list(found.values())


def _triggers(spec, config, root, tasks, rows):
    """What makes a session DELEGATED, in words."""
    import plan_price_rules
    import scaffold_plan as sp
    from lint_plan_strategy import _OPUS_LIMIT, _TOKEN_LIMIT
    own, found = {sp._numbered_id(up, up["task"]): up for up in rows if not sp._has(up["task"], "runs_in")}, []
    opus = [name for name, up in own.items() if up["task"].get("agent") == "Opus"]
    if len(opus) >= _OPUS_LIMIT:
        found.append(f"{len(opus)} Opus tasks: {' and '.join(opus)}")
    if spec.get("meta"):
        found.append("the plan is a Meta plan")
    causes = causes_of(spec, tasks, root, config, imports=False)
    chain = next((f"output chain: {name} {cause.text} of {cause.task}" for name in own for cause in causes[name]
                  if cause.task in own and cause.kind in ("file", "fact")), None)
    found += [chain] if chain else []
    if found or not root:
        return found
    for name, up in own.items():
        addends = plan_price_rules.estimate(spec, tasks, up["task"], root, config)["addends"]
        load = sum(number for addend, number in addends.items() if addend != "work")
        if load > _TOKEN_LIMIT:
            found.append(f"the context load of {name} is about {load:,} tokens, which is more than {_TOKEN_LIMIT:,}")
    return found


def session_modes(spec, config, root, tasks, _last, _errors, _notes):
    """The mode of each session, and the triggers behind DELEGATED."""
    from scaffold_plan import _has
    keep_sizes(tasks)
    for _where, rows in _sessions_of(tasks):
        session = rows[0]["session"]
        if _has(session, "mode") and (session["mode"] != "DELEGATED" or _has(session, "mode_reason")):
            continue
        triggers = _triggers(spec, config, root, tasks, rows)
        if not _has(session, "mode"):
            session["mode"] = "DELEGATED" if triggers else "DIRECT"
        if triggers and not _has(session, "mode_reason"):
            session["mode_reason"] = "; ".join(triggers)
    if tasks:
        tasks[0][2]["measured"].pop("sizes", None)  # a later rule may still change an output


def modes(spec, config, root, tasks, errors, _notes):
    """A typed mode is the computed one, or has its reason."""
    from scaffold_plan import MODES, _has
    for where, rows in _sessions_of(tasks):
        session = rows[0]["session"]
        if session.get("mode") not in MODES or _has(session, "mode_reason") or not any(up["pending"] for up in rows):
            continue
        triggers = _triggers(spec, config, root, tasks, rows)
        computed = "DELEGATED" if triggers else "DIRECT"
        if not triggers and any(kind == "task" and lacks_fields(up) for kind, _at, up in tasks[:1 + next(k for k, row in enumerate(tasks) if row[2] is rows[-1])]):
            continue  # the missing fields can still give a trigger
        if session["mode"] != computed:
            errors.append(f"{where}: 'mode' is {session['mode']}, and the build computes {computed}, because {'; '.join(triggers) or 'no trigger holds'}. "
                          "Remove the typed mode, or give the reason for it in 'mode_reason'")


def blind_tasks(_spec, _config, _root, tasks, errors, _notes):
    """No task that must not see a result runs where the result is known."""
    from scaffold_plan import _has
    for kind, where, up in tasks:
        blind = kind == "task" and any(entry.strip(" `.").lower() not in ("", "-", "none") for entry in re.split("[,;]", str(up["task"].get("blind_to") or "")))
        if blind and up["pending"] and _has(up["task"], "runs_in"):
            errors.append(f"{where}: 'blind_to' and 'runs_in' exclude each other, because the main session knows the files that 'blind_to' withholds. "
                          "Give the task to a runner, or drop 'blind_to'")
