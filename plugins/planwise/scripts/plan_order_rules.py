#!/usr/bin/env python3
"""Refuse a plan whose work starts too early, and name the sessions that must end first. `RULES` of `plan_resolve_rules.py` lists the rules:

* `gate_answers` walks the tasks once for each answer of a gate that lets the work go on. The answer skips each task between the one behind the gate and
  the one that its `then` opens with. A task that still runs must not need a file or a value of a skipped one, unless `if_absent` of its read covers
  it. An output that edits, moves or deletes a file needs it too. A command that only tests, removes or lists a file, or that ends well without it,
  needs none. An item must not lose a part of its tasks, unless the `then` names the item or another receiver for the rest, or the item has `owed_to`. An
  item that binds tasks or on which they rest loses nothing. The rule `promises` reports a read that only lacks `if_absent`, so this one is silent there.
* `own_commits` refuses a read at a commit that a task of the same session records, because the session commits at its end. A commit that a step
  records before the first edit of the file holds the earlier state, so it passes, and so does the last state of a deleted file. A `git diff`
  from such a commit shows the new work, so it is refused only when the command expects no difference. A diff or a `git grep` without a path reads each file.
  A file that a pathspec leaves out is not read, and with a variable in such a pathspec nobody knows which file is, so the rule is silent.
* `dependencies` refuses a `depends_on` entry whose task, session or sprint does not come earlier, and a cycle over the typed entries and those of
  `plan_edges.py`. The rule `ids` reports an id that the plan does not have. A derived entry can point to a later task of the same session, because
  the layers follow from the entries, and never to a later session. Two sprints of `parallel_pairs` share nothing that one of them needs,
  and none changes what the other one uses.
* `made_values` compares the order of a value and of its use. The task in `made_by` ends before each other task that cites the fact, and its step
  stands before each step of the own task that uses it. A check that runs behind all steps comes late enough. A `handoff` needs a reader, once
  each session has its fields: another task, a gate, or, when `made_by` names a step, a later step, a criterion or a check of the maker.
* `read_by` looks each reader of a `value-path` table of the design up: a design part that an item cites, an output of the plan or a file of today.
  A markdown link stands for its target, and what follows `#` or `:` behind a path is a place in the file.
* `assumptions` refuses a task that can start before the hypothesis, the question or the risk on which it rests is settled, by the task or the gate in
  `settled_by`. A gate stands behind the task that writes what its `hands` names. A file or a part that stands there before the gate may be handed
  as it is, although a later task changes it.

A verdict that rests on the order waits while a session that can give the order has no fields yet, and `read_by` waits for the items of all sessions.

`Order(spec, tasks, root, config)` answers whether one task ends before another one starts. The plan order alone says nothing about two sessions of a sprint or two
tasks of a session. Two sessions have an order only by a typed entry or by a cause of `STATE`, because only these reach the prerequisite line. A gate holds its task, and each later one of the session that has no fewer tasks in front. It searches the repository for the
readers of a file only when the cheap causes give no order.

`prerequisites(spec, tasks, root, config)` gives `{session id: line}` for `to_core`: the sessions whose state a session needs, in the order of the plan.
`sessions_of_sprint(spec, number)` expands an entry that names a whole sprint.

What it cannot see: what a `then` says without an id; a commit that a command names without a fact; and the file that `hands` describes without its path.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import fnmatch
import posixpath
import re
from collections import deque, namedtuple

from plan_edges import (
    SOURCES,
    STATE,
    Out,
    Use,
    _facts_of,
    _shares,
    _whole,
    causes_of,
    opens_file,
    paths_of,
)
from plan_fields import CITES, PLACE_RE, _objects, _plain, _spread, lacks_fields
from plan_moving_rules import OTHER_COMMANDS, Write, _looks, _touches

# The kinds of an item that ask for work. The others bind the tasks, or the tasks rest on them.
WORK_KINDS = ("requirement", "deliverable", "decision", "exit criterion", "flag")
FACT = r"\{fact:([^{}]+)\}"
AT_FACT_RE = re.compile(rf"(.*?)\s+at\s+{FACT}\s*", re.DOTALL)
FACT_RE = re.compile(FACT)
MADE_RE = re.compile(r"(\S+)(?:\s+step\s+(\d+))?")
OPEN_KINDS = ("hypothesis", "question", "risk")
# The columns of a `value-path` table, and what separates two readers in a cell.
VALUE_COLUMNS = ("Value", "Read by")
READERS_RE = re.compile(r"[,;&]|<br\s*/?>|\band\b", re.IGNORECASE)
# A remark in round brackets. Those of a folder, as in `src/(app)/a.py`, belong to its path.
REMARK_RE = re.compile(r"(?<![/\\])\([^()]*\)(?![/\\\w])")
# A markdown link with its text and its target, and the place behind a path: an anchor, a line, a test or a name.
LINK_RE = re.compile(r"!?\[([^\[\]]*)\]\(\s*<?([^()<>\s]+)>?(?:\s[^()]*)?\)")
PLACE_IN_FILE_RE = re.compile(r"(?:#|:(?![/\\])).*", re.DOTALL)
# What follows a file and names something in it: a part by its kind, or a name of the code.
IN_FILE_RE = re.compile(r"(?:the\s+)?(?:sections?|parts?|headings?|functions?|class(?:es)?|methods?|lines?|steps?|columns?|rows?|cells?|sheets?|keys?|fields?)\b.*", re.IGNORECASE | re.DOTALL)
CODE_NAME_RE = re.compile(r"\w*(?:_|[a-z][A-Z]|\w\.)\w*(?:\(.*\))?|\w+\(.*\)")
# A word of a git command that names a commit by a fact: `{fact:x}`, `{fact:x}~1`, `{fact:x}:<path>`, and the two ends of a range.
REVISION_RE = re.compile(r"(?P<left>\^)?\{fact:(?P<fact>[^{}]+)\}(?:[~^]\d*|\^\{\w*\})*(?P<path>:.*)?", re.DOTALL)
RANGE_RE = re.compile(r"(.*?)(?<![:/])\.{2,3}(?![/.])(.*)", re.DOTALL)
# An option of git whose next word is its value.
VALUE_OPTION_RE = re.compile(r"-[nmeCSGULO]|--(?:max-count|skip|format|pretty|grep|author|committer|since|until|after|before)")
# A pathspec of git with its signs, such as `:!docs`, `:/docs` and `:(top,exclude)docs`.
PATHSPEC_RE = re.compile(r":(?:\((?P<words>[^()]*)\)|(?P<signs>[!^/]+):?)(?P<path>.*)", re.DOTALL)
ID_FORMAT_RE = re.compile(r"--(?:format|pretty)=(?:t?format:)?%[Hh]")
CUTTERS = ("cut", "awk", "sed", "head", "tail", "tr")  # what can take the id out of a longer line


def _rows_of(tasks):
    """[(the id, the place in the spec, `up`)] for each task of version 2."""
    from scaffold_plan import _numbered_id
    return [(_numbered_id(up, up["task"]), where, up) for kind, where, up in tasks if kind == "task"]


# ---- the answers of a gate

def _answers(tasks):
    """(place, gate, answer, the ids of the skipped tasks) for each answer that somebody can still give and that skips a task."""
    import scaffold_plan as sp
    from plan_cover_rules import _number
    from plan_resolve_rules import WHO_ACTS_RE
    rows, seen = [(name, _number(name), where, up) for name, where, up in _rows_of(tasks)], set()
    rows = [row for row in rows if row[1]]
    for _name, _own, where, up in rows:
        session = up["session"]
        if id(session) in seen:
            continue
        seen.add(id(session))
        inside = [row for row in rows if row[3]["session"] is session]
        for at, gate in sp._located(session, "gates", where.rpartition(".")[0]):
            before = str(gate.get("before")).strip()
            blocked = next((row for row in inside if row[0] == before), None)
            if before == "session end":
                first, open_ = (*max(row[1] for row in inside)[:2], float("inf")), any(row[3]["pending"] for row in inside)
            elif blocked:
                first, open_ = blocked[1], blocked[3]["pending"]
            else:
                continue  # the lint asks for a task of the session
            for spot, answer in sp._located(gate, "outcomes", at) if open_ else ():
                opens = WHO_ACTS_RE.match(str(answer.get("then")).strip())
                to = _number(opens[0]) if opens else None
                skipped = {row[0] for row in rows if first <= row[1] < to} if to else ()
                if skipped:
                    yield spot, gate, answer, skipped


def _needs(where, up, finder):
    """(place, words, the task that makes it) for each file and value that a task takes from another one, without a file that `if_absent` covers."""
    import scaffold_plan as sp
    from plan_part_rules import _makers, _skips
    task, covered, found = up["task"], [], {}

    def made(path, exact=False):
        maker = _makers(sp._file_key(path, up), up, finder)[1]
        return maker if maker and maker.kind in ("create", "bring") and (not exact or maker.key == sp._file_key(path, up)) else None

    def add(at, path, exact=False):
        maker = made(path, exact)
        if maker:
            found.setdefault((at, sp._file_key(path, up)), (at, path, maker.task))

    for at, step in sp._located(task, "steps", where):
        for spot, read in sp._located(step, "reads", at):
            for path in paths_of(read["path"], up) if sp._is_text(read.get("path")) else ():
                maker = made(path)
                if maker and sp._has(read, "if_absent"):
                    covered.append(sp._file_key(path, up))
                elif maker and not (_skips(maker.task, up, finder) or sp._has(maker.out, "when") or sp._has(maker.out, "split")):
                    add(spot, path)
    for at, out in sp._located(task, "outputs", where):
        old = out.get("moved_from") if out.get("action") == "move" else out.get("path") if out.get("action") in ("edit", "delete") else None
        for path in paths_of(old, up) if sp._is_text(old) and not sp._has(out, "when") else ():
            add(at, path)
    for at, kind, obj, around in _objects(task, "task", where, up):
        if kind == "check":
            for path in (path for text in obj["reads"] for path in paths_of(text, around)) if sp._is_texts(obj.get("reads")) else ():
                add(at, path)
        for key in SOURCES.get(kind, ()):
            for word in sp._words_of(_spread(obj[key], around)) if sp._is_text(obj.get(key)) else ():
                if sp._is_path_word(word):
                    add(at, word)
        for key in (*(("command",) if kind in ("check", "run") else ()), *OTHER_COMMANDS.get(kind, ())):
            if sp._is_text(obj.get(key)) and key not in SOURCES.get(kind, ()):
                command, inner = _spread(obj[key], around), {**around, "task": task}
                for look in _looks(command, obj, inner):
                    if made(look.key, exact=True) and opens_file(command, look.key, obj, inner):
                        add(at, look.key, exact=True)
    values = [(where, f"the value {name}", maker) for name, row in _facts_of(task, up).items()
              if (maker := str(row.get("made_by") or "").split(" ")[0]) in finder.tasks and not (sp._has(row, "value") and not sp._has(row, "on_drift"))]
    return [row for (_at, key), row in found.items() if not any(sp._below(key, path) is not None for path in covered)] + values


def gate_answers(spec, _config, root, tasks, errors, _notes):
    """No answer of a gate takes the input of a task away, and none leaves an item half done."""
    import scaffold_plan as sp
    from plan_cover_rules import _acting, _covers
    from plan_part_rules import PartFinder
    from plan_resolve_rules import RECEIVER_RE
    answers = list(_answers(tasks))
    if not answers:
        return
    finder, rows, told = PartFinder(spec, root, tasks), _rows_of(tasks), set()
    needs = {name: _needs(where, up, finder) for name, where, up in rows if up["pending"]}
    for _spot, gate, answer, skipped in answers:
        for name, found in needs.items():
            for at, what, maker in found if name not in skipped else ():
                if maker in skipped and (at, what) not in told:
                    told.add((at, what))
                    errors.append(f"{at}: {what} is missing after the answer {answer.get('value')} of the gate {gate.get('id')}, because {maker} makes it and does not run then. "
                                  "Say in `if_absent` of a read of it what the step then does, or let the answer send the work elsewhere")
    acting = []
    for item in sp._rows(spec, "items"):
        if item.get("kind") in WORK_KINDS and not sp._has(item, "owed_to") and sp._is_text(item.get("id")):
            names = {sp._numbered_id(up, up["task"]) for entry in sp._spec_strings(item.get("tasks")) for _where, up in _acting(entry, tasks) or ()}
            names |= {name for name, _where, up in rows for key in ("steps", "criteria") for row in sp._rows(up["task"], key) if item["id"].strip() in _covers(row)}
            acting.append((item["id"].strip(), names))
    for spot, gate, answer, skipped in answers:
        then = str(answer.get("then")).strip()
        rest = then[re.match(r"\S+", then).end():]
        others = {name for name in RECEIVER_RE.findall(rest) if name not in skipped}
        for item, names in acting:
            lost = sorted(names & skipped)
            if not lost or names <= skipped or others or any(sp._names_part(rest, word) for word in (item, item.rpartition(".")[2])):
                continue
            errors.append(f"{spot}: after the answer {answer.get('value')} of the gate {gate.get('id')} the item {item} is done only in part: {', '.join(sorted(names - skipped))} runs, and "
                          f"{', '.join(lost)} does not. Name in 'then' who does the rest of {item}, or give the item 'owed_to'")


# ---- a commit of the own session

def _prints_commit(command):
    """A command prints the id of a commit that git makes or knows here. The result of `git merge-base` is never the work of the session."""
    import scaffold_plan as sp
    parts = sp._scan(command).parts
    last = max((k for k, part in enumerate(parts) if list(map(str, part.bare[:1])) == ["git"] and len(part.bare) > 1), default=None)
    if last is None:
        return False
    verb, rest = str(parts[last].bare[1]), list(map(str, parts[last].bare[2:]))
    pipe = [str(part.bare[0]) for part in parts[last + 1:] if part.before in sp.PIPES and part.bare]
    if any(program not in CUTTERS for program in pipe):
        return False
    if verb == "rev-parse":
        return not any(":" in word or (word.startswith("-") and not re.match(r"--(?:short|verify|quiet|revs-only)\b|-q$", word)) for word in rest)
    if verb in ("log", "show", "rev-list"):
        whole = any(map(ID_FORMAT_RE.fullmatch, rest)) or (verb == "rev-list" and "--count" not in rest)
        return whole or bool(pipe and any(word == "--oneline" or ID_FORMAT_RE.match(word) for word in rest))
    return verb == "describe"


def _commits(up):
    """The task has a command that commits."""
    import scaffold_plan as sp
    task = up["task"]
    return any(list(map(str, part.bare[:2])) == ["git", "commit"] for step in sp._rows(task, "steps") for run in sp._rows(step, "runs") if sp._is_text(run.get("command"))
               for part in sp._scan(_spread(run["command"], up), sp._is_powershell(run, task)).parts)


def _first_edit(up, key):
    """The first step that writes a file, by the changes and the parts of the task, or None."""
    import scaffold_plan as sp
    from plan_change_rules import _change_steps
    task, found = up["task"], []
    outs = [out for out in sp._rows(task, "outputs") if sp._is_text(out.get("path")) and sp._below(key, sp._file_key(_plain(out["path"], up), up)) is not None]
    for change in sp._rows(task, "changes"):
        if any(home is out for home in sp._home_outputs(change, task, up) for out in outs):
            found += _change_steps(change, task, up)
    found += [source[0] for out in outs for part in sp._rows(out, "holds") if (source := sp._step_of(part))]
    return min(found, default=None)


def _revisions(command, row, up):
    """(fact, the command needs the work of the session in this commit, paths from the project root, the paths that it leaves out) for each commit that a
    git command names by a fact.

    A diff and a `git grep` without a path read each file below their folder.
    """
    import scaffold_plan as sp
    from plan_output_rules import _folder
    from plan_take_rules import _tree_of
    wanted = [text.strip() for text in sp._spec_strings(row.get("expect"))]
    for part in sp._scan(command, sp._is_powershell(row, up["task"])).parts:
        words = list(map(str, part.bare))
        if words[:1] != ["git"] or len(words) < 3:
            continue
        folder = sp._in_folder(_folder(row, up), part.folder)
        top = _tree_of(folder, up["site"].root)[0].removeprefix(" of ")
        verb, rest, named, held, typed, first = words[1], words[2:], [], [], [], True
        compares = verb.startswith("diff")
        same = "empty" in wanted or "= 0" in wanted or (bool({"--exit-code", "--quiet"} & set(rest)) and (not wanted or "exit 0" in wanted))
        for k, word in enumerate(rest):
            if word == "--":
                typed += rest[k + 1:]
                break
            if word.startswith("-") or (k and VALUE_OPTION_RE.fullmatch(rest[k - 1])):
                continue
            ends = RANGE_RE.fullmatch(word) if "{fact:" in word else None
            forms = [(REVISION_RE.fullmatch(end), place) for place, end in enumerate(ends.groups() if ends else [word])]
            for form, place in forms:
                if form:
                    path = (form["path"] or "")[1:]
                    held += [sp._in_folder(folder if re.match(r"\.\.?/", path) else top, path)] if path else []
                    is_old = form["left"] or (not place if ends else compares and first and not form["path"])
                    named.append((form["fact"].strip(), not is_old or (compares and same)))
            if any(form for form, _place in forms):
                typed = []  # what stood in front is the text of a search or another commit
            elif sp._is_path_word(word) or PATHSPEC_RE.fullmatch(word):
                typed.append(word)
            first = False
        left = []
        for word in typed:
            form = PATHSPEC_RE.fullmatch(word)
            signs = [sign.strip() for sign in (form["words"].split(",") if form["words"] is not None else form["signs"])] if form else []
            path = sp._in_folder(top if {"/", "top"} & set(signs) else folder, (form["path"] if form else word) or ".")
            (left if {"!", "^", "exclude"} & set(signs) else held).append(path)
        if not held and (compares or verb == "grep"):
            held = [(top if compares else folder) or "."]
        if any(re.search(r"[${]", path) for path in left):
            continue
        for fact, needs in named:
            yield fact, needs, held, left


def _at_commits(where, up):
    """(place, key, fact, paths, the paths that a command leaves out) for each field of a task that reads files at a commit which a fact holds."""
    import scaffold_plan as sp
    from plan_output_rules import _folder
    for at, kind, obj, around in _objects(up["task"], "task", where, up):
        for key in (*SOURCES.get(kind, ()), *(("part",) if kind == "read" else ())):
            form = AT_FACT_RE.fullmatch(obj[key]) if sp._is_text(obj.get(key)) else None
            if form:
                words = paths_of(str(obj.get("path")), around) if key == "part" else sp._words_of(_spread(form[1], around))
                yield at, key, form[2].strip(), [word for word in words if key == "part" or sp._is_path_word(word)], []
        if kind in ("check", "run") and sp._is_text(obj.get("command")):
            base, command = FACT_RE.fullmatch(str(obj.get("base")).strip()), FACT_RE.sub(lambda form: f"{{fact:{form[1].strip()}}}", _spread(obj["command"], around))
            own, told, named = base[1].strip() if base else None, set(), set()
            for fact, needs, paths, left in _revisions(command.replace("{base}", f"{{fact:{own}}}") if own else command, obj, up):
                named.add(fact)
                if needs and (fact, *paths, "", *left) not in told:
                    told.add((fact, *paths, "", *left))
                    yield at, "base" if fact == own else "command", fact, paths, left
            if own and own not in named:
                yield at, "base", own, [sp._in_folder(sp._in_folder(_folder(obj, up), part.folder), word) for part in sp._scan(command, sp._is_powershell(obj, up["task"])).parts
                                        for word in map(str, [*part.bare, *(target for sign, target in part.redirects if sign == "<")]) if sp._is_path_word(word)], []


def _is_left_out(key, left):
    """A pathspec leaves a file out: it names the file, a folder above it, or a pattern, whose `*` takes a `/` too."""
    from scaffold_plan import _below
    return any(fnmatch.fnmatchcase(key, form) for path in left if "*" in path or "?" in path for form in (path, path.removeprefix("**/"), f"{path}/*")) or any(
        path == "." or _below(key, path) is not None for path in left)


def own_commits(_spec, _config, root, tasks, errors, _notes):
    """No task reads a file at a commit that its own session has not made yet."""
    import scaffold_plan as sp
    rows = _rows_of(tasks)
    known = {name: (k, up) for k, (name, _where, up) in enumerate(rows)}
    for _name, where, up in rows:
        for at, key, fact, paths, left in _at_commits(where, up) if up["pending"] else ():
            row = sp._cited(f"fact:{fact}", up, up["task"]) or {}
            made = MADE_RE.fullmatch(str(row.get("made_by")).strip())
            place, maker = known.get(made[1], (0, None)) if made else (0, None)
            if maker is None or maker["session"] is not up["session"] or not _prints_commit(str(row.get("command"))):
                continue
            keys = {sp._file_key(path, up): "the whole tree" if path == "." else path for path in paths}
            left = [sp._file_key(path, up) for path in left]
            lacking = [path for file, path in keys.items() if not _is_left_out(file, left)] if _commits(maker) else []
            for name, _where, other in rows[:place + 1] if not lacking else ():
                if other["session"] is not up["session"]:
                    continue
                for file, path in keys.items():
                    for act in other["site"].acts:
                        if act.task != name or act.kind == "remove" or _is_left_out(act.key, left) or not _touches(_whole(file), Write(name, act.key, "new"), root):
                            continue
                        inside = sp._below(file, act.key) is not None
                        first = _first_edit(other, file if inside else act.key) if other is maker and made[2] else None
                        if other is not maker or not made[2] or (first and first <= int(made[2])):
                            lacking.append(path if inside else act.key)
            if lacking:
                errors.append(f"{at}: '{key}' reads {', '.join(dict.fromkeys(lacking))} at {{fact:{fact}}}, a commit that {made[1]} makes in this session, and the session commits only at its end, "
                              "so this commit lacks the work. Read the file as it stands, or record the commit in a step before the first edit and name that step in `made_by`")


# ---- the typed dependencies

def _target(entry, spec):
    """The numbers of the sprint, the session and the task that an entry of `depends_on` names, or None."""
    abbrev = f"{spec.get('abbrev')}{'-META' if spec.get('meta') else ''}"
    name = str(entry.get("task")).strip()
    form = PLACE_RE.fullmatch(name if name.startswith(f"{abbrev}-") else f"{abbrev}-{name}")
    return tuple(int(number) for number in form.groups()[1:] if number) if form and form[1] == abbrev else None


def _pairs(spec):
    from scaffold_plan import is_int
    rows = spec.get("parallel_pairs")
    return [set(pair) for pair in (rows if isinstance(rows, list) else []) if isinstance(pair, list) and all(map(is_int, pair))]


def _chain(start, end, needs):
    """The shortest way over the producers from one task to another, as [(task, producer, why)], or None."""
    queue, came = deque([start]), {start: None}
    while queue:
        name = queue.popleft()
        if name == end:
            steps = []
            while came[name]:
                steps.append((came[name][0], name, came[name][1]))
                name = came[name][0]
            return steps[::-1]
        for producer, why in needs.get(name, ()):
            if producer not in came:
                came[producer] = (name, why)
                queue.append(producer)
    return None


def dependencies(spec, config, root, tasks, errors, _notes):
    """Each typed dependency comes earlier, and the typed and the derived ones form no cycle."""
    import scaffold_plan as sp
    from plan_cover_rules import _number
    from plan_resolve_rules import _place
    rows = [(name, _number(name), where, up) for name, where, up in _rows_of(tasks)]
    rows, pairs, ahead, needs = [row for row in rows if row[1]], _pairs(spec), [], {}
    if not rows:
        return
    places, folder = {name: own for name, own, _where, _up in rows}, rows[0][3]["site"].folder
    for name, own, where, up in rows:
        for at, edge in sp._located(up["task"], "depends_on", where):
            to = _target(edge, spec)
            if not to or not sp._is_text(edge.get("task")) or not _place(edge["task"].strip(), spec, folder):
                continue  # the rule on ids reports it
            why = " ".join(str(edge.get("why")).split())
            for other, place in places.items():
                if place[:len(to)] == to and other != name:
                    needs.setdefault(name, []).append((other, why))
            if to >= own[:len(to)] or {to[0], own[0]} in pairs:
                ahead.append((at, name, own, to, edge["task"].strip(), why, up))
    where_of = {name: (where, up) for name, _own, where, up in rows}
    for name, held in causes_of(spec, tasks, root, config).items() if pairs else ():
        shared = {}
        for cause in held if name in places and where_of[name][1]["pending"] else ():
            place, maker = _number(cause.task), where_of.get(cause.task)
            if cause.kind in (*STATE, "before") and place and place[0] != places[name][0] and {place[0], places[name][0]} in pairs and (not maker or maker[1]["pending"]):
                shared.setdefault(cause.task, []).append(cause.text)
        for other, texts in shared.items():
            errors.append(f"{where_of[name][0]}: {name} {' and '.join(dict.fromkeys(texts))}, so it needs {other}, and the sprints of the two tasks run at the same time by `parallel_pairs`. "
                          "Take the two sprints out of `parallel_pairs`, or drop what the two tasks share")
    causes = causes_of(spec, tasks, root, config, imports=False)
    late = [(name, cause) for name, held in causes.items() for cause in held if name in places and cause.task in places and places[cause.task] > places[name]]
    if not ahead and not late:
        return  # each entry points to an earlier task, so there is no cycle
    for name, held in causes_of(spec, tasks, root, config).items():
        needs.setdefault(name, []).extend((cause.task, cause.text) for cause in held)
    told = set()

    def cycle(name, others, why):
        """The chain behind the first of these producers that needs the task itself, once for each cycle."""
        for other, chain in ((other, _chain(other, name, needs)) for other in others):
            if chain:
                members = frozenset([name, *(step[1] for step in chain)])
                new = members not in told
                told.add(members)
                return ", and ".join(f"{one} needs {two} ({text})" for one, two, text in [(name, other, why), *chain]), new
        return "", True

    for at, name, own, to, typed, why, up in ahead:
        chain = cycle(name, [other for other, place in places.items() if place[:len(to)] == to and other != name], why)[0]
        if not up["pending"]:
            continue
        reason = "which holds this task itself" if to == own[:len(to)] and len(to) < 3 else "which is this task itself" if to == own else (
            "which runs at the same time by `parallel_pairs`" if {to[0], own[0]} in pairs else "which is not earlier in the plan")
        errors.append(f"{at}: 'task' names {typed}, {reason}. " + (f"The entries form a cycle: {chain}. " if chain else "") + "Name an earlier task, session or sprint, or change the order")
    for name, cause in late:
        where, up = where_of[name]
        chain, new = cycle(name, [cause.task], cause.text)
        if chain and new and up["pending"]:
            errors.append(f"{where}: the order of the tasks forms a cycle: {chain}. Split one of these tasks, or drop what they share")
        elif not chain and places[cause.task][:2] != places[name][:2] and {places[cause.task][0], places[name][0]} not in pairs and up["pending"]:
            errors.append(f"{where}: this task {cause.text}, so it must come after {cause.task}, which stands in a later session. Move this task behind it")


# ---- which task has ended when another one starts

class Order:
    """The order that the typed entries, the shared things and the sprints give."""

    def __init__(self, spec, tasks, root, config):
        self.given, self.pairs, self.graphs = (spec, tasks, root, config), _pairs(spec), {}
        self.ups = {name: up for name, _where, up in _rows_of(tasks)}

    def _graph(self, imports):
        """({task: [(producer, why)]}, {session: the sessions whose state it needs}). Only a search with `imports` reads the repository."""
        import scaffold_plan as sp
        from plan_cover_rules import _number
        if imports not in self.graphs:
            spec, tasks, root, config = self.given
            needs, sessions = {}, {}
            for name, held in causes_of(spec, tasks, root, config, imports=imports).items():
                own = _number(name)
                # A thing that only keeps two tasks apart gives no order between two sessions.
                needs[name] = [(cause.task, cause.text) for cause in held if cause.kind in STATE or (own and (_number(cause.task) or ())[:2] == own[:2])]
                if own:
                    sessions.setdefault(own[:2], []).extend((place[:2], "") for cause in held if cause.kind in STATE and (place := _number(cause.task)))
            for name, up in self.ups.items():
                own = _number(name)
                for edge in sp._rows(up["task"], "depends_on") if own else ():
                    to = _target(edge, spec)
                    if to:
                        needs.setdefault(name, []).extend((other, "") for other in self.ups if other != name and (_number(other) or ())[:len(to)] == to)
                        sessions.setdefault(own[:2], []).extend((place, "") for place in (sessions_of_sprint(spec, to[0]) if len(to) == 1 else [to[:2]]) if place != own[:2])
                        if len(to) == 3 and to[:2] != own[:2]:
                            needs[name].append((f"{name.rsplit('-S', 1)[0]}-S" + "-".join(f"{number:02d}" for number in to), ""))
            self.graphs[imports] = needs, sessions
        return self.graphs[imports]

    def after(self, late, early):
        """The first task cannot start before the second one has ended."""
        from plan_cover_rules import _number
        one, two = _number(late), _number(early)
        if not one or not two or one == two:
            return False
        if one[0] != two[0]:
            return one[0] > two[0] and {one[0], two[0]} not in self.pairs
        for imports in (False, True):
            needs, sessions = self._graph(imports)
            if _chain(late, early, needs) or (one[1] != two[1] and _chain(one[:2], two[:2], sessions)):
                return True
        return False

    def ended(self, early, late):
        """The second task finds the work of the first one done, because this one has started already or comes before it."""
        return (early in self.ups and not self.ups[early]["pending"]) or self.after(late, early)

    def depths(self, inside):
        """{task: how many of these tasks must run one after another in front of it}, as the layers of a dispatch.

        A cycle, which another rule reports, ends the count.
        """
        needs, found = self._graph(True)[0], dict.fromkeys(inside, 0)
        for _round in inside:
            found = {name: max((found[other] + 1 for other, _why in needs.get(name, ()) if other in found and other != name), default=0) for name in found}
        return found

    def behind_gate(self, name, gate):
        """A task starts only after the answer to a gate."""
        from plan_cover_rules import _number
        if gate.blocks is None:
            return name not in gate.inside and any(self.after(name, other) for other in gate.inside)
        if name == gate.blocks or self.after(name, gate.blocks):
            return True
        if name not in gate.inside or _number(name) < _number(gate.blocks):
            return False
        depths = self.depths(gate.inside)
        return depths[name] >= depths[gate.blocks]

    def ahead_of_gate(self, name, gate):
        """A task has ended when somebody asks for the answer to a gate."""
        if gate.blocks is None:
            return name in gate.inside or any(self.ended(name, other) for other in gate.inside)
        if self.ended(name, gate.blocks):
            return True
        depths = self.depths(gate.inside) if name in gate.inside else {}
        return name in depths and depths[name] < depths[gate.blocks]


# A gate: its place, the object, the task that it blocks or None for the end of the session, the tasks of the session, and the objects around one of them.
Gate = namedtuple("Gate", "at row blocks inside up")


def _gates(rows):
    """Each `Gate` of a session of version 2 that nobody has answered yet."""
    import scaffold_plan as sp
    seen, found = set(), []
    for _name, where, up in rows:
        if id(up["session"]) in seen:
            continue
        seen.add(id(up["session"]))
        inside = {name: other for name, _where, other in rows if other["session"] is up["session"]}
        for at, row in sp._located(up["session"], "gates", where.rpartition(".")[0]):
            before = str(row.get("before")).strip()
            open_ = any(other["pending"] for other in inside.values()) if before == "session end" else before in inside and inside[before]["pending"]
            if open_:
                found.append(Gate(at, row, None if before == "session end" else before, tuple(inside), up))
    return found


# ---- a value and its use

def _uses_of(name, where, up, facts):
    """[(place, key, the number of the first step that uses it, or None)] of each field of a task that cites one of these facts."""
    import scaffold_plan as sp
    from plan_change_rules import _change_steps
    task, found = up["task"], []
    steps = [at for at, _step in sp._located(task, "steps", where)]
    early = {}  # the first step that runs a check or a criterion
    for k, step in enumerate(sp._rows(task, "steps"), 1):
        for text in sp._spec_strings(step.get("checks")):
            early.setdefault(text.strip(), k)
    criterion = None
    for at, kind, obj, _around in _objects(task, "task", where, up):
        number = next((k for k, place in enumerate(steps, 1) if at == place or at.startswith(f"{place}.")), None)
        if kind == "criterion":
            criterion = sp._criterion_id(obj, task)
        elif kind == "check":
            number = min((early[text] for text in (criterion, str(obj.get("id") or f"{criterion}.{int(at.rpartition('[')[2][:-1]) + 1}")) if text in early), default=None)
        elif kind == "change":
            number = max((step for step in _change_steps(obj, task, up) if sp.is_int(step)), default=None)
        elif kind == "effect":
            number = obj["step"] if sp.is_int(obj.get("step")) else None
        for key, value in obj.items():
            texts = [value] if isinstance(value, str) else [text for text in value if isinstance(text, str)] if isinstance(value, list) else []
            if any(fact.strip() in facts for text in texts for fact in FACT_RE.findall(text)) or (
                    "fact" in CITES.get(kind, {}).get(key, ()) and any(text.strip() in facts for text in texts)):
                found.append((at, key, number))
    return found


def made_values(spec, config, root, tasks, errors, _notes):
    """No task and no step uses a value before another one makes it, and each value that is handed on has a reader."""
    import scaffold_plan as sp
    rows, order, cited = _rows_of(tasks), Order(spec, tasks, root, config), set()
    for name, where, up in rows:
        facts = _facts_of(up["task"], up)
        for fact, row in facts.items():
            made = MADE_RE.fullmatch(str(row.get("made_by") or "").strip())
            if not made or made[1] != name:
                cited.add(fact)
            if not made or (made[1] == name and not made[2]) or (made[1] != name and order.ended(made[1], name)) or not PLACE_RE.fullmatch(made[1]):
                continue
            # A fact whose own text cites this one brings it along.
            through = {other for other in facts if other == fact or fact in _facts_of({"text": f"{{fact:{other}}}"}, up)}
            uses = _uses_of(name, where, up, through)
            if made[1] == name:
                for at, key, step in uses:
                    if (step or 0) > int(made[2]) or at.startswith(f"{where}.criteria["):
                        cited.add(fact)
                    if step and step < int(made[2]) and up["pending"]:
                        errors.append(f"{at}: '{key}' uses {{fact:{fact}}} in step {step}, and 'made_by' of the fact says that step {made[2]} makes it. "
                                      "Move the step that makes the value in front, or correct 'made_by'")
                continue
            if not up["pending"]:
                continue
            at, key = uses[0][:2] if uses else (where, None)
            errors.append(f"{at}: {f'{key!r}' if key else 'the task'} cites {{fact:{fact}}}, which {made[1]} makes, and nothing lets that task end before {name} starts. "
                          "Move the task that makes the value in front, or correct 'made_by' of the fact")
    for up in {id(up["session"]): up for _name, _where, up in rows}.values():  # a gate shows the value to somebody
        cited.update(_facts_of({"text": list(sp._spec_strings(up["session"].get("gates"), skip=None))}, up))
    if not any(up["pending"] for _name, _where, up in rows) or any(lacks_fields(up) for _name, _where, up in rows):
        return  # an author reads the own session while another one has no fields yet
    for at, fact in sp._located(spec, "facts", "plan"):
        if fact.get("kind") == "handoff" and sp._is_text(fact.get("id")) and fact["id"] not in cited:
            errors.append(f"{at}: no task cites the handoff {fact['id']} besides its maker, so nobody reads what {fact.get('made_by')} hands on. Cite it as {{fact:{fact['id']}}} in the task that uses it, "
                          "or remove the fact. When a later step of the maker uses it, let 'made_by' name the step that makes it")


def _cited_parts(spec, parts):
    """The names of the design parts that an item cites by the heading or by words of the part."""
    import scaffold_plan as sp
    from plan_question_types import within, words_of
    from plan_questions_spec import _part_in_source, _quote
    found = set()
    for item in sp._rows(spec, "items"):
        path, quote = _quote(item)
        for design, part in parts if path else ():
            if design.stands_for(path) and (_part_in_source(str(item["source"].get("part")), [part.name], strict=False) or within(words_of(quote), words_of(part.text))):
                found.add(part.name)
    return found


def read_by(spec, config, root, tasks, errors, _notes):
    """Each reader in a `value-path` table of the design is a design part that an item cites, an output or a file of today."""
    import scaffold_plan as sp
    from plan_case_rules import design_parts
    from plan_fields import _files
    from plan_question_types import names_nobody, plain, read_table
    ups = [up for _name, _where, up in _rows_of(tasks)]
    if not root or not any(up["pending"] for up in ups) or any(map(lacks_fields, ups)):
        return  # an item of a session without fields can still cite the reader
    parts = design_parts(spec, root)
    tables = [(design, part, part.answers["value-path"]) for design, part in parts if part.answers.get("value-path")]
    if not tables:
        return
    with sp._work_folder(root):
        cited = _cited_parts(spec, parts)
    outputs, files = {act.key for act in tasks[-1][2]["site"].acts if act.kind != "remove"}, []

    def is_file(word):
        key = word.replace("\\", "/").removeprefix("./").rstrip("/")
        if not key or key.startswith(".."):
            return False
        if (root / key).exists() or any(f"/{path}".endswith(f"/{key}") or sp._below(path, key) is not None for path in outputs):
            return True
        files.extend(_files(config, root) if not files else ())
        return any(f"/{path}".endswith(f"/{key}") for path in files)

    def in_file(piece, front):
        """A piece behind a file names a part of this file. A bare name counts when a name stands behind the file too, as in `parse.py: rows, keys`."""
        text = piece.strip(" `")
        return bool(IN_FILE_RE.fullmatch(text) or CODE_NAME_RE.fullmatch(text) or (re.fullmatch(r"\w+", text) and re.search(r"(?::|\s)\s*`?\w+(?:\(\))?`?\s*$", front.strip())))

    def target(link, folder):
        """The file that a markdown link names, from the root or from the folder of the design, or its text when it names a cited part or a heading."""
        text, path = link[1], link[2]
        if "\0" in text or path.startswith("#"):
            return text
        near = posixpath.normpath(posixpath.join(folder, path))
        return near if is_file(PLACE_IN_FILE_RE.sub("", near)) and not is_file(PLACE_IN_FILE_RE.sub("", path)) else path

    def names_file(word):
        word = word.rstrip(":")
        return any(sp._is_path_word(path) and is_file(path) for path in (word, PLACE_IN_FILE_RE.sub("", word)))

    for design, part, answer in tables:
        folder = posixpath.dirname(str(design.path).replace("\\", "/"))
        for row in read_table(answer, VALUE_COLUMNS)[0]:
            cell = plain(row["Read by"])
            if names_nobody(row["Read by"]):
                continue  # the question about this table asks for a name
            for name in sorted(cited, key=len, reverse=True):  # a name can hold the word `and`
                cell = re.sub(rf"(?<![\w-]){re.escape(name)}(?![\w-])", "\0", cell, flags=re.IGNORECASE)
            cell = LINK_RE.sub(lambda link, folder=folder: target(link, folder), cell)
            bare = cell
            while bare != (bare := REMARK_RE.sub(" ", bare)):
                pass
            front = ""  # the last reader, when it is a file
            for piece in READERS_RE.split(bare if re.search(r"[\w\0]", bare) else cell):
                known_file = any(map(names_file, sp._words_of(piece.replace("`", " "))))
                if not re.search(r"[\w\0]", piece) or "\0" in piece or known_file or (front and in_file(piece, front)):
                    front = piece if known_file else "" if "\0" in piece else front
                    continue
                front = ""
                known = next((other.name for _design, other in parts if other.name not in cited and sp._names_part(piece.lower(), other.name.lower())), None)
                errors.append(f"{design.path}: the part {part.name} says in 'Read by' that {piece.strip(' `')} reads the value {row['Value'].strip(' `')}, and " + (
                    f"no item cites the design part {known}. Add the item that asks for this part" if known else
                    "this is no design part that an item cites, no output and no file of today. Name one of these, or drop the reader"))


# ---- work that rests on something open

def _waits(rows, early, late):
    """A session from that of the first task to that of the second one has no fields yet, and these can give the order of the two."""
    from plan_cover_rules import _number
    one, two = _number(early), _number(late)
    return bool(one and two) and one[0] == two[0] and any(one[:2] <= (_number(name) or ())[:2] <= two[:2] and lacks_fields(up) for name, _where, up in rows)


def _stands(typed, own, name, gate, rows, order, root):
    """A part of a file, or a file that is a part of a folder, stands there when the gate asks: on the disk, or by a task ahead of the gate."""
    import scaffold_plan as sp
    part, files = typed.strip("# "), [own]
    inner = [] if typed.startswith("#") else [sp._file_key(part.strip("`"), rows[0][2]), sp._file_key(f"{own}/{part.strip('`')}", rows[0][2])]
    inner = [key for key in inner if sp._below(key, own)]
    if any(root and (root / key).exists() for key in inner) or any(
            out.get("action") != "delete" and sp._is_text(out.get("path")) and sp._file_key(_plain(out["path"], up), up) in inner and order.ahead_of_gate(other, gate)
            for other, _where, up in rows if inner and other != name for out in sp._rows(up["task"], "outputs")):
        return True
    for other, _where, up in rows:
        for out in sp._rows(up["task"], "outputs") if other != name else ():
            if not sp._is_text(out.get("path")) or sp._file_key(_plain(out["path"], up), up) != own or not order.ahead_of_gate(other, gate):
                continue
            if lacks_fields(up) or part in [str(row.get("name")).strip("# ") for row in sp._rows(out, "holds")] + [str(out.get("section") or "").strip("# ")]:
                return True
            files += [sp._file_key(_plain(out["moved_from"], up), up)] if sp._is_text(out.get("moved_from")) else []
    texts = [(root / file).read_text(encoding="utf-8", errors="replace") for file in files if root and (root / file).is_file()]
    return any(re.search(rf"^#+\s*{re.escape(part)}\s*$", text, re.MULTILINE) if typed.startswith("#") else sp._names_part(text, part) for text in texts)


def assumptions(spec, config, root, tasks, errors, _notes):
    """No task starts before the thing on which it rests is settled, and no gate asks before its text is written."""
    import scaffold_plan as sp
    from plan_cover_rules import _acting, _number
    rows, order = _rows_of(tasks), Order(spec, tasks, root, config)
    gates = _gates(rows)
    for at, item in sp._located(spec, "items", "plan"):
        by = str(item.get("settled_by") or "").strip()
        if item.get("kind") not in OPEN_KINDS or sp._has(item, "answer") or not by:
            continue
        gate = next((gate for gate in gates if str(gate.row.get("id")).strip() == by), None)
        if not gate and not _number(by):
            continue  # the rule on ids reports an unknown one, and a gate with an answer blocks nothing
        resting = {sp._numbered_id(up, up["task"]): up for entry in sp._spec_strings(item.get("tasks")) for _where, up in _acting(entry, tasks) or ()}
        for name, up in resting.items():
            if not up["pending"] or name == by or (order.behind_gate(name, gate) if gate else order.ended(by, name)):
                continue
            if _waits(rows, (gate.blocks or gate.inside[-1]) if gate else by, name):
                continue
            what = f"the gate {by}" if gate else by
            wait = by if not gate else gate.blocks or "the session of the gate"
            errors.append(f"{at}: {name} rests on the {item['kind']} {item.get('id')}, which {what} settles by 'settled_by', and nothing keeps it from starting before that. "
                          f"Move it behind {what}, and let its 'depends_on' name {wait}")
    for gate in gates:
        typed = _plain(str(gate.row.get("hands") or ""), gate.up)
        text = _spread(typed, gate.up)
        words = (path.rstrip(".:") for word in sp._words_of(typed) for path in paths_of(word, gate.up))
        keys = {sp._file_key(word, gate.up): word for word in words if sp._is_path_word(word)}
        handed = [(Use(_whole(key), word), word) for key, word in keys.items() if key != "."]
        for name, _where, up in rows:
            for out in sp._rows(up["task"], "outputs") if up["pending"] and handed else ():
                if not sp._is_text(out.get("path")):
                    continue
                path, held = _plain(out["path"], up), [str(part.get("name")).strip() for part in sp._rows(out, "holds")]
                own = sp._file_key(path, up)
                write = Out(Write(name, own, "new"), path, tuple(sp._spec_strings(out.get("endings"))) if sp.path_kind(path) == "folder" else ())

                def is_old(key, own=own, held=held):
                    """The file stands below the folder of the output today, and no part of the output names it."""
                    return bool(sp._below(key, own)) and bool(root) and (root / key).exists() and not any(sp._names_part(part, key.rpartition("/")[2]) for part in held)

                word = next((word for use, word in handed if _shares(use, write, root) and not is_old(use.look.key)), None)
                parts = [part for part in (*held, str(out.get("section") or "").strip()) if part.strip("# ") and sp._names_part(text, part.strip("# "))]
                if not word or order.ahead_of_gate(name, gate) or _waits(rows, name, gate.blocks or gate.inside[-1]):
                    continue
                if out.get("action") in ("create", "move") or (out.get("action") == "edit" and not all(_stands(part, own, name, gate, rows, order, root) for part in parts)):
                    errors.append(f"{gate.at}: 'hands' gives the user {word}, which {name} writes, and nothing lets that task end before the gate {gate.row.get('id')} asks. "
                                  f"Put the gate behind {name}, and let the task that it blocks depend on it")


# ---- the prerequisites of a session

def sessions_of_sprint(spec, number):
    """The numbers (sprint, session) of each session of a sprint."""
    import scaffold_plan as sp
    return [(number, session["number"]) for sprint in sp._rows(spec, "sprints") if sp.is_int(sprint.get("number")) and sprint["number"] == number
            for session in sp._rows(sprint, "sessions") if sp.is_int(session.get("number"))]


def prerequisites(spec, tasks, root, config):
    """{session id such as S01-02: the ids of the sessions whose state its tasks need, in one line} for the sessions of version 2."""
    import scaffold_plan as sp
    from plan_cover_rules import _number
    abbrev, found = f"{spec.get('abbrev')}{'-META' if spec.get('meta') else ''}", {}
    causes = causes_of(spec, tasks, root, config)
    for name, _where, up in _rows_of(tasks):
        own = _number(name)
        if not own:
            continue
        needed = found.setdefault(own[:2], set())
        for edge in sp._rows(up["task"], "depends_on"):
            to = _target(edge, spec)
            needed.update((sessions_of_sprint(spec, to[0]) or [to]) if to and len(to) == 1 else [to[:2]] if to else [])
        needed.update(place[:2] for cause in causes[name] if cause.kind in STATE and (place := _number(cause.task)))
    return {"S{:02d}-{:02d}".format(*own): ", ".join(f"{abbrev}-S" + "-".join(f"{number:02d}" for number in place) for place in sorted(needed) if place < own)
            for own, needed in found.items()}
