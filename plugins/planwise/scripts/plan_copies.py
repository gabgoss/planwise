"""Join the fields copies of a built plan to the merged spec.

A build writes one fields copy, `<ABBREV>-SXX-YY-Fields.json`, into the folder of each session of version 2. `plan_fields.py` offers
`spec_from_copies` again.

* `spec_from_copies(plan_dir, notes=None)`: the merged spec in the form that `derive` leaves, or None for a plan without a copy. Each caller gets an
  object of its own. `plan_dir` holds the `Sprint-NN-*` folders, or one `Meta-` or `Exec-` folder that holds them. Sprints and sessions stand in the
  order of their numbers. `notes` is a list that receives one line for each of these:
  - the number of sessions without a copy, which are of version 1 and absent from the spec
  - a copy that lacks its plan or sprint part, and a sprint whose part no copy holds, which has its number and its sessions only
  - a key of the plan or the sprint that some copies lack: the spec has the value of the others
  - a key, a fact or an item with one id, or an answer to one question about one thing, that differs: the spec has the value of the first session
  - two folders with one number, two copies in one folder, and a copy that holds another session than its folder names. The spec leaves it out when that session has a copy too
  It raises ValueError for a copy that cannot be parsed or has no session, and for a folder with the copies of two plan halves. An OSError goes to the caller.
* `joined(copies, notes)`: the merged spec of parsed copies, a list of `Copy` in plan order, with the same notes. It holds the objects of the copies and no new ones.
* `one_of(places, notes)`: which of several folders with one number counts. `places` says for each path whether a copy stands below it.
* `copies_of(session_dir)`: the paths of the fields copies in a session folder. `read_copy` reads the first one.

A key that no copy holds is absent, and nothing is guessed. A second call parses the copies again only when a session folder came or went, or when the bytes of a
copy changed.

What it cannot see: what a session of version 1 writes or reads, the order of the sprints in a spec that does not follow their numbers, and which of two folders with
one number the last build wrote. It takes the last name, as the lint does.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import hashlib
import heapq
import json
import os
import re
from collections import namedtuple
from itertools import pairwise
from pathlib import Path, PurePath

# A session folder with a copy: its two numbers, the copy that counts, and its parsed data.
Copy = namedtuple("Copy", "sprint number path data")
# {plan folder: (the key of its copies, the joined spec as JSON, the notes)}
_HELD: dict = {}


def copies_of(session_dir):
    """The fields copies of a session folder, in the order of their names."""
    folder = Path(session_dir)
    return sorted(folder.glob("*-S*-*-Fields.json")) if folder.is_dir() else []


def spec_from_copies(plan_dir, *, notes=None):
    """The merged spec that the fields copies of a plan came from, or None without a copy."""
    from scaffold_plan import _rows
    said = []
    folder = _half_of(Path(os.path.abspath(plan_dir)))
    sessions = _session_folders(folder, said)
    found = [(numbers, place, copies) for numbers, place, copies in sessions if copies]
    key = tuple((place.as_posix(), *(path.name for path in copies), hashlib.sha256(copies[0].read_bytes()).hexdigest() if copies else "")
                for _numbers, place, copies in sessions)
    held = _HELD.get(folder)
    if found and (held is None or held[0] != key):
        added = []
        spec = joined([_parsed(numbers, place, copies[0]) for numbers, place, copies in found], added)
        for task in [task for sprint in spec["sprints"] for session in sprint["sessions"] for task in _rows(session, "tasks")]:
            for out in _rows(task, "outputs"):
                out.pop("readers", None)  # only the copy holds it
        held = _HELD[folder] = (key, json.dumps(spec), added)
    if old := [_id(*numbers) for numbers, _place, copies in sessions if not copies]:
        said.append(f"{len(old)} session{'s have' if len(old) > 1 else ' has'} no fields copy, so the spec leaves out what the version 1 sessions do: {', '.join(old)}")
    for numbers, _place, copies in found:
        if len(copies) > 1:
            said.append(f"{_id(*numbers)}: the folder holds {len(copies)} fields copies, {', '.join(path.name for path in copies)}. The first one counts")
    if notes is not None:
        notes += [*said, *(held[2] if found else ())]
    return json.loads(held[1]) if found else None


# ---- the folders

def _id(sprint, session):
    return f"S{sprint:02d}-{session:02d}"


def _numbered(folder, pattern):
    """{number: the folders whose name gives it, by name}."""
    found = {}
    for path in sorted(folder.iterdir()) if folder.is_dir() else ():
        if (match := pattern.match(path.name)) and path.is_dir():
            found.setdefault(int(match[1]), []).append(path)
    return dict(sorted(found.items()))


def _holds_copies(folder):
    """A session folder, a sprint folder or a plan folder holds a fields copy."""
    from scaffold_plan import SESSION_FOLDER_RE, SPRINT_FOLDER_RE
    below = [path for pattern in (SESSION_FOLDER_RE, SPRINT_FOLDER_RE) for paths in _numbered(folder, pattern).values() for path in paths]
    return bool(copies_of(folder)) or any(_holds_copies(path) for path in below)


def _half_of(folder):
    """The folder that holds the sprints: the plan folder itself, or its one `Meta-` or `Exec-` half with copies."""
    from parse_plans import EXEC_DIR_PREFIX, META_DIR_PREFIX
    from scaffold_plan import SPRINT_FOLDER_RE
    if not folder.is_dir() or _numbered(folder, SPRINT_FOLDER_RE):
        return folder
    halves = [path for path in sorted(folder.iterdir()) if path.name.startswith((EXEC_DIR_PREFIX, META_DIR_PREFIX)) and path.is_dir()]
    if len(halves) > 1:
        halves = [path for path in halves if _holds_copies(path)] or halves[:1]
    if len(halves) > 1:
        raise ValueError(f"{folder} holds the fields copies of two plans: {', '.join(path.name for path in halves)}. Name one of these folders")
    return halves[0] if halves else folder


def one_of(places, notes):
    """The last path with a copy below it, else the last one."""
    chosen = max(places, key=lambda path: (places[path], PurePath(path)))
    if len(places) > 1:
        notes.append(f"{', '.join(map(str, places))}: these folders have one number, and {PurePath(chosen).name} counts")
    return chosen


def _session_folders(folder, notes):
    """[((sprint number, session number), folder, its copies)] in the order of the numbers. Of two folders with one number the last one with a copy counts."""
    from scaffold_plan import SESSION_FOLDER_RE, SPRINT_FOLDER_RE

    def chosen(paths):
        return folder / one_of({path.relative_to(folder).as_posix(): _holds_copies(path) for path in paths}, notes) if len(paths) > 1 else paths[0]

    return [((sprint, number), place, copies_of(place)) for sprint, sprints in _numbered(folder, SPRINT_FOLDER_RE).items()
            for number, places in _numbered(chosen(sprints), SESSION_FOLDER_RE).items() for place in [chosen(places)]]


def _parsed(numbers, place, path):
    """The `Copy` of a session folder, or a ValueError that names the file."""
    import plan_fields
    try:
        data = plan_fields.read_copy(place)
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"{path}: this fields copy cannot be read: {exc}. Build the plan again") from exc
    if not isinstance(data, dict) or not isinstance(data.get("session"), dict) or not all(isinstance(data.get(part, {}), dict) for part in ("plan", "sprint")):
        raise ValueError(f"{path}: this fields copy does not hold the objects `plan`, `sprint` and `session`. Build the plan again")
    return Copy(*numbers, path, data)


# ---- the join

def joined(copies, notes):
    """The spec of parsed copies, which stand in plan order."""
    copies = _own_sessions(copies, notes)
    spec = _part("the plan", [(_id(*own[:2]), own.data.get("plan")) for own in copies], notes)
    sprints = {}
    for own in copies:
        sprints.setdefault(own.sprint, []).append(own)
    spec["sprints"] = []
    for number, group in sprints.items():
        sprint = _part(f"the sprint S{number:02d}", [(_id(*own[:2]), own.data.get("sprint")) for own in group], notes)
        spec["sprints"].append({"number": number, **sprint, "sessions": [own.data["session"] for own in group]})
    return spec


def _own_sessions(copies, notes):
    """The copies without each one that repeats the session of another folder, whose work would count twice."""
    folders, kept = {own[:2] for own in copies}, []
    for own in copies:
        held = (own.data.get("sprint", {}).get("number", own.sprint), own.data["session"].get("number"))
        twice = held != own[:2] and any(held == other for other in folders)
        if held != own[:2]:
            notes.append(f"{_id(*own[:2])}: {own.path.name} holds the session {held[1]} of the sprint {held[0]}{', which has a copy of its own, so this one is left out' if twice else ''}. "
                         "Build the plan again")
        if not twice:
            kept.append(own)
    return kept or copies


def _part(what, held, notes):
    """The keys of the plan part or of one sprint part. `held` lists (session id, the part or None)."""
    lacking, held = [name for name, part in held if part is None], [(name, part) for name, part in held if part is not None]
    if lacking:
        notes.append(f"{what}: {'no copy holds this part' if not held else f'the fields copy of {_names(lacking)} lacks this part'}")
    found = {}
    for key in dict.fromkeys(key for _name, part in held for key in part):
        having = [(name, part[key]) for name, part in held if key in part]
        if without := [name for name, part in held if key not in part]:
            notes.append(f"{what}: the fields copy of {_names(without)} lacks the key '{key}'. The value of {having[0][0]} counts")
        if key in ("facts", "items", "answers") and all(isinstance(value, list) for _name, value in having):
            found[key] = _joined_rows(what, key, having, notes)
        else:
            found[key] = _first(f"{what}: the key '{key}'", having, notes)
    return found


def _names(names):
    return ", ".join(names)


def _text(value):
    return json.dumps(value, sort_keys=True)


def _first(what, having, notes):
    """The value of the first session, with a note when another one holds a different value."""
    name, value = having[0]
    if others := [other for other, held in having[1:] if _text(held) != _text(value)]:
        notes.append(f"{what} has another value in the fields copy of {_names(others)} than in that of {name}, which counts")
    return value


def _joined_rows(what, key, having, notes):
    """The facts, the items or the answers of all copies, each one once. A copy leaves out a fact or an item of another session that its own session
    does not use. An answer has no id, so its question and what it is about stand for one."""
    rows, orders = {}, []
    for name, value in having:
        seen, order = {}, []
        for row in value:
            mark = _text(row["id"] if isinstance(row, dict) and "id" in row else [row["ask"], row.get("about")] if isinstance(row, dict) and "ask" in row else {"row": row})
            seen[mark] = seen.get(mark, 0) + 1
            order.append((mark, seen[mark]))  # two rows of one copy with one id are two rows
            rows.setdefault(order[-1], []).append((name, row))
        orders.append(order)
    return [_first(f"{what}: '{key}', {mark[0]}", rows[mark], notes) for mark in _in_order(orders, {mark: _place(held[0][1]) for mark, held in rows.items()})]


def _place(row):
    """() for a shared row, else the two numbers of the session in its id."""
    from plan_fields import SESSION_PREFIX_RE
    own = SESSION_PREFIX_RE.match(str(row.get("id"))) if isinstance(row, dict) else None
    return tuple(map(int, re.findall(r"\d+", own[1]))) if own else ()


def _in_order(orders, places):
    """The marks of several lists in one order that keeps the order of each list. Between two marks that no list orders, a shared one stands first, and then the
    sessions follow their numbers, as `load` puts them. Lists that contradict each other keep the order of the first one."""
    ranks = {mark: (place, k) for k, (mark, place) in enumerate(places.items())}
    behind, waits = {mark: set() for mark in places}, dict.fromkeys(places, 0)
    for order in orders:
        for one, other in pairwise(order):
            if other not in behind[one]:
                behind[one].add(other)
                waits[other] += 1
    free, found = [(ranks[mark], mark) for mark, count in waits.items() if not count], {}
    heapq.heapify(free)
    while len(found) < len(places):
        mark = heapq.heappop(free)[1] if free else next(mark for mark in places if mark not in found)
        if mark in found:
            continue
        found[mark] = None
        for other in behind[mark]:
            waits[other] -= 1
            if not waits[other]:
                heapq.heappush(free, (ranks[other], other))
    return list(found)
