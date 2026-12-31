#!/usr/bin/env python3
"""The checks of `plan_checks.py` on a name or a value of the last build that a text still holds. Both need the bodies folder.

* old-form: a task id or the name of a plan file that the build manifest holds, in `files` or `stale`, and that no plan file of today has. At `lint` it
  also reports the old number of sessions or tasks of `plan_size` in a sentence that speaks of the whole plan. It refuses, and nobody can dismiss
  an error, so it leaves out a change log, a sentence that says that the name is an old one, an id inside a longer one, and a command that searches it.
* stale-copy: the old value or statement of a fact, an item or a claim, as `<abbrev>-value-changes.jsonl` gives it. Each value that a field once had
  counts, unless it is the value of today. A value under four characters is searched with its unit. A value that the words beside it call old, as in
  `formerly 1400 rows`, passes. It warns.

Both read the texts and commands of the plan, the files of `design`, and the plan files of each sprint that nobody started. A sprint is started when
the Recovery file of one of its sessions says so. `settle` keeps the open hits of a started sprint. A shared fact or item is read always. stale-copy
also reads the backlog items of `resolves` and `owed_to`. Without a manifest or a record a check adds the note `no earlier build` and gives no hit.

What it cannot see: a dropped file that the author deleted before the build, because the manifest then forgets it, a name in the text of a session of
version 1, the name of a folder, an old value in other words, a value that a fact lost with the fact itself, and that a fact with an old id
means another thing today.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import json
import posixpath
import re
from pathlib import Path

from lint_verification_gates import SEVERITY_ERROR, SEVERITY_WARNING
from parse_plans import normalize_status
from plan_design_checks import counts, design_texts, is_past, logged, sizes
from plan_settle import SPRINT_FIELD
from plan_texts import SAMPLE_FOLDER, Text, sample, texts_of, told

TASK_ID = re.compile(r"(?:[A-Z][\w-]*?-)?(S\d{2,}-\d{2,}-\d{2,})(?=-)")
SESSION_STATUS = re.compile(r"^\*\*Session Status:\*\*[ \t]*([^\r\n]*)", re.MULTILINE)
FIELD = re.compile(r"(?:plan\.)?(?P<list>facts|items)\[(?P<id>.+)\]\.(?P<key>value|statement)|(?P<session>S\d+-\d+)\.tasks\[(?P<task>\d+)\]\.claims\[(?P<claim>.+)\]\.(?P<last>value|statement)")


# ---- what both checks read

def session_status(text):
    """The status word of a session from the text of its Recovery file, or None without one."""
    found = SESSION_STATUS.search(text)
    return normalize_status(found[1].upper()) if found else None


def _started(plan):
    """The numbers of the sprints in which a session began."""
    from plan_checks import SESSION_FILE_RE
    found = {up["sprint"].get("number") for _where, up, _task in plan.tasks if not up.get("pending", True)}
    for name in plan.tree.names:
        place = SESSION_FILE_RE.fullmatch(name) if name.endswith("-Recovery.md") else None
        if place and session_status(plan.tree.text(name)) not in (None, "NOT_STARTED", "PENDING"):
            found.add(int(place[2]))
    return found


def _sprint_of(record):
    """The sprint that a text belongs to, or None for a text of the whole plan."""
    own = re.match(r"S(\d+)-", record.session) or SPRINT_FIELD.match(record.field)
    return int(own[1]) if own else None


def _commands(plan):
    """A `Text` for each typed command, less the gates of the config."""
    from plan_name_checks import SEARCHES
    for command in plan.commands:
        if command.kind != "gate" and not SEARCHES.search(command.text):
            place = plan.place(command.session, command.text)
            yield Text(place["file"], place["line"], command.session, command.field, command.text, "command", command.text, command.row, command.up.get("task") or None)


def _read(plan):
    """The texts of the sprints that nobody started, of the whole plan and of the design files. One `Text` for each sentence of a place."""
    designs = design_texts(plan, code=True)
    started = plan._once("started sprints", lambda: _started(plan))
    plan.left_out(name for name in (*plan.old, *(session.id for session in plan.sessions)) if int(name[1:].partition("-")[0]) in started)

    def made():
        from plan_name_checks import SEARCHES
        texts = [record for record in (*plan.texts_with_code, *_commands(plan)) if _sprint_of(record) not in started]
        return [record for record in (*texts, *designs) if record.kind != "code" or not SEARCHES.search(record.text)]
    return plan._once("texts of the open sprints", made)


def _in_history(plan, record):
    """The line stands in a change log of its plan file. A design file has lost these lines already."""
    names = plan._once("names of shown files", lambda: {plan.tree.shown(name): name for name in plan.tree.names})
    if record.file not in names or record.file.endswith(".json"):
        return False
    return record.line in plan._once(f"change log of {record.file}", lambda: logged(plan.tree.text(names[record.file])))


def _bodies_file(plan, name):
    return Path(plan.bodies_dir) / name


# ---- old-form

def _manifest(plan):
    """(the hashes of `files`, those of `stale`, the plan size or None) of the last build, or None with a note."""
    from plan_build import (
        MANIFEST_ERRORS,
        manifest_path,
        read_manifest,
        read_plan_size,
        read_stale,
    )
    try:
        path = manifest_path(_bodies_file(plan, "spec.json"), plan.spec)
        if path.is_file():
            files = {str(name).replace("\\", "/"): None for name in read_manifest(path)}
            try:
                stale = {str(name).replace("\\", "/"): None for name in read_stale(path)}
            except MANIFEST_ERRORS:
                stale = {}
            return files, stale, read_plan_size(path)
        why = f"{path.name} does not stand in the bodies folder"
    except MANIFEST_ERRORS as exc:
        why = f"the manifest cannot be read: {type(exc).__name__}: {exc}"
    plan.notes.append(f"old-form: no earlier build, because {why}")
    return None


def _old_names(plan, files, stale):
    """({an old id without its abbreviation or an old file name: what it was}, the names of today)."""
    # A dropped file stays on the disk, so a plan folder holds it still. A tree in memory holds the new files only.
    gone = {name for name in stale if name not in files} if plan.tree.folder else set()
    today = [posixpath.basename(name) for name in plan.tree.names if name not in gone]

    def ids(names):
        return {hit[1] for name in names if name.endswith(".md") and (hit := TASK_ID.match(name))}
    was = [posixpath.basename(name) for name in (*files, *stale) if name.endswith((".md", ".json"))]
    known, stood = ids(today), set(today)
    old = {name: "the task" for name in sorted(ids(was) - known)}
    old.update({name: "the plan file" for name in dict.fromkeys(was) if name not in stood})
    return old, today, gone


def _pattern(old, abbrev):
    """One pattern for all old names. A name of a file counts also without its ending."""
    ids = [name for name, what in old.items() if what == "the task"]
    files = [re.escape(name.rsplit(".", 1)[0]) for name, what in old.items() if what != "the task"]
    forms = [f"(?:{re.escape(abbrev)}-)?(?P<id>{'|'.join(map(re.escape, ids))})"] if ids else []
    forms += [f"(?P<file>{'|'.join(sorted(files, key=len, reverse=True))})(?:\\.(?:md|json))?"] if files else []
    return re.compile(rf"(?<![\w-])(?:{'|'.join(reversed(forms))})(?![\w-]|\.\w)")


def _old_form(plan):
    from plan_build import is_meta
    held = _manifest(plan)
    if held is None:
        return
    files, stale, size = held
    old, today, gone = _old_names(plan, files, stale)
    if old:
        abbrev = f"{plan.spec.get('abbrev')}{'-META' if is_meta(plan.spec) else ''}"
        pattern = _pattern(old, abbrev)
        stands = sorted({name.rsplit(".", 1)[0] for name in today}, key=len, reverse=True)
        for record in _read(plan):
            if not pattern.search(record.text):
                continue
            text = record.text
            for name in stands:  # an old name can be the front of a name of today
                text = text.replace(name, "\N{MIDDLE DOT}" * len(name))
            hits = [hit for hit in pattern.finditer(text) if not is_past(text, *hit.span())]
            if hits and not _in_history(plan, record):
                names = ", ".join(dict.fromkeys(hit[0] for hit in hits))
                yield told(plan, record, f"{names} stood in the last build, and no plan file of today has this name. Write the id or the name of today, or take it out")
    yield from _old_size(plan, size, sizes(plan, gone))


def _old_size(plan, size, held):
    """The old number of sessions or tasks in a sentence about the whole plan. The build writes the new size, so only `lint` can compare."""
    if plan.at != "lint" or not size:
        return
    now = {"session": sum(map(len, held.values())), "task": sum(sum(rows.values()) for rows in held.values())}
    was = {"session": size["sessions"], "task": size["tasks"]}
    moved = {noun for noun in now if now[noun] != was[noun]}
    for record in _read(plan) if moved else ():
        if record.kind in ("code", "command") or not re.search(r"session|task", record.text, re.IGNORECASE) or re.search(r"\bsprint[ -]?\d|\bS\d\d\b", record.text, re.IGNORECASE):
            continue
        for count in counts(record.text):
            if count.noun in moved and count.whole and count.number == was[count.noun] and not is_past(record.text, count.start, count.start + len(count.said)) and not _in_history(plan, record):
                yield told(plan, record, f"'{count.said}' was the size of the plan in the last build, and it has {now[count.noun]} {count.noun}{'' if now[count.noun] == 1 else 's'} today. Correct the number")
                break


# ---- stale-copy

def _record(plan):
    """The entries of the record of changed values, or None without one. A cut line says nothing."""
    path, rows = _bodies_file(plan, f"{plan.spec.get('abbrev')}-value-changes.jsonl"), []
    try:
        lines = path.read_bytes().decode("utf-8", errors="replace").split("\n")  # a text of the record can hold a U+2028
    except (FileNotFoundError, NotADirectoryError):
        return None
    except (OSError, ValueError) as exc:
        plan.incomplete(f"the record of changed values cannot be read: {type(exc).__name__}: {exc}")
        return []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and isinstance(row.get("field"), str) and "old" in row and "new" in row:
            rows.append(row)
    return rows


def _today(plan, field):
    """(the reference to write, the object, its value) for the field of an entry, or None when the plan has it no more."""
    from scaffold_plan import _rows
    place = FIELD.fullmatch(field)
    if not place:
        return None
    if place["list"]:
        row = next((row for row in _rows(plan.spec, place["list"]) if str(row.get("id")) == place["id"]), None)
        cite = f"{{fact:{place['id']}}}" if place["list"] == "facts" else f"{{item:{place['id']}}}"
        return (cite, row, row.get(place["key"])) if row else None
    for _where, up, task in plan.tasks:
        if plan.session_of(up) == place["session"] and task.get("number") == int(place["task"]):
            row = next((row for k, row in enumerate(_rows(task, "claims"), 1) if place["claim"] in (str(row.get("id")), str(k))), None)
            return (f"{{claim:{row.get('id') or place['claim']}}}", row, row.get(place["last"])) if row else None
    return None


def _forms(value, name, row):
    """The patterns of a value: the literal, else the number with its unit. A statement can break over two lines."""
    from plan_value_checks import _literal, _with_unit
    if isinstance(value, str) and len(value.split()) > 3:
        text = r"\s+".join(map(re.escape, value.strip().rstrip(".").split()))
        return [re.compile(rf"(?<!\w){text}(?!\w)", re.IGNORECASE)]
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return []
    return [re.compile(form) for form in (_literal(value), _with_unit(value, name, row)) if form]


def _list_spans(text, old, new):
    """The span from the first to the last old member, when the text holds each of them and differs from the list of today."""
    def stands(member):
        return re.search(rf"(?<![\w-]){re.escape(str(member))}(?![\w-])", text)
    hits = [stands(member) for member in old]
    if len(old) < 2 or not all(hits) or (all(map(stands, new)) and all(member in new for member in old)):
        return []
    return [(min(hit.start() for hit in hits), max(hit.end() for hit in hits))]


def _entries(plan, rows):
    """[(what a message names, the row of the plan, old, new, a function that gives the spans of the old value in a text)] for each value that a
    field had and has no more. A field that changed twice has two of them."""
    from scaffold_plan import _rows
    values = [(row, row.get(key)) for row, key in [*((fact, "value") for fact in _rows(plan.spec, "facts")), *((claim, "value") for _where, _up, task in plan.tasks for claim in _rows(task, "claims"))]]
    found = {}
    for entry in rows:
        old, today = entry["old"], _today(plan, entry["field"])
        if today is None or old in (None, "", []) or old == today[2]:
            continue
        cite, row, new = today
        if any(value == old and type(value) is type(old) and other is not row for other, value in values):
            continue  # the text can mean the other fact
        if isinstance(old, list) and isinstance(new, list):
            def spans(text, old=old, new=new):
                return _list_spans(text, old, new)
        elif forms := _forms(old, str(row.get("id") or ""), row):
            fresh = _forms(new, str(row.get("id") or ""), row)

            def spans(text, forms=forms, fresh=fresh):
                return [] if any(form.search(text) for form in fresh) else [hit.span() for form in forms for hit in form.finditer(text)]
        else:
            continue
        found[json.dumps([entry["field"], old], sort_keys=True, default=str)] = cite, row, old, new, spans
    return list(found.values())


def _backlog(plan):
    """The texts of the backlog items in `resolves` and `owed_to`."""
    from parse_backlog import find_item_file
    from plan_resolve_rules import ITEM_RE
    from scaffold_plan import _rows, _spec_strings
    typed = [*_spec_strings(plan.spec.get("resolves")), *(text for item in _rows(plan.spec, "items") for text in _spec_strings(item.get("owed_to")))]
    names = dict.fromkeys(name for text in typed for name in ITEM_RE.findall(text.partition(" because")[0]))
    files = {}
    for name in names if plan.config else ():
        try:
            if path := find_item_file(name, plan.config):
                files[Path(path).resolve()] = Path(path).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError, KeyError, TypeError) as exc:
            plan.incomplete(f"the backlog item {name} cannot be read: {type(exc).__name__}: {exc}")
    for path, text in files.items():
        old = logged(text)
        shown = path.relative_to(plan.root.resolve()).as_posix() if path.is_relative_to(plan.root.resolve()) else path.as_posix()
        yield from (record for record in texts_of(shown, text, code=True) if record.line not in old)


def _shown(value):
    text = ", ".join(map(str, value)) if isinstance(value, list) else str(value)
    return text if len(text) < 90 else f"{text[:87]}..."


def _holds(text, spans):
    """The text holds the old value at a place where its words do not call it old."""
    return any(not is_past(text, *span) for span in spans(text))


def _stale_copy(plan):
    rows = _record(plan)
    if rows is None:
        plan.unfinished.add("stale-copy")
        plan.notes.append("stale-copy: no earlier build that changed a value, because the bodies folder holds no record of changed values")
        return
    entries, seen = _entries(plan, rows), set()
    for record in (*_read(plan), *_backlog(plan)) if entries else ():
        for cite, row, old, new, spans in entries:
            # A statement can fill several sentences, so its paragraph is searched too, and only its first sentence is told.
            wide = isinstance(old, str) and len(old.split()) > 3 and record.whole.startswith(record.text)
            if row is record.row or not (_holds(record.text, spans) or (wide and _holds(record.whole, spans))) or (record.file, record.line, record.text, cite) in seen or _in_history(plan, record):
                continue
            seen.add((record.file, record.line, record.text, cite))
            name = cite.strip("{}").replace(":", " ")
            remedy = f"Write {cite}" if record.task and not cite.startswith("{item:") else "Correct the text"
            yield told(plan, record, f"the text holds the old value of the {name}, which was {_shown(old)} and is {_shown(new)} today. {remedy}, or dismiss the hit when it means another thing")


# ---- the list

_GONE = f"{SAMPLE_FOLDER}/ABC-S01-01-03-Sonnet-Three.md"
_MANIFEST = {"stale": {_GONE: "0" * 64}}
_ROWS = {"id": "rows", "kind": "value", "value": 1500, "from": "assumption"}
_MOVED = [{"field": "plan.facts[rows].value", "old": 1400, "new": 1500}]


def _step(text, **more):
    return sample({"steps": [{"text": text}]}, **more)


CHECKS = (
    {"id": "old-form", "versions": (2,), "moments": ("lint", "build"), "severity": SEVERITY_ERROR, "reads_notes": True, "run": _old_form,
     "bad": {**_step("Start after S01-01-03."), "manifest": _MANIFEST}, "good": {**_step("Start after S01-01-01."), "manifest": _MANIFEST}},
    {"id": "stale-copy", "versions": (2,), "moments": ("build",), "severity": SEVERITY_WARNING, "reads_notes": True, "run": _stale_copy,
     "bad": {**_step("Stop at 1400 rows.", facts=[_ROWS]), "record": _MOVED}, "good": {**_step("Stop at {fact:rows} rows.", facts=[_ROWS]), "record": _MOVED}},
)
