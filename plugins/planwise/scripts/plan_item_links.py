#!/usr/bin/env python3
"""Refuse an extra section and an answer of the user that no item of a plan of version 2 stands behind.

Functions:

* `item_ids(spec, session=None)`: the ids that a text may name, in the order of the merged spec, or None for a plan or a session of
  version 1. `session` is an id such as `S01-02`. Its document may also use the short id of an item in the fields file of that
  session: `N1` beside `S01-02.N1`. Each other value, such as `PLAN`, gives the ids of the whole plan.
* `heading_errors(doc, body, ids, info=None)`: one line for each `###` heading below `## Plan-Specific Sections` that a bodies file
  writes and that does not end with the id of an item, as in `### Rollback table (D7)`. `body` is the document as `parse_bodies` of
  `plan_build.py` returns it. `info` is its entry of `doc_index`, and with it the bodies of the slots below that heading count too.
  Several ids stand in one bracket with a comma between them, and each one must exist. `ids` None gives no line.
* `decision_errors(spec, bodies_dir)`: `(errors, notes)` for the table `## Decisions` of `<ABBREV>-PlanNotes.md`. Each row names the
  item, or the items, that hold the answer. A plan of version 1 gives neither, and a missing file gives one note.

What this script cannot see: whether the item says the same as the heading or the answer, a `###` heading below another section, and
an answer in a text beside the table.
"""

import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True

EXTRA = "## Plan-Specific Sections"
DECISIONS = "## Decisions"
COLUMNS = ("Number", "Decision", "Reason", "Item")
HEADING_RE = re.compile(r" {0,3}###(?:[ \t]+([^\r\n]*))?")
BRACKET_RE = re.compile(r"\(([^()]*)\)$")
LIST_RE = re.compile(r"\s*(?:[-*+]|\d+[.)])\s+\S")
SHOWN = 20


def item_ids(spec, session=None):
    """The ids of the items that a document of this session, or of the plan, may name. None for version 1."""
    from plan_fields import _sessions, version_of
    from scaffold_plan import _is_text, _rows
    if not isinstance(spec, dict):
        return None
    own = next((obj for _at, name, obj in _sessions(spec) if name == session), None)
    if version_of(spec, own) == 1:
        return None
    ids = [row["id"].strip() for row in _rows(spec, "items") if _is_text(row.get("id"))]
    short = [name.removeprefix(f"{session}.") for name in ids] if own is not None else []
    return list(dict.fromkeys([*ids, *short]))


def _named(text):
    """The ids that a cell or a bracket holds, or an empty list when it holds words or nothing."""
    names = [part.strip().strip("`").strip() for part in text.split(",")]
    return names if all(name and not re.search(r"\s", name) and re.search(r"\w", name) for name in names) else []


def _known(ids):
    more = f" and {len(ids) - SHOWN} more" if len(ids) > SHOWN else ""
    return f"The plan holds {', '.join(ids[:SHOWN])}{more}" if ids else "The plan holds no item"


def _headings(text):
    """The text of each `###` heading of a body outside a fence."""
    from scaffold_plan import fence_step
    depth = ()
    for line in text.split("\n"):
        if not depth and (mark := HEADING_RE.fullmatch(line.rstrip())):
            yield mark[1] or ""
        depth = fence_step(line, depth)


def _extra_headings(body, info):
    """Each heading that the bodies of one document write below `## Plan-Specific Sections`."""
    from scaffold_plan import norm
    children = {child for child, parent in info.get("nested", ()) if parent == EXTRA}
    for heading, text in body["sections"].items():
        if heading == EXTRA or heading in children:
            yield from _headings(text)
    places = {norm(name): h3 for name, h2, h3 in info.get("markers", ()) if h2 == EXTRA}
    for (name, _k), text in body["fills"].items():
        if name not in places or not text:
            continue
        slot = f"<!-- FILL: {{{name}}} -->"
        if slot in (places[name] or ""):
            yield from _headings(places[name].replace(slot, text))
        else:
            yield from _headings(text)


def heading_errors(doc, body, ids, info=None):
    """The lint lines of the extra sections of one document."""
    from scaffold_plan import norm
    errors = []
    for text in _extra_headings(body, info or {}) if ids is not None else ():
        # A mark in a comment and closing `#` signs are no words of the heading.
        title = norm(re.sub(r"\s#+\s*$", "", re.sub(r"\s*<!--.*?-->\s*$", "", text)))
        bracket = BRACKET_RE.search(title)
        names = _named(bracket[1]) if bracket else []
        at = f"doc={doc} key=section: {EXTRA}: ### {title}"
        if not names:
            errors.append(f"{at}: the heading does not end with the id of the item that asks for it. "
                          f"Fix: write the id in round brackets at the end. {_known(ids)}")
        errors.extend(f"{at}: no item has the id {name}. {_known(ids)}" for name in names if name not in ids)
    return errors


def _section(lines):
    """The (number, line) pairs below `## Decisions` outside a fence, or None without that heading."""
    from scaffold_plan import fence_step, norm_heading
    found, depth, inside = None, (), False
    for number, line in enumerate(lines, 1):
        if not depth and re.match(r"##?\s", line):
            inside = norm_heading(line) == DECISIONS
            found = [] if inside and found is None else found
        elif inside and not depth and not line.startswith("```"):
            found.append((number, line))
        depth = fence_step(line, depth)
    return found


def _tables(rows):
    """The tables of these lines: lists of (number, line) with adjacent lines that start with a pipe."""
    tables, last = [], None
    for number, line in rows:
        if line.lstrip().startswith("|"):
            if last != number - 1:
                tables.append([])
            tables[-1].append((number, line))
            last = number
    return tables


def _row_errors(table, at, ids):
    from markdown_parser import retried_cells, split_row_cells
    head = split_row_cells(table[0][1])
    names = [cell.casefold() for cell in head]
    if "item" not in names:
        yield (f"{at}:{table[0][0]}: the table {DECISIONS} has no column Item. Its columns are {', '.join(COLUMNS)}, "
               "and Item holds the id of the item that holds the answer")
        return
    for number, line in table[1:]:
        cells = retried_cells(line, split_row_cells(line), len(head))
        if all(re.fullmatch(r":?-+:?", cell) for cell in cells):
            continue
        spot = f"{at}:{number}"
        if len(cells) != len(head):
            yield f"{spot}: the row has {len(cells)} cells, and the table {DECISIONS} has {len(head)} columns. Write a pipe in a cell as \\|"
            continue
        what = next((f" {cells[k]}" for k, name in enumerate(names) if name == "number" and cells[k]), "")
        found = _named(cells[names.index("item")])
        if not found:
            yield (f"{spot}: the decision{what} names no item, so no task sees the answer. "
                   f"Fix: add an item that holds it, and write its id into the column Item. {_known(ids)}")
        yield from (f"{spot}: the decision{what} names the item {name}, and no item has this id. {_known(ids)}"
                    for name in found if name not in ids)


def decision_errors(spec, bodies_dir):
    """(errors, notes) for the decisions of the plan notes."""
    ids = item_ids(spec)
    if ids is None:
        return [], []
    path = Path(bodies_dir) / f"{spec.get('abbrev')}-PlanNotes.md"
    if not path.is_file():
        return [], [f"{path.name} is missing from {Path(bodies_dir).as_posix()}, so this run tested no decision of the plan notes"]
    try:
        text = path.read_bytes().decode("utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        return [f"{path.name}: nobody can read this file ({type(exc).__name__}: {exc}). Fix: write it as UTF-8 text"], []
    rows = _section(text.replace("\r\n", "\n").split("\n"))
    if rows is None:
        return [], [f"{path.name} holds no section {DECISIONS}, so this run tested no decision of the plan notes"]
    tables = _tables(rows)
    if not tables:
        listed = next((number for number, line in rows if LIST_RE.match(line)), None)
        return [f"{path.name}:{listed}: {DECISIONS} is a list. Write it as a table with the columns {', '.join(COLUMNS)}"] if listed else [], []
    return [error for table in tables for error in _row_errors(table, path.name, ids)], []
