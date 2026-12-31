"""The build's own lines of a Sprint Plan: the total of its deliverables and the rows of its shared names.

`sprint_writeback` reads the filled plan files and writes these lines. `scaffold_render.py` offers each name of this
module again. This module imports nothing from `scaffold_render`.
"""

import posixpath
import re
import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from markdown_parser import (
    data_rows as _data_rows,
)
from markdown_parser import (
    fenced_lines as _fenced,
)
from markdown_parser import (
    retried_cells,
    split_row_cells,
)
from markdown_parser import (
    section_span as _section_span,
)
from scaffold_depends import MASTER_FILE_RE, depends_writeback

_COVERAGE_CMD_RE = re.compile(r"`python -B [^`]*--side (producer|receiver)[^`]*`")
_SPRINT_PLAN_NAME_RE = re.compile(r"-S(\d{2})-Sprint-Plan\.md$")
_TOTAL_RE = re.compile(r"(\*\*Total: )(\{writeback:deliverables_total\}|\d+)( deliverables\*\*)")
_TOTAL_REF_RE = re.compile(r"(rather than repeating )(\{writeback:deliverables_total_ref\}|\d+)(\.)")
_FIELDS_COPY_RE = re.compile(r"(?:^|/)Session-[^/]+/[^/]+-S\d+-\d+-Fields\.json$")
_WB_DELIVERABLES = "## Deliverables"
_WB_KEYS = "## Contract Keys"
_WB_NAME_RE = re.compile(r"\{writeback:[^}]+\}")
_KEY_COLUMNS = (6, (4, 5))  # the template's width and its Defining Task and Consuming Tasks columns


def _writeback_total(lines, doc, notes, findings):
    span = _section_span(lines, _WB_DELIVERABLES)
    if span is None:  # no heading is skipped; a heading the author changed is a finding
        fenced = _fenced(lines)
        findings.extend(f"NOTE: doc={doc} key=section: {line.strip()}: the heading is not the template's "
                        f"`{_WB_DELIVERABLES}`, so the write-back writes no count. Fix: rename the heading to "
                        f"`{_WB_DELIVERABLES}`."
                        for i, line in enumerate(lines) if i not in fenced and line.startswith(_WB_DELIVERABLES))
        return lines
    rows = _data_rows(lines, span)
    count = 0 if rows is None else rows[1] - rows[0]
    held, body, totals = [], [], 0

    def put(m):
        if m.group(2).isdigit() and int(m.group(2)) != count:
            held.append(m.group(2))
        return f"{m.group(1)}{count}{m.group(3)}"

    for line in lines[span[0]:span[1]]:
        totals += bool(_TOTAL_RE.search(line))
        body.append(_TOTAL_REF_RE.sub(put, _TOTAL_RE.sub(put, line)))
    if held:
        notes.append(f"NOTE: doc={doc} key=section: {_WB_DELIVERABLES}: the body states {held[0]}, and the build "
                     f"writes {count} from the Deliverables rows. Fix: delete the body, or correct its Total to the row count.")
    if not totals:
        findings.append(f"NOTE: doc={doc} key=section: {_WB_DELIVERABLES}: the section holds no Total line, so the "
                        "write-back writes no count. Fix: restore the template's Total line under the table.")
    return lines[:span[0]] + body + lines[span[1]:]


def _key_columns(header):
    """(width, (Defining Task column, Consuming Tasks column)) of a Contract Keys header row."""
    cells = split_row_cells(header)
    named = {cell: k for k, cell in enumerate(cells)}
    default = _KEY_COLUMNS[1]
    return len(cells), (named.get("Defining Task", default[0]), named.get("Consuming Tasks", default[1]))


def _names_sprint(row, abbrev, number, columns=_KEY_COLUMNS):
    """True when a task id in the Defining Task or Consuming Tasks cell of `row` carries sprint `number`."""
    width, at = columns
    cells = retried_cells(row, split_row_cells(row), width)  # a `|` inside a code span shifts the plain cells
    ids = re.compile(rf"(?<![\w-]){re.escape(abbrev)}-S(\d{{2}})-\d{{2}}-\d{{2}}(?!\d)")
    return any(int(m.group(1)) == number for k in at if k < len(cells) for m in ids.finditer(cells[k]))


def _key_names(rows):
    return ", ".join((split_row_cells(row) or [row])[0] for row in rows)


def _writeback_keys(lines, doc, number, abbrev, master, notes, findings):
    named = [([row for row in rows if _names_sprint(row, abbrev, number, columns)], head) for rows, columns, head in master]
    plain = [row for rows, _head in named for row in rows]
    head = next((head for rows, head in named if rows), [])  # the header of the table that gave the rows
    span = _section_span(lines, _WB_KEYS)
    if span and "<!-- from: facts -->" in (line.rstrip("\r") for line in lines[span[0]:span[1]]):
        return lines  # the render wrote the rows of version 2 from the facts
    rows = _data_rows(lines, span) if span else None
    if rows is None:
        if plain:  # the register names this sprint, and no table can take its rows
            what = "section" if span is None else "table"
            findings.append(f"NOTE: doc={doc} key=section: {_WB_KEYS}: the Sprint Plan has no Contract Keys {what}, "
                            f"and the Master Plan holds rows {_key_names(plain)} for this sprint. Fix: add the "
                            "template's Contract Keys section (and Contract Keys in the sprint's optional_sections), "
                            "or drop the rows from the Master Plan.")
        return lines
    crlf = lines[rows[0] - 1].endswith("\r")  # the separator row carries the Sprint Plan's own line ending
    authored = [row.rstrip("\r") for row in lines[rows[0]:rows[1]] if "{writeback:" not in row]
    removed = [row for row in authored if row not in plain]
    kept = {_key_names([row]) for row in plain}
    # Dropping a key the table held is a finding. A corrected row of a kept key and an empty table stay a NOTE.
    sink = findings if any(_key_names([row]) not in kept for row in removed) else notes
    if not plain:
        sink.append(f"NOTE: doc={doc} key=section: {_WB_KEYS}: the Master Plan holds no Contract Keys row for this "
                    "sprint, so the table has no rows. Fix: add the rows to the Master Plan, or drop Contract Keys "
                    "from the sprint's optional_sections.")
    elif authored and authored != plain:
        added = [row for row in plain if row not in authored]
        held = f"rows {_key_names(removed)}" if removed else "the same rows in another order"
        wrote = f"rows {_key_names(added)}" if added else "them in master order"
        sink.append(f"NOTE: doc={doc} key=section: {_WB_KEYS}: the body states {held}, and the build writes {wrote} "
                    "from the Master Plan Contract Keys rows. Fix: delete the body, or correct the Master Plan row.")
    # The rows keep the Master Plan's cells, so a table with other columns takes its header too. A plan
    # authored before the template gained a column keeps its own shape this way.
    own = lines[rows[0] - 2:rows[0]]
    if plain and head and split_row_cells(own[0]) != split_row_cells(head[0]):
        own = [line + ("\r" if crlf else "") for line in head]
    return lines[:rows[0] - 2] + own + [row + ("\r" if crlf else "") for row in plain] + lines[rows[1]:]


def _master_register(text):
    """(data rows, key columns, header and separator rows) of the first `## Contract Keys` table in `text`, without CR."""
    lines = text.split("\n")
    span = _section_span(lines, _WB_KEYS)
    rows = _data_rows(lines, span) if span else None
    if rows is None:
        return [], _KEY_COLUMNS, []
    head = [line.rstrip("\r") for line in lines[rows[0] - 2:rows[0]]] if rows[0] - 2 > span[0] else []
    return ([row.rstrip("\r") for row in lines[rows[0]:rows[1]]],
            _key_columns(head[0]) if head else _KEY_COLUMNS, head)


def _register_findings(registers):
    """Finding NOTE lines for register rows no reader can cut, and for tables whose columns differ."""
    lead = f"NOTE: doc=MASTER key=section: {_WB_KEYS}: "
    found = [f"{lead}the row {_key_names([row])} has another cell count than its header, so its task cells cannot "
             "be read. Fix: escape each `|` inside a cell as `\\|`."
             for rows, (width, _at), _head in registers for row in rows
             if len(retried_cells(row, split_row_cells(row), width)) != width]
    if len({tuple(split_row_cells(head[0])) for rows, _columns, head in registers if rows and head}) > 1:
        found.append(f"{lead}the Master Plan and its Part files hold tables with different columns, and a Sprint Plan "
                     "takes one header. Fix: give every table the same columns.")
    return found


def build_owned_lines(text):
    """The lines of a built document the build derives, without CR: Orchestration coverage
    commands, Sprint Plan Total lines and Contract Keys data rows."""
    lines = [line.rstrip("\r") for line in text.split("\n")]
    owned = [line for line in lines if _COVERAGE_CMD_RE.search(line) or _TOTAL_RE.search(line)
             or _TOTAL_REF_RE.search(line)]
    span = _section_span(lines, _WB_KEYS)
    rows = _data_rows(lines, span) if span else None
    return owned + ([] if rows is None else lines[rows[0]:rows[1]])


def old_part(files):
    """The files without the plan files of each session of version 2, which holds its fields copy in its folder.

    This is the one rule for each caller of `depends_writeback`. It reads the names of `files` and no text.
    """
    names = {rel: rel.replace("\\", "/") for rel in files}
    new = {posixpath.dirname(name) for name in names.values() if _FIELDS_COPY_RE.search(name)}
    return {rel: text for rel, text in files.items() if posixpath.dirname(names[rel]) not in new}


def sprint_writeback(files, abbrev, master=None):
    """Write the build-owned values of every Sprint Plan in `files`, and the derived Depends On entries.

    Return (new files, NOTE lines, finding NOTE lines). A finding is a `{writeback:` name that
    survives, a Deliverables section with no Total line, Contract Keys rows a table held whose key
    the write-back removed, a register row with a wrong cell count, or register tables with different columns. Pure: reads only the given text. The Deliverables Total line and its "rather than repeating"
    line take the count of the data rows of the first table under `## Deliverables`. The data rows
    of `## Contract Keys` become the Master Plan rows whose Defining Task or Consuming Tasks cell
    names a task of the sprint, verbatim and in master order, each in the Sprint Plan's own line
    ending, under the Master Plan's header when the two headers differ. `master` is the Master Plan text to read instead of the copy in `files`. The
    cross-session and cross-sprint Depends On entries are build-owned too: `depends_writeback`
    writes them into the three layers of each consumer task whose file is in `files`. A session
    of version 2 has its fields copy, `{Abbrev}-S{XX}-{YY}-Fields.json`, in its folder. The render
    wrote its entries from the fields, so its task files take none here and give no finding. A second
    pass over the result changes nothing.
    """
    if master is None:  # the Master Plan first, then its Part files
        names = sorted((r for r in files if MASTER_FILE_RE.search(r.replace("\\", "/"))), key=lambda r: ("-Part-" in r, r))
        texts = [files[r] for r in names]
    else:
        texts = [master]
    register = [_master_register(text) for text in texts]
    out, notes, findings = dict(files), [], _register_findings(register)
    for rel, text in files.items():
        m = _SPRINT_PLAN_NAME_RE.search(rel.replace("\\", "/"))
        if not m:
            continue
        doc, number = f"S{m.group(1)}", int(m.group(1))
        new = _writeback_total(text.split("\n"), doc, notes, findings)
        new = "\n".join(_writeback_keys(new, doc, number, abbrev, register, notes, findings))
        findings.extend(f"NOTE: doc={doc} key={name[1:-1]}: no template line takes this name, so it stays literal. "
                        "Fix: restore the template line that holds it, then run the write-back again."
                        for name in dict.fromkeys(_WB_NAME_RE.findall(new)))
        if new != text:
            out[rel] = new
    written, depends_notes, depends_findings = depends_writeback(old_part(out), abbrev, master)
    out.update(written)
    return out, notes + depends_notes, findings + depends_findings
