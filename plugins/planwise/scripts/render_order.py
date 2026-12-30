"""The order of the tasks: the layers of a session, the dependency cells and lines, and the prerequisites.

`scaffold_render.py` puts each list of this module into the list of its document, and offers each name again. This module imports nothing from `scaffold_render`.

* `depends_of(env, task)` returns the producers of a task: the entries of its plain `depends_on`, and behind them each producer of `env.edges` that they lack.
  The task file, the Orchestration and the Sprint Plan print this one list, also for a session of version 2 in a plan of version 1.
* `wait_lines(env)` returns one line for each of these producers of the task of `env`, with the cause and the state that the task waits for.
* `o_prerequisite` writes the pair `prerequisite`: each session that must be COMPLETE. `to_core` of `plan_fields.py` finds them.
* `s_prerequisites` writes the pair `prerequisites`: the sessions of other sprints that the sessions of the sprint wait for, and each program with its
  versions from the `tool` fields of its tasks. A session of version 1 waits for what its `cross-sprint:` entries name.

What it cannot see: a prerequisite that only the free text of an old session states, and a program without a `tool` field.
"""

import re
import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from render_rows import (
    H,
    consume,
    field_sub,
    header_cells,
    plan_text,
    printed_ids,
    read_pair,
    session_id,
    table_row,
    table_run,
    task_id,
    typed_objects,
)

ENTRY_RE = re.compile(r"-S(\d+)(?:-(\d+))?(?:-(\d+))?$")
TOOL_RE = re.compile(r"(\S.*?)(?: version)? v?(\d\S*)", re.IGNORECASE)


def is_int(value):
    """A JSON integer. A bool is not one, although Python counts it as an int."""
    return isinstance(value, int) and not isinstance(value, bool)


def int_deps(task):
    return [d for d in task["depends_on"] if is_int(d)]


def layers(tasks):
    lv = {}
    for t in tasks:
        lv[t["number"]] = 1 + max([lv[d] for d in int_deps(t)] or [0])
    out = {}
    for n, k in sorted(lv.items()):
        out.setdefault(k, []).append(n)
    return out


def dep_text(task, sep=", "):
    parts = [f"{d:02d}" if isinstance(d, int) else str(d) for d in task["depends_on"]]
    return sep.join(parts) or "-"


def _place(entry, env):
    """The numbers of the sprint, the session and the task that an entry of the Depends On line names."""
    if is_int(entry):
        return env.sprint["number"], env.session["number"], entry
    found = ENTRY_RE.search(str(entry))
    return tuple(int(number) for number in found.groups() if number) if found else ()


def _producers(env, task):
    """{the numbers of a producer: why the task needs it}, from the typed fields."""
    from plan_cover_rules import _number
    if env.typed_plan is None:
        return {}
    name = task_id(env.spec, env.sprint, env.session, task)
    rows = next((rows for key, rows in env.edges.items() if printed_ids(key, env.typed_plan) == name), ())
    return {_number(row["task"]): row["cause"] for row in rows}


def depends_of(env, task):
    """The entries of the Depends On line of a task: a number for a producer of its session, and else the full id behind `cross-session:` or `cross-sprint:`."""
    entries = list(task["depends_on"])
    for sprint, session, number in _producers(env, task):
        near = sprint == env.sprint["number"]
        entry = number if near and session == env.session["number"] else (
            f"cross-{'session' if near else 'sprint'}: {env.spec['abbrev']}-S{sprint:02d}-{session:02d}-{number:02d}")
        if entry not in entries:
            entries.append(entry)
    return entries


def wait_lines(env):
    """One line for each entry of the Depends On line of a task of version 2: the producer, its state, the cause that the fields show and the typed reason."""
    from plan_order_rules import _target
    from scaffold_plan import _is_text, _rows
    causes, typed, lines = _producers(env, env.task), [], []
    name = task_id(env.spec, env.sprint, env.session, env.task)
    for row in _rows(env.typed_task, "depends_on"):
        if _is_text(row.get("why")):
            why = plan_text(row["why"], env.typed_plan, f"{name}, `depends_on`", env.project_root, task=env.typed_task)
            typed.append((_target(row, env.typed_plan), why))
    for entry in depends_of(env, env.task):
        place = _place(entry, env)
        told = [f"this task {printed_ids(causes[place], env.typed_plan)}"] if place in causes else []
        # A typed sprint stands as one entry for each of its sessions, and each one has its reason.
        told += [why for to, why in typed if to and (to == place or len(to) == 1 and len(place) == 2 and to == place[:1])]
        told = [" ".join(text.split()) for text in told]
        told = [text.rstrip(".") if k < len(told) - 1 else text for k, text in enumerate(told)]
        shown = f"{entry:02d}" if is_int(entry) else entry.partition(": ")[2] or entry
        lines.append(f"- {shown} must be COMPLETE" + (f": {'. '.join(told)}" if told else ""))
    return lines


def task_rows(lines, i, env):
    """The session's task table (sprint plan and orchestration): number, name and title, agent, estimate, dependencies."""
    n = table_run(lines, i)
    consume(env, lines, i, n, "metadata")
    header = header_cells(lines, i)
    rows = [table_row("Tasks", header, (t["number"], f"{t['name']}: {t['title']}", t["agent"], f"~{t['estimate_k']}K", dep_text({**t, "depends_on": depends_of(env, t)})))
            for t in env.session["tasks"]]
    return (rows, n)


def o_layers(lines, i, env):
    env.rec.names(env.tmpl, lines[i], "derived")
    lv = layers([{**t, "depends_on": depends_of(env, t)} for t in env.session["tasks"]])
    txt = " · ".join(f"L{k} = {{" + ", ".join(str(n) for n in v) + "}" for k, v in lv.items())
    return ([field_sub(lines[i], txt)], 1)


def t_depends(lines, i, env):
    consume(env, lines, i, 1, "metadata")
    out = [field_sub(lines[i], dep_text({**env.task, "depends_on": depends_of(env, env.task)}))]
    if env.version == 2 and (waits := wait_lines(env)):
        out += ["", *waits]  # the blank line keeps a reader of the header from taking them for a part of the value
    return (out, 1)


def _waited(text):
    """The ids in a plain `prerequisite` that `to_core` wrote."""
    return [] if text.startswith("None") else [name for name in text.split(", ") if name]


def o_prerequisite(lines, i, env):
    """The sessions that must be COMPLETE before this one starts."""
    if env.version == 1:
        return None
    inner, count = read_pair(lines, i)
    consume(env, lines, i, count, "metadata")
    text = env.session["prerequisite"]
    value = ", ".join(f"{name} COMPLETE" for name in _waited(text)) or text
    return [lines[i], *(field_sub(line, value) if line.startswith("**Prerequisite:**") else line for line in inner), lines[i + count - 1]], count


def _programs(tools):
    """One text for each program, with its versions in their order. A text without a version at its end stands as it is."""
    found = {}
    for tool in sorted(tools, key=lambda text: (text.lower(), text)):
        form = TOOL_RE.fullmatch(tool)
        name, version = form.groups() if form else (tool, "")
        _name, versions = found.setdefault(name.lower(), (name, []))
        if version and version not in versions:
            versions.append(version)
    return [" ".join(filter(None, (name, ", ".join(sorted(versions, key=lambda text: [int(n) for n in re.findall(r"[0-9]+", text)])))))
            for name, versions in found.values()]


def s_prerequisites(lines, i, env):
    """The sessions of other sprints and the programs that must be there before the sprint starts, or `None`."""
    from plan_fields import version_of
    from render_prompt import _tools
    from scaffold_plan import _rows
    if env.version == 1:
        return None
    _inner, count = read_pair(lines, i)
    consume(env, lines, i, count, "derived")
    waits, tools = {}, set()
    for session in env.sprint["sessions"]:
        typed = typed_objects(env.typed_plan, env.sprint, session)[2]
        if typed is not None and version_of(env.typed_plan, typed) == 2:
            names = _waited(session["prerequisite"])
            for task in _rows(typed, "tasks"):
                place = f"{session_id(env.spec, env.sprint, session)}, `tool`"
                tools |= {" ".join(plan_text(tool, env.typed_plan, place, env.project_root, task=task).split()) for tool in _tools(task, env.typed_plan)}
        else:
            entries = [entry for task in session["tasks"] for entry in task["depends_on"] if not is_int(entry)]
            names = [entry.partition(":")[2].strip() for entry in entries if entry.startswith("cross-sprint:")]
        for name in names:
            found = ENTRY_RE.search(name)
            place = tuple(int(number) for number in found.groups()[:2] if number) if found else ()
            if place[:1] != (env.sprint["number"],):
                waits[place or (0, name)] = re.sub(r"(-S\d+-\d+)-\d+$", r"\1", name)
    rows = [f"- {waits[place]} COMPLETE" for place in sorted(waits, key=lambda place: (len(place) == 2 and isinstance(place[1], str), place))]
    rows += [f"- {tool}" for tool in _programs(tools)]
    return [lines[i], *(rows or ["- None"]), lines[i + count - 1]], count


# The handlers of version 2 for each document, each with the opening comment of its pair. `task_rows`, `o_layers` and `t_depends` serve both versions,
# so they match the lines of the template inside their pairs, and `scaffold_render.py` lists them.
SPRINT_ORDER = [H(r"<!-- from: prerequisites -->", s_prerequisites)]
SPRINT_INNER_ORDER = []
ORCH_ORDER = [H(r"<!-- from: prerequisite -->", o_prerequisite)]
TASK_ORDER = []
