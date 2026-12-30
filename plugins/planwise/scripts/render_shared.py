"""The files that two sprints write.

`scaffold_render.py` puts the handlers of `SPRINT_SHARED` into the list of the Sprint Plan. This module imports nothing from `scaffold_render`.

* `s_touches` writes the pair `shared` of a Sprint Plan. It joins the outputs of all sprints by their file, and it gives one row to each file and
  each task of another sprint that writes it: the task, a text that its work leaves in the file, the order of the two sprints, and what each
  task of this sprint does to the file. It returns None for version 1 and for a sprint that shares no file.
* `writes_of(up)` gives each `Written(key, path, does, out)` of one task: the file as the rules of the plan spell it, the path as the plan prints it, what
  the task does there, and the typed output or None for an output of version 1. A part of a split and the old path of a move count too.

A folder meets each file in it that has one of its endings, and a row joins what a task writes into the file and into its folders. The condition `outputs has shared` decides whether the section stands, and it compares whole
paths, so a folder or an old path alone opens no section.
"""

import os
import posixpath
import sys
from collections import namedtuple
from pathlib import Path

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from render_rows import H, output_growth, plan_text, printed_ids
from render_tables import code, filled_pair

Written = namedtuple("Written", "key path does out")


def writes_of(up):
    """Each `Written` of a task, each file once."""
    import scaffold_plan as sp
    from plan_conditions import _paths
    from plan_fields import _plain
    found = {}

    def add(path, does, out):
        path = _plain(path, up).strip()
        found.setdefault(sp._file_key(path, up), Written(sp._file_key(path, up), path, does, out))

    for out in sp._rows(up["task"], "outputs"):
        if not sp._is_text(out.get("path")):
            continue
        does = str(out.get("action") or "write")
        moved = _plain(out["moved_from"], up).strip() if out.get("action") == "move" and sp._is_text(out.get("moved_from")) else ""
        add(out["path"], f"move from {code(moved)}" if moved else does, out)
        for part in sp._split_paths(out):
            add(part, f"{does}, as a part of {code(_plain(out['path'], up).strip())}", out)
        if moved:
            add(moved, f"move to {code(_plain(out['path'], up).strip())}", None)
    for key in sorted(_paths(up)):  # an output of version 1 is a text
        found.setdefault(key, Written(key, key, "write", None))
    return list(found.values())


def _meet(one, other):
    """The path of the file that two writes share, or None. A folder with endings holds only files with one of them, and `none` stands for no ending."""
    from scaffold_plan import _below, _spec_strings
    if one.key == other.key:
        return one.path
    for folder, file in ((one, other), (other, one)):
        if rest := _below(file.key, folder.key):
            endings, is_folder = list(_spec_strings((folder.out or {}).get("endings"))), file.path.endswith(("/", "\\")) or (file.out or {}).get("endings")
            return None if endings and not is_folder and (posixpath.splitext(rest)[1] or "none") not in endings else file.path
    return None


def _first_line(text):
    return next((line.strip() for line in str(text).splitlines() if line.strip()), "")


def _parts(written, up, root):
    """([the names of the parts that the output holds], [(kind, new text) of each change in it])."""
    import scaffold_plan as sp
    task, plan = up["task"], up["plan"]
    if written.out is None:
        return [], []

    def told(text):
        return _first_line(plan_text(text, plan, f"{sp._numbered_id(up, task)}, the output {written.path}", root, task=task))

    holds = [told(part["name"]) for part in sp._rows(written.out, "holds") if sp._is_text(part.get("name"))]
    changes = [(str(change.get("kind")), told(change["new"]) if sp._is_text(change.get("new")) else "") for change in sp._rows(task, "changes")
               if any(out is written.out for out in sp._home_outputs(change, task, up))]
    return holds, changes


def _marker(writes, up, root):
    """The texts that the work of a task leaves in the file, for a search. `writes` holds the write of the file in front of those of its folders."""
    first, texts = writes[0], []
    if first.out is None and first.does.startswith("move to "):
        return "none, that task moves the file away"
    if (first.out or {}).get("action") == "delete":
        return "none, that task deletes the file"
    for written in writes:
        holds, changes = _parts(written, up, root)
        texts += [*holds, *(new for _kind, new in changes)]
    return ", ".join(dict.fromkeys(code(text) for text in texts if text)) or "none, the plan names no text"


def _own_changes(writes, up, root):
    """What a task does to the file, on one line. A write behind the first one names its folder."""
    from scaffold_plan import _numbered_id
    first, *more = [(written.path, _change(written, up, root)) for written in writes]
    return f"{printed_ids(_numbered_id(up, up['task']), up['plan'])}: {'; '.join([first[1], *(f'in {code(path)}: {change}' for path, change in more)])}"


def _change(written, up, root):
    from scaffold_plan import _is_text, _numbered_id
    out, (holds, changes) = written.out or {}, _parts(written, up, root)
    place = f"{_numbered_id(up, up['task'])}, the output {written.path}"

    def told(text):
        return " ".join(plan_text(text, up["plan"], place, root, task=up["task"]).split())

    growth = output_growth(out)
    parts = [written.does, *(f"{key}: {told(out[key])}" for key in ("section", "when") if _is_text(out.get(key))), f"adds {told(growth)}" if growth and growth != "0 bytes" else "",
             *(f"{kind} {code(new)}" if new else kind for kind, new in changes), *map(code, filter(None, holds))]
    return "; ".join(dict.fromkeys(filter(None, parts)))


def _nearest(writes, file):
    """The writes of one task that meet a file: the write of the file itself, and behind it those of its folders."""
    return sorted(writes.values(), key=lambda written: written.key != file)


def _order(own, other, apart):
    """The order of two sprints. Two sprints that the plan pairs may run in each order."""
    if {own.get("number"), other.get("number")} in apart:
        return "**none declared**: see the Master Plan's `(no edge)` row"
    return "prior: that sprint runs first" if other["number"] < own["number"] else "later: this sprint runs first"


def s_touches(lines, i, env):
    """One row for each file of this sprint and each task of another sprint that writes it too."""
    if env.version == 1:
        return None
    import scaffold_plan as sp
    from plan_conditions import _all_tasks
    from plan_order_rules import _pairs
    root = Path(os.path.abspath(env.project_root))
    config = env.config if isinstance(env.config, dict) else sp._found_config(root)
    mine, others = [], []
    for up in _all_tasks(env.typed_plan, root, config):
        (mine if up["sprint"] is env.typed_sprint else others).extend((written, up) for written in writes_of(up))
    shared = {}  # {(the file, the other task): (the path, the names around that task, {key: its write}, {own task: (the names around it, {key: its write})})}
    for written, up in mine:
        for other, around in others:
            if path := _meet(written, other):
                key = sp._file_key(path, up), sp._numbered_id(around, around["task"])
                _path, _around, theirs, own = shared.setdefault(key, (path, around, {}, {}))
                theirs.setdefault(other.key, other)
                own.setdefault(sp._numbered_id(up, up["task"]), (up, {}))[1].setdefault(written.key, written)
    apart = _pairs(env.typed_plan)
    rows = [{"file": code(path), "co-writer task": printed_ids(name, env.typed_plan), "co-writer delta marker (content anchor)": _marker(_nearest(theirs, file), around, root),
             "ordering": _order(env.typed_sprint, around["sprint"], apart), "this sprint adds": ". ".join(_own_changes(_nearest(writes, file), up, root) for up, writes in own.values())}
            for (file, name), (path, around, theirs, own) in shared.items()]
    return filled_pair("Cross-Sprint File Touches", lines, i, env, rows) if rows else None


# The handlers of version 2 for each document, each with the opening comment of its pair.
SPRINT_SHARED = [H(r"<!-- from: shared -->", s_touches)]
