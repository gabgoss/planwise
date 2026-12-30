"""How a runner waits for a long command, and the check that new code has a caller.

`render_checks.py` and `render_steps.py` print what this module returns. Both import it, so it imports them only inside its functions.

* `caller_checks(env, up)` is a source of `CHECK_SOURCES`. The task that adds the call of a new name gets the command of
  `check_symbol_callers.py` over the files that define the name. A task that only defines it gets a line with the task that adds the call, and
  an entry `none, <reason>` its reason. The script sees the functions, the options and the config keys of Python files. For any other name the
  runner looks for the call.
* `long_commands(env, up)` gives `{(phase, name): Long}` for each command above five minutes, by the `minutes` of a run or a check. The phases are
  `step`, `before` and `after`, and the names are `step 1`, `step 1 run 2` or the id of a check. `Long` has the `minutes`, the `timeout` in
  milliseconds, the file `log` for the output, and in `reads` the place whose saved output this one reads, or None when it runs the command.
  Two places share a run when the command, the folder, the shell and the owner are equal and no output of the task changes between them. A place that
  repeats its command runs it itself, and so does the second one of two runs in a step with another command between them.
* `run_once(source)` wraps a source of `CHECK_SOURCES`: a long command gets its timeout, and a place that reads a saved output becomes an item without the command.
* `wait_checks(env, up)` is a source of `CHECK_SOURCES` with the rule for all long commands of the task, once.
* `timeout_of(minutes)` is twice the duration, at most 600,000 ms, and `minutes_of(value, up)` the highest number of a typed duration.

What it cannot see: a run of another step that changes a file which no output names. A long command that only a claim or a fact holds gets no recipe.
"""

import functools
import os
import re
import shlex
import sys
from collections import namedtuple
from pathlib import Path

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from render_rows import printed_ids, task_id
from render_tables import _joined, code

# ---------------------------------------------------------------- the callers of new code

# An entry of `wired_at`: `wirer` holds the names around the task that adds the call, or None, and `caller` the parts of the entry.
Wire = namedtuple("Wire", "definer change names homes wirer caller entry")
REASON_RE = re.compile(r"\s*none(?:\s*[,:]\s*(?:because\s+)?|\s+because\s+)?", re.IGNORECASE)


def _wires(env):
    """[Wire] for each entry of `wired_at` in the plan, in the order of the plan. The documents of one render share them."""
    kept = vars(env.rec).setdefault("kept", {})
    if "wires" not in kept:
        kept["wires"] = _found_wires(env)
    return kept["wires"]


def _found_wires(env):
    import scaffold_plan as sp
    from plan_conditions import _all_tasks
    from plan_cover_rules import _new_names
    from plan_fields import _plain, caller_of
    ups, found = _all_tasks(env.typed_plan, env.project_root, env.config), []
    tasks = {sp._numbered_id(up, up["task"]): up for up in ups}
    written = {sp._file_key(_plain(out["path"], up), up) for up in ups for out in sp._rows(up["task"], "outputs") if sp._is_text(out.get("path"))}
    for name, up in tasks.items():
        def known(path, up=up):
            key = sp._file_key(path, up)
            return key in written or (up["site"].root / key).is_file()

        for change in sp._rows(up["task"], "changes"):
            homes = [_plain(out["path"], up).strip() for out in sp._home_outputs(change, up["task"], up)]
            for entry in sp._spec_strings(change.get("wired_at")):
                if entry.strip():
                    text = _plain(entry, up).strip()
                    caller = caller_of(text, known)
                    found.append(Wire(name, change, _new_names(change, up), homes, tasks.get(caller.task or name) if caller else None, caller, text))
    return found


def _shown_names(wire):
    """The new names of a change as code spans, or the first line of its new text."""
    names = wire.names or [line.strip() for line in str(wire.change.get("new") or "").strip().splitlines()[:1]] or ["a new name"]
    return _joined([code(name) for name in names])


def _is_seen(wire):
    """`check_symbol_callers.py` finds the definition: a function, an option or a script in a Python file that is no test."""
    text = str(wire.change.get("new") or "").strip().strip("`")
    return (bool(_scanned(wire.homes)) and wire.change.get("kind") != "design" and not text.startswith("class ")
            and not any(name[:1].isupper() for name in wire.names))


def _scanned(homes):
    return [path for path in homes if path.endswith((".py", ".pyi")) and not re.search(r"(?:^|[/\\])(?:tests[/\\]|test_[^/\\]*$)", path)]


def _in_repository(path, up, root):
    """(the repository of a path from the project root, the path as that repository spells it)."""
    from plan_fields import _from_root, repository_of
    from scaffold_plan import _file_key
    full = Path(os.path.abspath(root / os.path.expanduser(_file_key(path, up))))
    found = repository_of(full)
    return (".", _from_root(full, root)) if found in (None, repository_of(root)) else (_from_root(found, root), _from_root(full, found))


def _output_paths(up):
    import scaffold_plan as sp
    from plan_fields import _plain
    return [path for out in sp._rows(up["task"], "outputs") if sp._is_text(out.get("path")) and out.get("action") != "delete"
            for path in [_plain(out["path"], up).strip()] if not sp.is_outputs_path(path)]


def _folders(paths):
    """The folder of each path, without one that lies below another."""
    found = {path.rpartition("/")[0] or "." for path in paths}
    return sorted(one for one in found if one == "." or not any(other != one and (other == "." or one.startswith(f"{other}/")) for other in found))


def _caller_command(up, wires):
    """(the command, the forms of `expect`) for the names of `wires`, whose definitions stand in one repository. Only changes without a name expect `exit 0`."""
    root = up["site"].root
    homes = list(dict.fromkeys(_in_repository(path, up, root) for wire in wires for path in _scanned(wire.homes)))
    repository, files = homes[0][0], [path for _repository, path in homes]
    callers = []
    for wire in wires:
        if not wire.caller.path:  # only the task is named, so its outputs can hold the call
            outputs = (_in_repository(path, up, root) for path in _output_paths(up))
            callers += [path for place, path in outputs if place == repository]
        else:
            place, path = _in_repository(wire.caller.path, up, root)
            # The script joins a folder of another repository to the one that it searches.
            callers.append(path if place == repository else os.path.relpath(root / place / path, root / repository).replace(os.sep, "/"))
    folders = " ".join(f"--production {shlex.quote(folder)}" for folder in _folders([*files, *callers]))
    command = (f'python -B "{{plugin_root}}/scripts/check_symbol_callers.py" --repo {shlex.quote(repository)} --base {{base}} {folders} '
               f"-- {' '.join(map(shlex.quote, files))}")
    # The script also reports a new parameter, a new key, and a name of the same file that waits for its caller, so only the names of these changes decide.
    names = dict.fromkeys(f'not "ZERO {"flag" if name.startswith("-") else "function"} {name} ("' for wire in wires for name in wire.names)
    # The first line of the script. Without it the script stopped with an error, and a missing `ZERO` line says nothing.
    return command, [*names, 'has "added symbols scanned"'] if names else ["exit 0"]


def caller_checks(env, up):
    """The rows on the callers of the names that the task defines or whose call it adds."""
    from render_checks import Row, _built_place, check_row
    from scaffold_plan import _numbered_id
    own, notes, looks, groups = _numbered_id(up, up["task"]), [], [], {}
    for wire in _wires(env):
        names = _shown_names(wire)
        is_mine = wire.wirer is not None and _numbered_id(wire.wirer, wire.wirer["task"]) == own
        if wire.definer == own and wire.caller is None:
            reason = " ".join(printed_ids(REASON_RE.sub("", wire.entry, count=1), env.typed_plan).split())
            notes.append(f"Callers: nothing calls {names}{f', because {reason}' if reason else ''}")
        elif wire.definer == own and not is_mine:
            target = f" in {code(wire.caller.path)}" if wire.caller.path else ""
            notes.append(f"Callers: this task only defines {names}. {printed_ids(wire.caller.task, env.typed_plan)} adds the call{target} and checks it.")
        elif is_mine and wire.change.get("kind") == "design" and not wire.caller.task:
            notes.append(f"Callers: the call of {names} belongs to {printed_ids(wire.entry, env.typed_plan)}")
        elif is_mine and _is_seen(wire):
            repository = _in_repository(_scanned(wire.homes)[0], up, up["site"].root)[0]
            groups.setdefault((repository, wire.definer.rpartition("-")[0], bool(wire.names)), []).append(wire)
        elif is_mine:
            where = f"{code(wire.caller.path)}{f', {wire.caller.symbol}' if wire.caller.symbol else ''}" if wire.caller.path else "the outputs of this task"
            looks.append(f"Look for a call of {names} in {where}. Expect one that is no comment and no definition")
    rows, session = [], own.rpartition("-")[0]
    for (repository, definer, _named), mine in groups.items():
        command, expect = _caller_command(up, mine)
        base = "the base commit of " + (repository if repository != "." else "the session")
        if definer != session:
            base += f"{'' if repository == '.' else ' in the session'} {printed_ids(definer, env.typed_plan)}, which defines the name"
        rows.append(check_row(f"callers {len(rows) + 1}", command, expect, fails="a new name that no production file calls", before=False, measured=False,
                              more=[("base", base), *_built_place(env)]))
    rows += [Row(None, None, f"- callers {n} · runner · invariant: {text}") for n, text in enumerate(dict.fromkeys(looks), len(rows) + 1)]
    return rows + [Row(None, None, line) for line in dict.fromkeys(notes)]


# ---------------------------------------------------------------- the long commands

Long = namedtuple("Long", "minutes timeout log reads")
# A place that starts a command: its phase and name, the step behind which it stands, the number of its run in the step or 0, the key of equal commands,
# and whether it must run it itself.
_Start = namedtuple("_Start", "place step run key minutes alone")
MOST_MS = 600_000
HEAD = "Commands above five minutes"


def minutes_of(value, up):
    """The highest number in a typed duration, or 0 without one."""
    from plan_fields import _plain
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return 0
    return max(map(float, re.findall(r"\d+(?:\.\d+)?", _plain(value, up))), default=0) if isinstance(value, str) else value


def timeout_of(minutes):
    return int(min(MOST_MS, minutes * 2 * 60_000))


def _starts(env, up):
    """[_Start] for each run of a step, each check of the Before block, and each check and run of the After block, in the order of the work."""
    from render_checks import _only, _typed
    from scaffold_plan import _is_text, _rows, _spec_strings
    task, steps = up["task"], _rows(up["task"], "steps")
    effects = {effect.get("step") for effect in _rows(task, "effects") if isinstance(effect.get("step"), int)}

    def start(phase, name, step, row, command, run=0, times=1):
        around = {**_only(task), **_only(row)}
        owner = row["owner"] if _is_text(row.get("owner")) else "runner"
        key = (command.strip(), around.get("folder", ".").strip(), around.get("shell", "bash").strip(), owner)
        return _Start((phase, name), step, run, key, minutes_of(row.get("minutes"), up), type(times) is int and times > 1)

    in_steps, behind = [], []
    for n, step in enumerate(steps, 1):
        rows = _rows(step, "runs")
        for k, run in enumerate(rows, 1):
            if _is_text(run.get("command")):
                name = f"step {n}{f' run {k}' if len(rows) > 1 else ''}"
                in_steps.append(start("step", name, n, run, run["command"], k, run.get("times")))
                if _spec_strings(run.get("expect")) and n not in effects:
                    behind.append(start("after", name, len(steps) + 1, run, run["command"]))
    checks = [(name, check, command) for _place, name, check, command in _typed(env, up) if command]
    before, after = ([start(phase, name, step, check, command, times=check.get("repeats")) for name, check, command in checks] for phase, step in (("before", 0), ("after", len(steps) + 1)))
    return before, [*in_steps, *after, *behind]


def _changes_between(up):
    """A test whether a step changes an output, or acts on something outside, behind one step and up to another one."""
    from plan_output_rules import _written_by
    from scaffold_plan import _is_text, _rows
    task, writing, unknown = up["task"], {}, False
    for out in _rows(task, "outputs"):
        if _is_text(out.get("path")):
            steps = set().union(*(numbers for _name, numbers in _written_by(out, task, up)))
            unknown = unknown or not steps
            for n in steps:
                writing.setdefault(n, set()).add(" ".join(str(out.get("made_by") or "").split()))
    acting = {effect["step"] for effect in _rows(task, "effects") if isinstance(effect.get("step"), int)}
    last = len(_rows(task, "steps"))

    def changed(start, end, command):
        if any(n in acting or n in writing or unknown for n in range(start + 1, min(end, last) + 1)):
            return True
        # Nobody can tell whether another command of the first step writes its file before or after this one.
        return bool(writing.get(start, set()) - {"", " ".join(command.split())})
    return changed


def _is_apart(first, start, chain):
    """Another command stands between two runs of one step. It can change what the command reads, and no field says so."""
    return any(one.step == first.step == start.step and first.run < one.run < start.run and one.key != start.key for one in chain)


def _log(env, name, shell):
    folder = "$env:TEMP" if re.match(r"powershell|pwsh", shell, re.IGNORECASE) else "/tmp"
    own = task_id(env.spec, env.sprint, env.session, env.task)
    return f"{folder}/{own}-{re.sub(r'[^A-Za-z0-9_.]+', '-', name)}.log"


def long_commands(env, up):
    """{(phase, name): Long} for each place of the task that starts a command above five minutes."""
    from plan_conditions import LONG_MINUTES
    chains, changed, found = _starts(env, up), _changes_between(up), {}
    minutes = {}
    for start in (*chains[0], *chains[1]):
        minutes[start.key] = max(minutes.get(start.key, 0), start.minutes)
    for chain in chains:
        last = {}
        for start in chain:
            if minutes[start.key] <= LONG_MINUTES:
                continue
            first = last.get(start.key)
            if first and (start.alone or _is_apart(first, start, chain) or changed(first.step, start.step, start.key[0])):
                first = None
            if not first:
                last[start.key] = start
            name = (first or start).place[1]
            found[start.place] = Long(minutes[start.key], timeout_of(minutes[start.key]), _log(env, name, start.key[2]), name if first else None)
    return found


def wait_note(long):
    """What stands behind a long command of a step."""
    return f"; timeout: {long.timeout} ms, and wait for it as `{HEAD}` of this file says"


def saved_text(long):
    """The words that replace a command whose output an earlier place has saved."""
    return f"read the saved output of {long.reads} in {code(long.log)}, which runs the same command, and do not start it again"


COMMENT_RE = re.compile(r"# ([^·\r\n]+?) · ")


def run_once(source):
    """The source `source` of `CHECK_SOURCES` with the timeout of each long command, and with one run for equal ones."""
    @functools.wraps(source)
    def rows(env, up):
        from render_checks import Row
        found, longs = [], long_commands(env, up)
        for row in source(env, up):
            name = COMMENT_RE.match(row.after or row.before or "") if row.command else None
            blocks = [(text, longs.get((phase, name[1])) if name else None) for phase, text in (("before", row.before), ("after", row.after))]
            if not any(long for _text, long in blocks):
                found.append(row)
                continue
            runs = [f"{text}; timeout: {long.timeout} ms" if text and long and not long.reads else text if not long else None for text, long in blocks]
            items = [_read_item(text, long) if text and long and long.reads else None for text, long in blocks]
            found += [Row(row.command, *runs)] if any(runs) else []
            found += [Row(None, *items)] if any(items) else []
        return found
    return rows


def _read_item(comment, long):
    head, _arrow, rest = comment.removeprefix("# ").partition(" → ")
    return f"- {head.removesuffix(':')}: {saved_text(long)} → {rest}"


def wait_lines(longs):
    """The rule for the long commands of a task: which ones, how long each one takes, how to poll, and when to stop."""
    seen = {}
    for (_phase, name), long in longs.items():
        if not long.reads:
            seen.setdefault(name, f"{name} (about {long.minutes:g} minutes, timeout {long.timeout} ms, output in {code(long.log)})")
    return [f"{HEAD}: {', '.join(seen.values())}. For each one:",
            "- Start it with its timeout. When it can need longer than the timeout, start it in the background.",
            ("- Save its output and its exit code in its file. A place that reads the saved output takes both from there. After a later edit of an output the file is void, "
             "so run the command again."),
            "- A check of the After block that a step has run already, with no edit behind it, is not run again. Read its saved output.",
            ("- Poll a command in the background every 60 to 90 s with a signal that does not depend on it, such as a row count of the table that it fills. A line in its own log is no such "
             "signal. Do not end the turn while the command runs."),
            "- Stall rule: after two polls with no advance, stop the command, halt and report."]


def wait_checks(env, up):
    """The rule for the long commands of the task, once: in the Before block when it holds one of them, else in the After block."""
    from render_checks import Row
    longs = long_commands(env, up)
    is_early = any(phase == "before" for phase, _name in longs)
    return [Row(None, line if is_early else None, None if is_early else line) for line in (wait_lines(longs) if longs else [])]


def step_command(env, up, n, k, count):
    """The `Long` of the run `k` of the step `n`, which has `count` runs, or None."""
    return long_commands(env, up).get(("step", f"step {n}{f' run {k}' if count > 1 else ''}"))
