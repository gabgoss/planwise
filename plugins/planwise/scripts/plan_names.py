"""The names of a plan: the caps that cut them, and the names that a build writes. `scaffold_plan.py` and `spawn_lists.py` offer these functions again.

Name caps. The config's `plan_names` block sets three caps, in characters, and --config
names the config (without it the shipped defaults apply). `folder_max` (default 40) bounds
a sprint or session folder name, `Sprint-NN-<Name>` or `Session-NN-<Name>`. `file_max`
(default 80) bounds a task file name, `<ABBR>-SNN-NN-NN-<Agent>-<Name>.md`. Render cuts a
Name part that would pass its cap on a PascalCase word boundary, and prints one NOTE line
per cut. A cut Name also prints a NOTE for each spec value that still holds the old
folder or file text, because the spec's own paths are not rewritten. `path_max` (default
160) bounds the path of any generated file from the working
directory. Render refuses the whole plan and prints one PATH-CAP line per path over it,
with the measured length. An --out folder outside the working directory is measured inside the
plan folder only. The Consolidated Context part names a plan author writes by hand are not
generated here and stay uncapped.

* `fit_name(name, room)`, `cap_spec_names(spec, caps)`: cut one name, or each name of a copy of a spec.
* `load_name_caps(config_path)`, `load_render_config(config_path)`, `config_root(config_path)`: the caps, the config and the project root of a config file.
* `path_cap_lines(paths, out_dir, caps)`: the PATH-CAP lines of the paths over the cap.
* `built_spec(spec, config=None, plan_dir=None, folder=None)`: a copy of a spec that holds each name of a sprint, a session and a task as the build writes it. A fields copy
  holds the names as the author typed them, and the build cuts them. So each script that makes a path of the plan from typed fields takes the names from here.
* `names_of(folder, config=None)`, `planned_names(folder, config=None)`: the file name of each task in the fields copy of a session folder.

The module loads no other module of the plan scripts before a function needs it, because `token_saver_scan.py` takes `planned_names` in a plain scan.
"""

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import contextlib
import copy
import io
import json
import re
from functools import lru_cache
from pathlib import Path

# ---------------------------------------------------------------- name caps

# A PascalCase word: an acronym run, a capital with its lower-case tail, or a digit run.
NAME_WORD_RE = re.compile(r"[A-Z]+(?![a-z])[0-9]*|[A-Z][a-z0-9]*|[0-9]+")
DEFAULT_NAME_CAPS = {"folder_max": 40, "file_max": 80, "path_max": 160}


def fit_name(name, room):
    """`name` cut to at most `room` characters, on a PascalCase word boundary when a whole word fits."""
    if len(name) <= room:
        return name
    words = NAME_WORD_RE.findall(name)
    if "".join(words) != name:
        words = []
    kept = ""
    for word in words:
        if len(kept) + len(word) > room:
            break
        kept += word
    return kept or name[:max(room, 0)]


def load_name_caps(config_path):
    """(caps, error): the `plan_names` caps of a config file, or the defaults when no path is given.

    An unreadable config returns the defaults and a one-line reason, so the caller can say so.
    """
    if not config_path:
        return dict(DEFAULT_NAME_CAPS), None
    import config_loader
    try:
        # A config the YAML parser rejects raises its own error type, and load_config exits the
        # process on some bad shapes. The caps are optional, so every failure reads as "defaults",
        # and the build's own gates report the broken config.
        config = config_loader.load_config(config_path=Path(config_path))
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        # A ValueError's text says what to do, such as which command installs PyYAML.
        detail = f": {exc}" if isinstance(exc, ValueError) else ""
        return dict(DEFAULT_NAME_CAPS), f"cannot read plan_names from {config_path} ({type(exc).__name__}{detail}); the default caps apply"
    return config_loader.get_plan_names_config(config), None


def load_render_config(config_path):
    """The project config dict the render receives, or None when there is no path or it cannot be read.

    `load_name_caps` reads the same file and reports why it cannot be read, so this read prints nothing.
    """
    if not config_path:
        return None
    import config_loader
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            return config_loader.load_config(config_path=Path(config_path))
    except (Exception, SystemExit):  # noqa: BLE001
        return None


def config_root(config_path):
    """The project root a config file names, or None when there is no path or it cannot be read.

    `load_name_caps` reads the same file and reports why it cannot be read, so this read prints nothing.
    """
    if not config_path:
        return None
    import config_loader
    from token_saver_scan import config_project_root
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            return config_project_root(config_loader.load_config(config_path=Path(config_path)))
    except (Exception, SystemExit):  # noqa: BLE001
        return None


def _spec_strings(value, skip="name"):
    """Every string of a spec, leaving out the values of `skip` keys (the Name parts themselves)."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            if key != skip:
                yield from _spec_strings(item, skip)
    elif isinstance(value, list):
        for item in value:
            yield from _spec_strings(item, skip)


def cap_spec_names(spec, caps):
    """(copy of the spec with every over-cap Name part cut, NOTE lines, error lines).

    The spec must already pass `lint_spec`. A sprint or session Name keeps
    `Sprint-NN-<Name>` or `Session-NN-<Name>` inside `folder_max`. A task Name keeps
    `<ABBR>-SNN-NN-NN-<Agent>-<Name>.md` inside `file_max`. Each cut is on a PascalCase word
    boundary. A cut leaves a spec string that still names the old text, so each such string is
    reported. A cap with no room for even one character is an error, and nothing is cut then.
    """
    from render_rows import task_id
    out = copy.deepcopy(spec)
    strings = list(_spec_strings(spec))
    notes, errors = [], []

    def cut(obj, where, head, tail, limit, label):
        room = limit - len(head) - len(tail)
        if room < 1:
            errors.append(f"{where}: {label}_max {limit} leaves no room for a Name after '{head}'")
            return
        old = obj["name"]
        new = fit_name(old, room)
        if new == old:
            return
        notes.append(f"{where}: name {old} cut to {new} ({len(new)} of {room} characters; {label}_max {limit})")
        stale = sum(1 for s in strings if f"{head}{old}{tail}" in s)
        if stale:
            notes.append(f"{where}: {stale} spec value(s) still name {head}{old}{tail}; change them to {head}{new}{tail}")
        obj["name"] = new

    for sprint in out["sprints"]:
        cut(sprint, f"sprint {sprint['number']:02d}", f"Sprint-{sprint['number']:02d}-", "",
            caps["folder_max"], "folder")
        for session in sprint["sessions"]:
            where = f"sprint {sprint['number']:02d} session {session['number']:02d}"
            cut(session, where, f"Session-{session['number']:02d}-", "", caps["folder_max"], "folder")
            for task in session["tasks"]:
                head = f"{task_id(out, sprint, session, task)}-{task['agent']}-"
                cut(task, f"{where} task {task['number']:02d}", head, ".md", caps["file_max"], "file")
    return out, notes, errors


def repo_prefix(out_dir, root=None):
    """(the plan folder's path from the project root with forward slashes, whether it could be measured).

    The root is the working directory unless given. An output folder outside it cannot be measured,
    and the prefix is then empty, so only the path inside the plan folder is counted.
    """
    base = Path(root).resolve() if root else Path.cwd().resolve()
    try:
        rel = Path(out_dir).resolve().relative_to(base).as_posix()
    except ValueError:
        return "", False
    return ("" if rel == "." else rel), True


def over_cap_paths(paths, prefix, cap):
    """[(path from the project root, its length)] for each path longer than `cap` characters."""
    base = prefix.strip("/")
    full = [f"{base}/{p}" if base else p for p in paths]
    return [(p, len(p)) for p in full if len(p) > cap]


def path_cap_lines(paths, out_dir, caps):
    """PATH-CAP lines for every path over `path_max` once joined to the plan folder, and the summary line."""
    prefix, measured = repo_prefix(out_dir)
    hits = over_cap_paths(paths, prefix, caps["path_max"])
    lines = [f"PATH-CAP: {p} is {n} characters, over the {caps['path_max']} cap" for p, n in hits]
    if lines:
        where = "from the project root" if measured else "inside the plan folder only, because --out is outside the project root"
        lines.append(f"REFUSED: {len(hits)} generated path(s) are over the path cap, measured {where}. "
                     "Fix: shorten a sprint, session or task Name in the spec, or pass a shorter --out folder.")
    return lines


# ---- the names that the build writes

NO_NAMES = (OSError, ValueError, RecursionError, LookupError, TypeError, AttributeError)


def built_spec(spec, config=None, plan_dir=None, folder=None):
    """A copy of `spec` with each name as the build writes it: `cap_spec_names` cuts it by the caps of `config`.

    The caps can have changed since the build. So with `plan_dir`, the folder that holds the sprints, a name whose folder or file is absent gives way to the one on
    the disk with this number, when some cap gives it for the typed name. A caller that has a session folder passes it as `folder`, and it names its session and its sprint.
    """
    from config_loader import get_plan_names_config
    from plan_copies import session_places, task_files
    from render_rows import session_dir, sprint_dir, task_id
    out = cap_spec_names(spec, get_plan_names_config(config or {}))[0]
    places = session_places(plan_dir) if plan_dir else {}

    def take(typed, row, front, end, found, is_own=False):
        """Give `row` the name of `found`, its folder or its file on the disk."""
        core = found.name[len(front):len(found.name) - len(end)]
        if found.name == f"{front}{core}{end}" and (is_own or not (found.parent / f"{front}{row['name']}{end}").exists() and core == fit_name(typed["name"], len(core))):
            row["name"] = core

    for typed_sprint, sprint in zip(spec["sprints"], out["sprints"], strict=True):
        for typed_session, session in zip(typed_sprint["sessions"], sprint["sessions"], strict=True):
            for place in [folder] if folder and folder in places.get((sprint["number"], session["number"]), ()) else places.get((sprint["number"], session["number"]), ()):
                take(typed_sprint, sprint, sprint_dir({**sprint, "name": ""}), "", place.parent, place == folder)
                take(typed_session, session, session_dir(sprint, {**session, "name": ""}).rpartition("/")[2], "", place, place == folder)
                for typed, task in zip(typed_session["tasks"], session["tasks"], strict=True):
                    for file in task_files(place).get(task["number"], ()):
                        take(typed, task, f"{task_id(out, sprint, session, task)}-{task['agent']}-", ".md", file)
    return out


@lru_cache(maxsize=256)
def _typed_names(data):
    """The part of a fields copy, given as bytes, that the names come from."""
    held = json.loads(data.decode("utf-8"))
    rows = [{key: task[key] for key in ("number", "name", "agent")} for task in held["session"].get("tasks") or ()]
    sprint, session = ({key: held[part][key] for key in ("number", "name")} for part in ("sprint", "session"))
    return {"abbrev": held["plan"]["abbrev"], "meta": held["plan"].get("meta"), "sprints": [{**sprint, "sessions": [{**session, "tasks": rows}]}]}


@lru_cache(maxsize=32)
def _loaded_config(path, _time, _size):
    return load_render_config(path)


def _nearest_config(folder):
    from config_loader import find_config_upward
    path = find_config_upward(Path(folder).resolve())
    return _loaded_config(path, path.stat().st_mtime_ns, path.stat().st_size) if path else None


def names_of(folder, config=None):
    """{file name: number} of each task in the fields copy of a session folder, by `built_spec`. A copy that gives none raises an error of `NO_NAMES`.

    Without `config` the nearest config above the folder counts.
    """
    from plan_copies import copies_of
    from render_rows import task_filename
    folder = Path(folder).resolve()
    spec = built_spec(_typed_names(copies_of(folder)[0].read_bytes()), _nearest_config(folder) if config is None else config, folder.parent.parent, folder)
    sprint = spec["sprints"][0]
    return {task_filename(spec, sprint, sprint["sessions"][0], task): task["number"] for task in sprint["sessions"][0]["tasks"]}


def planned_names(folder, config=None):
    """`names_of` a session folder, or None without a fields copy that names a task."""
    from plan_copies import copies_of
    try:
        return (names_of(folder, config) or None) if copies_of(folder) else None
    except NO_NAMES:
        return None
