"""The step that loads a changed file again before a later step relies on it.

The host reads some files only when a session starts, and an installed plugin is a copy of its source. `render_steps.py` prints `reload_lines`, and
`render_slots.py` prints `reload_slots`. `render_steps.py` imports this module, so it imports that script only inside its functions.

* `RELOAD_PATHS` holds the closed list as (patterns, place, how). The place `project` is the project root and the home folder, and the place `plugin` is each folder
  that holds `.claude-plugin/plugin.json`, on the disk or by an output of the plan. A `reload` entry of `repos` stands in front of this list.
* `reloads(env)` gives each `Reload(task, step, how, files)` of the plan, in its order. `task` is the id of the task whose step `step` first relies on a changed file.
  `files` holds a `Changed(key, path, how, plugin, writers)` for each file that the same way loads again. A step of the task that writes the file counts only behind a
  planned stop, because a restart ends the session.
  A step relies on a changed file in these forms, and in no other one:
  * a read with `use: run` names it, and it is no program file, because a program comes from the disk at each start
  * a command of the step, or of a check that it runs, starts the host (`claude`, also behind a wrapper) and names the file in its own words, or reaches it by `reachable`. "A command names or
    reaches the file" counts for such a command only. A program such as `grep`, `ruff` or `python` reads the file from the disk, so it sees the new text
  * the text of the step, the method of such a check, or a command that starts the host holds the name of the agent, the skill or the command in code marks or behind `/`
  * such a check lists the hook or the settings file in `proves`
  * a command holds `{plugin_root}`, and the file belongs to the source of planwise, whose installed copy that name means
* `reload_lines(env, up, n)` gives the lines in front of step `n`, or none. They take no number.
* `reload_slots(env)` gives the list items ``- RELOAD `<path>` = (<how>; pending)`` for the Recovery file of a session, one for each file and each reload.

What it cannot see: a step that relies on a file only in the text of the bodies file; the steps of a task of version 1; the name of a file that a task writes into a folder;
a file next to a `SKILL.md` that no command names; a script that starts the host by itself; and a source of planwise that has no manifest on the disk yet.
"""

import os
import re
import shlex
import sys
from collections import namedtuple
from pathlib import PurePosixPath

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from render_rows import printed_ids, session_id
from render_shared import writes_of
from render_tables import _joined, code

NEW_SESSION = "start a new session"
RELOAD_PATHS = (
    ((".claude/agents/**/*.md", ".claude/skills/**", ".claude/commands/**/*.md", ".claude/hooks/**", ".claude/settings.json", ".claude/settings.local.json"), "project", NEW_SESSION),
    ((".claude-plugin/plugin.json", "agents/**", "skills/**", "commands/**", "hooks/**", ".mcp.json"), "plugin", f"install the plugin again, then {NEW_SESSION}"),
)
MANIFEST = ".claude-plugin/plugin.json"
Changed = namedtuple("Changed", "key path how plugin writers")
Reload = namedtuple("Reload", "task step how files")


# ---------------------------------------------------------------- the files that the host reads at a start

def _plugin_of(key, up, written):
    """The nearest folder above a file that holds a plugin, or None."""
    root = up["site"].root
    for above in PurePosixPath(key).parents:
        manifest = (above / MANIFEST).as_posix()
        if manifest in written or (root / manifest).is_file():
            return above.as_posix()
    return None


def _way(name, up, plugin):
    """How the host loads a file again, or None for a file that needs nothing."""
    import scaffold_plan as sp
    from plan_derive_rules import _from_repo, _glob_re

    def holds(patterns, path):
        return any(_glob_re(pattern).fullmatch(path) for pattern in patterns)

    if entry := sp._repo_of(name, up):
        inside = _from_repo(name, up, entry[0])
        for row in sp._rows(entry[1], "reload"):
            if inside is not None and sp._is_text(row.get("how")) and holds(sp._spec_strings(row.get("paths")), inside):
                return " ".join(row["how"].split()).rstrip(".")
    home = os.path.expanduser("~").replace("\\", "/").rstrip("/")
    places = {"project": [name, *([name[len(home) + 1:]] if name.startswith(f"{home}/") else [])],
              "plugin": [] if plugin is None else [name if plugin == "." else name[len(plugin) + 1:]]}
    return next((how for patterns, place, how in RELOAD_PATHS if any(holds(patterns, path) for path in places[place])), None)


def _changed_by(up, written):
    """[(`Changed`, the last step of the task that writes it, or None)] for each file of a task that the host reads at a start."""
    import scaffold_plan as sp
    from plan_output_rules import _written_by
    found, name = [], sp._numbered_id(up, up["task"])
    for write in writes_of(up):
        names = [f"{write.key}/x{'' if ending == 'none' else ending}" for ending in sp._spec_strings((write.out or {}).get("endings"))] or [write.key]
        plugin = _plugin_of(names[0], up, written)
        how = next(filter(None, (_way(one, up, plugin) for one in names)), None)
        if how:
            steps = set().union(*(numbers for _part, numbers in _written_by(write.out, up["task"], up))) if write.out else set()
            found.append((Changed(write.key, write.path, how, plugin, (name,)), max(steps, default=None)))
    return found


# ---------------------------------------------------------------- a step that relies on a file

def _commands(step, up):
    """(command, its row) for each run of a step and each check that it runs, and the checks themselves."""
    import scaffold_plan as sp
    from plan_output_rules import _check_ids
    named = {text.strip() for text in sp._spec_strings(step.get("checks"))}
    checks = [check for criterion in sp._rows(up["task"], "criteria") for name, check in zip(_check_ids(criterion, up["task"]), sp._rows(criterion, "checks"), strict=True)
              if named & {name, sp._criterion_id(criterion, up["task"])}]
    rows = [(run["command"], run) for run in sp._rows(step, "runs") if sp._is_text(run.get("command"))]
    rows += [(command, check) for check in checks if sp._is_text(command := check.get("command") or sp._claimed_command(check, up))]
    return rows, checks


def _touches(key, changed):
    """A path is the changed file, or it stands in the changed folder. A folder above the file does not name it."""
    from scaffold_plan import _below
    return _below(key, changed.key) is not None


def _host_starts(command, row, up):
    """[(the words of a start of the host, the keys of the files that it names or reaches)] of a command. `claude plugin` and `claude mcp` start no session."""
    import scaffold_plan as sp
    from plan_output_rules import _folder
    from plan_reach import _base, _started, reachable
    base, root, found = _folder(row, up), up["site"].root, []
    for part in sp._scan(command, sp._is_powershell(row, up["task"])).parts:
        at = sp._in_folder(base, part.folder)
        for program, rest in _started(part):
            if _base(program) == "claude" and rest[:1] not in (["plugin"], ["plugins"], ["mcp"]):
                paths = [path for word in map(str, rest) if (path := word.partition("=")[2] if word.startswith("-") else word) and sp._is_path_word(path)]
                keys = {sp._file_key(sp._in_folder(at, path), up) for path in paths}
                found.append((" ".join(map(str, rest)), keys | {sp._file_key(path, up) for path in reachable(shlex.join(["claude", *map(str, rest)]), root=root, folder=at)}))
    return found


def _called(changed):
    """The name by which a text starts an agent, a skill or a command, or None."""
    path = PurePosixPath(changed.key)
    if path.name == "SKILL.md":
        return path.parent.name
    return path.stem if path.suffix == ".md" and {"agents", "commands"} & set(path.parts[:-1]) else None


def _calls(text, name):
    """A text holds the name in code marks or behind a slash, also with the name of its plugin in front."""
    own = rf"(?:[\w-]+:)?{re.escape(name)}(?![\w-])"
    return bool(re.search(rf"(?<!`)(`+)(?!`)\s*[/@]?{own}(?![./])[^`\r\n]*\1|(?<![\w.~*/\\-])/{own}(?![./])", text))


def _is_own(changed, up):
    """The file belongs to a source of planwise itself, whose installed copy `{plugin_root}` names."""
    from plan_part_rules import _plugin_above
    if changed.plugin is None:
        return False
    folder = up["site"].root / changed.plugin
    return _plugin_above(folder / MANIFEST) == folder


def _relies(step, changed, up):
    """A step relies on a changed file in one of the forms of the docstring."""
    import scaffold_plan as sp
    from plan_edges import paths_of
    from plan_fields import _plain, _spread
    for read in sp._rows(step, "reads"):
        if read.get("use") == "run" and sp._is_text(read.get("path")) and any(
                _touches(sp._file_key(path, up), changed) and PurePosixPath(path).suffix.lower() not in sp.EXECUTED for path in paths_of(read["path"], up)):
            return True
    rows, checks = _commands(step, up)
    commands = [(_spread(command, up), row) for command, row in rows]
    starts = [start for command, row in commands for start in _host_starts(command, row, up)]
    if any(_touches(key, changed) for _words, keys in starts for key in keys):
        return True
    told = [_plain(str(row.get(key) or ""), up) for row, key in ((step, "text"), *((check, "method") for check in checks))]
    if (name := _called(changed)) and any(_calls(text, name) for text in (*told, *(words for words, _keys in starts))):
        return True
    if re.search(r"(?:^|/)(?:hooks(?:/|$)|settings(?:\.local)?\.json$)", changed.key) and any(
            _touches(sp._file_key(word.strip("`\"'"), up), changed) for check in checks for entry in sp._spec_strings(check.get("proves"))
            for word in sp._words_of(_plain(entry, up)) if word.strip("`\"'") and sp._is_path_word(word.strip("`\"'"))):
        return True
    return _is_own(changed, up) and any("{plugin_root}" in command for command, _row in commands)


# ---------------------------------------------------------------- the reloads of a plan

def _wait(pending, changed):
    """Add a changed file to the waiting ones. A second writer of a file joins the first one."""
    old = pending.get(changed.key)
    pending[changed.key] = changed._replace(writers=tuple(dict.fromkeys([*(old.writers if old else ()), *changed.writers])))


def reloads(env):
    """Each `Reload` of the plan. The documents of one render share them."""
    kept = vars(env.rec).setdefault("kept", {})
    if "reloads" not in kept:
        kept["reloads"] = _found(env)
    return kept["reloads"]


def _found(env):
    import scaffold_plan as sp
    from plan_conditions import _all_tasks
    from render_checks import up_of
    around = up_of(env)
    ups = _all_tasks(env.typed_plan, around["site"].root, around["config"])
    written, pending, found = {write.key for up in ups for write in writes_of(up)}, {}, []
    for up in ups:
        task, own = up["task"], _changed_by(up, written)
        stops = [stop["after_step"] for stop in sp._rows(task, "stops") if sp.is_int(stop.get("after_step"))]
        moved, loaded = set(), set()
        for n, step in enumerate(sp._rows(task, "steps"), 1):
            for changed, last in own:
                if n - 1 in stops and last is not None and last < n and changed.key not in moved:
                    _wait(pending, changed)
                    moved.add(changed.key)
            for how, plugin in dict.fromkeys((changed.how, changed.plugin) for changed in pending.values() if _relies(step, changed, up)):
                files = [changed for changed in pending.values() if (changed.how, changed.plugin) == (how, plugin)]
                found.append(Reload(sp._numbered_id(up, task), n, how, files))
                pending = {key: changed for key, changed in pending.items() if changed not in files}
                loaded |= moved & {changed.key for changed in files}
        for changed, _last in own:
            if changed.key not in loaded:
                _wait(pending, changed)
    return found


def _slot_names(env, session):
    """{(place of a reload, key of its file): the name of the slot} for a session. A second reload of one file names its step."""
    found, seen = {}, set()
    for k, reload in enumerate(reloads(env)):
        if reload.task.rpartition("-")[0] == session:
            for changed in reload.files:
                again = f" before {printed_ids(reload.task, env.typed_plan)} step {reload.step}" if changed.key in seen else ""
                found[k, changed.key] = f"RELOAD {code(changed.path)}{again}"
                seen.add(changed.key)
    return found


def _session(env):
    from scaffold_plan import _numbered_id
    return _numbered_id({"plan": env.typed_plan, "sprint": env.typed_sprint, "session": env.typed_session}, {"number": 0}).rpartition("-")[0]


def reload_lines(env, up, n):
    """The lines in front of step `n` of a task, or none."""
    from scaffold_plan import _numbered_id
    own, names, lines = _numbered_id(up, up["task"]), _slot_names(env, _session(env)), []
    for k, reload in enumerate(reloads(env)):
        if (reload.task, reload.step) != (own, n):
            continue
        writers = _joined([printed_ids(name, env.typed_plan) for name in dict.fromkeys(name for changed in reload.files for name in changed.writers)])
        slots = _joined([names[k, changed.key] for changed in reload.files])
        many = len(reload.files) > 1
        lines += ["", (f"**Reload before step {n}:** {writers} changed {_joined([code(changed.path) for changed in reload.files])}, and the host still holds the old text. "
                       f"While the slot{'s' if many else ''} {slots} of `{session_id(env.spec, env.sprint, env.session)}-Recovery.md` hold{'' if many else 's'} `pending`, HALT here: {reload.how}. "
                       f"Then write the time in place of `pending`, name {printed_ids(own, env.typed_plan)}, step {n}, in the resume line, and go on with step {n}. "
                       "A delegated runner returns PARTIAL at the HALT, and the orchestrator does this work.")]
    return lines


def reload_slots(env):
    """The slots of the Recovery file of a session, one line for each file that a task must load again."""
    if env.version == 1:
        return []
    return [f"- {name} = ({reloads(env)[k].how}; pending)" for (k, _key), name in _slot_names(env, _session(env)).items()]
