"""The tables of the Master Plan and the Sprint Plan that say who does what: sprints without a task, sprint pairs, modes, agents and session details.

`scaffold_render.py` puts each list of this module into the list of its document. This module imports nothing from `scaffold_render`.

* `deferred_rows(env)` gives one row for each sprint without a session and each session without a task, with the reason and the condition of the items of
  the kind `deferral` that name it in `owed_to`. It gives [] for a plan of version 1. `render_blocks.py` keeps `## Deferred Authoring` only when it has a row,
  and `m_deferred` prints the rows into the pair `deferral`.
* `condition_of(item, plan, root)` gives the text of `owed_when`: the command with its expected result, or the typed words. It is "" without one.
* `m_pairs` writes the pair `pairs`, one row for each pair of sprints that `parallel_pairs` names or that writes one file. The files follow the rules of
  `render_shared.py`, so a folder meets the files in it. The order of two tasks comes from `env.edges`, and that of two other sprints from their numbers.
* `m_strategy` writes the pair `strategy`, one line for each session with its mode and its agents.
* `s_details` writes the pairs `objective` and `key_requirements` of one session. The requirements are the items that its tasks cover.

Each handler returns None for a document of version 1, and `s_details` also for a session of version 1.

What it cannot see: a file that a sprint writes in a session which has no task yet. The row of such a parallel pair stays open.
"""

import os
import sys
from collections import Counter
from itertools import combinations
from pathlib import Path

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from render_criteria import _covers_by_item, _written
from render_rows import H, field_sub, item_part, item_text, session_id
from render_shared import _meet, writes_of
from render_tables import _id_order, _owed, code, filled_pair

# ---------------------------------------------------------------- sprints and sessions without a task

def condition_of(item, plan, root=None):
    """When the receiver of an owed item does the work, or "" without `owed_when`."""
    return _owed({**item, "owed_to": "x"}, plan, root).removeprefix("owed to x").removeprefix(", when: ")


def deferred_rows(env):
    """The rows of `## Deferred Authoring`, each with the lowered names of its columns."""
    from scaffold_plan import _is_text, _rows
    plan = getattr(env, "typed_plan", None)
    if getattr(env, "version", 1) == 1 or plan is None:
        return []
    empty = []
    for sprint in env.spec["sprints"]:
        number = f"{sprint['number']:02d}"
        if not sprint["sessions"]:
            empty.append((f"S{number}", f"Sprint-{number} ({sprint['name']})"))
        empty += [(f"S{number}-{session['number']:02d}", f"Sprint-{number} Session-{session['number']:02d}") for session in sprint["sessions"] if not session["tasks"]]
    rows, abbrev = [], plan.get("abbrev")
    for name, told in empty:
        spellings = {name, f"{abbrev}-{name}", f"{abbrev}-META-{name}"}
        items = sorted((item for item in _rows(plan, "items") if item.get("kind") == "deferral" and _is_text(item.get("owed_to")) and item["owed_to"].strip() in spellings), key=_id_order)
        texts = [[item_part(item, "reason", plan, env.project_root) for item in items], [condition_of(item, plan, env.project_root) for item in items]]
        reason, condition = ("; ".join(dict.fromkeys(filter(None, found))) or "-" for found in texts)
        rows.append({"sprint / session": told, "not authored because": reason, "unblocked when": condition})
    return rows


def m_deferred(lines, i, env):
    """One row for each sprint or session that has no task yet."""
    rows = deferred_rows(env)
    return filled_pair("Deferred Authoring", lines, i, env, rows) if rows else None


# ---------------------------------------------------------------- the pairs of sprints

def _writers(env):
    """{sprint number: [(Written, the names around the task)]} over the whole plan."""
    from plan_conditions import _all_tasks
    from scaffold_plan import _found_config
    root, found = Path(os.path.abspath(env.project_root)), {}
    config = env.config if isinstance(env.config, dict) else _found_config(root)
    for up in _all_tasks(env.typed_plan, root, config):
        found.setdefault(up["sprint"]["number"], []).extend((written, up) for written in writes_of(up))
    return found


def _shared_files(early, late):
    """{file: (its path, the tasks of the first sprint, the tasks of the second one)} for the writes of two sprints."""
    from scaffold_plan import _file_key, _numbered_id
    files = {}
    for one, up in early:
        for other, around in late:
            if path := _meet(one, other):
                _path, first, second = files.setdefault(_file_key(path, up), (path, {}, {}))
                first[_numbered_id(up, up["task"])] = second[_numbered_id(around, around["task"])] = None
    return files


def _short(name):
    return name[name.rindex("-S") + 1:]


def _edges_of(env, first, second, back=True):
    """(the edges between the tasks of two sprints that write one file, whether each two of them have an order). `back` also takes an edge from the second sprint."""
    def needs(late, early):
        return any(edge["task"] == early for edge in env.edges.get(late, ()))

    found, whole = [], True
    for one in first:
        for other in second:
            order = (one, other) if needs(other, one) else (other, one) if back and needs(one, other) else None
            found += [code(f"{_short(order[0])} → {_short(order[1])}")] if order else []
            whole = whole and order is not None
    return found, whole


def _per_file(files, edges):
    """The edges of each file, with its path in front when there are several files."""
    told = [(path, ", ".join(edges[key][0])) for key, (path, _first, _second) in files.items() if edges[key][0]]
    return "; ".join(f"{code(path)}: {text}" if len(files) > 1 else text for path, text in told)


def _parallel(env, files, early, late):
    """(the intersection, the verdict) of two sprints that run at the same time."""
    if files:
        edges = {key: _edges_of(env, first, second) for key, (_path, first, second) in files.items()}
        if loose := [code(path) for key, (path, _first, _second) in files.items() if not edges[key][1]]:
            return None, f"❌ NOT disjoint — MUST NOT run concurrently (shared file{'s' if len(loose) > 1 else ''}: {', '.join(loose)})"
        return None, f"⚠ NOT disjoint — qualified per-file: {_per_file(files, edges)}"
    if waiting := [f"Sprint-{sprint['number']:02d}" for sprint in (early, late) if not sprint["sessions"] or not all(session["tasks"] for session in sprint["sessions"])]:
        return "∅ so far", f"⚠ open until each session of {' and '.join(waiting)} has its tasks"
    return "∅", "✅ disjoint — parallel stands"


def m_pairs(lines, i, env):
    """One row for each two sprints that run at the same time or write one file."""
    if env.version == 1:
        return None
    from plan_order_rules import _pairs
    apart, writers, rows = _pairs(env.typed_plan), _writers(env), []
    for early, late in combinations(sorted(env.spec["sprints"], key=lambda sprint: sprint["number"]), 2):
        a, b = early["number"], late["number"]
        files, beside = _shared_files(writers.get(a, ()), writers.get(b, ())), {a, b} in apart
        if not files and not beside:
            continue
        paths = ", ".join(code(path) for path, _first, _second in files.values())
        if beside:
            # A reader of `Cross-Sprint File Touches` looks for the words `(no edge)`.
            name = f"Sprint-{a:02d} ∥ Sprint-{b:02d}{' (no edge)' if files else ''}"
            shown, verdict = _parallel(env, files, early, late)
        else:
            name, shown = f"Sprint-{a:02d} → Sprint-{b:02d}", None
            told = _per_file(files, {key: _edges_of(env, first, second, back=False) for key, (_path, first, second) in files.items()})
            verdict = f"✅ serial — ordering edge {code(f'Sprint-{a:02d} → Sprint-{b:02d}')}{f', by {told}' if told else ''}"
        rows.append({"declared pair": name, "intersection": shown or paths, "verdict": verdict})
    none = {"declared pair": "none declared", "intersection": "∅", "verdict": "serial order, no parallelism claimed, and no two sprints write one file"}
    return filled_pair("Declared pairs", lines, i, env, rows or [none])


# ---------------------------------------------------------------- the sessions

def m_strategy(lines, i, env):
    """The mode and the agents of each session."""
    if env.version == 1:
        return None
    rows = []
    for sprint in env.spec["sprints"]:
        for session in sprint["sessions"]:
            agents = ", ".join(f"{count} {agent}" for agent, count in Counter(task["agent"] for task in session["tasks"]).items())
            rows.append(f"- {session_id(env.spec, sprint, session)} {session['name']}: {session['mode']}, {agents or 'no task yet'}")
    return _written(lines, i, env, ["**Mode and agents of each session:**", "", *rows] if rows else [])


def _requirements(env):
    """One entry for each item that a task of the session covers, in the order of the ids."""
    from scaffold_plan import _rows
    if not env.session["tasks"]:
        return ["None: this session has no task yet. `## Deferred Authoring` of the Master Plan says why."]
    covers = _covers_by_item(env)
    items = sorted((item for item in _rows(env.typed_plan, "items")
                    if any(cover.up["session"] is env.typed_session for cover in covers.get(str(item.get("id")).strip(), ()))), key=_id_order)
    return [f"- {item['id']} ({item.get('kind')}): {item_text(item['id'], env.typed_plan, env.project_root)}" for item in items] or [
        "None: no task of this session covers an item of the plan."]


def s_details(lines, i, env):
    """The objective of a session, or its key requirements."""
    from plan_fields import version_of
    if env.version == 1 or env.typed_session is None or version_of(env.typed_plan, env.typed_session) == 1:
        return None
    if "from: objective " in lines[i]:
        return _written(lines, i, env, [field_sub("**Objective:**", " ".join(str(env.session["objective"]).split()))])
    return _written(lines, i, env, _requirements(env))


# The handlers of version 2 for each document, each with the opening comment of its pair.
MASTER_OVERVIEW = [H(r"<!-- from: deferral -->", m_deferred), H(r"<!-- from: pairs -->", m_pairs), H(r"<!-- from: strategy -->", m_strategy)]
SPRINT_INNER_OVERVIEW = [H(r"<!-- from: objective -->", s_details), H(r"<!-- from: key_requirements -->", s_details)]
