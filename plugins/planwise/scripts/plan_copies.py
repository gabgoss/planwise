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
  It raises `DoubleFolder` in the state that `check_folders` names.
* `check_folders(plan_dir, manifest=None)`: raises `DoubleFolder`, a ValueError, when two folders hold one sprint or one session, or when one session
  folder has two task files of one number, two fields copies, two Orchestrations or two Recovery files. Two Sprint Plans, two signoffs and two Master Plans count too. A new
  name or a new abbreviation leaves such a pair behind. No command works in this state, and nobody guesses which one counts. The message names both paths, and
  which one the manifest lacks. For two task files it also says how a note of a person gets out of the way. `manifest` belongs to `plan_dir`. Without it, and for each half of a plan, the
  one in `Plan-Build/<plan folder>/` counts, when that folder holds one manifest for it. A folder without a file of the plan is no second folder, and
  sessions without any fields copy are left alone. Each reader that lists the folders by itself calls it too. A plan folder with sprints of its own is
  asked for these only. Its `Meta-` or `Exec-` half is then another plan, which `check_below` finds. A plan folder without sprints is asked for its halves.
* `check_below(root)`: the same for each plan with a fields copy below a folder. What stands below `Outputs/` and a plan nested in another one are left out.
* `double_at(*paths)`: the message of `check_folders`, or "", for the plans that hold these files and folders. A plan folder is known by
  what it holds, and by no name above it. A folder asks both: the plan that it stands in, and each plan below it, seen from that folder. With `manifest` the one path is the folder of the plan. Each command that searches a plan asks it before its work.
* `session_places(plan_dir)`: {(sprint number, session number): each folder that holds a file of this session}, for each session with a fields copy.
* `task_files(folder)`: {task number: each task file that a build wrote} of a session folder with a fields copy. A file of another name, such as a copy or the notes of a
  person, is none, and neither is a file without the text of a task and without a comment of the build. A file that cannot be read counts by its name, and one that is gone does not count.
* `joined(copies, notes)`: the merged spec of parsed copies, a list of `Copy` in plan order, with the same notes. It holds the objects of the copies and no new ones.
* `one_of(places, notes)`: which of several folders with one number counts. `places` says for each path whether a copy stands below it.
* `copies_of(session_dir)`: the paths of the fields copies in a session folder. `read_copy` reads the first one.

A key that no copy holds is absent, and nothing is guessed. A second call parses the copies again only when a session folder came or went, or when the bytes of a
copy changed.

What it cannot see: what a session of version 1 writes or reads, the order of the sprints in a spec that does not follow their numbers, and an old folder
that holds no file of the plan, or an old task file whose name or text somebody changed. Of two such folders it takes the last name, as the lint does.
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
# What the text of a task file holds: the two parts of a task, or a comment of the build. Somebody can have edited the one or the other.
_TASK_TEXT_RES = re.compile(r"^\*\*Agent:\*\*", re.MULTILINE), re.compile(r"^##+\s*Required Context", re.MULTILINE)
_BUILT_RE = re.compile(r"^<!-- from: \S+ -->", re.MULTILINE)
PLAN_NAME_RE = re.compile(r"(?:Sprint|Session)-\d+-|(?:Meta|Exec)-")
_ABBREV = r"[A-Z][A-Z0-9]{1,5}(?:-META)?"  # as the lint of a spec takes it
# {plan folder: (the key of its copies, the joined spec as JSON, the notes)}
_HELD: dict = {}


class DoubleFolder(ValueError):
    """Two folders of a plan have one number, or two task files of one session folder."""


def copies_of(session_dir):
    """The fields copies of a session folder, in the order of their names."""
    folder = Path(session_dir)
    return sorted(folder.glob("*-S*-*-Fields.json")) if folder.is_dir() else []


def spec_from_copies(plan_dir, *, notes=None):
    """The merged spec that the fields copies of a plan came from, or None without a copy."""
    from scaffold_plan import _rows
    said = []
    folder = _half_of(Path(os.path.abspath(plan_dir)))
    check_folders(folder)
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


def _own_files(folder, *numbers):
    """Whether a folder holds a file of its sprint or its session, by the numbers in the name of the file."""
    return folder.is_dir() and any(folder.glob(f"*-S{'-'.join(f'{number:02d}' for number in numbers)}-*.md"))


def _sprint_places(folder):
    """{sprint number: {each folder of this sprint that holds a file of the plan: {session number: each such folder}}}."""
    from scaffold_plan import SESSION_FOLDER_RE, SPRINT_FOLDER_RE
    found = {}
    for sprint, tops in _numbered(folder, SPRINT_FOLDER_RE).items():
        for top in tops:
            held = {number: [place for place in places if copies_of(place) or _own_files(place, sprint, number)] for number, places in _numbered(top, SESSION_FOLDER_RE).items()}
            if any(held.values()) or _own_files(top, sprint):
                found.setdefault(sprint, {})[top] = {number: places for number, places in held.items() if places}
    return found


def session_places(plan_dir):
    found = {}
    for sprint, tops in _sprint_places(Path(plan_dir)).items():
        for held in tops.values():
            for number, places in held.items():
                found.setdefault((sprint, number), []).extend(places)
    return {numbers: places for numbers, places in sorted(found.items()) if any(map(copies_of, places))}


def _numbers_of(folder):
    """(sprint number, session number) in the names of a session folder and the folder above it, or None."""
    from scaffold_plan import SESSION_FOLDER_RE, SPRINT_FOLDER_RE
    found = SPRINT_FOLDER_RE.match(folder.parent.name), SESSION_FOLDER_RE.match(folder.name)
    return tuple(int(one[1]) for one in found) if all(found) else None


def _sets(folder, number, *endings):
    """(the ending, the files) for each ending that files of two abbreviations have in a folder. `number` is the middle of their names."""
    for ending in endings:
        form = re.compile(rf"{_ABBREV}{number}-{re.escape(ending)}")
        files = sorted(path for path in folder.iterdir() if form.fullmatch(path.name) and path.is_file())
        if len(files) > 1:
            yield ending, files


_UNREAD = set()  # the files that counted by their names only: the message names them, and no later call waits for them


def _task_text(path, *, is_alone):
    """The text of a file with the name of a task file, "" when the file is gone, or None when it cannot be read.

    Windows refuses a read for a moment while another process holds the file. A file that is alone with its number counts either way, so nobody waits for it.
    """
    def read(place):
        return place.read_text(encoding="utf-8", errors="replace")

    try:
        try:
            text = read(path)
        except PermissionError:
            if is_alone or path in _UNREAD:
                raise
            from plan_decisions import _read_retrying
            text = _read_retrying(read, path)
    except FileNotFoundError:  # renamed or deleted since the folder was listed, or a link to nothing
        text = ""
    except OSError:
        _UNREAD.add(path)
        return None
    _UNREAD.discard(path)
    return text


def task_files(folder):
    from scaffold_plan import AGENTS, NAME_RE
    folder, named, found = Path(folder), {}, {}
    if copies := copies_of(folder):
        numbers = "{:02d}-{:02d}".format(*_numbers_of(folder)) if _numbers_of(folder) else copies[0].name.removesuffix("-Fields.json").partition("-S")[2]
        form = re.compile(rf"{_ABBREV}-S{numbers}-(\d\d+)-(?:{'|'.join(AGENTS)})-(\w+)\.md")
        for path in sorted(copies[0].parent.glob("*.md")):
            if (match := form.fullmatch(path.name)) and NAME_RE.match(match[2]):
                named.setdefault(int(match[1]), []).append(path)
    for number, paths in named.items():
        for path in paths:
            text = _task_text(path, is_alone=len(paths) == 1)
            if text is None or _BUILT_RE.search(text) or all(one.search(text) for one in _TASK_TEXT_RES):
                found.setdefault(number, []).append(path)
    return found


def _doubles(folder):
    """(what has more than one place, the places) for each double number of a plan folder."""
    sprints = _sprint_places(folder)
    if any(copies_of(place) for tops in sprints.values() for held in tops.values() for places in held.values() for place in places):
        for ending, files in _sets(folder, "", "Master-Plan.md"):
            yield f"the plan has {len(files)} files {ending}", files
    for sprint, tops in sprints.items():
        if len(tops) > 1 and any(copies_of(place) for held in tops.values() for places in held.values() for place in places):
            yield f"sprint {sprint:02d} has {len(tops)} folders", list(tops)
            continue
        if any(copies_of(place) for held in tops.values() for places in held.values() for place in places):
            for ending, files in _sets(next(iter(tops)), f"-S{sprint:02d}", "Sprint-Plan.md", "Sprint-Signoff.md"):
                yield f"sprint {sprint:02d} has {len(files)} files {ending}", files
        for number, places in next(iter(tops.values())).items():
            if not any(map(copies_of, places)):
                continue
            if len(places) > 1:
                yield f"session {_id(sprint, number)} has {len(places)} folders", places
                continue
            for ending, files in _sets(places[0], f"-{_id(sprint, number)}", "Fields.json", "Orchestration.md", "Recovery.md"):
                yield f"session {_id(sprint, number)} has {len(files)} files {ending}", files
            yield from ((f"task {_id(sprint, number)}-{task:02d} has {len(files)} files", files) for task, files in task_files(places[0]).items() if len(files) > 1)


def _manifest_of(folder):
    """The manifest of a plan in the folder where the handler of a plan keeps its bodies, or None."""
    from constants import PLAN_BUILD_DIRNAME
    for home in (folder, folder.parent):  # a Meta plan stands one folder below the plan
        below = home.parent / PLAN_BUILD_DIRNAME / home.name
        found = [path for path in below.glob("*-build-manifest.json") if path.name.endswith("-META-build-manifest.json") == folder.name.startswith("Meta-")]
        if found:
            return found[0] if len(found) == 1 else None  # a new abbreviation leaves the old manifest beside the new one
    return None


def check_folders(plan_dir, manifest=None):
    plan_dir = _spelled(plan_dir)
    if not any(next(plan_dir.glob(f"{above}Sprint-*/Session-*/*-S*-*-Fields.json"), None) for above in ("", "*/")):
        return  # a plan of version 1 needs none of the further modules
    from parse_plans import EXEC_DIR_PREFIX, META_DIR_PREFIX
    from scaffold_plan import SPRINT_FOLDER_RE
    halves = [path for path in sorted(plan_dir.iterdir()) if path.name.startswith((EXEC_DIR_PREFIX, META_DIR_PREFIX)) and path.is_dir()]
    said = []
    for folder in [plan_dir] if _numbered(plan_dir, SPRINT_FOLDER_RE) else halves:
        for what, places in _doubles(folder):
            listed = _listed(manifest if manifest and folder == plan_dir else _manifest_of(folder))
            old = [place for place in places if not any(f"{name}/".startswith(f"{place.relative_to(folder).as_posix()}/") for name in listed)]
            way = [f"{place} is not in the manifest. Move what you need out of it, and take it out of the plan folder" for place in old] if 0 < len(old) < len(places) else [
                "Nobody can tell here which one the last build wrote. Move what you need out of the old one, and take it out of the plan folder"]
            note = ""
            if what.startswith("task "):
                note = ("One of them is an old task file or a note, and a note needs a name without the task number, such as "
                        f"`{'-'.join(places[0].name.split('-')[:-3])}-Notes.md`. ")
                if unread := [str(place) for place in places if place in _UNREAD]:
                    note += f"Nobody could read {' and '.join(unread)}, so the name alone counted. When it is a note, run the same command again. "
            elif " files " in what:
                note = "One of them belongs to an old abbreviation, or a person made it, and then it needs a name of another form. "
            said.append(f"{what}, and no command works beside both: {' and '.join(map(str, places))}. {note}{'. '.join(way)}")
    if said:
        raise DoubleFolder(". ".join(said))


def _listed(manifest):
    """The files in a manifest, or none when nobody can read it."""
    from plan_build import MANIFEST_ERRORS, read_manifest
    try:
        return list(read_manifest(manifest)) if manifest else []
    except MANIFEST_ERRORS:
        return []


def _spelled(path):
    """An absolute path in its spelling on the disk. Windows finds a folder by any letter case, and the names here are compared letter by letter.

    A short name such as `SPRINT~1` gets its long one when that is a name of a plan. Any other part that the disk does not list stays as it is.
    """
    path = Path(os.path.abspath(path))
    found = Path(path.anchor)
    for part in path.parts[1:]:
        try:
            names = os.listdir(found)
        except OSError:
            names = [part]
        if part not in names:
            long = (name for name in names if "~" in part and PLAN_NAME_RE.match(name) and (found / part).exists() and os.path.samefile(found / name, found / part))
            part = next((name for name in names if name.casefold() == part.casefold() and (found / part).exists()), None) or next(long, part)
        found /= part
    return found


def _holds_plan(folder):
    """Whether a folder is the one of a plan: a fields copy stands below its sprint folders or those of a half, or a Master Plan stands beside a sprint folder."""
    below = "Sprint-*/Session-*/*-S*-*-Fields.json"
    return any(next(folder.glob(f"{half}{below}"), None) for half in ("", "Meta-*/", "Exec-*/")) or (
        next(folder.glob("*-Master-Plan.md"), None) is not None and any(re.match(r"Sprint-\d+-", path.name) for path in folder.glob("Sprint-*") if path.is_dir()))


def _copies_below(folder):
    """The fields copies of the plans below a folder, by the rule of `files_below` of `plan_files.py`: none below `Outputs/`, and none of a nested plan."""
    if next(folder.rglob("*-S*-*-Fields.json"), None) is None:
        return []  # no plan here needs the further module
    from plan_files import files_below
    return files_below(folder, "*-S*-*-Fields.json")


def check_below(root):
    for plan_dir in sorted({path.parents[2] for path in _copies_below(_spelled(root))}):
        check_folders(plan_dir)


def double_at(*paths, manifest=None):
    try:
        for path in paths:
            if manifest:  # the caller names the folder of its plan, and the token scan of a build reads the halves too
                check_folders(path, manifest)
                check_below(path)
                continue
            path = _spelled(path)
            is_folder = path.is_dir()
            plan_dir = path if is_folder and _holds_plan(path) else next(filter(_holds_plan, path.parents), None)
            if plan_dir:
                check_folders(plan_dir)
            if is_folder:
                check_below(path)
    except DoubleFolder as exc:
        return str(exc)
    return ""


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
