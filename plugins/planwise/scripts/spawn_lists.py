"""What a runner may write and read, from the fields copy of its task. `spawn_prompt.py` offers `task_lists` and `open_task` again.

* `open_task(task_file, project_root)`: a `Job`, the opened task. Its fields: `file`, `folder` (of the session), `root`, `task_id`, `ids` (each task id of the
  session with its file), `typed` (the task as the copy holds it), `up` (what the rules of the plan scripts take) and `env` (what `session_readers` takes).
  It raises `DoubleFolder` of `plan_copies.py` when the plan has two folders or two task files for one number,
  `NoCopy` for a session without a fields copy of version 2, and ValueError with the file for one that cannot be used and for
  a task file that has another name than the task with its number, such as the old file of a renamed task. An OSError goes to the caller.
* `task_lists(job, *, recovery=None, auto_run=False)`: `{"write": [...], "read": [...]}`. Each path starts at the project root when it lies there, and a
  folder ends in a slash. It raises `LostPart` when a file lost a part that the task reads, and `TwoLists` when the `**Output:**` line of the task file and the
  fields copy name different paths. A run may add a path to the line and a person may change a field, so nobody can tell which side is current. A path of the line
  that a further source below allows is no difference.
  - An entry of `write` has `path`, `why`, `section` and `endings`. The sources are the outputs with their split names, each scratch folder of `takes`,
    the `log` of each effect, the copy that its `undo` restores, and the files in the `leaves` of each stop. An output with a `section` keeps this limit
    when a further source names its file. `recovery` is the Recovery file of a
    sequential dispatch, and `auto_run` adds the candidates file of the task.
  - An entry of `read` has `path`, `part`, `lines` as [first, last] of today or None, `again`, the same of each further place of the part, and `opened_by`:
    `runner` for a file that the runner takes into its context, and `command` for one that only a command opens. A file with both uses has `runner` in each entry.
    A file with `command` can hold what the runner must not see, such as the answers in the fields copy.
    The paths are those of `session_readers` of `render_readers.py`.
* `write_text(entries)`, `read_text(entries)`: one line for the prompt. The files with `command` stand apart in it.
* `outputs_of(job, file)`: the write targets of a task file as entries of `write`, without the other sources. A path that only the Output line names counts too.
* `built_spec(spec, config=None, plan_dir=None, folder=None)`: a copy of a spec that holds each name of a sprint, a session and a task as the build writes it. A fields copy
  holds the names as the author typed them, and the build cuts them. So each script that makes a path of the plan from typed fields takes the names from here.
* `names_of(folder, config=None)`, `planned_names(folder, config=None)`: the file name of each task in the fields copy of a session folder.
* `in_auto_run(job, config)`: whether an auto run works on this session now, by the state files of `auto_run.py`.

What it cannot see: a file that `undo` or `leaves` names without an extension, a slash or a code span, the target of an effect, which the slot `permitted` names,
and a file that a script writes by itself.
"""

from __future__ import annotations

import json
import os
import posixpath
import re
import sys
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from plan_copies import (
    DoubleFolder,  # noqa: F401  -- offered to the callers of this module
)
from typed_targets import (
    _BROKEN,
    _CITATION_RE,
    _COMMAND_WORDS,
    Entry,
    _file_words,
    write_targets,
)

COPY_PROGRAMS = {"cp", "mv", "copy", "move", "copy-item", "cpi", "move-item", "mi", "scp", "rsync", "robocopy", "xcopy", "install"}
_CODE_RE = re.compile(r"`([^`]+)`")
_WORD_RE = re.compile(r"\"[^\"]*\"|'[^']*'|[^\s\"'<>|;&]+")


class NoCopy(ValueError):
    """The session has no fields copy of version 2."""


class LostPart(ValueError):
    """A file does not hold a part that the task reads."""


class TwoLists(ValueError):
    """The Output line of the task file and the fields copy name different paths."""


# ---------------------------------------------------------------- the names that the build writes

NO_NAMES = (OSError, ValueError, RecursionError, LookupError, TypeError, AttributeError)


def built_spec(spec, config=None, plan_dir=None, folder=None):
    """A copy of `spec` with each name as the build writes it: `cap_spec_names` cuts it by the caps of `config`.

    The caps can have changed since the build. So with `plan_dir`, the folder that holds the sprints, a name whose folder or file is absent gives way to the one on
    the disk with this number, when some cap gives it for the typed name. A caller that has a session folder passes it as `folder`, and it names its session and its sprint.
    """
    from config_loader import get_plan_names_config
    from plan_copies import session_places, task_files
    from render_rows import session_dir, sprint_dir, task_id
    from scaffold_plan import cap_spec_names, fit_name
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
    from scaffold_plan import load_render_config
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


# ---------------------------------------------------------------- the task

def open_task(task_file, project_root):
    """The `Job` of a task file. The module docstring names its fields and its errors."""
    file, root = Path(os.path.abspath(task_file)), Path(os.path.abspath(project_root))
    if not file.is_file():
        raise ValueError(f"{file}: this task file does not exist")
    if not root.is_dir():
        raise ValueError(f"{root}: this project folder does not exist")
    try:
        return _opened(file, root)
    except _BROKEN as exc:
        raise ValueError(f"{file.parent}: the fields copy of this session holds a value of a wrong type: {type(exc).__name__}: {exc}. Build the plan again") from exc


def _opened(file, root):
    import typed_surfaces
    from parse_plans import EXEC_DIR_PREFIX, META_DIR_PREFIX
    from plan_copies import check_folders, spec_from_copies
    from render_readers import session_env
    from render_reads import _walk_of
    from render_rows import task_filename, task_id
    from scaffold_plan import NUMBERED_TASK_RE, _found_config, _rows
    folder, context = file.parent, SimpleNamespace()
    plan_dir = folder.parent.parent
    # The walk looks for the Recovery files below the folder of the plan, which can have another name than the plan.
    home = plan_dir.parent if plan_dir.name.startswith((EXEC_DIR_PREFIX, META_DIR_PREFIX)) else plan_dir
    config = {**(_found_config(root) or {}), "_plans_dir": home.parent}
    check_folders(plan_dir)
    if fault := typed_surfaces.copy_fault(context, folder):
        raise ValueError(f"{fault[0]}:{fault[1]}: this fields copy cannot be used, because {fault[2]}. Build the plan again")
    copy = typed_surfaces.copy_of(context, folder)
    if copy is None:
        raise NoCopy(f"{folder}: this session has no fields copy of version 2, so nothing gives the values of its prompt. Write the prompt by hand")
    spec = built_spec(spec_from_copies(plan_dir), config, plan_dir, folder)
    spec["plan_name"] = home.name
    config["plan_names"] = {"folder_max": sys.maxsize, "file_max": sys.maxsize}  # each name stands as on the disk now, so nothing cuts it again
    numbers = copy["sprint"].get("number"), copy["session"].get("number")
    sprint, session = next(((sprint, session) for sprint in _rows(spec, "sprints") for session in _rows(sprint, "sessions")
                            if (sprint.get("number"), session.get("number")) == numbers), (None, None))
    form = NUMBERED_TASK_RE.match(file.name)
    typed = next((task for task in _rows(session or {}, "tasks") if form and task.get("number") == int(form[1])), None)
    if typed is None:
        raise ValueError(f"{file}: the fields copy of this session holds no task with this number")
    env = session_env(spec, sprint, session, root, config=config, plan_dir=plan_dir)
    ids = {task_id(env.spec, env.sprint, env.session, task): folder / task_filename(env.spec, env.sprint, env.session, task) for task in env.session["tasks"]}
    own = next(task for task in env.session["tasks"] if task["number"] == typed["number"])
    if not _is_file(file, now := ids[task_id(env.spec, env.sprint, env.session, own)]):
        raise ValueError(f"{file}: the fields copy of this session gives the task with this number the file {now.name}, so this file is an old one. Use {now.name}, or build the plan again when it does not exist")
    return SimpleNamespace(file=file, folder=folder, root=root, task_id=task_id(env.spec, env.sprint, env.session, own), ids=ids, typed=typed,
                           up=_walk_of(env).around(typed), env=env, own=own)


def _is_file(file, now):
    try:
        return os.path.samefile(file, now)
    except OSError:
        return False


# ---------------------------------------------------------------- the writes

def _from_root(path, root):
    path = Path(os.path.abspath(path))
    return path.relative_to(root).as_posix() if path.is_relative_to(root) else path.as_posix()


def _output_sides(job, file):
    """(the entries of the fields copy, the paths that only the Output line names, the paths that only the copy names), by `write_targets`.

    The root of the config above the file can be another one than the root of the job."""
    from lint_gate_checks_verify import _lint_project_root
    found = write_targets(Path(file).read_text(encoding="utf-8-sig"), task_file=Path(file)) or ()
    home = Path(os.path.abspath(_lint_project_root(job.folder.parent.parent)))

    def shown(path):
        full = Path(os.path.abspath(home / path))
        return f"{_from_root(full, job.root)}{'/' if path.endswith('/') else ''}" if home != job.root and full.is_relative_to(job.folder) else path
    entries = [{"path": shown(target.path), "why": "output", "section": target.section, "endings": list(target.endings)}
               for target in sorted((target for target in found if isinstance(target, Entry)), key=lambda target: (target.path, target.section))]
    return entries, *(list(map(shown, getattr(found, side, ()))) for side in ("only_line", "only_copy"))


def outputs_of(job, file):
    """The write targets of a task file. Both sides count, because another runner may write each of them."""
    entries, line, _copy = _output_sides(job, file)
    return entries + [{"path": path, "why": "output", "section": "", "endings": []} for path in line]


def _key(name, job):
    """One spelling of a path from the project root. A name that only the run knows stands for its folder."""
    from scaffold_plan import _file_key
    name = name.strip().strip("`\"'").replace("\\", "/")
    if cited := _CITATION_RE.search(name):
        name = f"{name[:cited.start()].rpartition('/')[0]}/"
        if name == "/":
            return ""
    return f"{_file_key(name, job.up)}{'/' if name.endswith('/') else ''}" if name else ""


def _path_like(word):
    from scaffold_plan import _is_path_word
    return _is_path_word(word.replace("\\", "/")) and not re.search(r"://|[*<>|]", word)


def _prose_files(text, job):
    """The files that words name without a code span. A name without a folder needs to be on the disk."""
    return [word for word in _file_words(text.replace("\\", "/")) if _path_like(word) and ("/" in word or (job.root / word).exists())]


def _files_in(text, job):
    """Each file that a field names: the whole text, or the code spans and the path words of a sentence."""
    from plan_fields import _plain
    text = " ".join(_plain(text, job.up).split())
    whole = text.strip("`").replace("\\", "/")
    if "`" not in whole and _path_like(whole) and (
            " " not in whole or (job.root / whole).exists() or (len(_file_words(whole)) == 1 and re.search(r"\.\w+$", whole) and "/" in whole and (job.root / whole).parent.is_dir())):
        return [whole]
    pieces = _CODE_RE.split(text)
    return [word for k, piece in enumerate(pieces) for word in ([piece] if k % 2 and _path_like(piece) and " " not in piece else [] if k % 2 else _prose_files(piece, job))]


def _restored(command):
    """The copies that a command of `undo` reads: the operands of a copy program without its destination, or the files behind another program."""
    words = [word.strip("\"'") for word in _WORD_RE.findall(command)]
    program = re.split(r"[\\/]", words[0])[-1].lower().removesuffix(".exe") if words else ""
    if program not in COPY_PROGRAMS:
        return [] if program in _COMMAND_WORDS else [word for word in words[1:] if _path_like(word)]
    operands, named, before = [], False, ""
    for word in words[1:]:
        if before == "-destination":
            named = True
        elif not word.startswith("-"):
            operands.append(word)
        before = word.lower()
    return operands if named else operands[:-1]


def _undo_copies(effect, job):
    """The copy that `undo` restores. The target of the effect is no copy."""
    from plan_fields import _plain
    target = _plain(effect["target"], job.up) if isinstance(effect.get("target"), str) else ""
    targets = {_key(word, job).rstrip("/") for word in (target, *_file_words(target))}
    found = []
    for k, piece in enumerate(_CODE_RE.split(_plain(effect["undo"], job.up))):
        if k % 2:
            found += _restored(piece) if " " in piece.strip() else [piece] if _path_like(piece) else []
        else:
            found += _prose_files(piece, job)
    return [word for word in found if _key(word, job).rstrip("/") not in targets]


def _sources(job):
    """(path, why) of each file that a field beside `outputs` lets the runner write."""
    from scaffold_plan import _is_text, _rows
    for take in _rows(job.typed, "takes"):
        if take.get("kind") == "scratch" and _is_text(take.get("name")):
            yield f"{_plain_name(take['name'], job)}/", "scratch"
    for effect in _rows(job.typed, "effects"):
        if _is_text(effect.get("log")):
            yield from ((path, "log") for path in _files_in(effect["log"], job))
        if _is_text(effect.get("undo")):
            yield from ((path, "undo copy") for path in _undo_copies(effect, job))
    for stop in _rows(job.typed, "stops"):
        if _is_text(stop.get("leaves")):
            yield from ((path, "left at a stop") for path in _files_in(stop["leaves"], job))


def _plain_name(name, job):
    from plan_fields import _plain
    return _plain(name, job.up).strip().strip("`").replace("\\", "/").rstrip("/")


def _writes(job, recovery, auto_run):
    entries, line, copy = _output_sides(job, job.file)
    found = [(_key(path, job), why) for path, why in _sources(job)]
    if auto_run:
        found.append((_from_root(job.folder / "Outputs" / f"{job.task_id}-Candidates.md", job.root), "candidates"))
    if recovery:
        found.append((_from_root(recovery, job.root), "Recovery"))
    names = {posixpath.basename(entry["path"]) for entry in entries}
    for path, why in found:
        # An output with a section stays limited to it, although another field names the whole file.
        known = {entry["path"].casefold() for entry in entries}
        if path and path.casefold() not in known and not (why == "left at a stop" and path in names):
            entries.append({"path": path, "why": why, "section": "", "endings": []})
    late = [path for path in line if not any(_allows(entry, path) for entry in entries)]
    if late or copy:
        sides = [f"only {side} names {', '.join(f'`{path}`' for path in paths)}" for side, paths in ((f"the `**Output:**` line of {job.file.name}", late), ("the fields copy", copy)) if paths]
        raise TwoLists(f"{', and '.join(sides)}. Nobody can tell which side is current. Ask who changed it, and write the same paths on both sides")
    return entries


def _allows(entry, path):
    """A source of the write list already lets the runner write this path."""
    own, path = entry["path"].casefold(), path.casefold()
    return path == own or (own.endswith("/") and path.startswith(own) and not entry["endings"])


# ---------------------------------------------------------------- the reads

def _is_absent(path, job, finder):
    """The file is not on the disk, and no task before this one can still bring it."""
    file, writers, unknown = finder.history(path, job.up)
    return "{" not in path and not writers and not unknown and not (file and (job.root / file).is_file())


def _reads(job):
    from plan_price_rules import _look
    from render_readers import session_readers
    from render_reads import _walk_of
    found, finder, reads = {}, _walk_of(job.env).finder, session_readers(job.env)[job.task_id]
    own = {read.path.rstrip("/") for read in reads if read.use in (None, "write")}  # the runner opens what it writes
    for read in reads:
        path, lines, again = f"{read.path.rstrip('/')}/" if read.folder else read.path, read.lines, []
        if (path, read.part) in found:
            continue
        if read.part:
            state, _place, lines = _look(read.path, read.part, job.up, finder)
            if state == "none" or (state == "open" and _is_absent(read.path, job, finder)):
                raise LostPart(f"{path} does not hold the part {read.part} that {job.task_id} reads")
            again = [list(place) for place in finder.look(read.path, read.part, job.up).places[1:]]
        found[path, read.part] = {"path": path, "part": read.part, "lines": list(lines) if lines else None, "again": again,
                                  "opened_by": "runner" if read.path.rstrip("/") in own else "command"}
    return list(found.values())


def task_lists(job, *, recovery=None, auto_run=False):
    """What the runner of an opened task may write and read. The module docstring holds the form of the entries."""
    try:
        return {"write": _writes(job, recovery, auto_run), "read": _reads(job)}
    except _BROKEN as exc:
        raise ValueError(f"{job.folder}: the fields copy of this session holds a value of a wrong type: {type(exc).__name__}: {exc}. Build the plan again") from exc


def in_auto_run(job, config):
    """Whether a run state of the phase `run` names the Orchestration of this session as its current one."""
    from install_check import state_files
    plans = (config or {}).get("_plans_dir")
    own = (job.folder / next((path.name for path in sorted(job.folder.glob("*-Orchestration.md"))), "-")).as_posix()
    for path in state_files(Path(plans) / "Plan-Runs") if plans else ():
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue  # `auto_run.py` reports a state file that nobody can read
        current = state.get("current") if isinstance(state, dict) and state.get("phase") == "run" else None
        named = current.get("orchestration") if isinstance(current, dict) else None
        if isinstance(named, str) and named.strip() and f"/{own}".endswith(f"/{named.replace(chr(92), '/').removeprefix('./').lstrip('/')}"):
            return True
    return False


# ---------------------------------------------------------------- the text

def write_text(entries):
    """The write list as one line."""
    def shown(entry):
        limits = [f"only the section `{entry['section']}`"] if entry["section"] else []
        limits += [f"only files that end in {' or '.join(entry['endings'])}"] if entry["endings"] else []
        limit = f" ({'; '.join(limits)})" if limits else ""
        return f"`{entry['path']}`{limit}"
    return ", ".join(map(shown, entries))


def read_text(entries):
    """The read list as one line, with the lines of each part. The files that only a command opens stand behind the others."""
    def shown(entry):
        if not entry["part"]:
            return f"`{entry['path']}`"
        part = entry["part"].strip("`")
        if not entry["lines"]:
            return f"`{entry['path']}` (`{part}`, not written yet)"
        again = f", and again at {', '.join(f'{first}-{last}' for first, last in entry['again'])}" if entry["again"] else ""
        return f"`{entry['path']}` lines {entry['lines'][0]}-{entry['lines'][1]}{again} (`{part}`)"
    own, theirs = (", ".join(shown(entry) for entry in entries if (entry["opened_by"] == "command") is apart) for apart in (False, True))
    return ". ".join(filter(None, [own, theirs and f"A command opens the next files, and you never open them: {theirs}"]))
