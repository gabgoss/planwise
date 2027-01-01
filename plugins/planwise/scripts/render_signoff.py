"""The Sprint Signoff of a sprint with two or more sessions, in a plan of version 2.

`scaffold_render.py` renders the document with the handlers of `SIGNOFF`, and `linked(text, env)` then writes its links.
This module imports nothing from `scaffold_render`.

* `links` and `sessions` link the Sprint Plan and the Orchestrations. `objective` repeats what the Sprint Plan says: the body text of its
  section, or the purpose of the sprint without one.
* `criteria` prints the lines that `o_exit` of `render_acceptance.py` prints in the last session of the sprint. `anchors` gives each check
  of these criteria a row of its own, because each command has its own folder and its own expected value.
* Only the close knows the date, the agent, the results, the verdict and the notes. These places keep the words of the template, and none
  becomes a FILL marker. The renderer never reads the file on the disk, so it keeps nothing that a person wrote there.

What it cannot see: the value that a check gave before the work. The cell `Pre-Change` says `{measured}` there.
"""

import re
import sys
from types import SimpleNamespace

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from markdown_parser import split_row_cells
from render_checks import _expected, _placed, rooted
from render_criteria import (
    _around,
    _closing_items,
    _covers_by_item,
    _name,
    _or_none,
    _placed_command,
    _told,
    _written,
    closing_rows,
)
from render_links import BUILD_DAY, _to, with_links
from render_links import _written as _file_of
from render_rows import (
    H,
    item_text,
    plan_text,
    printed_ids,
    read_pair,
    session_dir,
    session_id,
    sprint_dir,
)
from render_tables import _owed, code, filled_pair

OBJECTIVE = "Sprint Objective"
OBJECTIVE_FILL = "2-3 sentences describing what this sprint "  # the marker below that heading in the Sprint Plan
BASE_RE = re.compile(r"(?<!\{)\{base\}(?!\})")


# ---------------------------------------------------------------- the links

def _beside(env):
    """`env` for the Sprint Plan. It stands in the folder of the Signoff, so a link from there is a link from here."""
    return SimpleNamespace(**{**vars(env), "tmpl": "sprint"})


def _sprint_plan(env):
    return f"{env.spec['abbrev']}-S{env.sprint['number']:02d}-Sprint-Plan.md"


def linked(text, env):
    """The whole text of the Signoff with a link in place of each `{link:<path>}`."""
    return with_links(text, env.spec, _file_of(_beside(env)), env.project_root).replace(BUILD_DAY, env.day)


def links(lines, i, env):
    """The link to the Sprint Plan."""
    return _written(lines, i, env, [f"**Sprint Plan:** {_to(_beside(env), f'{sprint_dir(env.sprint)}/{_sprint_plan(env)}')}"])


def sessions(lines, i, env):
    """One row for each session, and its name links the Orchestration. The other cells are those of the example row."""
    inner, _count = read_pair(lines, i)
    table = [split_row_cells(line) for line in inner if line.startswith("|")]
    example = dict(zip((name.lower() for name in table[0]), table[2], strict=False)) if len(table) > 2 else {}
    rows = []
    for session in env.sprint["sessions"]:
        name = session_id(env.spec, env.sprint, session)
        path = f"{session_dir(env.sprint, session)}/{name}-Orchestration.md"
        rows.append({**example, "session id": name, "name": _to(_beside(env), path, session["name"])})
    return filled_pair("Sessions Completed", lines, i, env, rows)


# ---------------------------------------------------------------- the objective

def objective(lines, i, env):
    """The objective of the Sprint Plan: the text of its body, or the purpose of the sprint."""
    body = env.bodies.get(f"S{env.sprint['number']:02d}") or {}
    texts = [text for (name, _number), text in body.get("fills", {}).items() if name.startswith(OBJECTIVE_FILL)]
    text = next(filter(None, [body.get("sections", {}).get(OBJECTIVE), *texts]), None)
    if text is not None:
        text = plan_text(text, env.typed_plan, f"{_sprint_plan(env)}, `{OBJECTIVE}`", env.project_root)
    return _written(lines, i, env, (text or env.sprint["purpose"]).split("\n"))


# ---------------------------------------------------------------- the exit criteria

def criteria(lines, i, env):
    """The exit criteria that the last session of the sprint tests."""
    return _written(lines, i, env, _or_none(closing_rows(env), "this sprint"))


def _anchor(env, cover, criterion, number, check, below):
    """The cells of one check: what a reader runs or does, where, and what it must give. A command of several lines goes into `below`, by its name."""
    from scaffold_plan import _rows, _spec_strings
    name, around = _name(env, cover.up), _around(env, cover.up)
    place, (label, row) = f"{name}, check {number}", criterion
    source = f"({row.get('strength') or 'must'}: {name} {label}, check {number})"
    expect = [" ".join(_told(env, cover.up, f"{place}, `expect`", text).split()) for text in _spec_strings(check.get("expect"))]
    command, own = _placed_command(check, cover.up)
    placed = dict(_placed(own, place, around))
    branches = len(_rows(row, "outcomes")) or 1  # the criterion accepts each outcome that it lists
    cells = {"phase": "task", "pre-change": "{measured}" if check.get("fails_on") == "today" else "invariant: {measured}", "branches": f"{branches}/{branches}"}
    if not command:
        method = " ".join(_told(env, cover.up, f"{place}, `method`", check.get("method") or "").split()).removesuffix(".")
        return {**cells, "mechanical anchor": f"{method} {source}", "folder": "-", "expect": ", ".join(expect)}
    text = printed_ids(_told(env, cover.up, f"{place}, `command`", rooted(command, own, around), True), env.typed_plan).strip()
    shown = code(text)
    if "\n" in text:
        shown, below[f"{name} {label}, check {number}"] = f"the command of check {number} in {name}, which stands below", text
    if "shell" in placed:
        shown += f", in the shell {code(placed['shell'])}"
    if BASE_RE.search(command):
        shown += f", with the base commit of {name.rpartition('-')[0]}"
    return {**cells, "mechanical anchor": f"{shown} {source}", "folder": code(placed.get("folder", ".")), "expect": _expected(expect)}


def anchors(lines, i, env):
    """One row for each check of each exit criterion, and one for a criterion that no check proves."""
    from plan_output_rules import _check_ids
    from render_claims import command_fence
    from scaffold_plan import _rows
    below, rows, empty = {}, [], dict.fromkeys(("folder", "expect", "phase", "pre-change", "branches"), "-")
    for item in _closing_items(env):
        found = [_anchor(env, cover, criterion, number, check, below) for cover in _covers_by_item(env).get(str(item["id"]).strip(), ())
                 for criterion in cover.criteria
                 for number, check in zip(_check_ids(criterion[1], cover.up["task"]), _rows(criterion[1], "checks"), strict=True)]
        text = f"{item['id']}: {item_text(item['id'], env.typed_plan, env.project_root)}"
        for cells in found or [{**empty, "mechanical anchor": _owed(item, env.typed_plan, env.project_root) or "No criterion of a task proves it"}]:
            rows.append({"#": len(rows) + 1, "exit criterion (verbatim)": text, "result": "not run", **cells})
    if not rows:
        rows.append({**empty, "#": "-", "exit criterion (verbatim)": _or_none([], "this sprint")[0], "mechanical anchor": "-", "result": "-"})
    (*pair, close), count = filled_pair("Mechanical Anchor Checks", lines, i, env, rows)
    return [*pair, *command_fence((name, text, ()) for name, text in below.items()), close], count


# The handlers, each with the opening comment of its pair.
SIGNOFF = [
    H(r"<!-- from: links -->", links),
    H(r"<!-- from: objective -->", objective),
    H(r"<!-- from: sessions -->", sessions),
    H(r"<!-- from: criteria -->", criteria),
    H(r"<!-- from: anchors -->", anchors),
]
