"""Compare the item texts in the files of a built plan with the items of its fields copies. The check `item-cover` of `plan_checks.py` calls it.

The places, each with the items that it must show:

* the two item tables of the Master Plan: the decisions, and every other item
* `## Guardrails` and `## Success Criteria` of a Sprint Plan: the guardrails and the exit criteria in its scope
* the `Performs:` lines and the criteria of a task file: the items in `covers`
* `Constraints in force:` of an Orchestration: the constraints and the guardrails in its scope
* the item table of an Execution Input: the items for which `items has sprint` holds
* the criteria of a Sprint Signoff: the exit criteria that its last session tests

* `differences(plan)`: a `Difference(file, line, item, message, session)` for each entry that is missing, added or worded in another way. A text that
  `stale-block` compares gives none, because that check reports each edit there, and an absent block belongs to `required-element`. So the entries that
  count stand in a file that a person fills, in a file with a broken block, or behind the comments of a pair. Without the bodies folder a pair with a body text counts too.
* `entries_of(kind, text)`: {name of the place: [`Entry`]} of a plan file. An entry without the id of an item has the id "".

A scope is the one that the renderer takes, by the functions of `render_criteria.py` and `render_readers.py`. A statement may stand alone or with its reason,
its answer and its default.

What it cannot see: an item text at another place, such as the notes of a task; the other columns of a table; the kind beside an id; and each place of a
plan whose copies differ or give no render, which `stale-block` reports. Beside an absent pair, a place without any entry says nothing, because the pair may
have taken them along.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import functools
import re
from collections import namedtuple
from types import SimpleNamespace

Difference = namedtuple("Difference", "file line item message session")
Entry = namedtuple("Entry", "id text number pair")
# A place: its heading, the pair that prints it, and how its entries read: the column of a table, or a pattern with the id and the text.
Place = namedtuple("Place", "name heading pair column pattern")

BOX_RE = re.compile(r"- \[[ xX]\] (?:(\S+): )?(.*)")
IN_FORCE_RE = re.compile(r"- (\S+) \((?:constraint|guardrail)\): (.*)")
PROVED_RE = re.compile(r"\s+- (?:Constraint|Guardrail|Exit criterion|Hypothesis) (\S+): (.*)")
PERFORMS_RE = re.compile(r"\s*- \*\*Performs:\*\*(?: (\S+): (.*))?")
PERFORMED_RE = re.compile(r"\s*- (\S+): (.*)")
FORCE = "**Constraints in force:**"
PLACES = {
    "master": (Place("decisions", "Decisions (Locked)", "decisions", "decision", None), Place("items", "Requirement Traceability", "items", "statement", None)),
    "sprint": (Place("guardrails", "Guardrails", "guardrails", "guardrail", None), Place("criteria", "Success Criteria", "criteria", None, BOX_RE)),
    "task": (Place("performs", "Execution Steps", "steps", None, PERFORMS_RE), Place("proves", "Success Criteria", "criteria", None, PROVED_RE)),
    "orchestration": (Place("in force", "Context Boundary", "boundary", None, IN_FORCE_RE),),
    "ei": (Place("items", "Items of This Sprint", "items", "statement", None),),
    "signoff": (Place("criteria", "EI Exit Criteria (verbatim quote)", "criteria", None, BOX_RE),),
}


# ---- the entries of a file

def _section(lines, heading):
    """(first, end) of the section below a heading, or None."""
    from render_blocks import block_name, blocks
    return next(((block.start + 1, block.end) for block in blocks(lines) if block.kind == "heading" and block_name(block.line).casefold() == heading.casefold()), None)


def _table_entries(lines, first, end, column, names):
    from markdown_parser import split_row_cells
    header, found = None, []
    for k in range(first, end):
        if not lines[k].startswith("|"):
            header = None
            continue
        cells = split_row_cells(lines[k])
        if header is None:
            header = [cell.casefold() for cell in cells]
        elif column in header and len(cells) == len(header) and not re.fullmatch(r"\|[\s:|-]+\|\s*", lines[k]):
            text = cells[header.index(column)]
            if "id" in header:
                name = cells[header.index("id")]
            else:
                name, colon, rest = text.partition(": ")
                name, text = (name, rest) if colon and " " not in name else ("", text)
            found.append(Entry(name, text, k, names[k]))
    return found


def _line_entries(lines, first, end, place, names):
    from plan_fields_pairs import _in_code
    code, found, deep = _in_code(lines), [], None
    for k in range(first, end):
        line = lines[k]
        if code[k] or not line.strip():
            continue
        if place.pattern is PERFORMS_RE:
            indent = len(line) - len(line.lstrip())
            if hit := PERFORMS_RE.fullmatch(line):
                deep = indent
                found += [Entry(hit[1], hit[2], k, names[k])] if hit[1] else []
            elif deep is not None and indent > deep and (hit := PERFORMED_RE.fullmatch(line)):
                found.append(Entry(hit[1], hit[2], k, names[k]))
            else:
                deep = None
        elif hit := place.pattern.fullmatch(line):
            found.append(Entry(hit[1] or "", hit[2], k, names[k]))
    return found


def _entries(place, lines, names):
    """The entries of a place, or None without its section."""
    span = _section(lines, place.heading)
    if span and place.pattern is IN_FORCE_RE:
        start = next((k for k in range(*span) if lines[k].startswith(FORCE)), None)
        span = (start + 1, next((k for k in range(start + 1, span[1]) if not lines[k].startswith("- ")), span[1])) if start is not None else None
    if span is None:
        return None
    return _table_entries(lines, *span, place.column, names) if place.column else _line_entries(lines, *span, place, names)


def entries_of(kind, text):
    from plan_writeback import pair_names
    lines = [line.removesuffix("\r") for line in text.split("\n")]
    names = pair_names(lines)
    return {place.name: found for place in PLACES.get(kind, ()) if (found := _entries(place, lines, names)) is not None}


# ---- the items of a place

class _Record:
    """The key under which the renderer keeps who covers which item."""


class _Scopes:
    """The items that each place must show, by the rules of the renderer."""

    def __init__(self, plan, fields):
        from scaffold_plan import _rows
        self.plan, self.fields, self.items = plan, fields, _rows(fields, "items")
        self.env = SimpleNamespace(rec=_Record(), typed_plan=fields, spec=fields, project_root=plan.root, config=plan.config)

    def of(self, place, kind, spot):
        """The items of a place, as {id: the item}."""
        import render_criteria as rc
        import render_readers as rr
        if kind == "task":
            items = self._of_task(place, spot)
        elif kind == "master":
            items = [item for item in self.items if (item.get("kind") == "decision") == (place.name == "decisions")]
        else:
            sprint = self.fields["sprints"][spot.sprint]
            self.env.sprint = sprint
            if kind == "orchestration":
                self.env.session = sprint["sessions"][spot.session]
                items = rr.in_force(self.env)
            elif kind == "ei":
                items = [item for item in self.items if self._binds(item, sprint)]
            elif kind == "signoff":
                items = rc._closing_items(self.env)
            elif place.name == "guardrails":
                items = rc._items(self.env, "guardrail", (sprint["number"],), from_above=True)
            else:
                items = rc._items(self.env, "exit criterion", (sprint["number"],))
        return {str(item.get("id")).strip(): item for item in items}

    def _binds(self, item, sprint):
        from plan_conditions import _binds_sprint
        return _binds_sprint(SimpleNamespace(sprint=sprint, plan={**self.fields, "items": [item]}, root=self.plan.root))

    def _of_task(self, place, spot):
        from plan_cover_rules import PROVEN, _covers, _steps_of
        from scaffold_plan import _rows
        sprint = self.fields["sprints"][spot.sprint]
        session = sprint["sessions"][spot.session]
        task = session["tasks"][spot.task]
        up = {"plan": self.fields, "sprint": sprint, "session": session, "task": task}
        steps = {n: _covers(step) for n, step in enumerate(_rows(task, "steps"), 1)}
        if place.name == "performs":
            names = set().union(*steps.values())
        else:
            names = set().union(*(_covers(row).union(*(steps.get(n, ()) for n in _steps_of(row, task, up))) for row in _rows(task, "criteria")))
        return [item for item in self.items if str(item.get("id")).strip() in names and (place.name == "performs" or item.get("kind") in PROVEN)]

    @functools.cached_property
    def texts(self):
        """{id: the texts that an entry may hold}. The first one is the text of the renderer."""
        from render_rows import item_statement, item_text
        return {str(item.get("id")).strip(): [_plain(text) for text in (item_text(item["id"], self.fields, self.plan.root), item_statement(item, self.fields, self.plan.root))]
                for item in self.items}


def _plain(text):
    return " ".join(str(text).split())


# ---- the comparison

def differences(plan):
    from plan_block_checks import comparison, missing_elements
    from scaffold_deviations import PlanReadError
    from scaffold_plan import SPEC_VALUE_ERRORS
    if plan.at == "lint":  # the tree is the render itself
        return []
    try:
        made = comparison(plan)
        absent = {(one.file, one.name) for one in missing_elements(plan)}
    except (OSError, PlanReadError, *SPEC_VALUE_ERRORS):  # `stale-block` reports it
        return []
    if made.differing:
        return []
    scopes, found = _Scopes(plan, made.fields), []
    for rel, kind, spot in _files(plan, made):
        found += _of_file(plan, made, rel, kind, spot, scopes, absent)
    return found


def _files(plan, made):
    """(path, kind, `Spot`) of each file with a place that belongs to version 2."""
    from plan_block_checks import _kind_of, _level_of, _spot
    from plan_fields import version_of
    whole = version_of(made.fields) == 2
    for rel in plan.tree.names:
        kind = _kind_of(rel) if rel.endswith(".md") else None
        if kind not in PLACES or {"Outputs", "Reviews"} & set(rel.split("/")):
            continue
        level = _level_of(plan, rel)
        spot = _spot(plan, rel, level)
        if "-" in level:
            known = spot.session is not None and rel in made.shapes and (kind != "task" or spot.task is not None)
        else:
            known = whole and (level == "PLAN" or spot.sprint is not None) and rel.count("/") == (level != "PLAN")
        if known:
            yield rel, kind, spot


def _of_file(plan, made, rel, kind, spot, scopes, absent):
    text = plan.tree.text(rel)
    compared = made.files.get(rel)
    told = [row for row in absent if row[0] == rel]
    held = entries_of(kind, text)
    for place in PLACES[kind]:
        entries = held.get(place.name)
        if entries is None:
            continue  # `required-element` reports an absent section

        def is_compared(pair, compared=compared):
            return bool(compared) and bool(pair) and pair not in compared.skipped

        loose = [entry for entry in entries if not is_compared(entry.pair)]
        whole = is_compared(place.pair) and f"<!-- from: {place.pair} -->" in text
        if whole and not loose:
            continue
        wanted = scopes.of(place, kind, spot)
        session = spot.level if spot.session is not None else ""
        for entry in loose:
            if entry.id in wanted:
                if _plain(entry.text) not in scopes.texts[entry.id]:
                    yield Difference(rel, entry.number + 1, entry.id, f"the item {entry.id} reads `{_plain(entry.text)}` below {place.heading!r}, and its statement is "
                                     f"`{scopes.texts[entry.id][0]}`. Write the statement, or change it in `items`", session)
            else:
                name = f"the item {entry.id}" if entry.id else f"`{_plain(entry.text)}`"
                yield Difference(rel, entry.number + 1, entry.id, f"{name} stands below {place.heading!r}, and " + (
                    "`items` does not bind it there" if entry.id in scopes.texts else "`items` holds no such entry") + ". Type it in `items`, or remove it here", session)
        gone = f"`{place.pair}` "
        if whole or (not entries and any(name.startswith(gone) for _rel, name in told)):
            continue  # another check tells of the pair
        for name in [name for name in wanted if name not in {entry.id for entry in entries}]:
            yield Difference(rel, 1, name, f"the item {name} is missing below {place.heading!r}. Add an entry with its statement `{scopes.texts[name][0]}`", session)
