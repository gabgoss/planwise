#!/usr/bin/env python3
"""What `plan_build.py` does only for a spec that holds a session of version 2.

`render_core` of `plan_build.py` calls these functions in this order:

* `is_typed(spec)`: whether a session of the spec is of version 2.
* `prepare(spec, spec_path, templates_dir, *, bodies_dir, project_root=None, config=None, plan_dir=None, state=None)`: reads the fields
  files in `bodies_dir`, and runs `derive`, `resolve` and `lint_spec` before `to_core`. It returns an object with `errors` and `notes`, each
  line once. For `keys` and `lint` a missing field is no error, by `sort_out` of `plan_owed.py`. Without an error it also holds `core`, the spec in the shape of version 1, `fields`, the merged spec behind
  `derive`, and `more`, the arguments that `render_all` takes for version 2. `state` is a dict that `keys`, `lint` and `build` give. The first two put their
  `command` and `session` into it. It receives `asks`, the open questions, `fields`, `typed` (the merged spec before `derive`), `copies` (the last fields copy of each session), `changes`, `answers` and
  `shared`. For `lint` and `build` an answer whose text changed is an error. Only `build` gives `plan_dir` too, which turns the test of the design parts on.
  Every command reads the last copies: from `plan_dir`, else from the folder that the manifest names.
  Each task of version 2 in `core` has the total of `price` as its `estimate_k`, and each output in `fields` its `limit`.
* `with_names(ready, core)`: the arguments of `render_all`, whose `fields` hold each name as the name caps cut it, and a neutral value in each
  missing field of `ready.lacks`. No other object gets these values.
* `finish(ready, core, files, index, *, project_root=None, plan_dir=None)`: puts the fields copy of each session of version 2 into the tree when
  `plan_dir` is given, and the fill names `step <n>` of each task into the index, under `steps`.

`cmd_build` calls these, and `cmd_lint` calls `keep_answers`:

* `version_errors(spec, manifest)`: the errors of a spec that gives no version. `manifest` is the path of the build manifest. A plan with a
  manifest needs no version, and each of its new sessions needs one.
* `record_changes(state, bodies_dir)`: appends each value that differs from the last fields copies to `<ABBREV>-value-changes.jsonl`, calls
  `keep_answers`, and returns the errors. When the answers cannot be written, the record goes back to its old length. The build calls it as its last step
  before the write, so a refused build records nothing.
* `keep_answers(state, bodies_dir)`: writes `<ABBREV>-answers.jsonl`, one line for each answer of version 2, and returns the errors. A line
  is found again by its question, what it is about, and `names`: the names of the sprint, the session and the task that hold the answer.
  Among sessions with one name the place of the line decides.
* `place_to_keep(out, spec, root)`: the plan folder `out` as the manifest keeps it, relative to the project root, or None for a plan without
  a session of version 2. `read_place(manifest)` gives this text back, or None.
* `with_logs(files, state, out, date=None)`: the tree with the change log and the dates of its last texts, behind the bodies and the write-backs.
  A file whose text is the one on the disk keeps its log and its dates.
* `with_prices(figures, core)`: the figures of `task_figures`, with the estimate of each task of version 2.

Helpers: `field_copies(fields, core, root=None)` gives these copies as {path in the tree: text}, also to the checks of `lint`. `last_copies(plan_dir, spec, manifest, notes)` returns the last fields copy of each session of the spec that has one. After a rename
two folders can hold a copy of one session, and the one that the manifest lists as built wins.
`lintable(fields)` is the spec that `lint_spec` gets. `signoffs(core, pairs, tree)` gives `add-sessions` the Sprint Signoffs of its sprints.
`hold_values(tasks, last)` serves `derive` of `plan_fields.py`: a task that has started keeps the growth, the producers and the samples of its
last copy, because the disk shows its own work.

What it cannot see: whether the fields files say what the author meant. `lint_spec` gets a Meta plan of version 1 with a session of version 2
without its key `meta`, because the schema of version 1 does not know the key. A growth in lines or as a share beside a typed `size_from` is
measured again in a started task, because the copy does not show which growth the author typed. An answer of a renamed task counts as a
new one. A session of version 1 shows no started task, so an answer about a file that only such a task writes is asked again.
This module imports `plan_build` and `plan_fields` only inside its functions, because both read each other that way.
"""

import copy
import hashlib
import json
import os
import re
import sys
import tempfile
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import plan_answer_rules

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

COPY_RE = re.compile(r".+-(S\d{2,}-\d{2,})-Fields\.json")
VERSION_1 = "the spec is read as version 1, so no rule of version 2 runs on its plan"  # the line of `lint_spec`, which `build` prints once
VERSION_FIX = 'add "spec_version": 2, or 1 for a plan that was built before this rule.'


def is_typed(spec):
    """Whether a spec holds a session of version 2, or is of version 2 itself."""
    from plan_fields import _has_version_2
    return isinstance(spec, dict) and _has_version_2(spec)


# ---------------------------------------------------------------- the last build

def _built_paths(manifest):
    """The files that the last build wrote, or None when no manifest can be read."""
    import plan_build as pb
    try:
        return set(pb.read_manifest(manifest))
    except pb.MANIFEST_ERRORS:
        return None


def place_to_keep(out, spec, root=None):
    """The plan folder as the manifest keeps it, or None for a plan without a session of version 2. On another drive it stays absolute."""
    if not is_typed(spec):
        return None
    try:
        return Path(os.path.relpath(out, root or os.curdir)).as_posix()
    except ValueError:
        return Path(os.path.abspath(out)).as_posix()


def read_place(manifest):
    """The plan folder that a manifest keeps, or None when it keeps none or cannot be read."""
    import plan_build as pb
    try:
        place = json.loads(Path(manifest).read_text(encoding="utf-8")).get("plan_dir")
    except pb.MANIFEST_ERRORS:
        return None
    return place if isinstance(place, str) and place.strip() else None


def last_copies(plan_dir, spec, manifest, notes):
    """The last fields copy of each session of `spec` below `plan_dir`, in the order of the spec."""
    from plan_fields import _sessions
    folder, found = Path(plan_dir), {}
    built = _built_paths(manifest) or ()
    paths = [path for path in folder.glob("Sprint-*/Session-*/*-Fields.json") if path.is_file()] if folder.is_dir() else []
    for path in sorted(paths, key=lambda path: (path.relative_to(folder).as_posix() in built, path.as_posix())):
        if not (match := COPY_RE.fullmatch(path.name)):
            continue
        try:
            held = json.loads(path.read_bytes().decode("utf-8"))
        except (OSError, ValueError, RecursionError):
            held = None
        if isinstance(held, dict) and all(isinstance(held.get(key), dict) for key in ("plan", "sprint", "session")):
            found[match[1]] = held
        else:
            if path.relative_to(folder).as_posix() in built:
                found.pop(match[1], None)  # an older copy of another folder or name says nothing about the last build
            notes.append(f"{path.relative_to(folder).as_posix()}: this fields copy cannot be read, so the build compares no value with it")
    return [found[name] for _at, name, _session in _sessions(spec) if name in found]


def record_changes(state, bodies_dir):
    """Append each changed value to the record in the bodies folder, and return the errors."""
    from plan_record_rules import _keep_changes
    errors, folder = [], Path(bodies_dir)
    record = folder / f"{(state.get('fields') or {}).get('abbrev')}-value-changes.jsonl"
    try:
        size = record.stat().st_size if record.is_file() else None
    except OSError as exc:
        return [f"{record.name}: cannot read this file: {exc}"]
    if state.get("copies"):
        _keep_changes(state["typed"], state["copies"], folder, errors)
    if not errors and (errors := keep_answers(state, bodies_dir)) and record.is_file() and record.stat().st_size != size:
        try:  # a refused call leaves the record as it was
            if size is None:
                record.unlink()
            else:
                os.truncate(record, size)
        except OSError as exc:
            errors.append(f"{record.name}: this file already holds the changed values of this call, and they cannot be taken out: {exc}")
    return errors


def version_errors(spec, manifest):
    """One error for a plan without a version and without a manifest, else one for each new session without a version."""
    import plan_build as pb
    from plan_fields import _sessions, version_of
    if version_of(spec) == 2:
        return []
    if not Path(manifest).exists():
        return [] if "spec_version" in spec else [f"plan: the spec gives no version, and {Path(manifest).name} does not exist"]
    built = _built_paths(manifest)
    if built is None:
        return []  # the guard of the build refuses a manifest that nobody can read
    docs = {*(pb.marker_record(manifest)[0] or ()), *filter(None, map(pb.doc_id, built))}
    held = {pb.session_of(doc) for doc in docs}
    return [f"{at}: the session {name} is new in this plan and gives no version. Add \"spec_version\": 2 to the session"
            for at, name, session in _sessions(spec) if name not in held and "spec_version" not in session]


# ---------------------------------------------------------------- the typed spec

def lintable(fields):
    """The merged spec for `lint_spec`: itself, or with a part of version 1 a copy in which that part holds no key of the build alone.

    The lint writes into the sessions of version 2, so the copy shares them with `fields`.
    """
    from plan_build import core_spec
    from plan_fields import _each, version_of
    new = version_of(fields) == 2
    if new and all(version_of(fields, session) == 2 for _at, sprint in _each(fields, "sprints") for _spot, session in _each(sprint, "sessions")):
        return fields
    core = core_spec(fields)
    out = {**(fields if new else core), **{key: fields[key] for key in ("facts", "items") if key in fields}}
    if not isinstance(fields.get("sprints"), list):
        return out
    out["sprints"] = []
    for sprint, plain in zip(fields["sprints"], core["sprints"], strict=True):
        own = sprint if new else plain
        if isinstance(sprint, dict) and isinstance(sprint.get("sessions"), list):
            own = {**own, "sessions": [session if version_of(fields, session) == 2 else old
                                       for session, old in zip(sprint["sessions"], plain["sessions"], strict=True)]}
        out["sprints"].append(own)
    return out


def _settle(typed, fields):
    """Give the merged spec before `derive` the `depends_on` that the lint left in `fields`, so an entry that it removed is no changed value."""
    from scaffold_plan import _plan_tasks
    for before, after in zip(_plan_tasks(typed), _plan_tasks(fields), strict=True):
        if "depends_on" in before:
            before["depends_on"] = copy.deepcopy(after["depends_on"])
    return typed


def _changes(typed, fields, copies):
    """Each typed value that differs from a last copy, and still does behind `derive`, once."""
    from plan_fields import changed
    found = []
    for one in copies:
        moved = {entry["field"] for entry in changed(one, fields)}
        found += [entry for entry in changed(one, typed) if entry["field"] in moved and entry not in found]
    return found


def prepare(spec, spec_path, templates_dir, *, bodies_dir, project_root=None, config=None, plan_dir=None, state=None):
    """Read, compute and check a typed spec, and give it the shape that the renderer knows. The module docstring names the result."""
    import plan_build as pb
    import plan_fields as pf
    import plan_owed as owed
    import scaffold_plan as sp
    root, shared, notes = Path(project_root) if project_root else Path.cwd(), {}, []
    config, builds = sp._found_config(root) if config is None else config, state is not None and bool(plan_dir)
    manifest = pb.manifest_path(spec_path, spec) if "abbrev" in spec else None
    built = plan_dir or (root / place if manifest and (place := read_place(manifest)) else None)
    copies = last_copies(built, spec, manifest, notes) if manifest and built else []
    value, twice = pf.read_json(spec_path)
    wanted = owed.sessions_to_read(spec, state)
    fields, faults = pf.load(spec, bodies_dir, wanted)
    typed = copy.deepcopy(fields)
    found, crash = {"load": [*(twice if value is not None else ()), *faults]}, None
    for name, check in (("derive", lambda: pf.derive(fields, root, copies, notes=notes, config=config)),
                        ("resolve", lambda: pf.resolve(fields, config, root, notes=notes, shared=shared)),
                        ("lint_spec", lambda: sp.lint_spec(lintable(fields), templates_dir, root, config=config, notes=notes, design_parts=builds, shared=shared))):
        try:
            found[name] = check()
        except sp.SPEC_VALUE_ERRORS as exc:  # a value of the wrong type, which a later check names
            crash = crash or exc
    if crash and not any(found.values()):
        raise crash
    errors, rest = owed.sort_out(found, fields, state, wanted)
    notes += rest
    if crash and not errors:
        notes.append(f"a check stopped at a missing field ({type(crash).__name__}: {crash})")
    ready = SimpleNamespace(errors=errors, lacks=(state or {}).get("lacks", ()), notes=[line for line in dict.fromkeys(notes) if line != VERSION_1])
    if ready.errors:
        return ready
    folder, typed = Path(bodies_dir), _settle(typed, fields)
    if state is not None:
        answers = None
        if state.get("command") != "keys":
            answers, ready.errors = _answers_of(fields, typed, folder, root, config, copies, only=wanted, gone=state.get("gone", ()))
        if ready.errors:
            return ready
        state["asks"] = owed.open_questions(fields, root, config, state)
        state.update(fields=fields, typed=typed, copies=copies, shared=shared, changes=_changes(typed, fields, copies), answers=answers)
    ready.fields, ready.core = fields, pf.to_core(fields, root, shared=shared)
    _measure(fields, ready.core, copies, root, config)
    ready.more = {"fields": fields, "bodies": pb.load_bodies(folder, spec["abbrev"])[0] if folder.is_dir() else {},
                  "changes": state["changes"] if state is not None else [], "shared": shared}
    return ready


def _measure(fields, core, copies, root, config):
    """Give each task of version 2 in `core` its price, and each output in `fields` its limit, from one walk over the plan."""
    from plan_derive_rules import _last_task
    from plan_fields import _walk, ceiling, price
    from plan_sizes import _sizes, keep_sizes
    from render_rows import typed_objects
    from render_window import _thousands
    from scaffold_plan import _has, _is_text, _rows
    walk = list(_walk(fields, config, root))
    keep_sizes(walk)
    for sprint in core["sprints"]:
        for session in sprint["sessions"]:
            for task in session["tasks"]:
                _plan, _sprint, around, own = typed_objects(fields, sprint, session, task)
                if found := price(fields, around, own, root=root, config=config, walk=walk) if own is not None else None:
                    # The header of the task file adds up its rounded addends, so this figure does too.
                    task["estimate_k"] = float(sum((_thousands(tokens, name == "work") for name, tokens in found["addends"].items()), Decimal(0)))
    for up in (up for kind, _at, up in walk if kind == "task"):
        former = {row["path"]: row for row in _rows(_last_task(copies, up), "outputs") if _is_text(row.get("path"))} if not up["pending"] else {}
        for out in _rows(up["task"], "outputs"):
            if (found := ceiling(fields, out, root, config, tasks=walk)) is None:
                continue
            old = former.get(out["path"], {})
            if not _has(out, "cap") and _is_limit(old.get("limit")) and all(old.get(key) == out.get(key) for key in ("action", "adds_bytes", "cap")):
                out["limit"] = old["limit"]
                continue
            out["limit"] = {"size": found[0], "unit": found[1]}
            if out.get("action") == "edit" and found[1] == "bytes" and not _has(out, "cap"):
                out["limit"]["room"] = found[0] - round(_sizes(walk, out["path"], up["task"], root, config, before=True)[0])


def _is_limit(value):
    from scaffold_plan import is_int
    return isinstance(value, dict) and is_int(value.get("size")) and isinstance(value.get("unit"), str) and ("room" not in value or is_int(value["room"]))


def with_names(ready, core):
    """The arguments of `render_all` for version 2. The typed fields take each name that the name caps cut in `core`.

    `ready.fields` keeps the typed names, so a fields copy never shows a cut name as a changed value.
    """
    from plan_owed import fill_neutral
    from render_rows import typed_objects
    fields = fill_neutral(copy.deepcopy(ready.fields), ready.lacks)
    for sprint in core["sprints"]:
        for session in sprint["sessions"]:
            for task in session["tasks"]:
                for typed, plain in zip(typed_objects(fields, sprint, session, task)[1:], (sprint, session, task), strict=True):
                    if typed is not None:
                        typed["name"] = plain["name"]
    return {**ready.more, "fields": fields}


def finish(ready, core, files, index, *, project_root=None, plan_dir=None):
    """Add the fields copies to `files` and the fill names of the steps to `index`. Both change in place."""
    from plan_fields import version_of
    from render_rows import typed_objects
    from scaffold_plan import _rows
    for sprint in core["sprints"]:
        for session in sprint["sessions"]:
            typed = typed_objects(ready.fields, sprint, session)[2]
            if version_of(ready.fields, typed) == 1:
                continue
            for task in _rows(typed, "tasks"):
                doc = "S{:02d}-{:02d}-{:02d}".format(*(obj["number"] for obj in (sprint, session, task)))
                index[doc]["steps"] = {f"step {n}" for n in range(1, len(_rows(task, "steps")) + 1)}
    if plan_dir:
        files.update(field_copies(ready.fields, core, project_root))


def field_copies(fields, core, root=None):
    """{the path in the tree: the text} of the fields copy of each session of version 2."""
    from plan_fields import session_copy, version_of
    from render_rows import session_dir, session_id, typed_objects
    found = {}
    for sprint in core["sprints"]:
        for session in sprint["sessions"]:
            typed = typed_objects(fields, sprint, session)[2]
            if version_of(fields, typed) == 2:
                found[f"{session_dir(sprint, session)}/{session_id(core, sprint, session)}-Fields.json"] = session_copy(fields, typed, root=root)
    return found


def with_prices(figures, core):
    """The figures of `task_figures`, where a task of version 2 has the estimate of `core` in place of None."""
    from plan_build import _task_rows
    prices = {doc: task.get("estimate_k") for doc, task in _task_rows(core)}
    return {doc: (prices.get(doc) if figure is None else figure, fills) for doc, (figure, fills) in figures.items()}


def signoffs(core, pairs, tree):
    """The Sprint Signoff in `tree` of each sprint of the (sprint, session) `pairs`. A plan of version 1 and a sprint with one session have none."""
    from scaffold_render import signoff_path
    return {rel: tree[rel] for rel in dict.fromkeys(signoff_path(core, sprint) for sprint, _session in pairs) if rel in tree}


# ---------------------------------------------------------------- a task that has started

def _bare_name(text):
    """A path as the source of a growth names it, without `./` in front and the words that `_told` of `plan_sizes.py` puts behind."""
    return re.split(r" below | in the project of ", text.strip().replace("\\", "/"))[0].removeprefix("./")


def _same_growth(out, old, up):
    """Whether the bytes of the last copy come from the growth that the author types today: its number of lines or its factor, and its file."""
    from plan_fields import _plain
    from plan_sizes import LINES_RE
    from scaffold_plan import _is_text, _share_of
    told, own = str(old.get("size_from")), [_bare_name(_plain(path, up)) for path in (out["path"], out.get("moved_from")) if _is_text(path)]
    if lines := LINES_RE.fullmatch(out["adds_bytes"].strip()):
        mean = re.search(r"the mean line of (?!the \d+ files )(.+)", told)
        named = [_bare_name(_plain(lines[2], up))] if lines[2] else own
        return told.startswith(f"{lines[1]} lines x ") and (_bare_name(mean[1]) in named if mean else not lines[2])
    factor, source = _share_of(out)
    if factor is None:
        return False
    name = _bare_name(_plain(source, up))
    if name == own[0] and out.get("action") != "create" and factor >= 0:
        factor -= 1  # a share of the file itself says what stays of it
    return told.startswith(f"{factor:g} x ") and (source == "reads" or _bare_name(told.partition(", the size of ")[2]) == name)


def hold_values(tasks, last):
    """Give each started task the growth of its last copy. Return a function that gives back the producers and the samples behind the rules.

    A value that the author types wins. A check keeps its values while its command and the changes of its task are the same.
    """
    from plan_derive_rules import _last_task, _version_2_tasks
    from scaffold_plan import _has, _is_text, _rows, is_int
    open_values = []
    for _where, up, task in _version_2_tasks(tasks) if last else ():
        former = {} if up["pending"] else _last_task(last, up)
        if not former:
            continue
        for out in _rows(task, "outputs"):
            old = next((row for row in _rows(former, "outputs") if _is_text(out.get("path")) and row.get("path") == out["path"]), {})
            if _is_text(out.get("adds_bytes")) and is_int(old.get("adds_bytes")) and not _has(out, "size_from") and _same_growth(out, old, up):
                out.update({key: old[key] for key in ("adds_bytes", "size_from") if key in old})
        open_values += [(former, task, check, [key for key in ("literal_from", "passes_on") if not _has(check, key)])
                        for criterion in _rows(task, "criteria") for check in _rows(criterion, "checks")]

    def give_back():
        def acts(row):
            return [[change.get(key) for key in ("kind", "old", "new")] for change in _rows(row, "changes")]

        for former, task, check, keys in open_values:
            old = next((row for criterion in _rows(former, "criteria") for row in _rows(criterion, "checks") if row.get("id") == check.get("id")), {})
            if old.get("command") == check.get("command") and acts(former) == acts(task):
                check.update({key: old[key] for key in keys if _has(old, key)})

    return give_back


# ---------------------------------------------------------------- the answers

def _names_at(spec, base):
    """The names of the sprint, the session and the task at a place of the spec; none for the plan."""
    names, value = [], spec
    for step in base:
        value = value[step]
        if isinstance(step, int):
            names.append(value.get("name"))
    return names


def _same_then(names, spec, base, copies):
    """Whether the last build had these names at this place too. A session without a copy cannot say no."""
    from scaffold_plan import _rows
    if not base:
        return True
    sprint = spec["sprints"][base[1]]
    numbers = [sprint.get("number"), sprint["sessions"][base[3]].get("number")]
    for one in copies:
        if [one["sprint"].get("number"), one["session"].get("number")] == numbers:
            tasks = _rows(one["session"], "tasks")
            return base[5] < len(tasks) and names == [one["sprint"].get("name"), one["session"].get("name"), tasks[base[5]].get("name")]
    return True


def _whole_answers(fields, gone):
    """The merged fields without the answers of the sessions in `gone`, whose entries may lack a key. Nobody stores them in such a call."""
    from plan_fields import _sessions
    from scaffold_plan import _rows
    if not gone:
        return fields
    fields = copy.deepcopy(fields)
    for _at, name, session in _sessions(fields):
        for task in _rows(session, "tasks") if name in gone else ():
            task.pop("answers", None)
    return fields


def _answers_of(fields, typed, folder, root, config, copies=(), *, only=None, gone=()):
    """(the bytes of the answers file or None for no file, one error for each answer that nobody gave again since its text changed).

    A hash covers what the author typed, because a computed value can change without a change of the plan. The stored hash of a part of a
    file stays while a started task of the plan writes the file. The id of a hit holds its text, so its hash never changes.
    With `only`, a list of session ids, each line of the plan and of another session stays as it is. `gone` lists the sessions that lack a field.
    Their lines and those of the plan stay too, because the text of such an answer is not whole.
    """
    import scaffold_plan as sp
    from plan_fields import _sessions, _walk
    from plan_source_rules import _begun
    fields, typed = _whole_answers(fields, gone), _whole_answers(typed, gone)
    path = Path(folder) / f"{fields['abbrev']}-answers.jsonl"
    try:
        held = path.read_bytes() if path.is_file() else None
    except OSError as exc:
        return None, [f"{path.name}: cannot read the last answers: {exc}"]
    with tempfile.TemporaryDirectory() as work:
        if held is not None:
            (Path(work) / path.name).write_bytes(b"")
        made = sp.store_answers(fields, work, root, config)
        if made is None:
            return None, []
        rows = [json.loads(line) for line in made.read_bytes().decode("utf-8").split("\n") if line]
    files, there, walk = {}, {}, []  # the file of each answer that is about no field, and the names at each place of today
    for k, (row, (_where, base, answer)) in enumerate(zip(rows, sp._answers(typed), strict=True)):
        row["names"] = _names_at(typed, base)
        if _same_then(row["names"], typed, base, copies):
            there[_holder(row)] = row["names"]
        hit = ":" in answer["ask"]
        place = None if hit else sp._place_of(answer["about"], base)
        if plan_answer_rules.is_wide(place):
            continue  # `store_answers` took the hash of the evidence
        if place is not None and (field := sp._field_at(typed, place)):
            text = json.dumps(sp._without_answers(field[1] if field[0] is None else field[0]), ensure_ascii=False, sort_keys=True)
            row["hash"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
        elif not hit and (unit := sp.UNIT_RE.fullmatch(answer["about"].strip())):
            files[k] = unit["path"]
    session_at = {tuple(map(int, re.findall(r"\d+", at))): name for at, name, _session in _sessions(typed)}
    session_named = {}  # two sessions of one sprint can have the same names
    for at, name, _session in _sessions(typed):
        session_named.setdefault(tuple(_names_at(typed, sp._place_of(at, ()))), []).append(name)

    def session_of(row):
        """The session of a stored answer: the one with its names. Among several ones, and without names, its place decides."""
        same, here = session_named.get(tuple(row["names"][:2]), []), session_at.get(_numbers(row)[:2])
        return here if row["names"] == [None] or here in same else next(iter(same), None)

    def stays(name):
        """This call neither compares nor writes the answers of a session, or of the plan for None."""
        return name in gone or (name is None and bool(gone)) or (only is not None and name not in only)

    errors, former, kept = [], {}, []
    for k, data in enumerate((held or b"").split(b"\n") if rows or only is not None or gone else (), 1):
        try:
            line = data.decode("utf-8")  # a line with a broken byte is refused, because nobody knows what stood there
            old = json.loads(line) if line.strip() else None
            if old is not None and "names" not in old:  # an older build kept the place alone
                old["names"] = there.get(_holder(old), [None])
            if old is not None and stays(session_of(old)):
                kept.append((_numbers(old), line))
            elif old is not None:
                former.setdefault(_known_by(old), []).append((old["answer"], old["reason"], old["hash"]))
        except (ValueError, TypeError, KeyError, RecursionError):
            errors.append(f"{path.name}:{k}: this line is no answer that the build wrote. Restore it, or delete the file, and then each answer counts as a new one")
    for k, row in enumerate(rows):
        if stays(session_at.get(_numbers(row)[:2])):
            continue
        same = [old for old in former.get(_known_by(row), ()) if old[:2] == (row["answer"], row["reason"])]
        if not same or row["hash"] in [old[2] for old in same]:
            continue
        walk = walk or (list(_walk(fields, config, root)) if k in files else [])
        if k in files and _begun(files[k], walk):
            row["hash"] = same[-1][2]
        else:
            errors.append(f"{row['at']}: the text at `{row['about']}` changed since the answer to {row['ask']}. {row['question'] or 'Is the answer still right?'} "
                          "Type a new answer, or the same one with a new reason")
    kept += [(_numbers(row), json.dumps(row, ensure_ascii=False)) for row in rows if not stays(session_at.get(_numbers(row)[:2]))]
    return "".join(f"{line}\n" for _at, line in sorted(kept, key=lambda one: (len(one[0]) > 1, one[0]))).encode("utf-8"), errors


def _numbers(row):
    """The numbers in the place of an answer: of its sprint, its session, its task and the answer, or of the answer alone for the plan."""
    return tuple(map(int, re.findall(r"\d+", row["at"])))


def _known_by(row):
    """What an answer is found again by: the names around it, the question and what it is about."""
    if not isinstance(row["names"], list):
        raise TypeError("names")
    return tuple(row["names"]), row["ask"], row["about"]


def _holder(row):
    """The place of the object that holds an answer."""
    return re.sub(r"\[\d+\]$", "", row["at"])


def keep_answers(state, bodies_dir):
    """Write the answers file when it differs from the one on the disk, and return the errors. A write that fails leaves the old file whole."""
    from atomic_replace import write_text_atomic
    if state.get("answers") is None:
        return []
    path = Path(bodies_dir) / f"{state['fields']['abbrev']}-answers.jsonl"
    try:
        if not path.is_file() or path.read_bytes() != state["answers"]:
            write_text_atomic(path, state["answers"].decode("utf-8"))
    except OSError as exc:
        return [f"{path.name}: cannot keep the answers in this file: {exc}"]
    return []


# ---------------------------------------------------------------- the dates of the last texts

def with_logs(files, state, out, date=None):
    """The tree with the log and the dates of the final texts. `files` has the names that the build writes below `out`."""
    from plan_build import PARTIAL_STATUS, READY_STATUS_RE
    from plan_open_slots import of_version_2
    from render_links import FIELD_DATE_RE, UPDATED, logged
    from scaffold_render import _today
    if not state.get("fields"):
        return files
    day, tree = date or _today(), dict(files)
    for rel, text in files.items():
        if not rel.endswith(".md") or not (Path(out) / rel).is_file() or not of_version_2(rel, state["fields"]):
            continue
        old = (Path(out) / rel).read_bytes().decode("utf-8", errors="replace").replace("\r\n", "\n")
        sprint = re.search(r"-S(\d{2,})-Sprint-Plan\.md$", rel)
        if sprint or rel.endswith("-Master-Plan.md"):
            if READY_STATUS_RE.search(text):  # a gate behind the last write set the other status
                old = re.sub(rf"^(\*\*Status:\*\* ){PARTIAL_STATUS}\b", r"\g<1>READY_TO_EXECUTE", old, count=1, flags=re.MULTILINE)
            tree[rel] = logged(text, old, state["changes"], day, int(sprint[1]) if sprint else None)
        elif UPDATED in text:
            new, before = text.split("\n"), old.split("\n")
            same = [line for line in new if not line.startswith(UPDATED)] == [line for line in before if not line.startswith(UPDATED)]
            tree[rel] = old if same else "\n".join(FIELD_DATE_RE.sub(rf"\g<1>{day}", line) for line in new)
    return tree
