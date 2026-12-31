"""How a plan file splits into generated and typed text, and its new text after a changed field.

The module writes nothing, and it holds no list of pairs: each name comes from the render or from the template.

* `find_pairs(lines, names)`: `(pairs, faults)`. A `Pair(name, scope, start, end)` runs from its opening comment to its closing one. Both are whole
  lines outside of a code block. `scope` is the heading in front of the pair. A fault is a sentence about a pair that is nested or not closed.
* `outside(lines, pairs)`: the lines with an empty line in place of each line of a pair.
* `new_text(old, skeleton, filled, template, *, started=False, only_pairs=False)`: `Result(text, faults, notes)` for one plan file of version 2. `old` is the text on the
  disk, `skeleton` what the render gave, `filled` the same text with the bodies in it, and `template` the body of the template with its pairs. With
  a fault `text` is None. With `only_pairs` no line outside of a pair changes. `started` says whether the session of the file has started, or it is a function that says so for a table row, which
  it gets as `{column name: cell}`.

What gets the text of the render:

* the text of each pair, by hand edited or not
* the title and each header line in front of the first `## `. A header line that is absent comes in behind the one that the render has in front of it
* elsewhere the values that the render wrote into a line of the template, such as a file name, while the fixed words of the line are unchanged

What stays, in a pair too: a ticked box, the `Review` and the `Orchestrator` line, a filled cell of `KEPT_COLUMNS`, a cell that the render leaves open, such as
`not run`, the count in front of the total in `1 / 2` sessions, and in a started session each status. A pair whose new text holds a FILL marker stays whole,
because no field fills it. A `Last Updated` line moves only when another text of the file does. Each other line keeps its bytes, its line end included.

What it cannot see: a line of the template whose fixed words somebody changed, so a name in it stays as it is. A tick finds its box by
the whole text, then by the words behind the lead, and then by the lead, which is the text up to the first colon or the end of the bold text, below the same box.
A tick that stays on changed words gives a note, and so does one whose box is gone. A list item that is absent is no fault.

A result and its command. In a table with the column `Mechanical Anchor` the command stands in the row, or in the fence below when it has several
lines, and a result whose command changed stays with a note. In another table with a fence of commands below it, as `command_fence` of `render_claims.py` writes
it, the value, the commit and the date of a row whose command changed go back to `not run yet` with a note. A change of blanks or of line ends is none.
"""

import re
import sys
from collections import Counter, namedtuple
from difflib import SequenceMatcher

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from markdown_parser import fence_step, split_row_cells
from render_blocks import COMMENT_RE, OMITTED, block_name, blocks, mark_of
from render_rows import brace_spans, table_row

Pair = namedtuple("Pair", "name scope start end")
Result = namedtuple("Result", "text faults notes")
MARK_RE = re.compile(r"<!-- (/?)from: (\S+) -->")
FILL_RE = re.compile(r"<!-- FILL: \{.*?\} -->")
LABEL_RE = re.compile(r"\*\*([^*:]+):\*\*")
BOX_RE = re.compile(r"((?:\s|>)*[-*+] \[)([ xX])(\] )(.*)")
SESSION_ID_RE = re.compile(r"\bS\d{2,}-\d{2,}\b")
STATUS_WORD_RE = re.compile(r"\W*[A-Z][A-Z_]+\b")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
KEPT_LABELS = ("Review", "Orchestrator")  # the review and the run write them
STATUS_LABELS = ("Status", "Session Status", "Current Step")
UPDATED = "Last Updated"
STATUS_COLUMN, KEPT_COLUMNS = "Status", ("Completed", "Summary File")
EMPTY_CELLS = ("", "-", "—")
OPEN_CELL_RE = re.compile(r"not run(?: yet)?|(?:invariant: )?\{measured\}|\{1-line note\}")  # the words of the render in a cell that the run or the close fills
COUNT_COLUMN, COUNT_RE = "Sessions", re.compile(r"(\d+\s*/\s*)\d+")
ANCHOR = "Mechanical Anchor"
COMMAND_RE = re.compile(r"# id: (\S(?:[^\r\n]*\S)?)[ \t]*")  # the line above each command in the fence below a table
CHECK_RE = re.compile(r"\([^():]*: ([^()]*, check [^()]+)\)")  # the check that an anchor runs, as `render_signoff.py` names it


# ---------------------------------------------------------------- the pairs

def _heading_key(line):
    """What a heading is found again by: the session id in it, which outlives a new name, else its words."""
    found = SESSION_ID_RE.search(line)
    return found[0] if found else block_name(line)


def _in_code(lines):
    """Whether each line belongs to a code block, by the rule of the renderer."""
    out, depth, skeleton = [], (), False
    for line in lines:
        if skeleton:
            out.append(True)
            skeleton = line.strip() != "```"
            continue
        skeleton = not depth and line.startswith("```markdown")
        before, depth = depth, depth if skeleton else fence_step(line, depth)
        out.append(bool(skeleton or before or depth))
    return out


def find_pairs(lines, names):
    """(each pair whose name is in `names`, one sentence for each broken one)."""
    pairs, faults, scope, k, start = [], [], "", 0, 0
    code = _in_code(lines)
    while k < len(lines):
        mark = None if code[k - start] else MARK_RE.fullmatch(lines[k])
        if mark is None or mark[2] not in names:
            if not code[k - start] and re.match(r"#{1,6} ", lines[k]):
                scope = _heading_key(lines[k])
            k += 1
            continue
        name = mark[2]
        if mark[1]:
            faults.append(f"the pair `{name}` closes in line {k + 1}, and nothing opens it there")
            k += 1
            continue
        end = next((j for j in range(k + 1, len(lines)) if lines[j] == f"<!-- /from: {name} -->"), None)
        inner = lines[k + 1:end]
        hit = next((inside[2] for line, held in zip(inner, _in_code(inner), strict=True)
                    if not held and (inside := MARK_RE.fullmatch(line)) and inside[2] in names), None)
        if end is None:
            faults.append(f"the pair `{name}` opens in line {k + 1} and is not closed")
            k += 1
            continue
        if hit:
            faults.append(f"the pair `{name}` of line {k + 1} holds a comment of the pair `{hit}`, so one of them is nested, doubled or not closed")
        pairs.append(Pair(name, scope, k, end))
        k = start = end + 1
        code = _in_code(lines[start:])  # a fence inside of a pair says nothing about the lines behind it
    return pairs, faults


def outside(lines, pairs):
    """The lines, with an empty one in place of each line of a pair."""
    out = list(lines)
    for pair in pairs:
        out[pair.start:pair.end + 1] = [""] * (pair.end + 1 - pair.start)
    return out


def _names(lines):
    """The name of each comment that opens a pair, those in a code block too."""
    return {mark[2] for line in lines if (mark := MARK_RE.fullmatch(line)) and not mark[1]}


def _matched(wanted, found, faults):
    """[(pair of the render, its pair on the disk)]. A name that the render writes once stands once in the file, and any other once below its heading."""
    out, times = [], Counter(pair.name for pair in wanted)
    for pair in wanted:
        many = times[pair.name] > 1
        hits = [one for one in found if one.name == pair.name and (not many or one.scope == pair.scope)]
        place = f"the pair `{pair.name}`" + (f" below the heading {pair.scope!r}" if many else "")
        if not hits:
            faults.append(f"{place} is absent, or it stands in an open code block")
        elif len(hits) > 1:
            faults.append(f"{place} is doubled, in the lines {', '.join(str(one.start + 1) for one in hits)}")
        else:
            out.append((pair, hits[0]))
    return out


# ---------------------------------------------------------------- the headings and the callouts

def _block_key(block):
    name = block_name(block.line)
    if block.kind == "item":
        name = re.sub(r"^\s*[-*+] \[[ xX]\] ", "", name)
    return block.kind, block.level, _heading_key(block.line) if block.kind == "heading" else name


def _structure(lines, filled, old, template, faults, notes):
    """Report each heading and callout that the file lacks, and each block of the template that only the file has.

    The lines hold no pair. The result is the place of each block that got a note, as (first line, the line behind it).
    """
    wanted, kept, there = (Counter(map(_block_key, blocks(one))) for one in (lines, filled, old))
    for key, count in wanted.items():
        kind, _level, name = key
        if kind != "item" and there[key] < min(count, kept[key]):  # a section body can take the place of one
            faults.append(f"the {kind} {name!r} of the render is absent")
    could = {_block_key(block) for block in blocks(template) if "{" not in block.line and (block.kind != "item" or ((mark := mark_of(block.line)) and mark["when"]))}
    behind, told = 0, []
    for block in blocks(old):
        key = _block_key(block)
        if block.start >= behind and key in could and key not in wanted:
            notes.append(f"the {block.kind} {key[2]!r} stays, and the render no longer has it")
            behind = next((k for k in range(block.end, len(old)) if old[k].strip()), len(old))
            told.append((block.start, behind))
    return told


# ---------------------------------------------------------------- what a run wrote

def _box_keys(lines):
    """{(the leads of the boxes around it, its own lead, how often the same ones came before): line number} for each box of a list."""
    out, above, seen = {}, [], Counter()
    for k, line in enumerate(lines):
        if not (box := BOX_RE.fullmatch(line)):
            continue
        indent, words = len(box[1]), box[4].strip()
        bold = re.match(r"\*\*(.+?)\*\*", re.sub(r"^<!--.*?-->\s*", "", words))
        lead = bold[1] if bold else re.split(r":(?:\s|$)", words, maxsplit=1)[0]
        lead = re.sub(r"\s*\(.*$", "", lead) or lead
        above = [row for row in above if row[0] < indent]
        key = (*(row[1] for row in above), lead)
        out[(*key, seen[key])] = k
        seen[key] += 1
        above.append((indent, lead))
    return out


def _behind_lead(line):
    """The words of a box behind its lead. A criterion without an id is numbered by its place, so its words tell more than `C1`."""
    words = re.sub(r"^<!--.*?-->\s*", "", BOX_RE.fullmatch(line)[4].strip())
    found = re.match(r"\*\*.+?\*\*[ \t]*:?(.*)|[^:]*:(?:\s+(.*))?$", words)
    return " ".join((found[1] or found[2] or "").split()) if found else ""


def _keep_ticks(new, old, notes, where):
    places, whole, words = _box_keys(new), {}, {}
    for k in places.values():
        whole.setdefault(BOX_RE.fullmatch(new[k])[4], []).append(k)
        words.setdefault(_behind_lead(new[k]), []).append(k)
    held = {_behind_lead(old[j]) for j in _box_keys(old).values()}
    for key, j in _box_keys(old).items():
        box = BOX_RE.fullmatch(old[j])
        if box[2] == " ":
            continue
        same = whole.get(box[4], ())
        k, own = same[0] if len(same) == 1 else places.get(key), _behind_lead(old[j])
        if own and (k is None or _behind_lead(new[k]) != own):
            if len(words.get(own, ())) == 1:
                k = words[own][0]
            elif k is not None and _behind_lead(new[k]) in held:
                k = None  # the lead belongs to another box of the file now
            elif k is not None:
                notes.append(f"{where}: the tick of {box[4][:80]!r} stays, and its words changed")
        if k is None:
            notes.append(f"{where}: the ticked box {box[4][:80]!r} is gone, because the render has no such box")
        else:
            row = BOX_RE.fullmatch(new[k])
            new[k] = f"{row[1]}{box[2]}{row[3]}{row[4]}"


def _commands(lines, k, names):
    """{id: its lines, blanks aside} from the fence that stands behind a table, whose last row stands in front of line `k`. `names` holds the ids of the rows."""
    k = next((j for j in range(k, len(lines)) if lines[j].strip()), len(lines))
    if k == len(lines) or not re.fullmatch(r"`{3,}", lines[k].strip()):
        return {}
    out, name = {}, None
    for line in lines[k + 1:]:
        if line.strip() == lines[k].strip():
            return out
        if (head := COMMAND_RE.fullmatch(line)) and head[1] in names and head[1] not in out:
            name = head[1]
            out[name] = ()
        elif name is not None and line.split():
            out[name] += (" ".join(line.split()),)
    return {}


def _tables(lines):
    """(header cells, {row key: line number}, {row key: its command}) of each table. A row is known by its ID, its sprint and session, its criterion and check,
    or its first cell. The third part is empty for a table without a fence of commands."""
    k = 0
    while k + 1 < len(lines):
        if not (lines[k].startswith("|") and re.fullmatch(r"\|[\s:|-]+\|\s*", lines[k + 1])):
            k += 1
            continue
        header, rows, k = split_row_cells(lines[k]), {}, k + 2
        by = ["ID"] if "ID" in header else ["Sprint", "Session"] if {"Sprint", "Session"} <= set(header) else header[:1]
        while k < len(lines) and lines[k].startswith("|"):
            cells = split_row_cells(lines[k])
            if len(cells) == len(header):
                key = tuple(cells[header.index(name)] for name in by)
                if ANCHOR in header:
                    text = cells[header.index(ANCHOR)]
                    key = cells[1].partition(":")[0], next(iter(CHECK_RE.findall(text)[-1:]), text)
                rows.setdefault(key, k)
            k += 1
        ids = {key: key[-1 if ANCHOR in header else 0].strip("` ") for key in rows if isinstance(key[0], str)}
        fence = _commands(lines, k, set(ids.values()))
        yield header, rows, {key: fence[name] for key, name in ids.items() if name in fence}


def _former_rows(new, old, rows, commands, before, ran):
    """{row key: (the key of the same row on the disk, whether its command is another one)}, for the rows that the disk holds.

    An id such as `K2` counts the rows, so a row that moved is found by its command, and by its second cell where several rows run the same one.
    """
    out, taken = {}, set()
    for key in rows:
        if key in before and commands.get(key) == ran.get(key):
            out[key] = key, False
            taken.add(key)
    for key, k in rows.items():
        if key in out or key not in commands:
            continue
        same = [one for one in before if one not in taken and one[:-1] == key[:-1] and ran.get(one) == commands[key]]  # a check stays with its criterion
        if len(same) > 1:
            words = split_row_cells(new[k])[1:2]
            same = [one for one in same if split_row_cells(old[before[one]])[1:2] == words]
        if len(same) == 1:
            out[key] = same[0], False
            taken.add(same[0])
    for key in rows:
        if key in before and key not in out and key not in taken:
            out[key] = key, True
    return out


def _open_cell(cell, was):
    """What a run wrote into a cell that the render leaves open, or None. The source behind `not run yet` comes from the render."""
    head, sep, source = cell.partition("; from ")
    if not OPEN_CELL_RE.fullmatch(head):
        return None
    if sep:
        was = was.partition(sep)[0]
        return None if was.strip() in EMPTY_CELLS else f"{was}{sep}{source}"
    return None if was.strip() in EMPTY_CELLS else was


def _keep_cells(new, old, started, notes, where):
    """Take the cells that a run or the close filled from the table with the same header."""
    held = list(_tables(old))
    for header, rows, commands in list(_tables(new)):
        before, ran = next((found[1:] for found in held if found[0] == header), ({}, {}))
        for key, (former, another) in _former_rows(new, old, rows, commands, before, ran).items():
            moved = another and ANCHOR not in header
            k = rows[key]
            cells, was, changed = split_row_cells(new[k]), split_row_cells(old[before[former]]), False
            gone = []
            for at, name in enumerate(header):
                given = cells[at]
                if name == STATUS_COLUMN:
                    given = was[at] if started(dict(zip(header, was, strict=True))) else given
                elif name in KEPT_COLUMNS:
                    given = was[at] if was[at].strip() not in EMPTY_CELLS else given
                elif (result := _open_cell(cells[at], was[at])) not in (None, cells[at]):
                    given = given if moved else result
                    gone += [result.partition("; from ")[0]] if moved else []
                if name == COUNT_COLUMN and cells[at].isdecimal() and (count := COUNT_RE.fullmatch(was[at])):
                    given = f"{count[1]}{cells[at]}"
                if given != cells[at]:
                    cells[at], changed = given, True
            if changed and ANCHOR in header and cells[-1] == was[-1] and (another or cells[header.index(ANCHOR)] != was[header.index(ANCHOR)]):
                notes.append(f"{where}: the result {cells[-1][:80]!r} of {key[1]} stays, and its anchor changed")
            if gone:
                notes.append(f"{where}: the result {', '.join(gone)[:80]!r} of {cells[0]} is gone, because its command changed, so run the new one")
            if changed:
                new[k] = table_row(header[0], header, cells)


def _keep_status(new, old, started):
    """Keep a status line that a run moved. A line that only points at another file holds no status word."""
    if not started({}):
        return
    held = {label[1]: line for line in old if (label := LABEL_RE.match(line)) and label[1] in STATUS_LABELS and STATUS_WORD_RE.match(line[label.end():])}
    for k, line in enumerate(new):
        if (label := LABEL_RE.match(line)) and label[1] in held:
            new[k] = held[label[1]]


# ---------------------------------------------------------------- the lines outside of a pair

def _front(lines):
    """The number of the first `## ` line outside of a code block."""
    return next((k for k, (line, code) in enumerate(zip(lines, _in_code(lines), strict=True)) if not code and line.startswith("## ")), len(lines))


def _header(new, old, template, edits, added, faults, notes, started):
    """Plan the edits of the title and the header lines."""
    ends = _front(new), _front(old), _front(template)
    title = [next((k for k in range(end) if lines[k].lstrip("\ufeff").startswith("# ")), None) for lines, end in zip((new, old), ends, strict=False)]
    if title[0] is not None:
        if title[1] is None:
            faults.append(f"the title {new[title[0]]!r} of the render is absent")
            return
        edits[title[1]] = ("\ufeff" if old[title[1]].startswith("\ufeff") else "") + new[title[0]]
    rows, held, could = ({}, {}, {})
    for lines, end, out in zip((new, old, template), ends, (rows, held, could), strict=True):
        for k in range(end):
            if label := LABEL_RE.match(lines[k]):
                out.setdefault(label[1], k)
    last = title[1]
    for name, k in rows.items():
        if name not in held:
            if last is None:
                last = 0
            added.setdefault(last, []).append(new[k])
            continue
        last = held[name]
        if name not in KEPT_LABELS and name != UPDATED and not (name in STATUS_LABELS and started({})):
            edits[last] = new[k]
    for name in could:
        if name in held and name not in rows and name not in _labels_in_pairs(template):
            notes.append(f"the line `**{name}:**` stays, and the render no longer has it")


def _labels_in_pairs(template):
    pairs, _faults = find_pairs(template, _names(template))
    return {label[1] for pair in pairs for line in template[pair.start:pair.end] if (label := LABEL_RE.match(line))}


class _Form:
    """A line of the template: its fixed texts, and the names of the slots between them. Slots without a blank or a mark between them are one name."""

    def __init__(self, line):
        self.slots, parts, at = [], [], 0
        box = BOX_RE.fullmatch(line)
        if box:
            parts, at, self.slots = [line[:len(box[1])]], len(box[1]) + 1, [None]  # the tick is a slot that the person fills
        for start, end, inner in brace_spans(line):
            if start < at:
                continue
            if len(parts) and self.slots and self.slots[-1] and re.fullmatch(r"[\w./-]*", line[at:start]):
                self.slots[-1] += f"}}{line[at:start]}{{{inner}"
                at = end
                continue
            parts.append(line[at:start])
            self.slots.append(inner)
            at = end
        self.parts = [*parts, line[at:]]
        fixed = "".join(self.parts)
        self.size = len(re.findall(r"[A-Za-z]", fixed if fixed.startswith(OMITTED) else COMMENT_RE.sub("", fixed)))
        self.lazy, self.greedy = (re.compile(f"([^\\r\\n]*{sign})".join(map(re.escape, self.parts))) for sign in ("?", ""))

    def values(self, line):
        """What stands in each slot of a line, or None for another line. A line that can be read in two ways has None in place of the doubtful value."""
        one, two = self.lazy.fullmatch(line), self.greedy.fullmatch(line)
        return [a if a == b else None for a, b in zip(one.groups(), two.groups(), strict=True)] if one else None

    def generated(self, values):
        """For each slot whether the render filled it, and nobody else."""
        return [name is not None and value is not None and value != f"{{{name}}}" and not FILL_RE.search(value) for name, value in zip(self.slots, values, strict=True)]

    def filled(self, values):
        return "".join(part + value for part, value in zip(self.parts, [*values, ""], strict=True))


def _forms(template, new):
    """The lines of the template with a slot, the ones with the most fixed letters first."""
    bare = [re.sub(r"\s*$", "", line) for line in template]
    forms = {line: _Form(line) for line in bare if "{" in line and brace_spans(line)}
    for line in new:  # the reason of an omission stands in no pair
        if line.startswith(OMITTED) and (head := re.match(rf"{re.escape(OMITTED)}[^:]+: ", line)):
            forms[head[0]] = _Form(f"{head[0]}{{reason}} -->")
    return sorted((form for form in forms.values() if form.size > 1), key=lambda form: -form.size)


def _named_lines(new, old, template, edits, notes):
    """Plan the edits of the lines that hold a name, a link or another value of the render."""
    heads = [[(block.start, block.level, found[0]) for block in blocks(lines) if block.kind == "heading" and (found := SESSION_ID_RE.search(block.line))] for lines in (new, old)]
    for k, level, name in heads[0]:  # the heading of a session has its id, and the template writes only the first one
        same = [[row[0] for row in rows if row[1:] == (level, name)] for rows in heads]
        if [len(rows) for rows in same] == [1, 1]:
            edits[same[1][0]] = new[k]
    forms, found = _forms(template, new), ({}, {})
    for lines, out in zip((new, old), found, strict=True):
        for k in range(_front(lines), len(lines)):
            text = lines[k].rstrip()
            hit = next(((form, values) for form in forms if text and (values := form.values(text)) is not None), None)
            if hit:
                out.setdefault(hit[0], []).append((k, text, hit[1]))
    for form, rows in found[0].items():
        rows, held = [row for row in rows if any(form.generated(row[2]))], found[1].get(form, [])
        if not rows or not held or {row[1] for row in rows} == {row[1] for row in held}:
            continue
        if len(rows) != len(held) and (len(held) > len(rows) or len({row[1] for row in rows}) > 1):
            notes.append(f"the lines {', '.join(str(k + 1) for k, _text, _values in held)} read like {rows[0][1][:80]!r} of the render, and nobody can tell which "
                         "one it is, so they stay")
            continue
        for (_k, _text, values), (j, text, was) in zip(rows, held, strict=False):
            given = [mine if made else theirs for made, mine, theirs in zip(form.generated(values), values, was, strict=True)]
            if None not in given and (line := form.filled(given)) != text:
                edits[j] = line


# ---------------------------------------------------------------- the whole file

def _raw(new, old, end):
    """The new lines of a pair, where each line that stays keeps its bytes. `end` is the line end of the opening comment."""
    bare, out = [line.removesuffix("\r") for line in old], []
    for kind, a, b, c, d in SequenceMatcher(None, bare, new, autojunk=False).get_opcodes():
        out += old[a:b] if kind == "equal" else [line + end for line in new[c:d]]
    return out


def new_text(old, skeleton, filled, template, *, started=False, only_pairs=False):
    """The new text of one plan file. The module docstring names what changes and what stays."""
    has_started = started if callable(started) else lambda _row: started
    raw = old.split("\n")
    lines, faults, notes = [line.removesuffix("\r") for line in raw], [], []
    render, full, form = skeleton.split("\n"), filled.split("\n"), template.split("\n")
    made = _names(render)
    names = made | _names(form)
    wanted, broken = find_pairs(render, names)
    full_pairs, more = find_pairs(full, names)
    if broken or more:
        return Result(None, [f"the new text is no valid plan file: {fault}. Change the field or the body text that holds this comment" for fault in (broken or more)], [])
    found, faults = find_pairs(lines, names)
    if faults:
        return Result(None, faults, [])
    matched = _matched(wanted, found, faults)
    texts = {(pair.name, pair.scope): full[pair.start + 1:pair.end] for pair in full_pairs}
    plain, bare = outside(render, wanted), outside(lines, found)
    shape = outside(form, find_pairs(form, names)[0])
    told = _structure(plain, outside(full, full_pairs), bare, shape, faults, notes)
    edits, added = {}, {}
    if not only_pairs:
        _header(plain, bare, form, edits, added, faults, notes, has_started)
    if faults:
        return Result(None, faults, [])
    notes += [f"the pair `{pair.name}` stays, and the render no longer has it" for pair in found
              if pair.name not in made and not any(start <= pair.start < end for start, end in told)]
    if not only_pairs:
        _named_lines(plain, bare, shape, edits, notes)
    inside = {}
    for pair, there in matched:
        text = list(texts.get((pair.name, pair.scope), render[pair.start + 1:pair.end]))
        was = lines[there.start + 1:there.end]
        if any(FILL_RE.search(line) for line in text):
            continue
        _keep_ticks(text, was, notes, f"the pair `{pair.name}`")
        _keep_cells(text, was, has_started, notes, f"the pair `{pair.name}`")
        _keep_status(text, was, has_started)
        inside[there.start] = there.end, text
    first = "\r" if raw[0].endswith("\r") else ""

    def ending(k):
        return "\r" if raw[k].endswith("\r") else "" if k < len(raw) - 1 else first

    def written():
        out, k = [], 0
        while k < len(raw):
            line = raw[k]
            if k in edits and edits[k] != lines[k]:
                line = edits[k] + ("\r" if raw[k].endswith("\r") else "")
            out.append(line)
            if k in added:
                out += [text + ending(k) for text in added[k]]
            if k in inside:
                end, text = inside[k]
                out += _raw(text, raw[k + 1:end], ending(k))
                k = end - 1
            k += 1
        return "\n".join(out)

    text = written()
    if text != old and not only_pairs:
        _date(bare, plain, edits)
        text = written()
    return Result(text, [], list(dict.fromkeys(notes)))


def _date(old, new, edits):
    """Give the `Last Updated` line of a changed file the date of the render."""
    at = [next((k for k in range(_front(lines)) if (label := LABEL_RE.match(lines[k])) and label[1] == UPDATED), None) for lines in (old, new)]
    if None not in at and (day := DATE_RE.search(new[at[1]])):
        edits[at[0]] = DATE_RE.sub(day[0], old[at[0]], count=1) if DATE_RE.search(old[at[0]]) else new[at[1]]
