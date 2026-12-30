"""What an earlier session hands to this one, and what the last session files for another plan.

`scaffold_render.py` puts the handlers of `ORCH_HANDOVERS` into the list of the Orchestration. This module imports nothing from `scaffold_render`.

* `flag_rows(env)` gives each `Flag(place, source, users, says, action)` of the session of `env`, in the order of the plan. It gives [] for version 1.
  `render_blocks.py` keeps `## Pre-Known Cross-Task Coordination Flags` when it has a row, and `o_flags` prints the rows into the pair `flags`, below one
  heading for each earlier session. Two things give a row:
  * a fact of the kind `handoff` that a task of an earlier session makes and that the text of a task of this session cites,
  * an item of the kind `flag` or `decision` with a task of this session in `tasks`, whose source is a file that a task of an earlier session writes.
    The last task that writes the file is the source.
* `owed_lines(env)` gives one checkbox for each item whose `owed_to` names a backlog item or another plan, in the last session of version 2 of the plan.
  Every other session gets []. `o_flags` prints them into the pair `owed`.

The column `Observation` holds words that stand in the task file too, because `flag_subject_diff.py` looks for them there. For a handoff that is the id, or
the value when the plan holds it. What was counted stands in the next column.

What it cannot see: a handoff that only the command of another fact cites, because no task file shows it.
"""

import os
import re
import sys
from collections import namedtuple
from pathlib import Path
from weakref import WeakKeyDictionary

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from markdown_parser import split_row_cells
from render_criteria import _written
from render_links import BUILD_DAY
from render_overview import condition_of
from render_rows import (
    D,
    H,
    item_part,
    item_text,
    plan_text,
    printed_ids,
    read_pair,
    sub_line,
    table_row,
    task_filename,
    task_id,
)
from render_shared import Written, _meet, writes_of
from render_tables import _id_order, code

# `place` holds the numbers of the source session, `source` its task, and `users` the numbers of the tasks of this session.
Flag = namedtuple("Flag", "place source users says action")
_FOUND = WeakKeyDictionary()  # {the record of one render: {the numbers of a session: its flags}}, because a document renders more than once


# ---------------------------------------------------------------- the flags

def _shown_facts(task, up):
    """The ids of the facts that the text of a task shows, also through a fact that is a text itself."""
    from plan_edges import CITATION_RE
    from scaffold_plan import _cited, _spec_strings
    texts, found = list(_spec_strings(task, skip=None)), {}
    for text in texts:  # the list grows by the text of each cited fact
        for kind, name in CITATION_RE.findall(text):
            row = _cited(f"fact:{name}", up, task) if kind == "fact" and name not in found else None
            if row:
                found[name] = row
                texts += [str(row.get("value"))] if row.get("kind") == "text" else []
    return {str(row.get("id")) for row in found.values()}


def _handoffs(env, own, mine):
    """A flag for each value that a task of an earlier session hands on. `mine` holds the names around each task of this session."""
    from plan_fields import PLACE_RE
    from scaffold_plan import _is_text, _rows
    plan, shown, found = env.typed_plan, [(up, _shown_facts(up["task"], up)) for up in mine], []
    for fact in (fact for fact in _rows(plan, "facts") if fact.get("kind") == "handoff"):
        maker, name = " ".join(str(fact.get("made_by") or "").split()), str(fact.get("id"))
        made, users = PLACE_RE.match(maker), [up for up, names in shown if name in names]
        if not users or not made or not made[4] or (int(made[2]), int(made[3])) >= own:
            continue
        place = f"fact {name}"
        text = plan_text(f"{{fact:{name}}}", plan, place, env.project_root, task=users[0]["task"])
        counted = " ".join(plan_text(fact["counted"], plan, f"{place}, `counted`", env.project_root).split()) if _is_text(fact.get("counted")) else ""
        found.append(Flag((int(made[2]), int(made[3])), printed_ids(maker, plan), [up["task"]["number"] for up in users], name if name in text else text,
                          f"Use the value {code(name)}{f': {counted}' if counted else ''}"))
    return found


def _source_of(path, up, earlier):
    """The names around the last task of an earlier session that writes this file, or None. A task that writes the file itself wins over one that writes its folder."""
    from scaffold_plan import _file_key, _numbered_id
    source, best = Written(_file_key(path, up), path, "", None), None
    for around, writes in earlier:
        for written in writes:
            gone = written.does.startswith("move to ") or (written.out or {}).get("action") == "delete"
            if gone or not _meet(written, source):
                continue
            rank = written.key == source.key, around["sprint"]["number"], around["session"]["number"], around["task"]["number"]
            if best is None or rank > best[0]:
                best = rank, _numbered_id(around, around["task"])
    return best


def _items(env, mine, earlier):
    """A flag for each flag or decision that comes from a file of an earlier session."""
    from plan_fields import _plain
    from scaffold_plan import _is_text, _numbered_id, _rows, _spec_strings
    plan, found = env.typed_plan, []
    writes = None
    for item in sorted((item for item in _rows(plan, "items") if item.get("kind") in ("flag", "decision")), key=_id_order):
        source, named = item.get("source"), {name.strip() for name in _spec_strings(item.get("tasks"))}
        users = [up for up in mine if _numbered_id(up, up["task"]) in named]
        if not users or not isinstance(source, dict) or not _is_text(source.get("path")):
            continue
        writes = [(up, writes_of(up)) for up in earlier] if writes is None else writes
        if best := _source_of(_plain(source["path"], users[0]).strip(), users[0], writes):
            (_exact, sprint, session, _task), name = best
            found.append(Flag((sprint, session), printed_ids(name, plan), [up["task"]["number"] for up in users],
                              f"{item['id']}: {item_text(item['id'], plan, env.project_root)}", "Do what the step of the task file says that performs it"))
    return found


def flag_rows(env):
    """Each `Flag` of the session, the earliest source session first."""
    plan = getattr(env, "typed_plan", None)
    if getattr(env, "version", 1) == 1 or plan is None or env.typed_session is None:
        return []
    from plan_conditions import _all_tasks
    from scaffold_plan import _found_config
    own, held = (env.sprint["number"], env.session["number"]), _FOUND.setdefault(env.rec, {})
    if own not in held:
        root = Path(os.path.abspath(env.project_root))
        tasks = _all_tasks(plan, root, env.config if isinstance(env.config, dict) else _found_config(root))
        place = [(up["sprint"]["number"], up["session"]["number"]) for up in tasks]
        mine, earlier = [up for up, at in zip(tasks, place, strict=True) if at == own], [up for up, at in zip(tasks, place, strict=True) if at < own]
        held[own] = sorted([*_handoffs(env, own, mine), *_items(env, mine, earlier)], key=lambda flag: flag.place) if mine else []
    return held[own]


def _flag_lines(lines, i, env):
    """One heading and one table for each source session. The first row of the template gives the columns."""
    inner, _count = read_pair(lines, i)
    at = next(k for k, line in enumerate(inner) if line.startswith("|"))
    heading, header = next(line for line in inner if line.startswith("### ")), split_row_cells(inner[at])
    around, out, last = (env.spec, env.sprint, env.session), [], None
    tasks, files = ({task["number"]: name(*around, task) for task in env.session["tasks"]} for name in (task_id, task_filename))
    for n, flag in enumerate(flag_rows(env), 1):
        if flag.place != last:
            name = f"{env.spec['abbrev']}-S{flag.place[0]:02d}-{flag.place[1]:02d}"
            out += [*([""] if out else []), sub_line(heading, env, {"source-session-id": D(name), "date": D(BUILD_DAY)}), "", *inner[at:at + 2]]
            last = flag.place
        into = [files[number] for number in flag.users]
        cells = {"flag #": n, "source task": flag.source, "consuming task": ", ".join(tasks[number] for number in flag.users), "observation": flag.says, "recommended action": flag.action,
                 "routed": f"✅ ROUTED {BUILD_DAY} into {', '.join(map(code, into))}"}
        out.append(table_row("Coordination Flags", header, [cells[name.lower()] for name in header]))
    return out


# ---------------------------------------------------------------- what the plan owes to others

def _is_outside(receiver, plan):
    """A receiver is a backlog item or another plan, and no part of this one."""
    from plan_fields import PLACE_RE
    from plan_resolve_rules import ITEM_RE
    name = re.split(r"[\s:,;()]", receiver.strip(), maxsplit=1)[0]
    own = f"{plan.get('abbrev')}{'-META' if plan.get('meta') else ''}"
    if ITEM_RE.match(name):
        return True
    if place := PLACE_RE.fullmatch(name):
        return place[1] != own
    return not re.fullmatch(r"S\d+(?:-\d+){0,2}", name) and name not in (plan.get("plan_name"), plan.get("abbrev"), own)


def owed_lines(env):
    """The steps of the closing checklist that file an owed item, in the last session of version 2."""
    if env.version == 1 or env.typed_plan is None:
        return []
    from plan_fields import version_of
    from scaffold_plan import _is_text, _rows
    plan, root = env.typed_plan, env.project_root
    places = [(sprint["number"], session["number"]) for sprint in _rows(plan, "sprints") for session in _rows(sprint, "sessions") if version_of(plan, session) == 2]
    if (env.sprint["number"], env.session["number"]) != max(places, default=None):
        return []
    out = []
    for item in sorted((item for item in _rows(plan, "items") if _is_text(item.get("owed_to")) and _is_outside(item["owed_to"], plan)), key=_id_order):
        when = condition_of(item, plan, root)
        out += [f"- [ ] **Hand over {item['id']}** — file the text below in {item_part(item, 'owed_to', plan, root)}{f'. The work starts when: {when}' if when else ''}",
                f"  Text: {item_text(item['id'], plan, root)}"]
    return out


def o_flags(lines, i, env):
    """The flags of the session, or the steps for the owed items."""
    if env.version == 1:
        return None
    if "from: owed " in lines[i]:
        return _written(lines, i, env, owed_lines(env))
    return _written(lines, i, env, _flag_lines(lines, i, env)) if flag_rows(env) else None


# The handlers of version 2 for each document, each with the opening comment of its pair.
ORCH_HANDOVERS = [H(r"<!-- from: flags -->", o_flags), H(r"<!-- from: owed -->", o_flags)]
