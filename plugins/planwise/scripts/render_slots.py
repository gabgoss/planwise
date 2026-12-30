"""The places of a Recovery file that the run fills: the steps, the base commits, the values that move and the session commits.

`scaffold_render.py` puts the handlers of `RECOVERY_SLOTS` into the list of the Recovery file. This module imports nothing from `scaffold_render`.

* `r_step_rows` gives one row for each task, for both versions.
* `r_steps` writes the pair `steps` when a task runs in the main session: behind the row of this task one row for each of its steps, because the
  orchestrator carries them out itself. The cell `1, step 2` is no task number, so no reader takes the status of a step for that of the task.
* `r_baselines` writes the pair `base`: a slot for the session base in each repository that needs one, one for each typed `base` of a check,
  and the lines of `reload_slots`.
* `r_census` and `r_consumes` write the pairs of the moving values, from the rows of `o_census` and `s_consumes`. A value of an earlier sprint has
  only the slot `CONSUMES`.
* `r_commit_pin` writes the pair `commit_pin`, one row for each repository in which the session has an output. A commit reads `-` until the run
  writes it, because each reader of this table takes `-` for no commit.

A slot reads `<name> = (<what is known>; pending)`. The run writes the value behind the `=`. `dispatch_preflight.py` leaves out the text in brackets,
so it finds the name and no value. Each handler returns None for version 1 and without a row.

What they cannot see: the repository of a file whose folder is not on the disk and that no entry of `repos` holds.
"""

import copy
import os
import re
import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from markdown_parser import split_row_cells
from render_checks import _base_of, _repository_name, up_of
from render_claims import o_census, s_consumes
from render_reload import reload_slots
from render_rows import (
    H,
    M,
    consume,
    header_cells,
    read_pair,
    session_id,
    sub_line,
    table_row,
    table_run,
    task_id,
    template_row,
)
from render_tables import code, filled_pair

OWN = "the session"  # what `_repository_name` calls the repository of the plan
CLAIM_ROW_RE = re.compile(r"S\d+-\d+-\d+ (.+)")


def r_step_rows(lines, i, env):
    n = table_run(lines, i)
    consume(env, lines, i, n, "metadata")
    rows = []
    for t in env.session["tasks"]:
        vals = {"Task 1": M(t["name"]), "Agent": M(t["agent"])}
        rows.append(template_row("Steps", lines, i, lambda k, cell, t=t, vals=vals: sub_line(cell, env, vals) if k else t["number"]))
    return (rows, n)


def r_steps(lines, i, env):
    """The rows of the tasks, and behind each task of the main session one row for each of its steps."""
    from scaffold_plan import _is_text, _rows
    main = {} if env.version == 1 else {
        task["number"]: len(_rows(task, "steps")) for task in _rows(env.typed_session, "tasks")
        if _is_text(task.get("runs_in")) and task["runs_in"].lstrip("`* ").casefold().startswith("main session")}
    if not any(main.values()):
        return None
    inner, count = read_pair(lines, i)
    at = next(k for k, line in enumerate(inner) if line.startswith("|")) + 2
    made, taken = r_step_rows(lines, i + 1 + at, env)
    header, rows = header_cells(lines, i + 1 + at), []
    for task, row in zip(env.session["tasks"], made, strict=True):
        rows.append(row)
        rows += [table_row("Steps", header, [f"{task['number']}, step {k}", task["name"], "main session", "PENDING", *["-"] * (len(header) - 4)])
                 for k in range(1, main.get(task["number"], 0) + 1)]
    return [lines[i], *inner[:at], *rows, *inner[at + taken:], lines[i + count - 1]], count


# ---------------------------------------------------------------- the base commits

def _tasks(env):
    """(the printed id, what the rules of the plan take as `up`) for each typed task of the session."""
    from scaffold_plan import _rows
    for task in _rows(env.typed_session, "tasks"):
        around = copy.copy(env)
        around.typed_task = task
        yield task_id(env.spec, env.sprint, env.session, task), up_of(around)


def _written_repositories(env):
    """The name of each repository in which the session has an output, that of the plan first. A file outside of each repository has no commit."""
    from plan_edges import _outs
    from plan_fields import repository_of
    from scaffold_plan import _repo_of
    found = {}
    for name, up in _tasks(env):
        root = up["site"].root
        for out in _outs({**up, "task": {"outputs": up["task"].get("outputs")}}, name):
            entry = _repo_of(out.write.key, up)
            if entry or not repository_of(root) or repository_of(root / os.path.expanduser(out.write.key)):
                found[_repository_name(out.write.key, up, entry[1] if entry else None)] = None
    return sorted(found or {OWN: None}, key=lambda name: name != OWN)


def _shown(repository):
    return "the repository of this plan" if repository == OWN else code(repository)


def _typed_bases(env):
    """({the name of a typed `base`: the checks that compare with it}, the repositories whose session base a command takes)."""
    from plan_lint_rules import COPY_RE
    from plan_moving_rules import BASE_RE
    from plan_order_rules import FACT_RE
    from plan_output_rules import _check_ids
    from scaffold_plan import _is_text, _rows
    typed, taken = {}, {}
    for own, up in _tasks(env):
        checks = [(f"{own} {name}", check) for criterion in _rows(up["task"], "criteria")
                  for name, check in zip(_check_ids(criterion, up["task"]), _rows(criterion, "checks"), strict=True)]
        for row in [*(check for _name, check in checks), *(run for step in _rows(up["task"], "steps") for run in _rows(step, "runs"))]:
            if _is_text(row.get("command")) and BASE_RE.search(row["command"]):
                taken[_base_of(row["command"], up, row)] = None
        for name, check in checks:
            base = " ".join(check["base"].split()) if _is_text(check.get("base")) else "base"
            if base == "base":
                continue  # the session base, which has its own slot
            if copied := COPY_RE.fullmatch(base):
                base = f"{own} copy in step {copied[1]}"
            elif cited := FACT_RE.fullmatch(base):
                base = f"fact:{cited[1].strip()}"
            typed.setdefault(base, []).append(name)
    return typed, taken


def r_baselines(lines, i, env):
    """One slot for the session base of each repository and for each typed base, and the slots of the files to load again."""
    if env.version == 1:
        return None
    inner, count = read_pair(lines, i)
    typed, taken = _typed_bases(env)
    session = code(f"{env.vals['Abbrev'][1]}_S{env.vals['XX'][1]}_BASE")
    slots = [f"- {session} = ({_shown(name)}; pending)" for name in dict.fromkeys([*_written_repositories(env), *taken])]
    slots += [f"- `BASE` {code(base)} = (check{'s' if len(names) > 1 else ''} {', '.join(names)}; pending)" for base, names in typed.items()]
    return [lines[i], *inner, *slots, *reload_slots(env), lines[i + count - 1]], count


# ---------------------------------------------------------------- the values that move

def _rows_from(handler, name, columns, env):
    """The cells of these columns in each row that a handler of another document writes, so both files show one list of ids."""
    close = f"<!-- /from: {name} -->"
    found = handler([f"<!-- from: {name} -->", table_row(name, columns, columns), "|---" * len(columns) + "|", close], 0, env)
    if found is None:
        return []
    made = found[0][3:]
    return [split_row_cells(line) for line in made[:table_run(made, 0)]]


def _consumed(env):
    """[(id, producing task)] of the values of earlier sprints that a task of this session cites."""
    own = f"{session_id(env.spec, env.sprint, env.session)}-"
    return [(name.strip("`"), maker) for name, maker, users in _rows_from(s_consumes, "consumes", ("Name", "Producing Task", "Consuming Task"), env)
            if any(user.startswith(own) for user in users.split(", "))]


def _slots(lines, i, slots):
    """The pair at line `i` with these slots, or None without one."""
    inner, count = read_pair(lines, i)
    return ([lines[i], *inner, *slots, lines[i + count - 1]], count) if slots else None


def r_census(lines, i, env):
    """One slot for each value that the work of another task moves. The name of a claim is the one that its task cites, and the note holds its row."""
    if env.version == 1:
        return None
    consumed, slots = {name for name, _maker in _consumed(env)}, []
    for cell, value in _rows_from(o_census, "census", ("Name", "Scaffold value"), env):
        name = cell.strip("`")
        if name in consumed:
            continue
        claim = CLAIM_ROW_RE.fullmatch(name)
        row = f"; row {code(name)}" if claim else ""
        slots.append(f"- CENSUS {code(claim[1] if claim else name)} = (scaffold {value}{row}; pending)")
    return _slots(lines, i, slots)


def r_consumes(lines, i, env):
    """One slot for each value that a task of an earlier sprint makes."""
    if env.version == 1:
        return None
    return _slots(lines, i, [f"- CONSUMES {code(name)} = (producer {maker}; pending)" for name, maker in _consumed(env)])


# ---------------------------------------------------------------- the session commits

def r_commit_pin(lines, i, env):
    """One row for the commit of the session in each repository that holds an output of it."""
    if env.version == 1:
        return None
    return filled_pair("Session Commit Pin", lines, i, env, [
        {"repository": _shown(name), "session commit": "-", "push state": "not pushed", "recorded at": "-"} for name in _written_repositories(env)])


# The handlers of version 2 for each document, each with the opening comment of its pair.
RECOVERY_SLOTS = [
    H(r"<!-- from: steps -->", r_steps),
    H(r"<!-- from: base -->", r_baselines),
    H(r"<!-- from: census -->", r_census),
    H(r"<!-- from: consumes -->", r_consumes),
    H(r"<!-- from: commit_pin -->", r_commit_pin),
]
