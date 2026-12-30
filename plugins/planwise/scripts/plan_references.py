#!/usr/bin/env python3
"""Print counts, member lists, owners, readers and sizes from the plan itself: the references that `substitute` of `plan_fields.py` writes.

* `{count:<list>}` and `{list:<list>}`: the length and the members of a list. The lists are closed. `criteria`, `checks`, `steps` and `outputs`
  belong to the task whose text it is. `tasks` and `sessions` count in the whole plan, and in one part of it with `of S01` or `of S01-02`.
  `items of <kind>` and `members of <fact>` name a kind of item and a fact. `rows of <first column>` is a table that an output of the task promises.
* `{owner:<item, path or fact>}`: the tasks that act on an item, the task that creates a file or else the first one that writes it, and the
  task that makes a fact. An item that another plan receives prints the receiver.
* `{readers:<path>}`: the tasks whose steps or checks read a path, a folder above it or a file below it, or `none`.
* `{size:<task, session, sprint or path>}`: thousands of tokens, as in `~12K`. A task has the total of `price`, and a session or a sprint the sum of its tasks.
* `{lines:<path>}`: the lines of a file.

A file has the size that the task receives. A file that nobody made before has the size that the tasks give it. The short id of a fact or an item of a
fields file counts in the texts of its own session.

`size_places(data)` lists each place of `{size:}` in the parts of a fields copy. `branches(fact)` gives the words of a fact with what follows each one.

What it cannot see: the members of a value that a command gives or that can move, and the files that a folder holds.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import re

from plan_fields import (
    BRACES_RE,
    _each,
    _plain,
    _session_id,
    _walk,
    price,
    version_of,
)
from plan_sizes import _disk_size, _sizes

LISTS = ("criteria", "checks", "steps", "outputs", "tasks", "sessions", "items of <kind>", "members of <fact>", "rows of <first column>")
FORMS = ("count:<list>", "list:<list>", "owner:<item, path or fact>", "readers:<path>", "size:<task, session, sprint or path>", "lines:<path>")
PART_RE = re.compile(r"(?:(?P<abbrev>[A-Z][A-Z0-9]*(?:-META)?)-)?S(?P<sprint>\d+)(?:-(?P<session>\d+)(?:-(?P<task>\d+))?)?")


class NoReference(Exception):
    """A reference names nothing. The text says why."""


class _Plan:
    """The plan around one text."""

    def __init__(self, spec, task, root):
        import scaffold_plan as sp
        self.spec, self.task, self.root, self._ups = spec, task, root, None
        self.rows = [({"plan": spec, "sprint": sprint, "session": session}, row) for _at, sprint in _each(spec, "sprints")
                     for _spot, session in _each(sprint, "sessions") for row in sp._rows(session, "tasks")]
        self.own = next((up for up, row in self.rows if row is task), None)

    def ups(self):
        if self._ups is None:
            from scaffold_plan import _found_config
            self.config = _found_config(self.root)
            self._ups = list(_walk(self.spec, self.config, self.root))
        return [up for kind, _at, up in self._ups if kind == "task"]

    def up(self):
        """The surroundings of the text, for the spelling of a path."""
        found = next((up for up in self.ups() if up["task"] is self.task), None) or next(iter(self.ups()), None)
        if found is None:
            raise NoReference("The plan holds no task of version 2")
        return found

    def named(self, key, name):
        """The entry of `facts` or `items` with an id, in the own session also with the short one, or None."""
        from scaffold_plan import _rows
        session = _session_id(self.own["sprint"], self.own["session"]) if self.own else None
        rows = {str(row.get("id")).strip(): row for row in _rows(self.spec, key)}
        return rows.get(f"{session}.{name}") or rows.get(name)

    def part(self, name):
        """The (up, task) rows of a task, a session or a sprint."""
        from scaffold_plan import is_int
        form = PART_RE.fullmatch(name)
        own = f"{self.spec.get('abbrev')}{'-META' if self.spec.get('meta') else ''}"
        if not form or form["abbrev"] not in (None, own):
            return []
        wanted = [int(form[key]) for key in ("sprint", "session", "task") if form[key]]
        numbers = [([up["sprint"].get("number"), up["session"].get("number"), row.get("number")], up, row) for up, row in self.rows]
        return [(up, row) for given, up, row in numbers if all(map(is_int, given[:len(wanted)])) and given[:len(wanted)] == wanted]


def _task_id(up, task):
    from scaffold_plan import _numbered_id
    return _numbered_id(up, task)


# ---- the lists

def _members(plan, name):
    """The members of a list as texts."""
    import scaffold_plan as sp
    word, _of, rest = name.partition(" of ")
    rest = rest.strip()
    if word in ("criteria", "checks", "steps", "outputs") and not rest:
        if plan.task is None:
            raise NoReference(f"The list {word} belongs to the text of a task")
        if word == "steps":
            return [str(k) for k, _step in enumerate(sp._rows(plan.task, "steps"), 1)]
        if word == "outputs":
            return [_plain(str(out.get("path")), {"plan": plan.spec}) for out in sp._rows(plan.task, "outputs")]
        names = [(sp._criterion_id(row, plan.task), row) for row in sp._rows(plan.task, "criteria")]
        return [own for own, _row in names] if word == "criteria" else [
            str(check["id"]) if sp._is_text(check.get("id")) else f"{own}.{k}" for own, row in names for k, check in enumerate(sp._rows(row, "checks"), 1)]
    if word in ("tasks", "sessions") and (rest or not _of):
        rows = plan.part(rest) if rest else plan.rows
        if rest and not rows:
            raise NoReference(f"The plan has no sprint, session or task {rest}")
        ids = [_task_id(up, row) for up, row in rows]
        return ids if word == "tasks" else list(dict.fromkeys(one.rpartition("-")[0] for one in ids))
    if word == "items" and rest:
        if rest not in sp.ITEM_KINDS:
            raise NoReference(f"No item has the kind {rest}. The kinds are {', '.join(sp.ITEM_KINDS)}")
        own = f"{_session_id(plan.own['sprint'], plan.own['session'])}." if plan.own else None
        return [str(row.get("id")).removeprefix(own or "\0") for row in sp._rows(plan.spec, "items") if row.get("kind") == rest]
    if word == "members" and rest:
        return _members_of_fact(plan, rest)
    if word == "rows" and rest:
        return _members_of_table(plan, rest)
    raise NoReference("")


def _members_of_fact(plan, name):
    import scaffold_plan as sp
    fact = plan.named("facts", name)
    if fact is None:
        raise NoReference(f"The plan holds no fact {name}")
    if fact.get("kind") == "words":
        return [_word(outcome)[0] for outcome in sp._rows(fact, "outcomes")]
    if sp._has(fact, "on_drift") or not isinstance(fact.get("value"), list):
        raise NoReference(f"The fact {name} {'can move' if sp._has(fact, 'on_drift') else 'has no list as its value'}, so cite {{fact:{name}}}")
    return [str(value) for value in fact["value"]]


def _members_of_table(plan, column):
    """The rows of a table that an output of the task promises in `rows`."""
    import scaffold_plan as sp
    if plan.task is None:
        raise NoReference("The rows of a table belong to the text of a task")
    entries = [entry.partition(":") for out in sp._rows(plan.task, "outputs") for entry in sp._spec_strings(out.get("rows"))]
    said = next((count.strip() for name, _colon, count in entries if name.strip() == column), None)
    if said is None:
        raise NoReference(f"No output of the task lists the rows of {column} in `rows`")
    form = re.fullmatch(r"items of (\S+)|= \{fact:([^{}]+)\}", said)
    if form and form[2]:
        raise NoReference(f"The task counts the rows of {column}, so cite {{fact:{form[2]}}}")
    row = next((row for row in sp._rows(plan.task, "criteria") if form and sp._criterion_id(row, plan.task) == form[1]), {})
    if isinstance(row.get("items"), list):
        return [str(value) for value in row["items"]]
    raise NoReference(f"Nobody knows the number of the rows of {column}{': the output promises at least 1' if said == '>= 1' else ''}")


# ---- the words of a fact

def _word(outcome):
    """(the word, its exit code or None, what follows) of one outcome."""
    form = re.fullmatch(r"(.*?)(?::\s*exit (\d+))?\s*", str(outcome.get("value")), re.DOTALL)
    return form[1], form[2], str(outcome.get("then"))


def makes_words(fact, task, own):
    """The task makes the words of a fact: `made_by` names it, or without `made_by` a verdict of the task takes its words from the fact."""
    from scaffold_plan import _has, _rows
    if _has(fact, "made_by"):
        return bool(own) and str(fact["made_by"]).split()[:1] == [own]
    names = [str(row.get("words")).strip() for row in _rows(task or {}, "verdicts")]
    return any(name in (fact.get("id"), f"{{fact:{fact.get('id')}}}") for name in names)


def branches(fact):
    """The words of a fact, each one with what follows it."""
    from scaffold_plan import _rows
    return "; ".join(f"{word}{f' (exit {code})' if code else ''}: {then}" for word, code, then in map(_word, _rows(fact, "outcomes")))


# ---- the tasks and the files

def _acts_for(plan, entry):
    """The ids of the tasks that an entry of `items[].tasks` stands for: its own, or those of the tasks that write into its folder."""
    import scaffold_plan as sp
    folder = re.fullmatch(r"writes:\s*(\S.*)", entry, re.DOTALL)
    if not folder:
        return [entry]
    ups = plan.ups()
    acts = ups[-1]["site"].acts if ups else []
    found = {act.task for up in ups for key in [sp._file_key(_plain(folder[1], up), up)] for act in acts if key == "." or sp._below(act.key, key) is not None}
    if not found:
        raise NoReference(f"No task writes into {folder[1]}, which the item names")
    return [name for up, row in plan.rows if (name := _task_id(up, row)) in found]


def _owner(plan, name):
    import scaffold_plan as sp
    item, fact = plan.named("items", name), plan.named("facts", name)
    if item:
        found = list(dict.fromkeys(name for entry in item["tasks"] for name in _acts_for(plan, entry.strip()))) if sp._is_texts(item.get("tasks")) else []
        found = found or [item["owed_to"].strip()] if found or sp._is_text(item.get("owed_to")) else []
        if not found:
            raise NoReference(f"No task acts on the item {name}")
        return ", ".join(found)
    if fact:
        makers = [_task_id(up, row) for up, row in plan.rows if fact.get("kind") == "words" and makes_words(fact, row, None)]
        if sp._is_text(fact.get("made_by")):
            makers = [fact["made_by"].split()[0]]
        if not makers:
            raise NoReference(f"No task makes the fact {name}")
        return ", ".join(makers)
    key, writes = sp._file_key(name, plan.up()), []
    for up in plan.ups():
        for out in sp._rows(up["task"], "outputs"):
            if not sp._is_text(out.get("path")) or out.get("action") == "delete":
                continue
            paths = [sp._file_key(path, up) for path in (_plain(out["path"], up), *sp._split_paths(out))]
            if any(sp._below(key, path) is not None for path in paths):
                writes.append((key not in paths, out.get("action") not in ("create", "move"), len(writes), _task_id(up, up["task"])))
    if not writes:
        raise NoReference(f"The plan holds no item and no fact {name}, and no task writes a file {name}")
    return min(writes)[3]


def _readers(plan, name):
    import scaffold_plan as sp
    key, found, known = sp._file_key(name, plan.up()), [], (plan.root / name).exists()
    for up in plan.ups():
        task = up["task"]
        paths = [read["path"] for step in sp._rows(task, "steps") for read in sp._rows(step, "reads") if sp._is_text(read.get("path"))]
        paths += [path for row in sp._rows(task, "criteria") for check in sp._rows(row, "checks") for path in sp._spec_strings(check.get("reads")) if path.strip() != "none"]
        keys = [sp._file_key(_plain(path, up), up) for path in paths]
        if any((sp._below(key, one), sp._below(one, key)) != (None, None) for one in keys):
            found.append(_task_id(up, task))
        known = known or any(sp._is_text(out.get("path")) and sp._file_key(_plain(out["path"], up), up) == key for out in sp._rows(task, "outputs"))
    if not found and not known:
        raise NoReference(f"Neither the disk nor a task has a file {name}")
    return ", ".join(found) or "none"


def _measured(plan, name):
    """(bytes, lines) of a file as the task of the text receives it, or behind the tasks that make it."""
    import scaffold_plan as sp
    if not plan.ups():
        size = _disk_size(plan.root / name)
        if (plan.root / name).is_file():
            return size
        raise NoReference(f"The disk has no file {name}")
    up = plan.up()
    key, last = sp._file_key(name, up), plan.ups()[-1]["task"]
    own = [(plan.task, True), (plan.task, False)] if up["task"] is plan.task else []
    for task, before in (*own, (last, False)):
        size = _sizes(plan._ups, key, task, plan.root, plan.config, before=before)
        if size and size[0]:
            return size
    if (plan.root / key).is_file():
        return 0, 0
    raise NoReference(f"Neither the disk nor a task has a file {name}")


def _size(plan, name):
    from read_limits import content_class_for_path, estimate_tokens
    from scaffold_plan import is_number
    if PART_RE.fullmatch(name):
        rows = plan.part(name)
        if not rows:
            raise NoReference(f"The plan has no sprint, session or task {name}")
        tokens = 0
        for up, task in rows:
            if version_of(plan.spec, up["session"]) == 2:
                tokens += price(plan.spec, up["session"], task, root=plan.root)["total"]
            else:
                tokens += 1000 * task["estimate_k"] if is_number(task.get("estimate_k")) else 0
    else:
        tokens = estimate_tokens(round(_measured(plan, name)[0]), content=content_class_for_path(name))
    return f"~{tokens / 1000:.0f}K" if tokens >= 9_950 else f"~{tokens / 1000:.1f}K"


def reference(name, spec, task, command, root):
    """The text for a reference such as `count:criteria`. Raises `NoReference` with the reason when it names nothing."""
    kind, _colon, rest = name.partition(":")
    if rest != rest.strip() or not rest:
        raise NoReference(f"The lists are {', '.join(LISTS)}" if kind in ("count", "list") else "")
    plan = _Plan(spec, task, root)
    rest = re.sub(r"\{fact:([^{}]+)\}", lambda m: f"{{fact:{(plan.named('facts', m[1].strip()) or {}).get('id', m[1])}}}", rest)
    rest = _plain(rest, {"plan": spec})
    if kind in ("count", "list"):
        try:
            found = _members(plan, rest)
        except NoReference as exc:
            raise NoReference(f"{exc}{'. ' if str(exc) else ''}The lists are {', '.join(LISTS)}") from None
        return str(len(found)) if kind == "count" else " ".join(found) if command else ", ".join(found) or "none"
    if kind == "lines":
        return str(round(_measured(plan, rest)[1]))
    return {"owner": _owner, "readers": _readers, "size": _size}[kind](plan, rest)


def size_places(data):
    """[{"place", "of"}] for each `{size:}` in the texts of a fields copy."""
    found = []

    def look(value, at):
        if isinstance(value, dict):
            for key in sorted(value):
                look(value[key], f"{at}.{key}" if at else key)
        elif isinstance(value, list):
            for k, row in enumerate(value):
                look(row, f"{at}[{k}]")
        elif isinstance(value, str) and "{size:" in value:
            found.extend({"place": at, "of": m["name"].partition(":")[2]} for m in BRACES_RE.finditer(value) if (m["name"] or "").startswith("size:"))
    look(data, "")
    return found
