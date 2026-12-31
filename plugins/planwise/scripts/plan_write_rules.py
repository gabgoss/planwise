#!/usr/bin/env python3
"""Refuse two tasks that write one file or take one shared thing without an order, and a shared file without a `section`.

* `shared_writes(spec, config, root, tasks, errors, notes)`: a rule in the form of `RULES` of `plan_resolve_rules.py`, which `resolve` of
  `plan_fields.py` calls behind them. It returns nothing and adds its errors to `errors`:
  - Two tasks of two sprints that `parallel_pairs` runs at the same time write one file, or take one git index, port, scratch folder or temp name.
    Each pair of tasks gives one error, which names what they share.
  - A task that creates or edits a file which another task writes too owes a `section`, also when the two have an order. An edit of a
    file inside a folder that another task writes owes one as well. A new file there owes none.

It leaves out what another rule reports: a file, a number or a read that two such sprints share by `dependencies` of `plan_order_rules.py`, and
a missing `section` of two outputs with one spelling of the path by the lint. Two sprints that `parallel_pairs` does not name run in the order of
the plan. Two sessions of one sprint may take one name. A task that has started changes nothing any more, and it owes nothing.

What it cannot see: an order that only the text of `ordering` states, the takes of a task of version 1, a take that its author has not typed yet, and an output
that lies in the scratch folder of another task.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from pathlib import Path

from plan_edges import (
    STATE,
    Out,
    Use,
    _outs,
    _shares,
    _takes,
    _whole,
    causes_of,
)
from plan_fields import _plain, version_of
from plan_moving_rules import Write
from plan_order_rules import _pairs, _rows_of

FOLDERS = ("scratch", "temp name")  # the kinds whose names are paths


def shared_writes(spec, config, root, tasks, errors, _notes):
    rows = _rows_of(tasks)
    if not rows:
        return
    pairs = _pairs(spec)
    writers = {**_old_writers(spec, rows[0][2]), **{name: _outs(up, name) for name, _where, up in rows}}
    _at_one_time(rows, pairs, writers, causes_of(spec, tasks, root, config) if pairs else {}, root, errors)
    _sections(rows, pairs, writers, root, errors)


def _old_writers(spec, up):
    """{task id: its `Out`} of the tasks of version 1, those behind the last session of version 2 included."""
    import scaffold_plan as sp
    found = {}
    for sprint in sp._rows(spec, "sprints"):
        for session in sp._rows(sprint, "sessions"):
            for task in sp._rows(session, "tasks") if version_of(spec, session) == 1 else ():
                around = {**up, "sprint": sprint, "session": session}
                name = sp._numbered_id(around, task)
                for path in sp._spec_strings(task.get("outputs")):
                    if spelled := sp.role_spellings(sp.plain_path(sp._clean_file_cell(path)), up["site"].root or Path.cwd())[-1]:
                        found.setdefault(name, []).append(Out(Write(name, sp._file_key(spelled, around), "new"), spelled, ()))
    return found


def _apart(one, two, pairs):
    """Two tasks stand in two sprints that run at the same time."""
    from plan_cover_rules import _number
    places = _number(one), _number(two)
    return all(places) and places[0][0] != places[1][0] and {places[0][0], places[1][0]} in pairs


def _shared_file(outs, others, root):
    """The path of the narrower one of two outputs that share a file, or None."""
    for mine in outs:
        for other in others:
            if _shares(Use(_whole(mine.write.key), mine.path), other, root) and _shares(Use(_whole(other.write.key), other.path), mine, root):
                return max(mine, other, key=lambda out: len(out.write.key)).path
    return None


def _shared_names(up, other):
    """The things that two tasks take, as text. A folder shares each path below it."""
    import scaffold_plan as sp
    found = []
    for (kind, key), name in _takes(up).items():
        for (their_kind, their_key), theirs in _takes(other).items():
            if kind in FOLDERS and their_kind in FOLDERS:
                mine, own = sp._file_key(key, up), sp._file_key(their_key, other)
                if sp._below(mine, own) is not None or sp._below(own, mine) is not None:
                    found.append(f"the {kind} {name}" + ("" if mine == own else f", and the other one the {their_kind} {theirs}"))
            elif (kind, key) == (their_kind, their_key) and kind != "whole tree run":
                found.append(f"the {kind} {name}")
    return list(dict.fromkeys(found))


def _at_one_time(rows, pairs, writers, causes, root, errors):
    from plan_cover_rules import _number
    known = {name: up for name, _where, up in rows}
    told = {frozenset((name, cause.task)) for name, held in causes.items() for cause in held if cause.kind in (*STATE, "before")}
    for name, where, up in rows:
        for other in dict.fromkeys((*known, *writers)) if up["pending"] else ():
            peer = known.get(other)
            if not _apart(name, other, pairs) or (peer and (not peer["pending"] or _number(other) > _number(name))):
                continue
            is_told = frozenset((name, other)) in told
            path = None if is_told else _shared_file(writers.get(name, ()), writers.get(other, ()), root)
            names = [text for text in _shared_names(up, peer) if not (is_told and text.startswith("the number "))] if peer else []
            what = [f"write {path}"] * bool(path) + [f"take {' and '.join(names)}"] * bool(names)
            if what:
                errors.append(f"{where}: {name} and {other} both {' and '.join(what)}, and the sprints of the two tasks run at the same time by `parallel_pairs`. "
                              "Take the two sprints out of `parallel_pairs`, or give each task its own file or name")


def _sections(rows, pairs, writers, root, errors):
    """The `section` that a task owes for each file that another task writes too."""
    import scaffold_plan as sp
    known, outs = {name for name, _where, _up in rows}, {}
    for name, _where, up in rows:
        for out in sp._rows(up["task"], "outputs"):
            for path in (_plain(path, up).strip() for path in (out["path"], *sp._split_paths(out))) if sp._is_text(out.get("path")) else ():
                endings = tuple(sp._spec_strings(out.get("endings"))) if sp.path_kind(path) == "folder" else ()
                outs.setdefault(name, []).append((out.get("action"), Out(Write(name, sp._file_key(path, up), "new"), path, endings)))
    for name, held in writers.items():
        if name not in known:
            outs[name] = [("edit", out) for out in held]
    for name, where, up in rows:
        for at, out in sp._located(up["task"], "outputs", where) if up["pending"] else ():
            if not sp._is_text(out.get("path")) or out.get("action") not in ("create", "edit") or sp._has(out, "section") or sp._twins(out["path"], up):
                continue
            path = _plain(out["path"], up).strip()
            key = sp._file_key(path, up)
            if sp.path_kind(path) == "folder":
                continue
            hit = next(((other, row.path) for other, held in outs.items() if other != name and not _apart(name, other, pairs) for action, row in held
                        if row.write.key == key or (out["action"] == "edit" and action in ("create", "edit") and sp._below(key, row.write.key) and _shares(Use(_whole(key), path), row, root))), None)
            if hit:
                errors.append(f"{at}: missing required key 'section' (owed when another task writes the same file). {hit[0]} writes {hit[1]} too. "
                              "Name the heading or the symbol to which this task limits its write")
