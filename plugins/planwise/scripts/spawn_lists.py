"""What a runner may write and read, from the fields copy of its task. `spawn_prompt.py` offers `task_lists` and `open_task` again.

* `open_task(task_file, project_root)`: a `Job`, the opened task. Its fields: `file`, `folder` (of the session), `root`, `task_id`, `ids` (each task id of the
  session with its file), `typed` (the task as the copy holds it), `up` (what the rules of the plan scripts take) and `env` (what `session_readers` takes).
  It raises `NoCopy` for a session without a fields copy of version 2, and ValueError with the file for one that cannot be used. An OSError goes to the caller.
* `task_lists(job, *, recovery=None, auto_run=False)`: `{"write": [...], "read": [...]}`. Each path starts at the project root when it lies there, and a
  folder ends in a slash. It raises `LostPart` when a file lost a part that the task reads.
  - An entry of `write` has `path`, `why`, `section` and `endings`. The sources are the outputs with their split names, each scratch folder of `takes`,
    the `log` of each effect, the copy that its `undo` restores, and the files in the `leaves` of each stop. `recovery` is the Recovery file of a
    sequential dispatch, and `auto_run` adds the candidates file of the task.
  - An entry of `read` has `path`, `part`, `lines` as [first, last] of today or None, `again`, the same of each further place of the part, and `opened_by`:
    `runner` for a file that the runner takes into its context, and `command` for one that only a command opens. A file with both uses has `runner` in each entry.
    A file with `command` can hold what the runner must not see, such as the answers in the fields copy.
    The paths are those of `session_readers` of `render_readers.py`.
* `write_text(entries)`, `read_text(entries)`: one line for the prompt. The files with `command` stand apart in it.
* `outputs_of(job, file)`: the write targets of a task file as entries of `write`, without the other sources.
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
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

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
    from plan_fields import spec_from_copies
    from render_readers import session_env
    from render_reads import _walk_of
    from render_rows import task_filename, task_id
    from scaffold_plan import NUMBERED_TASK_RE, _found_config, _rows
    folder, context = file.parent, SimpleNamespace()
    if fault := typed_surfaces.copy_fault(context, folder):
        raise ValueError(f"{fault[0]}:{fault[1]}: this fields copy cannot be used, because {fault[2]}. Build the plan again")
    copy = typed_surfaces.copy_of(context, folder)
    if copy is None:
        raise NoCopy(f"{folder}: this session has no fields copy of version 2, so nothing gives the values of its prompt. Write the prompt by hand")
    plan_dir = folder.parent.parent
    spec = spec_from_copies(plan_dir)
    numbers = copy["sprint"].get("number"), copy["session"].get("number")
    sprint, session = next(((sprint, session) for sprint in _rows(spec or {}, "sprints") for session in _rows(sprint, "sessions")
                            if (sprint.get("number"), session.get("number")) == numbers), (None, None))
    form = NUMBERED_TASK_RE.match(file.name)
    typed = next((task for task in _rows(session or {}, "tasks") if form and task.get("number") == int(form[1])), None)
    if typed is None:
        raise ValueError(f"{file}: the fields copy of this session holds no task with this number")
    # The walk looks for the Recovery files below the folder of the plan, which can have another name than the plan.
    home = plan_dir.parent if plan_dir.name.startswith((EXEC_DIR_PREFIX, META_DIR_PREFIX)) else plan_dir
    config, spec["plan_name"] = {**(_found_config(root) or {}), "_plans_dir": home.parent}, home.name
    env = session_env(spec, sprint, session, root, config=config, plan_dir=plan_dir)
    ids = {task_id(env.spec, env.sprint, env.session, task): folder / task_filename(env.spec, env.sprint, env.session, task) for task in env.session["tasks"]}
    own = next(task for task in env.session["tasks"] if task["number"] == typed["number"])
    return SimpleNamespace(file=file, folder=folder, root=root, task_id=task_id(env.spec, env.sprint, env.session, own), ids=ids, typed=typed,
                           up=_walk_of(env).around(typed), env=env, own=own)


# ---------------------------------------------------------------- the writes

def _from_root(path, root):
    path = Path(os.path.abspath(path))
    return path.relative_to(root).as_posix() if path.is_relative_to(root) else path.as_posix()


def outputs_of(job, file):
    """The write targets of a task file, by `write_targets`. The root of the config above the file can be another one than the root of the job."""
    from lint_gate_checks_verify import _lint_project_root
    found = write_targets(Path(file).read_text(encoding="utf-8-sig"), task_file=Path(file)) or ()
    home = Path(os.path.abspath(_lint_project_root(job.folder.parent.parent)))
    entries = []
    for target in sorted((target for target in found if isinstance(target, Entry)), key=lambda target: (target.path, target.section)):
        path, full = target.path, Path(os.path.abspath(home / target.path))
        if home != job.root and full.is_relative_to(job.folder):
            path = f"{_from_root(full, job.root)}{'/' if path.endswith('/') else ''}"
        entries.append({"path": path, "why": "output", "section": target.section, "endings": list(target.endings)})
    return entries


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
    entries = outputs_of(job, job.file)
    found = [(_key(path, job), why) for path, why in _sources(job)]
    if auto_run:
        found.append((_from_root(job.folder / "Outputs" / f"{job.task_id}-Candidates.md", job.root), "candidates"))
    if recovery:
        found.append((_from_root(recovery, job.root), "Recovery"))
    names = {posixpath.basename(entry["path"]) for entry in entries}
    for path, why in found:
        known = {entry["path"] for entry in entries if not entry["section"]}
        if path and path not in known and not (why == "left at a stop" and path in names):
            entries.append({"path": path, "why": why, "section": "", "endings": []})
    return entries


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
