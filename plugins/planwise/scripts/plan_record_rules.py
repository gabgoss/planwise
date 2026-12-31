#!/usr/bin/env python3
"""The record of changed values: which fields of a merged spec differ from the last fields copy of a session.

* `changes_of(old_copy, spec)`: the entries that `changed` of `plan_fields.py` returns. An object of a list is paired with its old one by its
  name, else by its content, else by its place.
* `_keep_changes(merged, last_copy, folder, errors)`: appends the entries to `<ABBREV>-value-changes.jsonl` in a folder. An entry that the
  record already holds as the last one of its field is not written again.

What it cannot see: a field that only the copy holds, because `derive` wrote it, and why the author changed a value.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import contextlib
import copy
import json
import re
import time

from plan_fields import (
    CITATION_RE,
    SESSION_PREFIX_RE,
    _each,
    _has_version_2,
    _session_id,
    changed,
    derive,
    repository_of,
)

# The keys that name an object of a list, and those by which one without a name is found again.
NAMED_BY = ("id", "path", "number", "name")
KNOWN_BY = ("text", "command", "method", "statement", "new", "old", "given", "value", "ask", "kind")


def changes_of(old_copy, spec):
    """The entries for the fields that differ from the last fields copy of a session."""
    from scaffold_plan import _numbered_id, _rows
    parts = [old_copy.get(key) for key in ("plan", "sprint", "session")] if isinstance(old_copy, dict) else [None]
    if not all(isinstance(part, dict) and part for part in parts) or not isinstance(spec, dict) or not _has_version_2(spec):
        return []
    found, own = [], _session_id(*parts[1:])
    tasks = [(_numbered_id({"plan": spec, "sprint": sprint, "session": session}, task), task)
             for _at, sprint in _each(spec, "sprints") for _spot, session in _each(sprint, "sessions") for _place, task in _each(session, "tasks")]

    def add(field, old, new, users):
        found.append({"field": field, "old": old, "new": new, "date": time.strftime("%Y-%m-%d"), "tasks": users})

    def rows(old, new, field, users):
        """Objects are paired by their name, else by their content, else by their place."""
        pairs, left = {}, list(range(len(old)))
        for test in (lambda k, j: next(((held := old[j].get(key, j + 1 if key == "number" else None)) == new[k][key] or (key == "path" and str(held).endswith(f"/{new[k][key]}"))
                                       for key in NAMED_BY if key in new[k]), False),
                     lambda k, j: next((new[k][key] == old[j].get(key) for key in KNOWN_BY if key in new[k]), False),
                     lambda k, j: k == j and not any(key in new[k] and key in old[j] for key in NAMED_BY)):
            for k in range(len(new)):
                hit = next((j for j in left if test(k, j)), None) if k not in pairs else None
                if hit is not None:
                    pairs[k] = hit
                    left.remove(hit)
        for k, row in enumerate(new):
            one = old[pairs[k]] if k in pairs else None
            name = next((obj[key] for key in NAMED_BY for obj in (one, row) if obj and obj.get(key) is not None), pairs.get(k, k) + 1)
            who = users
            if field.endswith(".tasks"):
                who = [task for task, obj in tasks if obj is row]
            elif field in ("plan.facts", "plan.items"):
                foreign = SESSION_PREFIX_RE.match(str(name))
                if one is None and foreign and foreign[1] != own:
                    continue  # the copy leaves out what its session does not use
                who = _users(row, spec, tasks)
            if one is None:
                add(f"{field}[{name}]", None, row, who)
            else:
                fields(one, row, f"{field}[{name}]", who)

    def fields(old, new, where, users):
        for key, value in new.items():
            was, field = old.get(key), f"{where}.{key}"
            if isinstance(value, dict) and isinstance(was, dict):
                fields(was, value, field, users)
            elif isinstance(value, list) and isinstance(was, list) and all(isinstance(row, dict) for row in (*value, *was)):
                rows(was, value, field, users)
            elif value != was and not (key == "adds_bytes" and _is_noted(value, old)):
                add(field, was, value, users)

    fields(parts[0], {key: value for key, value in spec.items() if key != "sprints"}, "plan", [])
    for _at, sprint in _each(spec, "sprints"):
        for _spot, session in _each(sprint, "sessions"):
            if own and _session_id(sprint, session) == own:
                fields(parts[1], {key: value for key, value in sprint.items() if key != "sessions"}, own.partition("-")[0], [])
                fields(parts[2], session, own, [name for name, task in tasks if any(task is row for row in _rows(session, "tasks"))])
    return found


def _is_noted(value, old):
    """The copy notes that its number of bytes comes from this typed growth."""
    front = re.match(r"-?[\d.]+ (?:lines?|(?=x ))", value) if isinstance(value, str) else None
    return front is not None and str(old.get("size_from")).startswith(front[0].strip())


def _users(row, spec, tasks):
    """The ids of the tasks that name or cite a fact or an item, also through another fact."""
    from scaffold_plan import _rows, _spec_strings

    def names(obj):
        return any(text.strip() in ids or ids & {m[2] for m in CITATION_RE.finditer(text)} for text in _spec_strings(obj, skip=None))

    ids, size = {row.get("id")} if isinstance(row.get("id"), str) else set(), 0
    while size != len(ids):
        size = len(ids)
        ids |= {fact["id"] for fact in _rows(spec, "facts") if isinstance(fact.get("id"), str) and names({**fact, "id": ""})}
    acts = [text.strip() for text in _spec_strings(row.get("tasks"))]
    return [name for name, task in tasks if name in acts or names(task)]


def _keep_changes(merged, last_copy, folder, errors):
    """Append the entries of `changed` to the record. `derive` rewrites typed values, so a field counts only when it still differs behind it."""
    import config_loader
    from scaffold_plan import config_root
    copies = [one for one in last_copy if isinstance(one, dict)] if isinstance(last_copy, list) else []
    found = [changed(one, merged) for one in copies]
    if not any(found):
        return
    top = repository_of(folder)
    config, later, entries = config_loader.find_config_upward(folder, stop_at=top) if top else None, copy.deepcopy(merged), {}
    derive(later, config_root(config) or top or folder, copies)
    for one, rows in zip(copies, found, strict=True):
        moved = {entry["field"] for entry in changed(one, later)} if rows else ()
        for entry in rows:
            if entry["field"] in moved and entry not in entries.setdefault(entry["field"], []):
                entries[entry["field"]].append(entry)
    path = folder / f"{merged.get('abbrev')}-value-changes.jsonl"
    try:
        data, former = path.read_bytes() if path.exists() else b"", {}
        for line in data.decode("utf-8", errors="replace").split("\n"):  # a value can hold a U+2028
            with contextlib.suppress(ValueError, AttributeError, TypeError):  # a cut line says nothing
                row = json.loads(line)
                former.setdefault(row.get("field"), []).append((row.get("old"), row.get("new")))
        new = [entry for field, rows in entries.items() for entry in rows if (entry["old"], entry["new"]) not in former.get(field, [])[-len(rows):]]
        if new:
            with path.open("ab") as file:
                file.write(b"\n" if data and not data.endswith(b"\n") else b"")
                file.write("".join(f"{json.dumps(entry, ensure_ascii=False)}\n" for entry in new).encode("utf-8"))
    except OSError as exc:
        errors.append(f"{path.name}: cannot keep the changed values in this file: {exc}")
