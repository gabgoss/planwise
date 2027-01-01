#!/usr/bin/env python3
"""Tell which typed fields and which answers a plan of version 2 still owes, and print them. `plan_build.py` offers `cmd_keys` and `cmd_lint` again.

An owed field that is absent is no wrong field. The spec lint and `load` of `plan_fields.py` give it as a `MissingField`, a text like each other
error, with the attributes `session`, `path` and `need`. Only `keys` and `lint` treat it apart. Every other command refuses it as an error.

What the two commands print for version 2, beside the lines that `plan_build.py` describes:

* `keys` prints one line for each task of version 2, and below it each question that the task owes already:
      fields={file} owed={names}
  `owed` holds paths below the task with commas between them, or `none`. The fields file need not exist.
* `lint` prints one line for each missing field of a session, at most 20 and then a line with the number of the others. `keys_missing` counts them all:
      FIELDS-MISSING: {session} {path}: {what it needs}
  `path` starts at the session, as in `task[0].steps[1].if_fails`, and is the name of the fields file when the file is missing.
* `lint` and `build` print one line for each open question. `PLAN` stands in place of the task for a question that the planner answers:
      ASK: {task} {question id}: {words} | about: {place} | answer: {where the answer goes}
  The line of a session in `lint` ends in `asks_open=<n>`.
* `lint` runs the checks of `plan_build_checks.py` when no other error stands. An error of one is a `LINT:` line, and an open warning an `OPEN:` line.
* A marker inside a pair `<!-- from: ... -->` is owed by a field, so neither command counts it as a body.

`keys` exits 2 while a question of the design or of the spec is open, also with --session. A question of a task changes no exit code there.
`lint` exits 1 for a missing field, an open question and an open warning. `lint --session` reads the fields file of this session alone. It leaves out each error that
rests on a session without all of its fields, and stores the answers of this session alone.

Functions:

* `missing_key(where, key, up, form, clause)`: the error of the spec lint for an absent key, a `MissingField` when the author of a session types it.
* `sessions_to_read(spec, state)`: the ids of the fields files that a command reads, or None for each one.
* `sort_out(found, fields, state, wanted)`: `(errors, notes)` for the errors of the readers, by the name of the reader. It puts the missing
  fields into `state["missing"]`, those of each session into `state["lacks"]`, and the sessions that lack one into `state["gone"]`.
* `fill_neutral(fields, lacks)`: the fields, where each missing one of `lacks` holds a neutral value. `with_names` of `plan_typed_build.py` calls it
  for the copy that the renderers get, so no missing field stops a render. A build refuses a missing field, and `fields` refuses a file with `NEUTRAL`.
* `open_questions(fields, root, config, state)`: a list of `Open(group, task, line, gates)`. `group` is the id of a session or `PLAN`.
* `mark_pairs(files, index, templates_dir)`: puts `paired` and `in_pairs` into the index of each document with a pair: the pairs that a section body
  would replace, by heading, and the markers inside a pair.
* `refuse(errors, state)`: prints the errors of a spec, for `lint` behind the missing fields.
* `cmd_keys(args)`, `cmd_lint(args)`: the two commands. They return the exit code.

An error of a rule about a task, a fact or an item that lacks a field of its author rests on that field, so it waits until the field stands there. An error about
a field of the planner, a key that nobody knows or the form of a value does not wait, and neither does one of a session whose fields file is missing.
Each command counts the errors that wait in one `NOTE:` line. A call for one session counts those that wait for a field of this session.

What it cannot see: whether an error rests on a missing field when its text names neither the session nor a missing reader. The rules of
`plan_lint_rules.py`, `plan_change_rules.py` and `plan_write_rules.py` that need a reading of the text report their absent keys as plain errors, and so
does an object of a fields file without an id, because nobody can tell its session.
This module imports the other scripts only inside its functions, because they import it.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import copy
import re
from collections import namedtuple
from pathlib import Path

PLAN = "PLAN"
SHOWN = 20  # the most FIELDS-MISSING lines of one session
DESIGN_ASK = "plan.design: ASK: "  # how the spec lint begins the line of an open question of a design file
IN_SESSION_RE = re.compile(r"(sprint\[\d+\]\.session\[\d+\])\.?(.*)", re.DOTALL)
STEP_RE = re.compile(r"(\w+)(?:\[\d+\])?")
SHARED_RE = re.compile(r"plan\.(facts|items)\[(\d+)\](.*)", re.DOTALL)
SESSION_ID_RE = re.compile(r"(S\d{2,}-\d{2,})\.")
UNREAD_RE = re.compile(r": (?:so )?nobody reads |, so nobody reads what ")  # an error that a later session with a reader settles
READERS = ("who-reads",)  # the questions that a later session with a reader settles
MISSING_RE = re.compile(r"([^:]+): missing required key '(\w+)'")
UNIT_RE = re.compile(r"sprint\[\d+\]\.session\[\d+\]\.task\[\d+\]|plan\.(?:facts|items)\[\d+\]")
NEUTRAL = "(this field is not typed yet)"
COUNTED = ("id", "number")  # the place in the list gives an absent one
COSTS = ("cost_expected", "cost_per_launch", "cost_total")  # no clause owes the last two while the first one is absent, and a sum reads all three
NEUTRAL_VALUES = {**dict.fromkeys(("text", "amount", "value", "from", "drift", "text or texts"), NEUTRAL), "texts": [NEUTRAL], "int": 1}
PAIR_RE = re.compile(r"\s*(?:> ?)*<!-- (/?)from: (\S+) -->\s*")

Open = namedtuple("Open", "group task line gates")


class MissingField(str):
    """The error text of an owed field of the author that is absent.

    `session` is an id such as `S01-02`. `path` starts at the session, as in `task[0].steps`, or names the missing fields file. `need` says what belongs there.
    `form` is the form of the value in `SCHEMA_2`, or None for a missing file.
    """

    def __new__(cls, text, session="", path="", need="", form=None):
        self = super().__new__(cls, text)
        self.session, self.path, self.need, self.form = session, path, need, form
        return self

    def line(self):
        return f"FIELDS-MISSING: {self.session} {self.path}: {self.need}"


# ---------------------------------------------------------------- the missing fields

def _what(form):
    """The words for a form of `SCHEMA_2`."""
    from scaffold_plan import FORMS
    if isinstance(form, tuple):
        return f"one of {', '.join(form)}"
    if form in FORMS:
        return FORMS[form][0]
    below = re.search(r"[\[{](.+)[\]}]", form or "")
    if not below:
        return "a value"
    return f"a list with at least one {below[1]}" if form.startswith("[") else f"an object of the kind {below[1]}"


def _of_author(path, key):
    """Whether the author of a session types the key of the object at a path such as `task[0].outputs[1]`."""
    from plan_fields import AUTHOR_KEYS
    steps = [*(STEP_RE.match(step)[1] for step in path.split(".")[1:]), key]
    if steps[0] == "outputs" and len(steps) > 1:
        return steps[1] in AUTHOR_KEYS["output"]
    return steps[0] in AUTHOR_KEYS["task"]


def missing_key(where, key, up, form, clause):
    """The error for an absent key. `up` maps the kinds of the objects around it to these objects, and `clause` is the one that owes the key."""
    from plan_fields import _session_id
    from scaffold_plan import ALWAYS, _rows
    why = "" if clause == ALWAYS else f" (owed when {clause.text})"
    text, need = f"{where}: missing required key '{key}'{why}", f"{_what(form)}{why}"
    if (place := IN_SESSION_RE.fullmatch(where)) and place[2].startswith("task[") and _of_author(place[2], key):
        if name := _session_id(up.get("sprint") or {}, up.get("session") or {}):
            return MissingField(text, name, f"{place[2]}.{key}", need, form)
    elif place := SHARED_RE.fullmatch(where):
        ids = [str(row.get("id")) for row in _rows(up.get("plan") or {}, place[1])]
        own = up.get(place[1][:-1])
        if own and (name := SESSION_ID_RE.match(str(own.get("id")))):
            nth = sum(one.startswith(name[0]) for one in ids[:int(place[2])])
            return MissingField(text, name[1], f"{place[1]}[{nth}]{place[3]}.{key}", need, form)
    return text


def fill_neutral(fields, lacks):
    """Give each missing field of `lacks` a neutral value in the merged `fields`, in place, so that the renderers read a whole object.

    A list, an object and a word of a closed list stay absent, because each renderer knows an object without one. An entry of
    `omit_sections` that lacks a key goes, because no neutral name is a block of the template. Only the render may get these fields.
    """
    from plan_fields import _sessions
    from scaffold_plan import _field_at, _has, _place_of, _rows
    for error in lacks:
        found = MISSING_RE.match(error)
        value = NEUTRAL_VALUES.get(error.form)
        place = _place_of(found[1], ()) if found and value is not None and found[2] not in COUNTED else None
        held = _field_at(fields, place) if place is not None else None
        if held and isinstance(held[0], dict):
            keys, value = (COSTS, "0 USD") if found[2] in COSTS else ([found[2]], value)
            held[0].update({key: copy.deepcopy(value) for key in keys if key == found[2] or not _has(held[0], key)})
        if held and found[1].rpartition(".")[2].startswith("omit_sections["):
            _field_at(fields, place[:-1])[0][place[-1]] = None
    for session in (session for _at, _name, session in _sessions(fields)) if lacks else ():
        for task in _rows(session, "tasks"):
            if isinstance(task.get("omit_sections"), list):
                task["omit_sections"] = [row for row in task["omit_sections"] if row is not None]
    return fields


def sessions_to_read(spec, state):
    """The session of a `keys` or `lint` call as a list, empty for one without a fields file, or None for each session of the plan."""
    from plan_fields import _sessions, version_of
    one = (state or {}).get("session")
    if not one or one == PLAN:
        return None
    return [name for _at, name, session in _sessions(spec) if name == one and version_of(spec, session) == 2]


def _names(error, sessions, abbrev):
    """The text names a session of the list, or one of its tasks, facts or items. An id with the abbreviation of another plan is none of them."""
    own = rf"(?:(?<![A-Za-z0-9])(?<![A-Za-z0-9]-)|(?<![\w-]){re.escape(str(abbrev))}-(?:META-)?)"
    return bool(sessions) and bool(re.search(rf"{own}(?:{'|'.join(map(re.escape, sessions))})(?!\d)", error))


def _of_fields(error, unit):
    """The error is about what the author typed in this task, fact or item. An error about a field of the planner, or about the form of a value, is not."""
    from scaffold_plan import FORMS
    where, _sep, said = error.partition(": ")
    forms = "|".join(map(re.escape, ("one of ", "a list of objects", "an object", "a non-empty string or an object", *(form[0] for form in FORMS.values()))))
    if re.match(rf"missing required key|unknown key|key '|expected an object|'\w+' must be (?:{forms})", said):
        return False
    path, key = f"task[0]{where.removeprefix(unit)}", re.search(r"'(\w+)'", said)
    if unit.startswith("plan.") or (key is None and path == "task[0]"):
        return True
    return _of_author(path, key[1] if key else "")


def _rests(reader, error, places, gone, units, abbrev):
    """An error rests on a field that is not typed yet. `units` maps each task, fact and item that lacks a field to its session."""
    place = IN_SESSION_RE.match(error)
    own = places.get(place[1]) if place else None
    others = [name for name in gone if name != own]
    if reader == "resolve":
        return own in gone or _names(error, others, abbrev) or bool(gone and UNREAD_RE.search(error))
    if reader not in ("derive", "lint_spec"):
        return False
    if _names(error, others, abbrev) if reader == "derive" else any(f"{name}." in error for name in others):
        return True
    if not (unit := UNIT_RE.match(error)) or not _of_fields(error, unit[0]):
        return False
    return unit[0] in units or any(name == own and at.startswith("plan.") for at, name in units.items())  # a task can cite a fact that lacks a field


def sort_out(found, fields, state, wanted):
    """(the errors of a plan, notes). `found` maps the name of each reader to its errors. A build gets each missing field as an error."""
    from plan_fields import _sessions
    errors = list(dict.fromkeys(error for rows in found.values() for error in rows))
    if state is None:
        return errors, []
    if "command" not in state:
        return [error for error in errors if not error.startswith(DESIGN_ASK)], []
    broken = {name for _at, name, _session in _sessions(fields)
              if any(f"-fields-{name}.json: cannot read this file" in error for error in found["load"])}
    missing = [error for error in errors if isinstance(error, MissingField)]
    gone = list(dict.fromkeys([error.session for error in missing] + sorted(broken)))
    state["gone"] = gone
    state["missing"] = [error for error in missing if error.session not in broken and (wanted is None or error.session in wanted)]
    state["lacks"] = missing
    unread = {error.session for error in missing if error.form is None} | broken  # nobody typed a field there, so an error is about the shared spec
    units = {unit[0]: error.session for error in missing if error.session not in unread and (unit := UNIT_RE.match(error))}
    told_of = [name for name in gone if wanted is None or name in wanted]
    places, kept, rest = {at: name for at, name, _session in _sessions(fields)}, [], 0
    for reader, rows in found.items():
        for error in rows:
            if isinstance(error, MissingField) or error.startswith(DESIGN_ASK):
                continue
            if _rests(reader, error, places, gone, units, fields.get("abbrev")):
                # A call for one session reads no other one, so only the fields that this session lacks are told.
                rest += _rests(reader, error, places, told_of, {at: name for at, name in units.items() if name in told_of}, fields.get("abbrev"))
            else:
                kept.append(error)
    told = [f"{rest} error(s) that rest on the missing fields of {', '.join(told_of)} are left out. Each one that still holds prints when the fields stand there"]
    return list(dict.fromkeys(kept)), told if rest else []


def refuse(errors, state):
    """Print the errors of a spec of version 2. Return None, as `refuse_errors` of `plan_build.py` does."""
    from plan_build import refuse_errors
    if (state or {}).get("command") == "lint":
        _print_missing(state.pop("missing", ()))
    return refuse_errors(errors, "spec lint", "correct the spec or the fields file, then re-run this command.")


def _print_missing(rows):
    """At most `SHOWN` lines for each session."""
    for name in dict.fromkeys(row.session for row in rows):
        own = [row for row in rows if row.session == name]
        print("\n".join(row.line() for row in own[:SHOWN]))
        if len(own) > SHOWN:
            print(f"FIELDS-MISSING: {name} +{len(own) - SHOWN} more")


# ---------------------------------------------------------------- the open questions

def _asker(ask, fields):
    """(the session, the id of the task) that owes an answer, or `PLAN` twice for the planner."""
    from plan_fields import _each, _session_id
    from scaffold_plan import _numbered_id
    place = re.match(r"(sprint\[\d+\])\.(session\[\d+\])\.(task\[\d+\])", ask.about)
    if ask.who == "planner" or not place:
        return PLAN, PLAN
    sprint = dict(_each(fields, "sprints"))[place[1]]
    session = dict(_each(sprint, "sessions"))[place[2]]
    task = dict(_each(session, "tasks"))[place[3]]
    return _session_id(sprint, session), _numbered_id({"plan": fields, "sprint": sprint, "session": session}, task)


def open_questions(fields, root, config, state):
    """Each open question that a command prints, those of the planner first. A design file that nobody can read gives none, because the lint names it.

    With a session that lacks a field, a question that a later reader settles is left out for each task before that session.
    """
    from plan_fields import _sessions
    from plan_questions import DesignError, owed
    from scaffold_plan import _work_folder
    order = [name for _at, name, _session in _sessions(fields)]
    last = max((order.index(name) for name in state.get("gone", ()) if name in order), default=-1)
    found = []
    for moment in ("design", "spec", "tasks"):
        try:
            with _work_folder(Path(root)):
                asks = owed(fields, moment, config=config)
        except (DesignError, OSError, UnicodeDecodeError):
            continue
        for ask in asks:
            group, task = _asker(ask, fields) if moment == "tasks" else (PLAN, PLAN)
            if ask.id in READERS and group in order and order.index(group) < last:
                continue
            lacks = f" | missing: {'; '.join(ask.missing)}" if moment == "design" else ""
            line = " ".join(f"ASK: {task} {ask.id}: {ask.words} | about: {ask.about}{lacks} | answer: {ask.goes_to}".split())
            found.append(Open(group, task, line, moment != "tasks"))
    return sorted(found, key=lambda ask: ask.group != PLAN)


# ---------------------------------------------------------------- the pairs of a document

def mark_pairs(files, index, templates_dir):
    """Tell the lint which sections and which markers of a document the typed fields fill. A document of version 1 has no pair."""
    import plan_build as pb
    sets = pb.sp.template_heading_sets(templates_dir)
    for rel, text in files.items():
        info = index.get(pb.doc_id(rel))
        if info is None or "<!-- from: " not in text:
            continue
        lines, spans, opened = text.split("\n"), [], {}
        for k, line in enumerate(lines):
            if pair := PAIR_RE.fullmatch(line):
                if not pair[1]:
                    opened[pair[2]] = k
                elif pair[2] in opened:
                    spans.append((opened.pop(pair[2]), k, pair[2]))
        spans.sort()
        levels, paired, inside, seen = pb.heading_levels(lines, sets[pb.sp.file_kind(rel)][0]), {}, set(), {}
        for k, level in levels.items():
            end = pb.section_end(lines, levels, k)
            if level > 1 and (names := [name for first, last, name in spans if first < end and last > k]):
                held = paired.setdefault(pb.heading_text(lines[k]), [])
                held += [name for name in names if name not in held]
        for k, line in enumerate(lines):
            for name in map(pb.sp.norm, pb.MARKER_RE.findall(line)):
                seen[name] = seen.get(name, 0) + 1
                if any(first < k < last for first, last, _name in spans):
                    inside.add((name, seen[name]))
        info.update(paired=paired, in_pairs=inside)


def _open_pairs(docs, index, session):
    """One line for each marker inside a pair that nothing fills. The build refuses such a slot."""
    from plan_build import missing_keys, session_of
    return [f"NOTE: doc={doc} marker={name} [{k}]: a pair of typed fields holds this marker, so no body is owed. The build refuses the open slot. "
            "Type the field that fills it" for doc, info in index.items() if info.get("in_pairs") and session in (None, session_of(doc))
            for name, k, _h2, _h3 in missing_keys(docs.get(doc), {**info, "in_pairs": ()}) if (name, k) in info["in_pairs"]]


# ---------------------------------------------------------------- the commands

def _fields_lines(doc, spec, state):
    """The `fields=` line of a task of version 2 and its open questions; nothing for another document."""
    from plan_fields import _each, _session_id, version_of
    fields = state.get("fields")
    for _at, sprint in _each(fields, "sprints") if fields else ():
        for _spot, session in _each(sprint, "sessions"):
            name = _session_id(sprint, session)
            for at, task in _each(session, "tasks") if version_of(fields, session) == 2 else ():
                if doc == f"{name}-{task['number']:02d}":
                    names = [row.path.removeprefix(f"{at}.") for row in state["missing"] if row.session == name and row.path.startswith(f"{at}.")]
                    return [f"  fields={spec['abbrev']}-fields-{name}.json owed={','.join(names) or 'none'}",
                            *(ask.line for ask in state["asks"] if ask.group == name and ask.task.endswith(f"-{doc}"))]
    return []


def cmd_keys(args):
    import plan_build as pb
    state = {"command": "keys", "session": args.session}
    ready = pb.render_command(args, state=state)
    if ready is None:
        return 2
    _caps, spec, _core, _files, index = ready
    figures = pb.task_figures(spec)
    total = 0
    shown = 0
    for doc, info in index.items():
        if args.session and pb.session_of(doc) != args.session:
            continue
        shown += 1
        filled = set(figures.get(doc, (None, {}))[1])  # the spec fills these, so no body is needed
        markers = [m for m in pb.missing_keys(None, info) if m[0] not in filled]
        total += len(markers)
        print(f"doc {doc} markers={len(markers)}")
        counts = {}
        for name, _k, _h2, _h3 in markers:
            counts[name] = counts.get(name, 0) + 1
        for name, count in counts.items():
            print(f"  marker {name} count={count}")
        print(f"  headings: {' | '.join(info['headings'])}")
        for line in _fields_lines(doc, spec, state):
            print(line)
    asks = [ask for ask in state.get("asks", ()) if ask.group == PLAN]
    for ask in asks:
        print(ask.line)
    sessions, tasks = pb.plan_size(spec)
    agents = {"agents_delegated": sessions, "agents_workflow_max": len(spec["sprints"]) + 3 * sessions}
    config = pb.render_config(args)
    if config is not None:
        print(pb.planned_line(spec, config, agents))
    print(f"plan_size sessions={sessions} tasks={tasks} {' '.join(f'{key}={n}' for key, n in agents.items())}")
    print(f"fill_markers={total} docs={shown}")
    return 2 if any(ask.gates for ask in asks) else 0


def cmd_lint(args):
    import plan_build as pb
    import plan_build_checks as build_checks
    state = {"command": "lint", "session": args.session}
    ready = pb.render_command(args, state=state)
    if ready is None:
        _print_missing(state.get("missing", ()))  # a render that a missing field stopped
        return 2
    _caps, spec, core, files, index = ready
    if not Path(args.bodies_dir).is_dir():
        print(f"REFUSED: {args.bodies_dir} is not a folder. Fix: pass the folder that holds the bodies files.")
        return 2
    docs, load_errors, _figures = pb.load_all_bodies(args.spec, args.bodies_dir, core, index, spec)
    manifest = pb.manifest_path(args.spec, spec)
    known, unrecorded = pb.marker_record(manifest)
    granted = pb.granted_table(manifest)
    typed, told = state.get("typed", spec), []
    load_errors = [*load_errors, *((args.session or PLAN, line) for line in pb.typed_build.keep_answers(state, args.bodies_dir))]
    if args.session in (None, PLAN):
        errors, told = pb.item_links.decision_errors(typed, args.bodies_dir)
        load_errors = [*load_errors, *((PLAN, line) for line in errors)]
    lines, rows = pb.lint_bodies(index, docs, load_errors, args.session, known, granted, unrecorded, typed)
    warned = []
    if state.get("fields") and lines:
        told = [*told, "the checks did not run, because of the errors of this call"]
    elif state.get("fields"):
        faults, warned, more = build_checks.lint_checks(args, state, core, files, docs)
        told = [*told, *more]
        for group, line in faults:
            lines.append(line)
            next((row for row in rows if row["group"] == group), rows[0])["errors"] += 1
    for line in lines:
        print(f"LINT: {line}")
    missing = state.get("missing", [])
    for row in rows:
        for line in row["missing"][:pb.DETAIL_LIMIT]:
            print(f"MISSING: {line}")
        if len(row["missing"]) > pb.DETAIL_LIMIT:
            print(f"MISSING: +{len(row['missing']) - pb.DETAIL_LIMIT} more")
        own = [field for field in missing if field.session == row["group"]]
        _print_missing(own)
        row["fields"] = len(own)
    # Both reports go before the summary lines, which stay last.
    notes = pb.ignored_report(docs, index, args.session) + pb.unasked_report(docs, index, known, args.session, granted,
                                                                             unrecorded) + _open_pairs(docs, index, args.session)
    for line in [f"NOTE: {line}" for line in told] + notes + pb.added_report(rows, manifest, unrecorded):
        print(line)
    asks = [ask for ask in state.get("asks", ()) if args.session in (None, ask.group)]
    for ask in asks:
        print(ask.line)
    for line in warned:
        print(line)
    new = typed_sessions(state)
    for row in rows:
        if row["group"] == PLAN:
            print(f"plan missing={row['keys_missing']} errors={row['errors']}")
        else:
            counted = f" asks_open={sum(ask.group == row['group'] for ask in asks)}" if row["group"] in new else ""
            print(f"session={row['group']} keys_missing={row['keys_missing'] + row['fields']} errors={row['errors']}{counted}")
    if lines:
        return 2
    return 1 if asks or warned or any(row["keys_missing"] or row["fields"] for row in rows) else 0


def typed_sessions(state):
    """The ids of the sessions of version 2."""
    from plan_fields import _sessions, version_of
    fields = state.get("fields")
    return {name for _at, name, session in _sessions(fields) if version_of(fields, session) == 2} if fields else set()
