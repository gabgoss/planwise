#!/usr/bin/env python3
"""Read the typed fields of a plan of version 2, merge them, and refuse entries that contradict each other.

The planner types the shared spec. The author of a session types the fields file `<ABBREV>-fields-SXX-YY.json` in the
bodies folder:

    {"facts": [...], "items": [...], "tasks": [{"number": 1, "steps": [...], "outputs": [{"path": "<path>", "holds": [...]}]}]}

`number` says which task of the spec an entry completes, and `path` which output. An entry holds no other key of the planner. `AUTHOR_KEYS` lists the keys of the author.

Functions:

* `version_of(spec, session=None)`: 1 or 2. The number of the session wins over the number of the plan.
* `read_json(path)`: the value of a JSON file and its errors. A key that stands twice in one object is an error.
* `load(spec, bodies_dir, sessions=None, last_copy=None)`: `(merged spec, errors)`. The given spec stays as it is, and a spec without a
  session of version 2 comes back itself. `sessions` limits the files to read to ids such as `S01-02`. The id of each
  fact and item of a fields file gets its session in front, as in `S01-02.row_size`. The fields of the session cite the
  short id, and the merged spec holds the full one there too. With `last_copy`, a list of what `read_copy` gave, it adds each entry of
  `changed` to `<ABBREV>-value-changes.jsonl` in the bodies folder, once.
* `changed(old_copy, spec)`: a list with `field`, `old`, `new`, `date` and `tasks`, the ids of the tasks that use it, for each field of a merged
  spec that differs from a fields copy or that the copy lacks. A field that only the copy holds is no change, because `derive` wrote it.
* `resolve(spec, config, root, notes=None)`: every error that the rules of `plan_resolve_rules.py` find in a merged spec.
  `notes` is a list that receives each line that refuses nothing: the title behind each cited number, and what nobody could look up.
* `derive(spec, root, last_copy=None, notes=None, config=None)`: writes the values that nobody types into a merged spec, by the
  rules of `plan_derive_rules.py`, and returns the errors. `last_copy` is a list of what `read_copy` gave for the sessions. Without `config`
  it reads the config below `root`. A second call changes nothing. Call it before `resolve` and before the lint.
* `size_after(spec, path, task, root=None, config=None)`: the bytes of a file behind the work of a task, or None for another task. It is the
  size on the disk plus the growth of each writer up to the task. `root` is the working folder when it is absent.
* `ceiling(spec, output, root=None, config=None)`: `(number, unit)`, the limit of an output in `bytes`, `lines` or `tokens`, or None when it has none.
* `substitute(text, spec, task=None, command=False, root=None)`: `(text, errors)`, with the value in place of each `{fact:<id>}` and
  `{claim:<id>}`, and of each reference of `plan_references.py`, such as `{count:criteria}`. A value that can move, or that nobody knows yet, becomes `{census:<id>}`, in a text with `(after task <id>)` when an earlier
  task moves it. Doubled braces become single ones.
* `to_core(spec, root=None)`: a copy in the shape of version 1, which the renderer knows.
* `repository_of(path)`: the nearest folder at or above a path that holds `.git`, or None. The path need not exist.
* `price(spec, session, task, root=None)`: `{"addends": {<name>: <tokens>}, "total": <sum>, "assumed": <count>}` of a task behind `derive`, or None for a
  task that is not in the session or is of version 1. `plan_price_rules.py` holds the addends, and `assumed` counts its figures without a recorded run.
* `session_copy(spec, session, root=None)`: the text of the fields copy of one session of the merged spec. Each output has `readers`, the
  tests and scripts below `root` that `readers` of `impact_search.py` finds. `sizes` lists each place of `{size:}`, when there is one.
* `read_copy(session_dir)`: the parsed fields copy of a session folder, or None.

The rules of `derive` stand in `plan_derive_rules.py`, `plan_cover_rules.py`, `plan_moving_rules.py`, `plan_source_rules.py`, `plan_producer_rules.py` and `plan_program_texts.py`, and those of `resolve` in `plan_resolve_rules.py`, `plan_part_rules.py`, `plan_source_rules.py`, `plan_cover_rules.py`, `plan_output_rules.py`, `plan_named_files.py` and `plan_limit_rules.py`. `DERIVE` and `RULES` give their order.
`plan_record_rules.py` compares the values for `changed` and writes the record of `load`.
These modules import this one, so its functions import them when they run. A helper that several of them need stands here.

What it cannot see: a key that stands twice in the shared spec, which its caller reads, unless the caller uses `read_json`.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import copy
import json
import os
import re
import subprocess
from collections import namedtuple
from pathlib import Path

# The keys that the author of a session types, by the kind of object. Every other key of a task or an output is the planner's.
AUTHOR_KEYS = {
    "task": ("answers", "folder", "shell", "untouched", "takes", "steps", "criteria", "claims", "changes", "effects", "verdicts",
             "over_limit", "stops", "omit_sections"),
    "output": ("line_ends", "made_by", "adds_bytes", "cap", "size_from", "rows", "holds"),
}
# The planner's keys that an entry of the author holds. The first one says which object the entry completes.
ENTRY_KEYS = {"task": ("number", "outputs"), "output": ("path",)}
FILE_KEYS = ("facts", "items", "tasks")

# The keys that cite an id or a step number, by the kind of object, and what the value may name.
CITES = {
    "dependency": {"tasks": ("task",)},
    "item": {"tasks": ("task",), "settled_by": ("task", "gate"), "shown_by": ("fact",)},
    "fact": {"made_by": ("task",)},
    "gate": {"before": ("task",)},
    "edge": {"task": ("task", "session", "sprint")},
    "output": {"names_from": ("fact",)},
    "part": {"from": ("step",), "criterion": ("criterion",)},
    "take": {"freed_in": ("step",)},
    "step": {"covers": ("item",), "checks": ("check", "criterion")},
    "criterion": {"covers": ("item",)},
    "change": {"step": ("step",), "criterion": ("criterion",)},
    "effect": {"step": ("step",), "approval": ("gate",)},
    "verdict": {"words": ("fact",), "second": ("task",)},
    "stop": {"after_step": ("step",)},
}

CITATION_RE = re.compile(r"(?<!\{)\{(fact|claim):([^{}]+)\}(?!\})")
# What `substitute` reads: a doubled brace, a variable of the shell, a citation in any spelling, a reference such as `{count:criteria}`, and another name in braces.
# A blank behind the colon opens no reference, so `{size: 3}` stays as it is.
REFERENCE_RE = re.compile(r"(?:count|list|owner|readers|size|lines):(?!\s)")
BRACES_RE = re.compile(r"\{\{|\}\}|\$\{(?!\{)|\{(?P<name>\s*(?:fact|claim):[^{}]*|" + REFERENCE_RE.pattern + r"(?:[^{}]|\{fact:[^{}]*\})*|[A-Za-z_][\w.<>-]*(?::[^{}\s]*)?)\}")
PLACE_RE = re.compile(r"([A-Z][A-Z0-9]*(?:-META)?)-S(\d+)(?:-(\d+)(?:-(\d+))?)?")
SESSION_PREFIX_RE = re.compile(r"(S\d{2,}-\d{2,})\.")
STEP_RE = re.compile(r"\s*(?:step\s+)?(\d+)\b(?!\.\d)")


# ---- reading and merging

def version_of(spec, session=None):
    """1 or 2, the version of a session, or of the plan without one."""
    from scaffold_plan import is_int
    own = session.get("spec_version") if isinstance(session, dict) else None
    number = own if own is not None else spec.get("spec_version") if isinstance(spec, dict) else None
    return 2 if is_int(number) and number == 2 else 1


class _Object(dict):
    """A JSON object that remembers which of its keys stood twice."""

    twice: tuple = ()


def _object(pairs):
    found = _Object(pairs)
    keys = [key for key, _value in pairs]
    found.twice = tuple(key for key in found if keys.count(key) > 1)
    return found


def _doubles(value, where=""):
    """The path of each key that stands twice in one object."""
    if isinstance(value, _Object):
        above = f"{where}." if where else ""
        yield from (f"{above}{key}" for key in value.twice)
        for key, below in value.items():
            yield from _doubles(below, f"{above}{key}")
    elif isinstance(value, list):
        for k, below in enumerate(value):
            yield from _doubles(below, f"{where}[{k}]")


def read_json(path):
    """(value, errors) of a JSON file. The value is None when the file cannot be read."""
    path = Path(path)
    try:
        value = json.loads(path.read_bytes().decode("utf-8-sig"), object_pairs_hook=_object)
    except (OSError, ValueError, RecursionError) as exc:
        return None, [f"{path.name}: cannot read this file: {exc}"]
    errors = [f"{path.name}: {at}: this key stands twice in one object, and a reader keeps only the last one. Remove one"
              for at in _doubles(value)]
    return value, errors


def _each(obj, key):
    """(place such as `task[0]`, object) for each object of the list `sprints`, `sessions` or `tasks`."""
    rows = obj.get(key)
    return [(f"{key[:-1]}[{k}]", row) for k, row in enumerate(rows if isinstance(rows, list) else []) if isinstance(row, dict)]


def _objects(obj, kind, where, up=None):
    """(where, kind, object, the objects around it by kind) for an object of version 2 and each one below it.

    The tasks of a session of version 1 follow another schema, so the walk leaves them out.
    """
    from scaffold_plan import SCHEMA_2, _located
    up = {**(up or {}), kind: obj}
    yield where, kind, obj, up
    old = kind == "plan" and version_of(obj) == 1
    for key, (form, *_clauses) in SCHEMA_2[kind].items():
        if key in ("sprints", "sessions", "tasks") and form is None:
            for at, row in _each(obj, key) if key != "tasks" or version_of(up.get("plan"), obj) == 2 else ():
                yield from _objects(row, key[:-1], at if kind == "plan" else f"{where}.{at}", up)
            continue
        below = re.search(r"[\[{](.+)[\]}]", form) if isinstance(form, str) else None
        if not below or (old and key not in ("facts", "items")):
            continue
        if isinstance(obj.get(key), dict):
            yield from _objects(obj[key], below[1], f"{where}.{key}", up)
        for at, row in _located(obj, key, where):
            yield from _objects(row, below[1], at, up)


def _session_id(sprint, session):
    from scaffold_plan import is_int
    numbers = [obj.get("number") for obj in (sprint, session)]
    return "S{:02d}-{:02d}".format(*numbers) if all(is_int(n) for n in numbers) else None


def _sessions(spec):
    """(where, id such as S01-02, session) for each session with two numbers."""
    return [(f"{at}.{spot}", name, session) for at, sprint in _each(spec, "sprints")
            for spot, session in _each(sprint, "sessions") if (name := _session_id(sprint, session))]


def _has_version_2(spec):
    return version_of(spec) == 2 or any(version_of(spec, session) == 2 for _at, _name, session in _sessions(spec))


def _wrong_owner(row, kind, where, errors, name):
    """Refuse the keys of the author in an object of the planner."""
    errors.extend(f"{where}: key '{key}' belongs to the author of the session. Type it in {name}" for key in row if key in AUTHOR_KEYS[kind])


def _typed_keys(row, kind, where, errors):
    """Refuse each key of a fields file that its author does not own, that the build computes or that no object holds."""
    from scaffold_plan import COMPUTED, SCHEMA_2
    for at, below, obj, _up in _objects(row, kind, where):
        own = (*ENTRY_KEYS[below], *AUTHOR_KEYS[below]) if below in AUTHOR_KEYS else SCHEMA_2[below]
        for key in obj:
            if key in COMPUTED.get(below, ()):
                errors.append(f"{at}: the build computes the key '{key}'. Remove it")
            elif key not in own and key in SCHEMA_2[below]:
                errors.append(f"{at}: key '{key}' belongs to the planner. Type it in the shared spec")
            elif key not in own:
                errors.append(f"{at}: unknown key '{key}' (the keys are {', '.join(own)})")


def _named_rows(rows, given, kind, where, errors):
    """(where, the planner's object, the author's entry) for each entry that names one object, and an error for each other one."""
    from scaffold_plan import _quoted, is_int
    key, taken = ENTRY_KEYS[kind][0], {}

    def spelled(value):
        return os.path.normpath(value) if isinstance(value, str) else value if is_int(value) else None

    for k, entry in enumerate(given):
        at, name = f"{where}[{k}]", spelled(entry.get(key)) if isinstance(entry, dict) else None
        if name is None:
            errors.append(f"{at}: expected an object with the '{key}' of the {kind} that it completes, got {_quoted(entry)}")
            continue
        found = next((row for row in rows if name == spelled(row.get(key))), None)
        if found is None:
            known = ", ".join(str(row.get(key)) for row in rows) or "none"
            errors.append(f"{at}: '{key}' is {entry[key]}, and the shared spec lists no such {kind} there. It lists: {known}")
        elif name in taken:
            errors.append(f"{at}: '{key}' is {entry[key]}, which {taken[name]} already completes. Write one entry for each {kind}")
        else:
            taken[name] = at
            yield at, found, entry


def _scope_ids(data, name, held, file, errors):
    """Put the session in front of the id of each fact and item of a fields file, and in each place of the file that cites one."""
    from scaffold_plan import _is_text, _located
    full = {"fact": {}, "item": {}}
    for kind, names in full.items():
        for at, row in _located(data, f"{kind}s", ""):
            if not _is_text(row.get("id")):
                continue  # the lint asks for the id
            short = row["id"].strip()
            if SESSION_PREFIX_RE.match(short):
                errors.append(f"{file}: {at[1:]}: 'id' must be the short id, because the build puts the session in front, got {short}")
            elif short in held:
                errors.append(f"{file}: {at[1:]}: 'id' is {short}, which the shared spec holds too, so a citation could mean either one. "
                              "Take another id")
            names[short] = f"{name}.{short}"

    def cited(value):
        if isinstance(value, str):
            return CITATION_RE.sub(lambda m: f"{{fact:{full['fact'].get(m[2], m[2])}}}" if m[1] == "fact" else m[0], value)
        return [cited(row) for row in value] if isinstance(value, list) else value

    for kind in ("fact", "item", "task"):
        for at, row in _located(data, f"{kind}s", ""):
            for _at, below, obj, _up in _objects(row, kind, at):
                for key, value in obj.items():
                    ids = next((full[k] for k in full if k in CITES.get(below, {}).get(key, ())), {})
                    if below == kind != "task" and key == "id":
                        ids = full[kind]
                    if isinstance(value, str):
                        obj[key] = ids.get(value.strip()) or cited(value)
                    elif isinstance(value, list) and any(isinstance(entry, str) for entry in value):
                        obj[key] = [ids.get(entry.strip()) or cited(entry) if isinstance(entry, str) else entry for entry in value]


def load(spec, bodies_dir, sessions=None, *, last_copy=None):
    """(the spec merged with the fields file of each session of version 2, errors)."""
    from scaffold_plan import COMPUTED, _located, _rows
    if not isinstance(spec, dict):
        return spec, []
    errors, merged, folder, abbrev = [], copy.deepcopy(spec), Path(bodies_dir), spec.get("abbrev")
    wanted = None if sessions is None else set(sessions)
    listed = {name: (at, session) for at, name, session in _sessions(merged)}
    form = re.compile(rf"{re.escape(str(abbrev))}-fields-(S\d{{2,}}-\d{{2,}})\.json")
    files = sorted((m[1], path) for path in (folder.iterdir() if folder.is_dir() else ()) if (m := form.fullmatch(path.name)))
    for name, path in files:
        if wanted is not None and name not in wanted:
            continue
        if name not in listed:
            errors.append(f"{path.name}: the shared spec lists no session {name}")
        elif version_of(merged, listed[name][1]) == 1:
            errors.append(f"{path.name}: the session {name} is of version 1, which has no fields file. Add \"spec_version\": 2 to the session")
    errors.extend(f"the shared spec lists no session {name}" for name in sorted((wanted or set()) - {n for n, _p in files} - listed.keys()))
    if _has_version_2(spec):
        errors.extend(f"{at}: the build computes the key '{key}'. Remove it" for at, kind, obj, _up in _objects(merged, "plan", "plan")
                      for key in obj if key in COMPUTED.get(kind, ()))
    held = {row["id"].strip() for key in ("facts", "items") for row in _rows(merged, key) if isinstance(row.get("id"), str)}
    for name, (where, session) in listed.items():
        if version_of(merged, session) == 1:
            continue
        path = folder / f"{abbrev}-fields-{name}.json"
        for at, task in _each(session, "tasks"):
            _wrong_owner(task, "task", f"{where}.{at}", errors, path.name)
            for spot, out in _located(task, "outputs", f"{where}.{at}"):
                _wrong_owner(out, "output", spot, errors, path.name)
        if wanted is not None and name not in wanted:
            continue
        if not path.is_file():
            errors.append(f"{path.name}: this file is missing from {folder}. It holds the typed fields of the session {name}")
            continue
        data, faults = read_json(path)
        errors.extend(faults)
        if data is not None:
            _merge(merged, session, data, name, held, path.name, errors)
    if last_copy and _has_version_2(spec):
        from plan_record_rules import _keep_changes
        _keep_changes(merged, last_copy, folder, errors)
    return merged if _has_version_2(spec) else spec, errors


def _merge(merged, session, data, name, held, file, errors):
    """Add the data of one fields file to the merged spec."""
    from scaffold_plan import _quoted, _rows
    if not isinstance(data, dict):
        errors.append(f"{file}: expected an object with the keys {', '.join(FILE_KEYS)}, got {_quoted(data)}")
        return
    errors.extend(f"{file}: unknown key '{key}' (the keys are {', '.join(FILE_KEYS)})" for key in data if key not in FILE_KEYS)
    for key in FILE_KEYS:
        rows = data.get(key, [])
        if not isinstance(rows, list):
            errors.append(f"{file}: '{key}' must be a list of objects, got {_quoted(rows)}")
        for k, row in enumerate(rows if isinstance(rows, list) else []):
            if isinstance(row, dict):
                _typed_keys(row, key[:-1], f"{file}: {key}[{k}]", errors)
            elif key != "tasks":
                errors.append(f"{file}: {key}[{k}]: expected an object, got {_quoted(row)}")
    _scope_ids(data, name, held, file, errors)
    for key in ("facts", "items"):
        if rows := _rows(data, key):
            merged[key] = [*(merged[key] if isinstance(merged.get(key), list) else []), *rows]
    tasks = data["tasks"] if isinstance(data.get("tasks"), list) else []
    for at, task, entry in _named_rows(_rows(session, "tasks"), tasks, "task", f"{file}: tasks", errors):
        task.update((key, entry[key]) for key in AUTHOR_KEYS["task"] if key in entry)
        outputs = entry.get("outputs", [])
        if not isinstance(outputs, list):
            errors.append(f"{at}: 'outputs' must be a list of objects, got {_quoted(outputs)}")
            continue
        for _at, out, row in _named_rows(_rows(task, "outputs"), outputs, "output", f"{at}.outputs", errors):
            out.update((key, row[key]) for key in AUTHOR_KEYS["output"] if key in row)


# ---- the record of changed values

def changed(old_copy, spec):
    """The entries for the fields that differ from the last fields copy of a session."""
    from plan_record_rules import changes_of
    return changes_of(old_copy, spec)


# ---- the fields copy

def _with_readers(spec, sprint, session, root):
    """A copy of a session with the readers of each output, from one index."""
    from impact_search import _Index, readers
    from scaffold_plan import _is_text, _rows
    session, index = copy.deepcopy(session), None
    for task in _rows(session, "tasks") if version_of(spec, session) == 2 else ():
        up = {"plan": spec, "sprint": sprint, "session": session, "task": task}
        for out in _rows(task, "outputs"):
            index, found = index or _Index(root or Path.cwd()), []
            for path in (out.get("path"), out.get("moved_from") if out.get("action") == "move" else None):
                found += readers(_plain(path, up), index=index, action=out.get("action")) if _is_text(path) else []
            out["readers"] = [row for k, row in enumerate(found) if row not in found[:k]]
    return session


def session_copy(spec, session, *, root=None):
    """The text of the fields copy: the plan without its sprints, the sprint without its sessions, and the session itself.

    The plan part leaves out each fact and item of another session that nothing of this one cites.
    """
    from scaffold_plan import _rows
    sprint = next(sp for sp in _rows(spec, "sprints") if any(se is session for se in _rows(sp, "sessions")))
    own, kept = _session_id(sprint, session), set()
    rows = {key: _rows(spec, key) for key in ("facts", "items")}

    def belongs(row, text):
        name = str(row.get("id"))
        foreign = SESSION_PREFIX_RE.match(name)
        acts = any(f"-{own}-" in str(task) for task in row["tasks"]) if isinstance(row.get("tasks"), list) else False
        return not foreign or foreign[1] == own or acts or re.search(rf"(?<![\w.-]){re.escape(name)}(?![\w-])", text)

    text, size = json.dumps(session, ensure_ascii=False), -1
    while size != len(kept):  # a row that stays can cite another one
        size = len(kept)
        for key, found in rows.items():
            for k, row in enumerate(found):
                if (key, k) not in kept and belongs(row, text):
                    kept.add((key, k))
                    text += json.dumps(row, ensure_ascii=False)
    plan = {key: value for key, value in spec.items() if key != "sprints"}
    plan.update({key: [row for k, row in enumerate(found) if (key, k) in kept] for key, found in rows.items() if key in spec})
    data = {"plan": plan, "sprint": {key: value for key, value in sprint.items() if key != "sessions"}, "session": session}
    from plan_references import size_places
    if places := size_places(data):
        data["sizes"] = places
    data["session"] = _with_readers(spec, sprint, session, root)
    return json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


def read_copy(session_dir):
    """The parsed fields copy of a session folder, or None. A copy that is no JSON raises ValueError."""
    folder = Path(session_dir)
    found = sorted(folder.glob("*-S*-*-Fields.json")) if folder.is_dir() else []
    return json.loads(found[0].read_bytes().decode("utf-8")) if found else None


# ---- the rules

def repository_of(path):
    """The nearest folder at or above a path that holds `.git`, or None. The path need not exist."""
    from scaffold_plan import _repository
    return _repository(Path(os.path.abspath(os.path.expanduser(path))))


def resolve(spec, config, root, notes=None):
    """Every error that the rules of `RULES` find in a merged spec. A spec without a session of version 2 has none."""
    if not isinstance(spec, dict) or not _has_version_2(spec):
        return []
    from plan_resolve_rules import RULES
    errors, root = [], Path(os.path.abspath(root)) if root else None
    tasks = list(_walk(spec, config, root))
    for rule in RULES:
        rule(spec, config, root, tasks, errors, [] if notes is None else notes)
    return errors


def _walk(spec, config, root):
    """(kind, where, up) for each sprint and each task of version 2, in the order of the spec.

    `up` maps the names that `scaffold_plan` gives its rules. `up["before"]` knows the files before the task and `up["site"]`
    those after it, and for a sprint both know the files at its start. `up["measured"]` keeps what `_mean_line` read, for this walk only.
    """
    import scaffold_plan as sp
    site = sp.Site(root, sp._plan_folder(spec, config), [])
    sprints, measured = sp._on_disk(site.folder, sp.SPRINT_FOLDER_RE), {}

    def now():
        return site._replace(acts=list(site.acts))

    for sprint_at, sprint in _each(spec, "sprints"):
        folders = sp._on_disk(sprints.get(_hashable(sprint.get("number"))), sp.SESSION_FOLDER_RE)
        up = {"config": config, "plan": spec, "sprint": sprint, "session": {}, "folder": None, "measured": measured}
        yield "sprint", sprint_at, {**up, "site": now(), "before": now()}
        for session_at, session in _each(sprint, "sessions"):
            folder = folders.get(_hashable(session.get("number")))
            statuses = sp._recovery_statuses(folder)
            for task_at, task in _each(session, "tasks"):
                status = statuses.get(_hashable(task.get("number")), "PENDING")
                around = {**up, "session": session, "task": task, "folder": folder, "site": site, "before": now(), "pending": status == "PENDING"}
                if version_of(spec, session) == 1:
                    for path in task["outputs"] if sp._is_texts(task.get("outputs")) else []:
                        if name := sp.role_spellings(sp.plain_path(sp._clean_file_cell(path)), root or Path.cwd())[-1]:
                            site.acts.append(sp.Act("name", sp._file_key(name, around), sp._numbered_id(around, task)))
                    continue
                sp._lint_held(task, "", [], around, status)  # records what the task does with each file. The lint reports its errors
                known = len(around["before"].acts)
                site.acts[known:] = [act._replace(key=sp._file_key(_plain(act.key, around), around)) if "{" in act.key else act
                                     for act in site.acts[known:]]
                yield "task", f"{sprint_at}.{session_at}.{task_at}", {**around, "site": now()}


def _hashable(number):
    from scaffold_plan import is_int
    return number if is_int(number) else None


def _plain(text, up):
    """A text with each fact that holds one text or number in place of its citation."""
    from scaffold_plan import _plain_text
    return _plain_text(text, up)


def _git(folder, *args, text=""):
    """The parts between the NUL bytes that a git command prints, or None when it did not run."""
    from check_identifier_leaks import git_env
    try:
        done = subprocess.run(["git", "-c", "core.quotepath=off", "-C", str(folder), *args], input=text.encode("utf-8"),
                              capture_output=True, env=git_env(), check=False)
    except OSError:
        return None
    # `check-ignore` exits 1 when git ignores none of the paths.
    return done.stdout.decode("utf-8", errors="replace").split("\0")[:-1] if done.returncode in (0, 1) else None


def _from_root(path, root):
    """A path from the project root, or the full path when no relative one leads there, as to another drive."""
    try:
        return Path(os.path.relpath(path, root)).as_posix()
    except ValueError:
        return Path(path).as_posix()


def _files(config, root):
    """Each file below the project root as a path from it: those of its repository and of each repository of `repos`."""
    from scaffold_plan import _is_text, _rows
    folders = [root, *(Path(os.path.abspath(root / os.path.expanduser(entry["path"]))) for entry in _rows(config or {}, "repos") if _is_text(entry.get("path")))]
    found = set()
    for folder in dict.fromkeys(folders):
        names = _git(folder, "ls-files", "-z", "-c", "-o", "--exclude-standard") if repository_of(folder) and folder.is_dir() else None
        if names is None:
            names = []
            for above, below, files in os.walk(folder):
                below[:] = [name for name in below if name != ".git"]
                names += [os.path.relpath(os.path.join(above, name), folder) for name in files]
        found.update(_from_root(folder / name, root) for name in names)
    return found


# ---- the computed values

def derive(spec, root, last_copy=None, notes=None, config=None):
    """Write each value that nobody types into a merged spec, and return the errors. A spec without a session of version 2 stays as it is."""
    from plan_derive_rules import DERIVE
    from scaffold_plan import _found_config
    if not isinstance(spec, dict) or not _has_version_2(spec):
        return []
    errors, root = [], Path(os.path.abspath(root)) if root else None
    config = _found_config(root) if config is None and root else config
    tasks = list(_walk(spec, config, root))
    for _name, rule in DERIVE:
        if rule:
            rule(spec, config, root, tasks, [copy for copy in last_copy or [] if copy], errors, [] if notes is None else notes)
    return errors


# ---- sizes

def price(spec, session, task, *, root=None):
    """The addends of a task estimate, their sum and the number of assumed figures, or None."""
    from plan_price_rules import estimate
    from scaffold_plan import _found_config, _rows
    if not isinstance(spec, dict) or not any(row is task for row in _rows(session, "tasks")):
        return None
    root = Path(os.path.abspath(root or "."))
    config = _found_config(root)
    return estimate(spec, list(_walk(spec, config, root)), task, root, config)


ASSUMED_LINE = 60  # the bytes of a line when no file of the same kind stands on the disk
LINES_RE = re.compile(r"(-?\d{1,9}) lines?(?: like (\S.*))?")
NOTED_RE = re.compile(r"(-?\d+) lines x (\d+(?:\.\d+)?) bytes")


def size_after(spec, path, task, root=None, config=None):
    """The bytes of a file behind the work of a task. A task whose Recovery row reads COMPLETE adds nothing, because the disk shows its work."""
    root = Path(os.path.abspath(root or "."))
    size = _sizes(list(_walk(spec, config, root)), path, task, root, config)
    return None if size is None else round(size[0])


def ceiling(spec, output, root=None, config=None):
    """(number, unit) of the first limit that applies: the `cap`, the warning limit of one read, or the size before the task with its growth and a quarter more."""
    import scaffold_plan as sp
    from read_limits import READ_TOKEN_WARN, bytes_per_token, content_class_for_path
    root = Path(os.path.abspath(root or "."))
    tasks = list(_walk(spec, config, root))
    up = next((up for kind, _at, up in tasks if kind == "task" and any(out is output for out in sp._rows(up["task"], "outputs"))), None)
    if up is None or not sp._is_text(output.get("path")) or output.get("action") == "delete":
        return None
    if sp._has(output, "cap"):
        cap = re.fullmatch(r"(\d+)\s+(bytes|lines)", _plain(str(output["cap"]), up).strip())
        return (int(cap[1]), cap[2]) if cap else None
    if sp.path_kind(output["path"]) in ("folder", "media"):
        return None
    after = _sizes(tasks, output["path"], up["task"], root, config)[0]
    if sp._has(output, "split") or after / bytes_per_token(content=content_class_for_path(output["path"])) < READ_TOKEN_WARN:
        return READ_TOKEN_WARN, "tokens"
    moved = output.get("action") == "move" and sp._is_text(output.get("moved_from"))
    before = _sizes(tasks, output["moved_from"] if moved else output["path"], up["task"], root, config, before=True)[0]
    before = 0 if output.get("action") == "create" else before
    return round(after + abs(after - before) / 4), "bytes"


def _sizes(tasks, path, task, root, config, before=False):
    """(bytes, lines) of a file behind the work of a task, or `before` it. None: the walk holds no such task. `task` is the object or the id."""
    import scaffold_plan as sp
    rows = [(up, up["task"]) for kind, _at, up in tasks if kind == "task"]
    own = next((up for up, row in rows if row is task or (isinstance(task, str) and sp._numbered_id(up, row) == task)), None)
    if own is None:
        return None
    key = sp._file_key(_plain(path, own), own)
    size = _disk_size(root / key)
    for up, row in rows:
        if before and row is own["task"]:
            break
        name = sp._numbered_id(up, row)
        if not any(act.done for act in up["site"].acts if act.task == name):
            size = _behind(size, key, up, row, tasks, root, config)
        if row is own["task"]:
            break
    return size


def _disk_size(path):
    data = path.read_bytes() if path.is_file() else b""
    return len(data), len(data.splitlines())


def _behind(size, key, up, task, tasks, root, config):
    """The size of a file behind one task."""
    import scaffold_plan as sp
    outputs = [out for out in sp._rows(task, "outputs") if sp._is_text(out.get("path"))]
    if any(out.get("action") == "move" and sp._is_text(out.get("moved_from")) and sp._file_key(_plain(out["moved_from"], up), up) == key for out in outputs):
        size = (0, 0)
    for out in outputs:
        if sp._file_key(_plain(out["path"], up), up) != key:
            continue
        if out.get("action") == "delete":
            size = (0, 0)
            continue
        size = _size_before(out, up, task, tasks, root, config, size)
        grown = _growth(out, up, task, tasks, root, config, size)
        size = tuple(max(one + more, 0) for one, more in zip(size, grown[:2], strict=True)) if grown else size
        size = size if size[0] >= 1 else (0, 0)  # a file without bytes has no lines
    return size


def _size_before(out, up, task, tasks, root, config, size=None):
    """(bytes, lines) from which an output grows: nothing for a new file, and the size of the old path for a moved one."""
    from scaffold_plan import _is_text
    if out.get("action") == "create":
        return 0, 0
    if out.get("action") == "move" and _is_text(out.get("moved_from")):
        return _sizes(tasks, out["moved_from"], task, root, config, before=True)
    return _sizes(tasks, out["path"], task, root, config, before=True) if size is None else size


def _growth(out, up, task, tasks, root, config, size=None):
    """(bytes, lines, where the number comes from) that a task adds to an output, or None when nobody can measure it."""
    import scaffold_plan as sp
    adds, size = out.get("adds_bytes"), _size_before(out, up, task, tasks, root, config, size)
    lines, (factor, source) = LINES_RE.fullmatch(adds.strip()) if sp._is_text(adds) else None, sp._share_of(out)
    if sp.is_int(adds):
        noted = NOTED_RE.search(str(out.get("size_from")))
        return adds, int(noted[1]) if noted else adds / _mean_line(out, None, up, task, tasks, root, config, size)[0], out.get("size_from")
    if lines:
        mean, told = _mean_line(out, lines[2], up, task, tasks, root, config, size)
        return int(lines[1]) * mean, int(lines[1]), f"{lines[1]} lines x {round(mean, 1):g} bytes, {told}"
    if factor is None:
        return None
    key = sp._file_key(_plain(out["path"], up), up)
    if source == "reads":
        found = [_read_size(read, up, task, tasks, root, config) for step in sp._rows(task, "steps") for read in sp._rows(step, "reads")
                 if sp._is_text(read.get("path")) and read.get("use") in (None, "copy")]
        names = ", ".join(dict.fromkeys(_told(row[2], up, root, config) for row in found))
        whole = tuple(sum(row[k] for row in dict.fromkeys(found)) for k in (0, 1))
        told = f"{factor:g} x {round(whole[0])} bytes, the size of {names}"
    elif sp._file_key(_plain(source, up), up) == key and out.get("action") != "create":
        whole, factor = size, factor - 1 if factor >= 0 else factor
        told = f"{factor:g} x {round(size[0])} bytes, the size of {_told(source, up, root, config)}"
    else:
        whole = _sizes(tasks, _plain(source, up), task, root, config, before=True)
        told = f"{factor:g} x {round(whole[0])} bytes, the size of {_told(source, up, root, config)}"
    return (factor * whole[0], factor * whole[1], told) if whole[0] else None


def _read_size(read, up, task, tasks, root, config):
    """(bytes, lines, path, part) of what a step reads: the section below a heading, or else the whole file."""
    import scaffold_plan as sp
    from plan_change_rules import _headings
    path, part = _plain(read["path"], up), str(read.get("part") or "")
    full, size = root / sp._file_key(path, up), _sizes(tasks, path, task, root, config, before=True)
    wanted = _headings([part.strip()], ())
    if wanted and full.is_file():
        rows = full.read_bytes().splitlines(keepends=True)
        lines = [row.decode("utf-8", errors="replace").lstrip("\ufeff").rstrip("\r\n") for row in rows]
        titles = _headings(lines, sp.fenced_lines(lines))
        start = next((title for title in titles if title[1:] == wanted[0][1:]), None)
        if start:
            end = next((k for k, level, _words in titles if k > start[0] and level <= start[1]), len(rows))
            return sum(map(len, rows[start[0]:end])), end - start[0], path, part
    return *size, path, "" if size[0] else part


# A path that the lint of `size_from` cannot read as one word, and one that it takes for a file.
UNREAD_RE = re.compile(r"[\s\"'`;|&<>(),={}*?]|[:.]$")
FILE_WORD_RE = re.compile(r"\w/|/\w|\.[A-Za-z]\w*$")


def _all_files(up, root, config):
    """The names of all files of the project, read once for each walk."""
    if "" not in up["measured"]:
        up["measured"][""] = sorted(_files(config, root))
    return up["measured"][""]


def _example(names, up):
    """The first file whose name the lint reads and that no earlier task removes, or None."""
    from scaffold_plan import _lost
    return next((name for name in names if not UNREAD_RE.search(name) and FILE_WORD_RE.search(name) and not _lost(name, up["before"], up)), None)


def _told(path, up, root, config):
    """A path in words from which the lint of `size_from` reads a place: `./` in front of a plain name, and the folder behind a name with a blank."""
    text = path.replace("\\", "/")
    if not UNREAD_RE.search(text):
        return path if FILE_WORD_RE.search(text) else f"./{text}"
    folder = text.rpartition("/")[0]
    while UNREAD_RE.search(folder):
        folder = folder.rpartition("/")[0]
    if folder:
        return f"{path} below {folder}/"
    other = _example(_all_files(up, root, config), up)
    return f"{path} in the project of {other if FILE_WORD_RE.search(other) else f'./{other}'}" if other else path


def _mean_line(out, like, up, task, tasks, root, config, size):
    """(the mean bytes of a line, the words for its source): of a named file, of the file itself, or of the files with the same ending."""
    import scaffold_plan as sp
    path, source = _plain(out["path"], up), _plain(str(out.get("size_from") or ""), up)
    noted = NOTED_RE.search(source)
    if noted:
        return float(noted[2]), source.partition(", ")[2]
    if not like and size[1]:
        return size[0] / size[1], f"the mean line of {_told(out['moved_from'] if out.get('action') == 'move' else path, up, root, config)}"
    for name in [_plain(like, up)] if like else [word.rstrip(".:") for word in sp._words_of(source) if sp._is_path_word(word)]:
        measured = _sizes(tasks, name, task, root, config, before=True)
        if measured[1]:
            return measured[0] / measured[1], f"the mean line of {_told(name, up, root, config)}"
    ending, kept = os.path.splitext(path)[1], up["measured"]
    if ending and ending not in kept:
        kept[ending] = [(name, found) for name in _all_files(up, root, config) if name.endswith(ending) and (found := _disk_size(root / name))[1]]
    sizes = [row for row in kept[ending] if row[0] != sp._file_key(path, up)] if ending else []
    if sizes:
        example = _example([name for name, _found in sizes], up)
        return sum(found[0] for _name, found in sizes) / sum(found[1] for _name, found in sizes), (
            f"the mean line of the {len(sizes)} files with the ending {ending}, {f'such as {example}' if example else f'for {_told(path, up, root, config)}'}")
    return ASSUMED_LINE, f"an assumed line, because no file like {_told(path, up, root, config)} stands on the disk"


# ---- a caller in `wired_at`

# The id of the task that adds a call. The name of a file can open with the same words.
WIRING_TASK_RE = re.compile(r"[`\"'(]*([A-Z][A-Z0-9]*(?:-META)?-S\d+-\d+-\d+)(?![\w/\\-]|\.\w)[`\"')]*[:,]?\s*")
# What can stand between a path and the symbol or the part behind it. The colon of a drive has a slash behind it.
CUT_RE = re.compile(r"::|#+|[:,]?\s+|[:,]+$")
Caller = namedtuple("Caller", "task path symbol")


def _unmarked(text, path=True):
    """A path without the quotes and the round brackets around it, or with `path` False the text behind one without a mark that opens in front of it.
    A bracket in a name, as in `src/(app)/a.py`, stays."""
    while text:
        opens = text.count("(") - text.count(")")
        if path and (text[0] in "`\"'" or (text[0] == "(" and (opens > 0 or re.fullmatch(r"\([^()]*\)", text)))):
            text = text[1:]
        elif (text[-1] in "`\"'" and (path or text.count(text[-1]) % 2)) or (text[-1] == ")" and opens < 0):
            text = text[:-1]
        else:
            break
    return text


def starts_of(text):
    """[(a path, the text behind it)] for each place at which a path can end, the longest path first."""
    cuts = [(text, ""), *reversed([(text[:m.start()], text[m.end():]) for m in CUT_RE.finditer(text)])]
    return [(_unmarked(path), _unmarked(rest.strip(), path=False)) for path, rest in cuts if _unmarked(path).strip()]


def is_caller_path(text):
    from scaffold_plan import _is_path_word
    return _is_path_word(text) or re.fullmatch(r"[A-Z][a-z]+file", text) is not None


def caller_of(text, known=lambda path: False):
    """The task, the path and the symbol that an entry of `wired_at` names, or None for `none, <reason>`.

    The task is None and the path empty when the entry names none. `known` says whether a file has a path, because a name can hold a
    blank. Without a known one the path is the first word. Quotes, backticks and round brackets around the id and the path do not count.
    """
    text = text.strip()
    if re.match(r"none(?![\w./\\#-])", text, re.IGNORECASE):
        return None
    form = WIRING_TASK_RE.match(text)
    rest = text[form.end():] if form else text
    starts = starts_of(rest) or [("", "")]
    path, symbol = next((row for row in starts if known(row[0])), starts[-1])
    if form and not known(path) and not is_caller_path(path):
        path, symbol = "", _unmarked(rest, path=False)
    return Caller(form[1] if form else None, path, symbol)


def _wires_a_file(caller, design):
    """An entry of `wired_at` names a file, and not only a task, the reason for no caller, or for a `design` a later plan."""
    return bool(caller and caller.path) and not (design and not caller.task and not re.search(r"[/\\.]", caller.path))


# ---- the citations

def substitute(text, spec, task=None, command=False, *, root=None):
    """(the text with a value in place of each citation, errors).

    `spec` is behind `derive`, and `task` is the object of the task whose text it is, because a claim belongs to its task. In a
    `command` the members of a list stand as words, and each name in braces must be known. `root` is the working folder when it is absent.
    """
    import scaffold_plan as sp
    from plan_moving_rules import moved_after
    from plan_references import FORMS, NoReference, branches, makes_words, reference
    from scaffold_render import RUNTIME_NAME_RE
    errors, opened, up = [], 0, {"plan": spec}
    own = next((sp._numbered_id({"plan": spec, "sprint": sprint, "session": session}, task) for _at, sprint in _each(spec, "sprints")
                for _spot, session in _each(sprint, "sessions") if any(row is task for row in sp._rows(session, "tasks"))), None)

    def shown(name):
        """The text for one citation, or None when it names nothing."""
        row = sp._cited(name, up, task or {})
        if row is None and name == "fact:own_ids":  # in a plan of version 1 each new session holds the fact
            row = next((fact for fact in sp._rows(spec, "facts") if str(fact.get("id")).endswith(".own_ids")), None)
        if row is None:
            return None
        kind, _colon, key = name.partition(":")
        if sp._has(row, "unverified"):
            return f"UNVERIFIED ({row['unverified']})"
        if row.get("kind") == "words" and not command and makes_words(row, task, own):
            return branches(row)
        value = row.get("value")
        if kind == "claim" and value is None and not sp._has(row, "command"):
            value = row.get("statement")
        if row.get("kind") == "words":
            value = [re.sub(r":\s*exit \d+\s*$", "", str(outcome.get("value"))) for outcome in sp._rows(row, "outcomes")]
        if value not in (None, "", []) and not sp._has(row, "on_drift"):
            if row.get("kind") == "text":
                inner, faults = substitute(value, spec, task, command, root=root)
                errors.extend(faults)
                return inner
            return (" " if command else ", ").join(map(str, value)) if isinstance(value, list) else str(value)
        made = re.fullmatch(r"(\S+)(?:\s+step\s+(\d+))?", str(row.get("made_by")).strip()) if kind == "fact" else None
        if made and own and made[1] == own:
            return f"the value {key} of {f'step {made[2]}' if made[2] else 'this task'}"
        after = None if command else moved_after(spec, row, task)
        return f"{{census:{key}}}" + (f" (after task {after})" if after else "")

    def allowed():
        run_time = [name.replace(r"\S+", "<name>") for name in re.findall(r"[^|]+", RUNTIME_NAME_RE.pattern)]
        return ", ".join(f"{{{name}}}" for name in ("base", *run_time, *FORMS, *sorted(sp._citations(spec, task) - {"plugin_root"})))

    def write(match):
        nonlocal opened
        if match[0] == "{{":
            opened += 1
            return "{"
        if match[0] == "}}":  # without an opened pair these are two single braces, as at the end of `${A:-${B}}`
            opened, paired = max(opened - 1, 0), opened > 0
            return "}" if paired else "}}"
        name = match["name"]
        if name is None:
            return match[0]
        if REFERENCE_RE.match(name):
            try:
                return reference(name, spec, task, command, Path(os.path.abspath(root or ".")))
            except NoReference as exc:
                errors.append(f"{match[0]} names nothing. {exc}{'. ' if str(exc) else ''}Double a brace that stands for itself")
                return match[0]
        cites = re.match(r"\s*(?:fact|claim):", name)
        value = shown(name) if cites else None
        if value is not None:
            return value
        if name != "fact:own_ids" and (cites or (command and name != "base" and not RUNTIME_NAME_RE.fullmatch(name))):
            errors.append(f"{match[0]} names nothing. The allowed names are {allowed()}. Double a brace that stands for itself")
        return match[0]

    return BRACES_RE.sub(write, text), errors


# ---- the shape of version 1

def to_core(spec, root=None):
    """A copy of a merged spec in the shape that the renderer knows: each session of version 2 has the keys of version 1.

    The texts keep their citations, and `substitute` writes the values. Without `root`, or for a file that does not exist yet, a
    row has the size 0. A key such as `mode` or `estimate_k` that the build writes later wins over the default here.
    """
    import scaffold_plan as sp
    from plan_build import core_spec
    core = core_spec(spec)
    if not isinstance(core, dict) or not _has_version_2(core):
        return core
    first, abbrev = True, f"{spec.get('abbrev')}{'-META' if spec.get('meta') else ''}"
    for _at, sprint in _each(core, "sprints"):
        for _spot, session in _each(sprint, "sessions"):
            if version_of(core, session) == 2:
                own = f"{abbrev}-{_session_id(sprint, session)}"
                up, others = {"plan": core, "sprint": sprint, "session": session}, []
                for _where, task in _each(session, "tasks"):
                    others += _old_task(task, own, abbrev, {**up, "task": task}, root)
                session.setdefault("mode", "DIRECT")
                session.setdefault("prerequisite", "None (first session)" if first else ", ".join(dict.fromkeys(others)) or "None")
                _keep(session, "session")
                session.pop("spec_version", None)
            first = False
        if version_of(core) == 2:
            _keep(sprint, "sprint")
    if version_of(core) == 2:
        core["dependencies"] = [{"dependency": f"{row.get('plan')}: {row.get('artifact')}", "status": str(row.get("needs")),
                                 "required_for": ", ".join(row["tasks"]) if sp._is_texts(row.get("tasks")) and row["tasks"] else "the plan"}
                                for row in sp._rows(core, "dependencies")]
        core["decisions"] = [{"id": row.get("id"), "decision": row.get("statement") or (row.get("source") or {}).get("part", ""),
                              "rationale": row.get("reason", "")} for row in sp._rows(core, "items") if row.get("kind") == "decision"]
        core["spec_version"] = 1
    _keep(core, "plan")
    return core


def _keep(obj, kind):
    """Remove each key that version 1 does not know."""
    from scaffold_plan import SCHEMA_1
    for key in obj.keys() - set().union(*SCHEMA_1[kind]):
        del obj[key]


def _old_task(task, own, abbrev, up, root):
    """Give a task the keys of version 1, and return the ids of the other sessions that it depends on."""
    import scaffold_plan as sp
    others, edges, rows = [], [], {}
    for edge in sp._rows(task, "depends_on"):
        name = str(edge.get("task")).strip()
        name = name if name.startswith(abbrev) else f"{abbrev}-{name}"
        form = PLACE_RE.fullmatch(name)
        if form and form[4] and name.startswith(f"{own}-"):
            edges.append(int(form[4]))
            continue
        near = form and form[3] and name.startswith(own.rpartition("-")[0] + "-")
        edges.append(f"{'cross-session' if near else 'cross-sprint'}: {name}")
        others.append(f"{form[1]}-S{form[2]}" + (f"-{form[3]}" if form[3] else "") if form else name)
    for step in sp._rows(task, "steps"):
        for read in sp._rows(step, "reads"):
            if sp._is_text(read.get("path")):
                rows.setdefault((_plain(read["path"], up), read.get("part")), []).append(read)
    task["required_context"] = [_context_row(path, part, reads, root) for (path, part), reads in rows.items()]
    task["depends_on"] = edges
    task["outputs"] = [_plain(out["path"], up) for out in sp._rows(task, "outputs") if sp._is_text(out.get("path"))]
    if not sp.is_number(task.get("estimate_k")):
        task["estimate_k"] = round(sum(row["tokens_k"] for row in task["required_context"]))
    _keep(task, "task")
    return others


def _context_row(path, part, reads, root):
    """A Required Context row for one file or one part of it. The priority 1 marks what the runner reads into its context."""
    from read_limits import bytes_per_token
    full = os.path.join(root, os.path.expanduser(path)) if root else ""
    size = os.path.getsize(full) if os.path.isfile(full) else 0
    row = {"priority": 2 if all(read.get("use") for read in reads) else 1, "path": path, "kib": round(size / 1024, 1),
           "tokens_k": round(size / bytes_per_token() / 1000, 1), "purpose": "; ".join(dict.fromkeys(str(read.get("for", "")) for read in reads))}
    return {"kind": "span", "span": part, **row} if part else row
