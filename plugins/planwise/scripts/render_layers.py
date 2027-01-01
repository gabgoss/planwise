"""The table that shows how the tasks of one layer collide.

`scaffold_render.py` puts the handlers of `ORCH_LAYERS` into the list of the Orchestration. This module imports nothing from `scaffold_render`.

* `o_intersection` gives the rows of a session of version 1. It compares whole paths and leaves two columns to the author.
* `o_collisions` writes the pair `collisions` of a session of version 2, with one row for each layer and a text in each cell. It asks the functions
  of `plan_edges.py` which files a task uses and writes, so the table and the order of the tasks follow one rule. Two outputs collide when one
  holds the other, or when both are one file and not each of them has a section of its own. `collides` of `typed_targets.py` says when two tasks
  take one thing, as it does for the overlap of two tasks at dispatch. It returns None for version 1.

What `o_collisions` cannot see: that one of two sections stands inside the other, and a file that only the text of a step names.
"""

import copy
import sys
from itertools import combinations, product

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from render_checks import up_of
from render_order import (
    depends_of,
    layers,
)
from render_rows import (
    H,
    _numbered,
    consume,
    header_cells,
    output_entries,
    output_text,
    plan_text,
    session_dir,
    sub_line,
    table_row,
    table_run,
    task_filename,
)
from render_tables import code, filled_pair
from token_saver_derived import (
    _names_no_path,
    _write_set_keys,
    joined_outputs,
)
from typed_targets import collides, thing_of


def o_intersection(lines, i, env):
    """One row per layer: the files two members write, as the first of them spells each."""
    n = table_run(lines, i)
    consume(env, lines, i, n, "derived")
    tasks = {t["number"]: t for t in env.session["tasks"]}
    writes = {number: output_entries(t) for number, t in tasks.items()}
    # The plan folder is unknown here, so the session folder stands in for the plan root.
    folder = env.project_root / session_dir(env.sprint, env.session)
    own = {task_filename(env.spec, env.sprint, env.session, t): folder for t in tasks.values()}
    rows = []
    for k, members in layers(env.session["tasks"]).items():
        first, shared = {}, set()
        paths = [(o["path"], m) for m in members for o in writes[m] if not _names_no_path(o["path"])]
        # `Outputs/` reads from the parent of the task file, whose name does not matter.
        keys = [key for key, _ids in _write_set_keys([(o, "m") for o, _ in paths], {"m": (folder / "m", None)},
                                                     own, folder, env.project_root)]
        joined = joined_outputs(keys, own)
        for m in members:
            mine = {}
            for key, (out, by) in zip(keys, paths):
                if by == m:
                    mine.setdefault(joined.get(key, key), out)
            shared |= {first[key] for key in mine if key in first}
            first = {**mine, **first}
        wt = " / ".join(", ".join(output_text(o) for o in writes[m]) for m in members)
        verdict = ("✅ single member" if len(members) == 1 else
                   "✅ disjoint — parallel stands" if not shared else "❌ NOT disjoint — serialized")
        mem = ", ".join(str(m) for m in members)
        inter = ", ".join(f"`{s}`" for s in sorted(shared)) or "∅"
        derived = {"layer": f"L{k}", "members": f"{{{mem}}}", "member write-targets": wt,
                   "intersection": inter, "verdict": verdict}
        # A layer-mate read needs two members. A DIRECT session has neither a layer-mate nor a shared namespace.
        if env.session["mode"] == "DIRECT":
            derived.update({"reads from a layer-mate's output": "n/a", "allocates from": "n/a"})
        elif len(members) == 1:
            derived["reads from a layer-mate's output"] = "n/a"
        # One cell per header column. A column this function cannot derive becomes a FILL marker named by its header.
        cells = [derived[h.lower()] if h.lower() in derived else sub_line("{" + h + "}", env)
                 for h in header_cells(lines, i)]
        rows.append(table_row("Layers", header_cells(lines, i), cells))
    return (rows, n)


# ---------------------------------------------------------------- version 2

def _section(out):
    """The section of an output in one spelling, or "" without one."""
    from scaffold_plan import _is_text
    text = out.get("section")
    return " ".join(text.replace("`", " ").strip().strip("#").split()).lower() if _is_text(text) else ""


def _writes_of(up, name):
    """[(`Out`, its section)] of a task, the files that its effects change included."""
    from plan_edges import _outs
    from scaffold_plan import _rows
    found = [(one, _section(out)) for out in _rows(up["task"], "outputs") for one in _outs({**up, "task": {"outputs": [out]}}, name)]
    return found + [(one, "") for one in _outs({**up, "task": {"effects": up["task"].get("effects")}}, name)]


def _both_write(mine, theirs, root):
    """(the paths that two tasks write both, the files in which each of them has a section of its own)."""
    from plan_edges import Use, _shares, _whole
    shared, apart = {}, {}
    for one, own in mine:
        for two, other in theirs:
            # Each side can limit its folder to some endings, so both are asked.
            if not all(_shares(Use(_whole(a.write.key), a.path), b, root) for a, b in ((one, two), (two, one))):
                continue
            inner = one if len(one.write.key) >= len(two.write.key) else two
            is_apart = one.write.key == two.write.key and own and other and own != other
            (apart if is_apart else shared).setdefault(inner.write.key, inner.path)
    return shared, {key: path for key, path in apart.items() if key not in shared}


def _read_from(up, own, theirs, root):
    """The paths of another task that a task reads, runs or searches, also with a run over the whole tree. A file that it writes too is no read."""
    from plan_edges import _runs_over, _shares, _takes, _uses
    keys = {out.write.key for out, _section in own}
    uses = [*_uses(up), *_runs_over(_takes(up))]
    return {out.write.key: out.path for out, _section in theirs if out.write.key not in keys and any(_shares(use, out, root) for use in uses)}


def _joined(numbers):
    return " and ".join(filter(None, (", ".join(map(str, numbers[:-1])), str(numbers[-1]))))


def o_collisions(lines, i, env):
    """One row for each layer: what its members write, read from each other and take, and which of them must wait."""
    if env.version == 1:
        return None
    from plan_edges import _takes
    plain, ups, rows = {t["number"]: t for t in env.session["tasks"]}, {}, []
    for number in plain:
        around = copy.copy(env)
        around.typed_task = _numbered(env.typed_session["tasks"], number)
        ups[number] = up_of(around)
    root = up_of(env)["site"].root
    writes = {number: _writes_of(up, str(number)) for number, up in ups.items()}
    # The line `Declared layers` counts the same producers.
    for layer, members in layers([{**task, "depends_on": depends_of(env, task)} for task in env.session["tasks"]]).items():
        shared, apart, reads, waits, takers, names, held = {}, {}, [], {}, {}, {}, {}
        for one, two in combinations(members, 2):
            both, own = _both_write(writes[one], writes[two], root)
            shared.update(both)
            apart.update(own)
            for path in both.values():
                waits.setdefault((one, two), {})[code(path)] = None
        for reader in members:
            for writer in members:
                found = _read_from(ups[reader], writes[reader], writes[writer], root) if reader != writer else {}
                for path in found.values():
                    reads.append(f"{reader} reads {code(path)} (Task {writer}'s Output)")
                    waits.setdefault((min(reader, writer), max(reader, writer)), {})[code(path)] = None
            held[reader] = _takes(ups[reader])
            for take, name in held[reader].items():
                if thing := thing_of(take):  # a run over the whole tree is none, and `_read_from` shows what it reads
                    told = plan_text(name, env.typed_plan, f"task {reader}, `takes`", env.project_root, task=ups[reader]["task"])
                    names.setdefault(thing, (take.kind, code(told)))
                    if reader not in takers.setdefault(thing, []):  # one task can spell a thing in two ways
                        takers[thing].append(reader)
        for pair in combinations(members, 2):
            for one, two in product(*(held[number] for number in pair)):
                if collides(one, two):
                    both = dict.fromkeys(f"the {kind} {name}" for kind, name in (names[thing_of(one)], names[thing_of(two)]))
                    waits.setdefault(pair, {})[" and ".join(both)] = None
        if waits:
            order = "; ".join(f"{two} after {one} on {', '.join(things)}" for (one, two), things in sorted(waits.items()))
            verdict = f"❌ NOT {'disjoint' if shared else 'parallel'} — serialized: {order}"
        elif apart:
            verdict = f"✅ disjoint — Option A, each task has its own section of {', '.join(map(code, apart.values()))}"
        else:
            verdict = "✅ single member" if len(members) == 1 else "✅ disjoint — parallel stands"
        rows.append({
            "layer": f"L{layer}", "members": f"{{{', '.join(map(str, members))}}}",
            "member write-targets": " / ".join(", ".join(map(output_text, output_entries(plain[number]))) for number in members),
            "intersection": ", ".join(map(code, shared.values())) or "∅",
            "reads from a layer-mate's output": "n/a" if len(members) == 1 else "; ".join(reads) or "∅",
            "allocates from": "; ".join(f"{names[key][1]} ({names[key][0]}, task{'s' if len(numbers) > 1 else ''} {_joined(numbers)})" for key, numbers in takers.items()) or "∅",
            "verdict": verdict})
    return filled_pair("Layers", lines, i, env, rows)


# The handlers of version 2 for each document, each with the opening comment of its pair.
ORCH_LAYERS = [H(r"<!-- from: collisions -->", o_collisions)]
