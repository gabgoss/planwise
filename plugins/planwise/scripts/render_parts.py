"""The parts of each output with their writer and their readers, and the deliverables of a sprint.

`scaffold_render.py` puts the handlers of `TASK_PARTS` into the list of the task file and those of `SPRINT_PARTS` into the
list of the Sprint Plan, in front of its own ones. This module imports nothing from `scaffold_render`.

* `t_expected` writes the pair `parts` of a task file: one row for each part in `holds` and for each change of an output, or one for the whole
  file. `Read by` names each later task that reads the part. Below the table stand the parts that this task reads from an earlier one, so the
  writer and the reader show one literal name. A part that shows a verdict has its closed list of words in both files.
* `s_deliverables` writes the pair `deliverables` of a Sprint Plan: the outputs behind the items of the kind `deliverable`, and each other
  output and the summary of each session as a `working file`. The line behind the table counts its rows by class.

Both return None for a document of version 1.
"""

import re
import sys
from collections import namedtuple

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from render_checks import up_of
from render_rows import (
    H,
    is_outputs_path,
    item_statement,
    output_entries,
    plan_text,
    printed_ids,
    session_dir,
    session_id,
    task_id,
)
from render_tables import code, filled_pair
from render_totals import total_line

# One part of an output. `name` is what a read names, and None stands for the whole file. `shown` is the literal text that the task types.
Part = namedtuple("Part", "name shown kind source criterion")


# ---------------------------------------------------------------- the parts of the outputs

def _words_by_part(task, up):
    """{id of a part: the words that it can show}. A verdict belongs to the part of its name, or else to the next part without one of its own."""
    import scaffold_plan as sp
    from plan_producer_rules import _outcomes
    verdicts = sp._rows(task, "verdicts")
    parts = [part for out in sp._rows(task, "outputs") for part in sp._rows(out, "holds")]
    names = {str(verdict.get("name")).strip() for verdict in verdicts}
    alone, found = [part for part in parts if sp._gives_verdict(part) and str(part.get("name")).strip() not in names], {}
    for verdict in verdicts:
        held = [part for part in parts if str(part.get("name")).strip() == str(verdict.get("name")).strip()]
        if not held and alone:
            held = [alone.pop(0)]
        for part in held:
            found[id(part)] = [text for text in _outcomes(verdict, up) if text]
    return found


def _parts_of(out, up, env):
    """Each `Part` of an output, the changes that a task makes in it among them."""
    import scaffold_plan as sp
    from plan_output_rules import _called, _written_by
    task, plan, root = up["task"], up["plan"], env.project_root
    criteria, words = sp._rows(task, "criteria"), _words_by_part(task, up)
    alone = sp._criterion_id(criteria[0], task) if len(criteria) == 1 else "-"
    place = f"{printed_ids(sp._numbered_id(up, task), plan)}, `outputs`"

    def told(text, command=False):
        return " ".join(plan_text(str(text), plan, place, root, command, task).split())

    def criterion(row):
        return str(row["criterion"]).strip() if sp._has(row, "criterion") else alone

    found = []
    for part in sp._rows(out, "holds"):
        if not sp._is_text(part.get("name")):
            continue
        name = told(part["name"])
        kind = "heading" if name.startswith("#") else str(part.get("kind") or "-")
        if listed := words.get(id(part)):
            shown = list(map(code, listed))
            kind += f", one of {', '.join(shown[:-1])} or {shown[-1]}" if len(shown) > 1 else f", always {shown[0]}"
        found.append(Part(name, name, kind, told(part["from"]) if sp._is_text(part.get("from")) else "-", criterion(part)))
    steps = {}
    for name, numbers in _written_by(out, task, up):
        if name:
            steps.setdefault(name, sorted(numbers))
    for change in sp._rows(task, "changes"):
        text = next((change[key] for key in ("new", "old") if sp._is_text(change.get(key))), None)
        if text and any(own is out for own in sp._home_outputs(change, task, up)):
            numbers = [change["step"]] if sp.is_int(change.get("step")) else steps.get(_called(change), [])
            source = f"step{'s' if len(numbers) > 1 else ''} {', '.join(map(str, numbers))}" if numbers else "-"
            found.append(Part(_called(change), told(text), str(change.get("kind") or "-"), source, criterion(change)))
    made = code(told(out["made_by"], True)) if sp._is_text(out.get("made_by")) else "-"
    return found or [Part(None, "the whole file", str(out.get("action") or "-"), made, alone)]


def _paths(out, up):
    import scaffold_plan as sp
    from plan_fields import _plain
    path = _plain(out["path"], up).strip()
    return [path, *sp._split_paths({**out, "path": path})]


def _reads_of(up):
    """[(path, part or "")] of what the steps and the checks of a task read."""
    import scaffold_plan as sp
    from plan_edges import paths_of
    from plan_fields import _plain
    task = up["task"]
    reads = [(path, _plain(read["part"], up) if sp._is_text(read.get("part")) else "") for step in sp._rows(task, "steps") for read in sp._rows(step, "reads")
             if sp._is_text(read.get("path")) for path in paths_of(read["path"], up)]
    return reads + [(path, "") for row in sp._rows(task, "criteria") for check in sp._rows(row, "checks") for text in sp._spec_strings(check.get("reads"))
                    for path in paths_of(text, up)]


def _same_place(read, reader, path, writer):
    """A read opens the file that the other task writes, a folder above it, or a file in the folder that it writes."""
    import scaffold_plan as sp
    one, other = sp._file_key(read, reader), sp._file_key(path, writer)
    if one == other or sp._below(one, other) is not None or sp._below(other, one) is not None:
        return True
    if is_outputs_path(path) or is_outputs_path(read):  # the same short name stands in the folder of each session
        short, long = sorted((one, other), key=len)
        return "/Outputs/" in short and f"/{long}".endswith(f"/{short}")
    return sp._same_file(read, path, writer)


def _taken(parts, paths, writer, reader):
    """The parts of an output that another task reads. A read without a part, or of a file without parts, takes the whole file."""
    import scaffold_plan as sp
    found = set()
    for read, wanted in _reads_of(reader):
        if any(_same_place(read, reader, path, writer) for path in paths):
            named = [part for part in parts if part.name and sp._names_part(wanted, part.name)]
            # The longer name wins over one inside it, as `Route Count` over `Route`.
            named = [part for part in named if not any(part.name != other.name and part.name in other.name for other in named)]
            found.update(part for part in parts if not wanted or part.name is None or part in named)
    return [part for part in parts if part in found]


def _tasks_of(env):
    """`up` of each task of version 2, in the order of the plan."""
    from plan_fields import version_of
    from scaffold_plan import _rows
    around = up_of(env)
    return [{**around, "sprint": sprint, "session": session, "task": task} for sprint in _rows(env.typed_plan, "sprints") for session in _rows(sprint, "sessions")
            if version_of(env.typed_plan, session) == 2 for task in _rows(session, "tasks")]


def _producers(session, number):
    """The numbers of the tasks of a session that must end before one of its tasks."""
    rows, found, waiting = {task["number"]: task["depends_on"] for task in session["tasks"]}, set(), [number]
    while waiting:
        new = {edge for edge in rows.get(waiting.pop(), ()) if isinstance(edge, int)} - found
        found |= new
        waiting += new
    return found


def _is_later(one, other, env):
    """The task `one` can run behind the task `other`. In the session of `env` the dependencies decide, and between sessions the numbers."""
    place, behind = ((up["sprint"].get("number"), up["session"].get("number")) for up in (one, other))
    if place != behind:
        return place > behind
    return one["task"] is not other["task"] and one["task"].get("number") not in _producers(env.session, other["task"].get("number"))


def t_expected(lines, i, env):
    """One row for each part of each output, and below the table the parts that this task reads from an earlier one."""
    import scaffold_plan as sp
    if env.version == 1:
        return None
    plan, up, others = env.typed_plan, up_of(env), _tasks_of(env)

    def name(other):
        return printed_ids(sp._numbered_id(other, other["task"]), plan)

    def outputs(other, reader=None):
        """The paths and the parts of each output, or with a `reader` of each one that it opens."""
        for out in sp._rows(other["task"], "outputs"):
            if sp._is_text(out.get("path")) and (reader is None or any(_same_place(read, reader, path, other) for read, _part in _reads_of(reader) for path in _paths(out, other))):
                yield _paths(out, other), _parts_of(out, other, env)

    rows, told = [], []
    later = [other for other in others if _is_later(other, up, env)]
    for paths, parts in outputs(up):
        readers = {name(other): _taken(parts, paths, up, other) for other in later}
        rows += [{"output": code(paths[0]), "part": part.shown if part.name is None else code(part.shown), "kind": part.kind, "comes from": part.source,
                  "criterion": part.criterion, "read by": ", ".join(reader for reader, taken in readers.items() if part in taken) or "-"} for part in parts]
    for other in others:
        if other["task"] is not up["task"] and _is_later(up, other, env):
            told += [f"- {code(paths[0])}: {code(part.shown)} ({part.kind}) of {name(other)}" for paths, parts in outputs(other, up)
                     for part in _taken(parts, paths, other, up) if part.name]
    out, count = filled_pair("Expected Output", lines, i, env, rows)
    if told:
        out[-1:-1] = ["", "Parts that this task reads from an earlier task, each with its literal name:", "", *dict.fromkeys(told)]
    return out, count


# ---------------------------------------------------------------- the deliverables of a sprint

def _promised(up):
    """{number of an output of the task: the deliverables that it holds}. The steps that cover an item tell its outputs, and without one each output counts."""
    import scaffold_plan as sp
    from plan_cover_rules import _covers
    from plan_fields import _plain
    from plan_output_rules import _written_by
    own, task, found = sp._numbered_id(up, up["task"]), up["task"], {}
    outs = [(k, out) for k, out in enumerate(sp._rows(task, "outputs")) if sp._is_text(out.get("path"))]
    for item in sp._rows(up["plan"], "items"):
        if item.get("kind") != "deliverable":
            continue
        entries = [text.strip() for text in sp._spec_strings(item.get("tasks"))]
        folders = [sp._file_key(_plain(form[1], up).strip(), up) for text in entries if (form := re.fullmatch(r"writes:\s*(\S.*)", text, re.DOTALL))]
        below = [k for k, out in outs if any(folder == "." or sp._below(sp._file_key(_plain(out["path"], up), up), folder) is not None for folder in folders)]
        steps = {n for n, step in enumerate(sp._rows(task, "steps"), 1) if str(item.get("id")).strip() in _covers(step)}
        if own not in entries and not below:
            continue
        written = [k for k, out in outs if any(steps & numbers for _name, numbers in _written_by(out, task, up))]
        for k in written or below or [k for k, _out in outs]:
            found.setdefault(k, []).append(item)
    return found


def s_deliverables(lines, i, env):
    """The outputs that a deliverable promises, and behind them each other output and the summary of each session."""
    if env.version == 1:
        return None
    typed = {(up["sprint"].get("number"), up["session"].get("number"), up["task"].get("number")): up for up in _tasks_of(env)}
    promised, working = [], []
    for session in env.sprint["sessions"]:
        folder, written = session_dir(env.sprint, session).rpartition("/")[2], set()
        for task in session["tasks"]:
            up = typed.get((env.sprint["number"], session["number"], task["number"]))
            items = _promised(up) if up else {}
            for k, entry in enumerate(output_entries(task)):
                path = re.sub(r"^(?:\./)+", "", entry["path"])
                path = f"{folder}/{path}" if is_outputs_path(path) else path
                written.add(path)
                row = {"deliverable": code(path), "producer": task_id(env.spec, env.sprint, session, task)}
                if k in items:
                    texts = [item_statement(item, env.typed_plan, env.project_root) for item in items[k]]
                    promised.append({**row, "class": entry.get("action") or "-", "description": "; ".join(dict.fromkeys(texts))})
                else:
                    working.append({**row, "class": "working file", "description": f"An output of the task: {task['title']}"})
        name = session_id(env.spec, env.sprint, session)
        if (summary := f"{folder}/Outputs/{name}-Summary.md") not in written:
            working.append({"deliverable": code(summary), "class": "working file", "producer": name, "description": "The summary of the session"})
    rows = [{"#": n, **row} for n, row in enumerate(promised + working, 1)]
    out, count = filled_pair("Deliverables", lines, i, env, rows)
    total = total_line(rows, "deliverables", by=lambda row: row["class"])
    at = next((k for k, line in enumerate(out) if line.startswith("**Total: ")), None)
    out[-1 if at is None else at:-1 if at is None else at + 1] = ["", total] if at is None else [total]
    return out, count


# The handlers of version 2, each with the opening comment of its pair.
TASK_PARTS = [H(r"<!-- from: parts -->", t_expected)]
SPRINT_PARTS = [H(r"<!-- from: deliverables -->", s_deliverables)]
