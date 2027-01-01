"""The places of a plan file that a run or a person fills, and what `scaffold_plan.py fields` does with each of them. The module writes nothing.

One rule holds: no filled place changes without a word about it. Each function appends a sentence to `notes` for what it tells, and to `faults` for what it refuses.

A place is found by its identity, and never by its whole line. A row is known by the numbers of its sprint and its session, by its id, or by its first cell. A column
is known by its name, and a check by its id. A link in a cell, a further column or a new name hides none of them.

* `merged(was, now, former)`: what a header line or a typed cell becomes, as `(value, what)`. `former` is a `Former(last, older)`: what the last fields copies gave, and what
  older values of the fields gave. A value that one of them gave is no edit, so the new one takes its place. For another one:
  - `what` is "kept": its field did not change, so the text stays
  - "both": the field changed too, so nobody can choose
  - "unknown": no copy says what the last build gave, so the new value counts, and the caller quotes the lost one
* `keep_ticks(new, old, where, said)`: a box finds its box by its words, then by its lead, below the same box and with the same task and session in both leads. Whatever stands
  between its brackets and is not blank is its mark, and it stays. A link and a number in brackets make no box, unless the render has a box with the same words.
* `keep_cells(new, old, former, where, said, started)`: the cells of each table.
* `keep_status(new, old, where, said, started)`: a status line that a run or a person moved.
* `Said(notes, faults, ids, session)`: where the sentences go. `ids` holds each `S01`, `S01-01` and `S01-01-02` of the fields, and an `Ids` also what the last builds wrote. `strict` is False for a caller that compares a file with its
  render. Then a value of nobody follows the render as in a file that no run touched, and a lost place gives a note.
* `unwritten(text, givens, mask)`: the parts of a Recovery file that no build and no field gave, as `{part: its first other line}`. A part is a pair, or `REST` for all lines outside of the pairs.
* `former_fields(fields, copies)`: the specs of the last fields copies.
* `older_texts(spec, recorded, render)`: the skeletons with every recorded value of a field, by a slot in the place of the value. `_same` compares a text with a slot. A value that the
  render checks, or whose slot it does not print, is rendered itself. `cut` of the result says whether `OLDER_RENDERS` left a value out.
* `with_last_values(fields, unread, lacks, copies, *, whole)`: gives the fields the last values of what nobody typed today, from the fields copies.
* `with_last_outputs(fields, copies)`: gives them the outputs of the copies, where the sizes of the two differ.
* `without_figures(line)`: a line without the figures of the write-back.
* `record_rows(bodies_dir, abbrev)`: the rows of the record of changed values.
* `former_texts(ready, bodies_dir, plan_dir, known, render)`: a function that gives for a path what the last build wrote there, as a `Former` of texts.

A filled place without a partner in the new text is a fault, and its sentence names it. When its task or its session left the fields, it goes with a note that quotes it.
A result belongs to what it proved: the command, and for a check of a Signoff also its folder and its expected value. When one of these changes, the result goes back to its first word
with a note. The value from before the work stays while the command and the folder do. A box belongs to the task behind `Accept` in its group, or behind `Owner:` at its end.
No other id in its words names an owner.

What it cannot see: a table that somebody turned into prose, a row that somebody added by hand and left without a status, a date or a result, and an edit of a header line
into a value that the field had before. Another day counts as no edit only where the render writes the day of its run.
"""

import contextlib
import copy
import functools
import itertools
import json
import re
import sys
from collections import Counter, namedtuple
from pathlib import Path

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from markdown_parser import (
    fence_step,
    split_row_cells,
    split_row_cells_code_aware,
)
from render_rows import table_row

Row = namedtuple("Row", "line key words cells")
Table = namedtuple("Table", "header rows proofs commands odd")
BOX_RE = re.compile(r"((?:\s|>)*[-*+] \[)( )(\] )(.*)")  # a box as the render writes it
MARKED_RE = re.compile(r"((?:\s|>)*(?:[-*+]|\d+[.)])\s*\[)((?:\[[^\[\]]*\]|[^\[\]])*)(\]\s*)(.*)")  # an item of a file that begins with brackets, whatever they hold
OWNER_RE = re.compile(r"\*\*Accept (\S+?)(?: \([^*]*\))?\*\*|.* \u2014 Owner: (\S+)$")  # the two places in which the render names the owner of a box
REST = ("", "")  # stands for the lines outside of the pairs
DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
LABEL_RE = re.compile(r"\*\*([^*:]+):\*\*")
SESSION_ID_RE = re.compile(r"\bS\d{2,}-\d{2,}\b")
PLACE_ID_RE = re.compile(r"\bS\d{2,}(?:-\d{2,}){0,2}\b")
OWNER_ID_RE = re.compile(r"(?<=-)S\d{2,}(?:-\d{2,}){0,2}(?![\w-])")  # an id behind the abbreviation of its plan, so no word such as `S256`
SLOT_RE = re.compile(r"Zq\d{6}qZ")  # stands for each recorded value of a field
DAY_SLOT = "Zq000000qZ"  # stands for the day of a run in a known text. A typed date stays as it is
WILD = "\ue002"  # stands in a line for what a function carried into the new line
STATUS_WORD_RE = re.compile(r"\W*[A-Z][A-Z_]+\b")
STATUS_LABELS = ("Status", "Session Status", "Current Step")
MOVED_RE = re.compile(r"\W*(?:COMPLETE|IN[ _]PROGRESS|BLOCKED)\b")  # a status that only a person or a run writes
KEPT_COLUMNS = ("completed", "summary file")
TYPED_COLUMNS = ("phase", "branches")  # the render fills them, and the template asks the person of the close to correct them
RESULT_COLUMNS = ("result", "verdict", "pre-change", "commit")
EMPTY_CELLS = ("", "-", "—")
OPEN_CELL_RE = re.compile(r"not run(?: yet)?|(?:invariant: )?\{measured\}|\{1-line note\}")  # the words of the render in a cell that the run or the close fills
INVARIANT = "invariant: "
COUNT_RE = re.compile(r"(\d+\s*(?:/|of)\s*)\d+\b(.*)")
ANCHOR = "mechanical anchor"
COMMAND_RE = re.compile(r"# id: (\S(?:[^\r\n]*\S)?)[ \t]*")  # the line above each command in the fence below a table
CHECK_RE = re.compile(r"\([^():]*: ([^()]*, check [^()]+)\)")  # the check that an anchor runs, as `render_signoff.py` names it
# The figures of the write-back in a line. They move without an edit.
FIGURE_RE = re.compile(r"\d+ windows, the largest ~\S*K \([^()\r\n]*\)|~[\d.,]+K\b|, estimated\b|\b(?:above|within)(?= the session target)|(?<= over )\d+(?= (?:files|distinct paths)\b)")
OLDER_RENDERS = 12  # how many renders the older values of the fields may cost
NOT_ALL = f" The script did not compare each recorded value, because they need more than {OLDER_RENDERS} renders."
_COUNT, _SLOTS = itertools.count(1), {}  # {a slot: the recorded texts of its field}
NAMED_BY = ("id", "path", "number", "name")  # what a row of the fields is known by in the record of changed values


class _Values(list):
    """Values of the last builds. A slot in one of them stands for each recorded value of its field."""

    def __contains__(self, value):
        return any(_same(value, one) for one in self)


class Former(namedtuple("Former", "last older")):
    """What the last fields copies gave for one place, and what older values of the fields gave."""

    __slots__ = ()

    @property
    def every(self):
        return _Values([*self.last, *self.older])


class Ids(set):
    """The ids of the fields. `built` holds the ids that a build wrote once, so an id in `built` alone has left the fields. `last` gives the `Former` of the file,
    and `cut` says whether the older values are more than the renders could compare."""

    def __init__(self, now=(), built=(), last=lambda: Former([], []), cut=lambda: False):
        super().__init__(now)
        self.built, self.last, self.cut = built, last, cut


class Said:
    """The sentences for the caller, and what the functions ask about the fields."""

    def __init__(self, notes, faults, ids, session="", *, strict=True):
        self.notes, self.faults, self.session, self.strict = notes, faults, session, strict
        self.ids = ids if isinstance(ids, Ids) else Ids(ids)
        self.carried, self.offset = {}, 0

    def carry(self, k, rest, line):
        """Hand on that the old line `k` of a pair gave something to the new line `line`. `rest` is the old line without it, with a blank mark or with `WILD` in its place. The
        other words of the old line came from nowhere else, so only a known text makes them no loss."""
        self.carried[self.offset + k] = rest, line

    def left(self, owner):
        """Whether `owner`, the words that name whom a place belongs to, holds the id of a task or a session that a build knew and the fields do not hold any more."""
        return any(name in self.ids.built and name not in self.ids for name in OWNER_ID_RE.findall(owner))

    def wrote(self, line):
        """Whether a build wrote this line."""
        return any(_same(line, one.removesuffix("\r")) for text in self.ids.last().every for one in text.split("\n"))

    def lost(self, owner, what, fix):
        """A filled place without a partner."""
        if self.left(owner):
            self.notes.append(f"{what} is gone, because its task or session left the fields")
        elif self.strict:
            self.faults.append(f"{what} has no partner in the new text. {fix}, or put its field back")
        else:
            self.notes.append(f"{what} is gone, because the render has no such place")


def _shown(text):
    text = " ".join(text.split())
    return repr(text if len(text) <= 160 else f"{text[:157]}...")


# ---------------------------------------------------------------- a header line and a typed cell

def without_figures(line):
    """The line without the figures of the write-back. Behind the first one of a budget line stand the words of the author, whose numbers are typed."""
    return FIGURE_RE.sub("", line, count=1 if line.startswith("**Token Budget:**") else 0)


def _bare(value):
    return None if value is None else without_figures(" ".join(value.split()))


def _same(value, given):
    """Whether a build gave this value. `given` can hold slots."""
    if value == given or value is None or given is None or not (names := SLOT_RE.findall(given)):
        return value == given
    texts = {name: DAY_RE.pattern if name == DAY_SLOT else "|".join(re.escape(_bare(text)) for text in _SLOTS.get(name, ())) for name in names}
    parts = SLOT_RE.split(given)
    form = re.escape(parts[0]) + "".join(f"(?:{texts[name]}){re.escape(part)}" for name, part in zip(names, parts[1:], strict=True))
    return re.fullmatch(form, value) is not None


def with_recorded(line, days=(), most=64):
    """A line of a known text with the recorded values in the place of its slots, at most this many, and with each of these days in the place of the day of a run."""
    names = [*dict.fromkeys(SLOT_RE.findall(line))]
    for texts in itertools.islice(itertools.product(*(days if name == DAY_SLOT else _SLOTS.get(name, ()) for name in names)), most):
        given = dict(zip(names, texts, strict=True))
        yield SLOT_RE.sub(lambda slot, given=given: given[slot[0]], line)


def merged(was, now, former):
    """(what stands in the new text, "" or "kept" or "both" or "unknown"). None is an absent line."""
    held = _bare(was)
    if held == _bare(now) or held in _Values(map(_bare, former.every)):
        return now, ""
    if not former.last:
        return now, "unknown"
    return (was, "kept") if all(_bare(one) == _bare(now) for one in former.last) else (now, "both")


def told(what, was, now, state, said):
    """The sentence for the outcome of `merged`."""
    shown = [_shown(value) if value is not None else "nothing" for value in (was, now)]
    more = NOT_ALL if state in ("kept", "both") and said.ids.cut() else ""
    if state == "kept":
        said.notes.append(f"{what} stays: {shown[0]}. No {'compared' if more else 'recorded'} value of its field gives that, and the field of today gives {shown[1]}.{more} Give both places one value")
    elif state == "both":
        said.faults.append(f"{what}: its field changed, and no {'compared' if more else 'recorded'} value of the field gives what the file has.{more} The file has {shown[0]}, and the field gives {shown[1]}. Give both places one value")
    elif state == "unknown" and was is not None and said.strict:
        said.notes.append(f"{what} follows its field, and no fields copy says who wrote the old text: {shown[0]}")


def keep_status(new, old, where, said, started):
    """Keep a status line that a run or a person moved. A line that only points at another file holds no status word."""
    held = {}
    for line in old:
        if (label := LABEL_RE.match(line)) and label[1] in STATUS_LABELS and STATUS_WORD_RE.match(line[label.end():]):
            held.setdefault(label[1], line)
    for k, line in enumerate(new):
        if (label := LABEL_RE.match(line)) and label[1] in held and held[label[1]].rstrip() != line.rstrip() and (started({}) or said.strict):
            new[k] = held[label[1]]
            if not started({}):
                said.notes.append(f"{where}the status {_shown(new[k])} stays, although the session has not started")


# ---------------------------------------------------------------- the boxes

def in_code(lines):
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


def _boxes(items):
    """{(the leads of the boxes around it, its own lead, how often the same ones came before): (line number, the ids in these leads, its words, its owner, its twin)} for each box of
    a list, given as (line number, line, words). The owner is what the render names as one, in this box or in a box around it. The twin counts the boxes with the same words below the
    same leads."""
    out, above, seen = {}, [], Counter()
    for k, line, words in items:
        indent = len(re.match(r"(?:\s|>)*", line)[0])
        bold = re.match(r"\*\*(.+?)\*\*", re.sub(r"^<!--.*?-->\s*", "", words))
        lead = bold[1] if bold else re.split(r":(?:\s|$)", words, maxsplit=1)[0]
        lead = re.sub(r"\s*\(.*$", "", lead) or lead
        above = [row for row in above if row[0] < indent]
        key = (*(row[1] for row in above), lead)
        named = OWNER_RE.match(words)
        above.append((indent, lead, (named[1] or named[2]) if named else ""))
        out[(*key, seen[key])] = k, tuple(OWNER_ID_RE.findall(" ".join(key))), words, " ".join(row[2] for row in above), (key[:-1], words, seen[key[:-1], words, "words"])
        seen[key] += 1
        seen[key[:-1], words, "words"] += 1
    return out


def _behind_lead(words):
    """The words of a box behind its lead. A criterion without an id is numbered by its place, so its words tell more than `C1`."""
    found = re.match(r"\*\*.+?\*\*[ \t]*:?(.*)|[^:]*:(?:\s+(.*))?$", re.sub(r"^<!--.*?-->\s*", "", words))
    return " ".join((found[1] or found[2] or "").split()) if found else ""


def _items(old, texts):
    """{line number: (its mark, its words)} for each item of a file that can be a box. `texts` holds the words of the boxes of the render, and only they make a box of a link and of a number."""
    out = {}
    for k, line in enumerate(old):
        if not (item := MARKED_RE.fullmatch(line)):
            continue
        mark, words, glued = item[2], item[4].strip(), item[3] == "]"
        if glued and words not in texts:  # such as a mark in two brackets
            words = max((text for text in texts if words.endswith(text)), key=len, default=words)
        if words in texts or not (re.fullmatch(r"\s*\^?\d+\s*", mark) or (glued and words.startswith(("(", "[", ":")))):
            out[k] = mark, words
    return out


def keep_ticks(new, old, where, said):
    """Take each mark of the boxes on the disk. The module docstring says how a box finds its partner. One box of the render takes one mark, and the first look gives each box,
    marked or not, the one with the same words. So each mark stands at its partner at the end, or a sentence names it."""
    fresh = {k: box for k, line in enumerate(new) if (box := BOX_RE.fullmatch(line))}
    others = {line for k, line in enumerate(new) if k not in fresh}  # the render writes an item such as `[Optional] read it` itself
    places, whole, words = _boxes((k, new[k], box[4].strip()) for k, box in fresh.items()), {}, {}
    for k, ids, text, _owner, _twin in places.values():
        whole.setdefault((ids, text), []).append(k)
        words.setdefault((ids, _behind_lead(text)), []).append(k)
    twins = {twin: k for k, _ids, _text, _owner, twin in places.values()}
    items = _items(old, {text for _k, _ids, text, _owner, _twin in places.values()})
    boxes = _boxes((j, old[j], text) for j, (_mark, text) in items.items())
    held = {(ids, _behind_lead(text)) for _j, ids, text, _owner, _twin in boxes.values()}
    partner = {j: twins[twin] for j, _ids, _text, _owner, twin in boxes.values() if twin in twins}
    taken = {*partner.values()}
    for key, (j, ids, text, owner, _twin) in boxes.items():
        mark, k, own = items[j][0], partner.get(j), _behind_lead(text)
        if not mark.strip() or old[j] in others:
            continue
        if k is None:
            same = whole.get((ids, text), ())
            k = same[0] if len(same) == 1 else places.get(key, (None,))[0]
            if own and (k is None or _behind_lead(fresh[k][4].strip()) != own):
                if len(words.get((ids, own), ())) == 1:
                    k = words[ids, own][0]
                elif k is not None and (ids, _behind_lead(fresh[k][4].strip())) in held:
                    k = None  # the lead belongs to another box of the file now
                elif k is not None and k not in taken:
                    said.notes.append(f"{where}: the tick of {text[:80]!r} stays, and its words changed")
            k = None if k in taken else k
            taken.add(k)
        if k is not None:
            new[k] = f"{fresh[k][1]}{mark}{fresh[k][3]}{fresh[k][4]}"
            item = MARKED_RE.fullmatch(old[j])
            said.carry(j, f"{item[1]} {item[3]}{item[4]}", new[k])
        elif not said.wrote(old[j]):
            said.lost(owner, f"{where}: the ticked box {text[:80]!r}", "Take its mark out")


# ---------------------------------------------------------------- the tables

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


def _plain(cell):
    """The words of a cell without a link, code marks and emphasis."""
    return " ".join(re.sub(r"\[([^\]]*)\]\([^()]*\)", r"\1", cell).replace("`", "").replace("*", "").split())


def _key_columns(header):
    names = [_plain(name).casefold() for name in header]
    return next((by for by in (("sprint", "session"), ("session id",), ("id",)) if set(by) <= set(names)), names[:1])


def _number(name, cell):
    """The number of a sprint or a session: in front, behind the word for it, or in an id. A digit within a name is none."""
    if found := re.match(r"(?:(?:sprint|session)[\s-]*)?#?(\d+)(?![\w.])", cell, re.IGNORECASE):
        return int(found[1])
    found = re.match(r"(?:[A-Z][\w-]*-)?S(\d{2,})(?:-(\d{2,}))?(?![\w.])", cell)
    part = found and found[1 if name == "sprint" else 2]
    return int(part) if part else None


def _key(header, cells):
    """The identity of a row. Two numbers name a session, however its cells are written."""
    if ANCHOR in header:
        text = cells[header.index(ANCHOR)]
        return cells[1].partition(":")[0], next(iter(CHECK_RE.findall(text)[-1:]), text)
    out = []
    for name in _key_columns(header):
        cell = _plain(cells[header.index(name)])
        number = _number(name, cell) if name in ("sprint", "session") else None
        out.append(cell if number is None else number)
    return tuple(out)


def _place_of(header, key):
    """The id of the task or the session that a row belongs to. The words of a dependency, a claim or a command name no owner, whatever id they hold."""
    if key and all(isinstance(part, int) for part in key):
        return "-S" + "-".join(f"{number:02d}" for number in key)
    words = str(key[1] if ANCHOR in header else key[0])
    if ANCHOR in header:
        return words.partition(" ")[0] if re.fullmatch(r"\S+ [^()]*, check [^()]+", words) else ""
    if re.fullmatch(r"S\d{2,}-\d{2,}-\d{2,} \S+", words):  # a claim in a census: its task, then its name
        return f"-{words.partition(' ')[0]}"
    return words.partition(" ")[0] if _key_columns(header)[0] in ("session id", "id") else ""


def tables(lines, known=()):
    """A `Table` for each table of the lines. `proofs` holds what the result of a row belongs to, and `commands` that part of it that gives the value. `odd` holds the rows with a wrong number of cells.

    A header with another number of cells than the line below it is damaged. A header of `known` with the right number takes its place, or else the last cells of its own. A row that
    fits a header of `known` and not its own one is read by that header.
    """
    out, k, code = [], 0, in_code(lines)
    while k + 1 < len(lines):
        if code[k] or not (lines[k].lstrip().startswith("|") and re.fullmatch(r"\s*\|[\s:|-]+\|\s*", lines[k + 1])):
            k += 1
            continue
        header, rows, odd, k = [_plain(cell).casefold() for cell in split_row_cells(lines[k])], [], [], k + 2
        if len(header) != (width := len(split_row_cells(lines[k - 1]))):
            header = next((one for one in known if len(one) == width), [*[""] * (width - len(header)), *header[-width:]])
        while k < len(lines) and lines[k].lstrip().startswith("|"):
            cells = split_row_cells(lines[k])
            if len(cells) > len(header):
                cells = split_row_cells_code_aware(lines[k])
            if len(cells) < len(header) and (own := next((one for one in known if len(one) == len(cells) and set(one) <= set(header)), None)):
                given = dict(zip(own, cells, strict=True))  # somebody added a column and left this row as the render wrote it
                cells = [given.get(name, "") for name in header]
            if len(cells) > len(header) or (known and len(cells) < len(header)):
                odd.append(lines[k])
            else:
                cells += [""] * (len(header) - len(cells))
                rows.append(Row(k, _key(header, cells), cells[1:2], cells))
            k += 1
        ids = {row.key: str(row.key[-1 if ANCHOR in header else 0]).strip("` ") for row in rows}
        fence = _commands(lines, k, set(ids.values()))
        commands, proofs = {}, {}
        for row in rows:
            command = fence.get(ids[row.key])
            if ANCHOR in header:
                given = {name: " ".join(CHECK_RE.sub("", cell).split()) for name, cell in zip(header, row.cells, strict=True) if name in (ANCHOR, "folder", "expect")}
                commands.setdefault(row.key, (command or (), given.get(ANCHOR), given.get("folder")))
                proofs.setdefault(row.key, (*commands[row.key], given.get("expect")))
            elif command is not None:
                commands.setdefault(row.key, command)
                proofs.setdefault(row.key, command)
        out.append(Table(header, rows, proofs, commands, odd))
    return out


def _partners(new, old):
    """[(new row, the same row on the disk, whether the result of the row belongs to something else)].

    An id such as `K2` counts the rows, so a row that moved is found by its command, and by its second cell where several rows run the same one.
    """
    out, free, open_ = [], list(old.rows), list(new.rows)

    def take(test, another):
        for row in list(open_):
            hits = [one for one in free if test(row, one)]
            if len(hits) == 1 and sum(test(other, hits[0]) for other in open_) == 1:
                out.append((row, hits[0], another(row, hits[0])))
                free.remove(hits[0])
                open_.remove(row)

    def proof(row, one):
        return new.proofs.get(row.key), old.proofs.get(one.key)

    def equal(row, one):
        mine, theirs = proof(row, one)
        if ANCHOR in new.header and mine and theirs:  # a column that somebody took out says nothing
            return all(None in pair or pair[0] == pair[1] for pair in zip(mine, theirs, strict=True))
        return mine == theirs

    def same_check(row, one):
        return row.key[:-1] == one.key[:-1] and proof(row, one)[0] is not None and equal(row, one)  # a check stays with its criterion

    def never(_row, _one):
        return False

    take(lambda row, one: row.key == one.key and row.words == one.words and equal(row, one), never)
    take(lambda row, one: row.key == one.key and equal(row, one), never)
    take(lambda row, one: same_check(row, one) and row.words == one.words, never)
    take(same_check, never)
    take(lambda row, one: row.key == one.key, lambda row, one: not equal(row, one))
    return out, free


def _open_cell(cell, was):
    """What a run wrote into a cell that the render leaves open, or None. The source behind `not run yet` comes from the render."""
    head, sep, source = cell.partition("; from ")
    if not OPEN_CELL_RE.fullmatch(head):
        return None
    if sep:
        was = was.partition(sep)[0]
    if was.strip() in EMPTY_CELLS or OPEN_CELL_RE.fullmatch(was.strip()):
        return None
    if head.endswith("{measured}"):  # the prefix says what the value means, and it follows the field
        was = (INVARIANT if head.startswith(INVARIANT) else "") + was.removeprefix(INVARIANT)
    return f"{was}{sep}{source}"


def _filled(table, row, bases, new):
    """The cells of a row that a run or a person filled, as [(column, cell)]. A value that the last build gave is none."""
    runs = {name for one in new for name in _open_columns(one)}
    spots = [(name, cell) for name, cell in zip(table.header, row.cells, strict=True) if cell.strip() not in EMPTY_CELLS and (
        name == "status" or name in KEPT_COLUMNS or (name == "sessions" and COUNT_RE.fullmatch(cell))
        or (name in (*RESULT_COLUMNS, *runs) and not OPEN_CELL_RE.fullmatch(cell.partition("; from ")[0])))]
    if not spots:
        return []
    typed, held = _key_columns(table.header)[0] == "dependency", {}
    for one in (one for text in bases().every for one in text if set(_key_columns(one.header)) <= set(table.header)):
        for base in (base for base in one.rows if base.key == row.key):
            for name, cell in zip(one.header, base.cells, strict=True):
                held.setdefault(name, []).append(cell)
    return [(name, cell) for name, cell in spots if (name in KEPT_COLUMNS or MOVED_RE.match(cell)) and not (typed and cell in _Values(held.get(name, ())))
            or (cell not in _Values(held.get(name, ())) and (name != "status" or name in held))]


def _open_columns(table):
    """The columns in which the render leaves a cell open for a run."""
    return {name for row in table.rows for name, cell in zip(table.header, row.cells, strict=True) if OPEN_CELL_RE.fullmatch(cell.partition("; from ")[0])}


def _shown_row(header, key):
    return " / ".join(str(part) for part in key) if any(isinstance(part, str) for part in key) else _place_of(header, key)[1:]


def keep_cells(new, old, former, where, said, started):
    """Take the cells that a run, the close or a person filled, and hand on each row that gave one. `former` is a `Former` of the lines of the same pair."""
    fresh = tables(new)
    held = tables(old, [table.header for table in fresh])
    bases = functools.cache(lambda: Former(*([tables(lines) for lines in part] for part in former)))
    gone = [(table, table.rows) for table in held]
    for table in fresh:
        near = [one for one in held if any(one is row[0] for row in gone) and set(_key_columns(table.header)) <= set(one.header) and (ANCHOR in one.header) == (ANCHOR in table.header)]
        before = max(near, key=lambda one: len(set(one.header) & set(table.header)), default=None)
        if before is None:
            continue
        pairs, rest = _partners(table, before)
        gone = [(one, rest if one is before else rows) for one, rows in gone]
        _keep_table(new, old, table, before, pairs, bases, where, said, started)
    for table, rows in gone:
        for row in rows:
            if cells := _filled(table, row, bases, fresh):
                what = f"{where}: the filled row {_shown_row(table.header, row.key)[:80]!r} ({', '.join(f'{name}: {cell}' for name, cell in cells)[:160]})"
                said.lost(_place_of(table.header, row.key), what, "Empty these cells")


def _keep_table(new, lines, table, before, pairs, bases, where, said, started):
    from token_saver_writeback import _rewrite_cell
    shown = split_row_cells(new[table.rows[0].line - 2]) if table.rows else []
    if _open_columns(table) or {"status", *KEPT_COLUMNS} & set(table.header):
        if before.odd:
            told_by = said.faults if said.strict else said.notes
            told_by += [f"{where}: the row {_shown(line)} has another number of cells than its table has columns, so nobody can read it. Correct the row" for line in before.odd]
        for at, name in enumerate(before.header):
            words = [row.cells[at] for row in before.rows if row.cells[at].strip() not in EMPTY_CELLS] if said.strict and name not in table.header else []
            if words and not any(name in one.header for text in bases().every for one in text):
                said.notes.append(f"{where}: the column {name!r} is gone, because the render has no such column. It held {_shown('; '.join(words))}")

    def given(name, key):
        """What the last copies and the older values of the fields gave for this cell."""
        return Former(*([row.cells[one.header.index(name)] for text in part for one in text if name in one.header and one.header[0] == table.header[0]
                         for row in one.rows if row.key == key.key and (key.words == row.words or sum(other.key == row.key for other in one.rows) == 1)] for part in bases()))

    for row, old, another in pairs:
        cells, moved, title, rests = list(row.cells), [], _shown_row(table.header, row.key), {}
        for at, name in enumerate(table.header):
            if name not in before.header:
                continue
            now, was = row.cells[at], old.cells[before.header.index(name)]
            if name == "status":
                cells[at] = _status(before, name, old, was, now, given, title, where, said, started)
            elif name in KEPT_COLUMNS:
                cells[at] = was if was.strip() not in EMPTY_CELLS else now
            elif name == "sessions" and now.isdecimal() and was.strip() not in (*EMPTY_CELLS, now):
                count = COUNT_RE.fullmatch(was)
                cells[at] = f"{count[1]}{now}{count[2]}" if count else now
                if count:
                    rests[name] = was[count.end(1):count.start(2)]
                if not count and was not in given(name, old).every and not was.isdecimal():
                    told(f"{where}: the cell `Sessions` of {title}", was, now, "unknown", said)
            elif name in TYPED_COLUMNS and ANCHOR in table.header and said.strict:
                value = given(name, old)
                cells[at], state = merged(was, now, value if value.last or name != "phase" else Former([now], []))
                told(f"{where}: the cell `{name.capitalize()}` of {title}", was, now, state, said)
            elif (result := _open_cell(now, was)) not in (None, now):
                if another and not (name == "pre-change" and table.commands.get(row.key) == before.commands.get(old.key)):
                    moved.append(result.partition("; from ")[0])
                else:
                    cells[at] = result
                    rests[name] = WILD + "".join(was.partition("; from ")[1:])
            if cells[at] != now and cells[at] == was:
                rests.setdefault(name, WILD)
        if moved:
            why = "the text of its check changed" if ANCHOR in table.header else "its command changed"
            name = row.key[1] if ANCHOR in table.header else row.cells[0]
            said.notes.append(f"{where}: the result {', '.join(moved)[:80]!r} of {name} is gone, because {why}, so run the new one")
        if cells != row.cells:
            new[row.line] = table_row(shown[0], shown, cells)
            if rests and len(split_row_cells(lines[old.line])) == len(before.header):
                rest = lines[old.line]
                for name, text in rests.items():
                    rest = _rewrite_cell(rest, before.header.index(name), text, len(before.header))
                said.carry(old.line, rest, new[row.line])


def _status(table, name, old, was, now, given, title, where, said, started):
    if was == now or was.strip() in EMPTY_CELLS:
        return now
    is_run = started(dict(zip([part.capitalize() if part != "id" else "ID" for part in table.header], old.cells, strict=True)))
    if not said.strict:
        return was if is_run else now
    base = given(name, old)
    if _key_columns(table.header)[0] == "dependency":
        if not base.last and MOVED_RE.match(was):
            return was
        value, state = merged(was, now, base)
        told(f"{where}: the cell `Status` of {title}", was, now, state, said)
        return value
    if not MOVED_RE.match(was) and was in base.every:
        return now
    if not is_run:
        said.notes.append(f"{where}: the status {_shown(was)} of {title} stays, although its session has not started")
    return was


# ---------------------------------------------------------------- the Recovery file

def parts_of(lines, names):
    """{(the name of a pair, how often it came before): the pair}. A changed heading above a pair does not hide it."""
    from plan_fields_pairs import find_pairs
    seen = Counter()
    return {(pair.name, seen.update([pair.name]) or seen[pair.name]): pair for pair in find_pairs(lines, names)[0]}


def unwritten(text, givens, mask):
    """{part: its first line that the nearest text lacks, "" for a line that is gone} for each part of a Recovery file that equals the same part of none of the texts `givens`.

    `givens` is read one by one, and only until each part is known. `mask` gives the lines of a text without the figures of the write-back.
    """
    from plan_fields_pairs import _names, outside

    def parts(one):
        lines = one.replace("\r\n", "\n").removeprefix("\ufeff").rstrip("\n").split("\n")
        pairs, masked = parts_of(lines, _names(lines)), mask("\n".join(lines))
        return {REST: outside(masked, pairs.values()), **{part: masked[pair.start + 1:pair.end] for part, pair in pairs.items()}}

    def same(line, one):
        return _same(line, one)

    left, lines = None, {}
    for given in givens:
        if given.replace("\r\n", "\n") == text.replace("\r\n", "\n"):
            return {}
        left = parts(text) if left is None else left
        for part, theirs in parts(given).items():
            mine = left.get(part)
            if mine is None:
                continue
            if len(mine) == len(theirs) and all(same(line, one) for line, one in zip(mine, theirs, strict=True)):
                del left[part]
            else:
                others = [line for line in mine if not any(same(line, one) for one in theirs)]
                lines[part] = min(lines.get(part, (len(mine) + 1, "")), (len(others), next(iter(others), "")), key=lambda row: row[0])
        if not left:
            break
    left = parts(text) if left is None else left
    bare = text.replace("\r\n", "\n").split("\n")
    whole = dict(zip(reversed(mask("\n".join(bare))), reversed(bare), strict=True))  # the sentence quotes the line of the file with its figures
    return {part: whole.get(line, line) for part in left for line in [lines.get(part, (0, ""))[1]]}


# ---------------------------------------------------------------- the fields of the last build

def _set(spec, field, value):
    """Put an older value into its place, as the record of changed values names the field."""
    from plan_fields import _session_id
    front, _dot, rest = field.partition(".")
    obj = spec if front == "plan" else None
    for sprint in spec.get("sprints", ()):
        obj = sprint if front == f"S{sprint['number']:02d}" else obj
        for session in sprint.get("sessions", ()):
            obj = session if front == _session_id(sprint, session) else obj
    parts = re.findall(r"([^.\[\]]+)(?:\[([^\]]*)\])?(?:\.|$)", rest)
    for name, row in parts[:-1]:
        obj = obj.get(name) if isinstance(obj, dict) else None
        if row and isinstance(obj, list):
            obj = next((one for one in obj if isinstance(one, dict) and any(str(one.get(key)) == row for key in NAMED_BY)), None)
    if not isinstance(obj, dict) or not parts or parts[-1][1]:
        return False
    if value is None:
        return obj.pop(parts[-1][0], None) is not None
    obj[parts[-1][0]] = copy.deepcopy(value)
    return True


def former_fields(fields, copies):
    """The specs of the last fields copies, at most four: for each copy one with its own plan, its own sprint and its own facts and items, and with the other copies where it has none."""
    from plan_fields import _session_id

    def take(obj, held, keep):
        for key in [key for key in obj if key not in held and key not in keep]:
            del obj[key]
        obj.update({key: copy.deepcopy(value) for key, value in held.items() if key not in keep})

    kept = ("sprints", "sessions", "facts", "items", "answers")
    sessions, out = {_session_id(one["sprint"], one["session"]): one["session"] for one in copies}, []
    for first in copies:
        if len(out) == 4:
            break
        spec, near = copy.deepcopy(fields), [first, *(one for one in copies if one is not first)]
        take(spec, first["plan"], kept)
        for key in ("facts", "items"):
            rows = {row["id"]: row for one in reversed(near) for row in one["plan"].get(key) or () if isinstance(row, dict) and isinstance(row.get("id"), str)}
            if isinstance(spec.get(key), list):
                spec[key] = [copy.deepcopy(rows.get(row["id"], row)) if isinstance(row, dict) and isinstance(row.get("id"), str) else row for row in spec[key]]
        for sprint in spec["sprints"]:
            if held := next((one["sprint"] for one in near if one["sprint"].get("number") == sprint["number"]), None):
                take(sprint, held, kept)
            for session in sprint["sessions"]:
                if session_held := sessions.get(_session_id(sprint, session)):
                    take(session, session_held, ())
                    for task in session.get("tasks") or ():
                        for row in task.get("outputs") or ():
                            row.pop("readers", None)  # only the copy holds it
        out += [spec] if spec not in out else []
    return out


def _recorded(fields, copies, changes):
    """{field: each recorded value of it, None for an absent one}, the newest last, without the answers, which no file shows.

    A copy that another copy overtook counts as a record too.
    """
    held = {}

    def add(field, value):
        if value not in held.setdefault(field, []):
            held[field].append(value)

    for one in copies:
        for front, part in (("plan", one["plan"]), (f"S{one['sprint'].get('number', 0):02d}", one["sprint"])):
            for key, value in part.items():
                if key not in ("facts", "items", "answers", "number") and not isinstance(value, (list, dict)):
                    add(f"{front}.{key}", value)
    for row in changes:
        if isinstance(row, dict) and isinstance(field := row.get("field"), str) and ".answers" not in field:
            add(field, row.get("old"))
            add(field, row.get("new"))
    return {field: values for field, values in held.items() if len(values) > 1}


class _Texts(list):
    """Skeletons of older values. `cut` says whether the limit of the renders left a value out."""

    cut = False


def older_texts(spec, recorded, render, budget=OLDER_RENDERS):
    """The skeletons that hold every recorded value of a field, in few renders, however long the record is.

    A field with recorded texts gets a slot in the place of its value, and `_same` compares a line with the slot by all of these texts. So one render is enough for each age of
    each field, and for a line with two fields of different ages. Fields that were absent once are absent in a second render. Each other value is rendered itself, the newest first
    and one of each field at a time: a value that is no text, one of a field that the render checks, and one of a field whose slot it does not print.
    """
    out, seen = _Texts(), []

    def made(values):
        """Whether a render reads the spec with these values, {field: value}. Its skeleton joins the result. A spec that was rendered before costs nothing."""
        from scaffold_plan import SPEC_VALUE_ERRORS
        one = copy.deepcopy(spec)
        put = [_set(one, field, value) for field, value in values.items()]
        if not any(put) or one in seen:
            return True
        if len(seen) >= budget:
            out.cut = True
            return True
        seen.append(copy.deepcopy(one))
        try:
            skeleton = render(one)
        except (OSError, *SPEC_VALUE_ERRORS):
            skeleton = None
        out.extend([skeleton] if skeleton else [])
        return bool(skeleton)

    def split(values, others):
        """Render `values` beside `others`, by halves where the render refuses them. The result holds the fields whose value it refuses alone."""
        if made({**others, **values}):
            return set()
        if len(values) < 2:
            return {*values}
        rows = [*values.items()]
        return set().union(*(split(dict(part), others) for part in (rows[:len(rows) // 2], rows[len(rows) // 2:])))

    slots = {}
    for field, values in recorded.items():
        if texts := [value for value in values if isinstance(value, str)]:
            slots[field] = f"Zq{next(_COUNT):06d}qZ"
            _SLOTS[slots[field]] = texts
    refused = split(slots, {}) if slots else set()
    printed = "\n".join(text for skeleton in out for text in skeleton.values())
    slots = {field: slot for field, slot in slots.items() if field not in refused and slot in printed}
    if absent := {field: None for field, values in recorded.items() if None in values}:
        split(absent, slots)
    rest = {field: [value for value in reversed(values) if value is not None] for field, values in recorded.items()
            if field not in slots or any("{" in str(value) or "|" in str(value) for value in values)}  # the render prints a mark in other words
    for back in range(max(map(len, rest.values()), default=0)):
        split({field: values[back] for field, values in rest.items() if len(values) > back}, slots)
    return out


def record_rows(bodies_dir, abbrev):
    """The rows of the record of changed values, in their order. No folder and no record give none."""
    path = Path(bodies_dir) / f"{abbrev}-value-changes.jsonl" if bodies_dir else None
    for line in path.read_text(encoding="utf-8", errors="replace").split("\n") if path and path.is_file() else ():
        try:
            yield json.loads(line)
        except ValueError:  # a cut line says nothing
            continue


# ---------------------------------------------------------------- the last values of a session that nobody typed today

def _same_row(rows, row, k):
    """The object of `rows` that stands for `row`, by the first name that both have, else by its place."""
    for key in NAMED_BY:
        if isinstance(row, dict) and row.get(key) is not None and (hits := [one for one in rows if isinstance(one, dict) and one.get(key) == row[key]]):
            return hits[0]
    named = any(isinstance(row, dict) and row.get(key) is not None for key in NAMED_BY)
    return rows[k] if not named and k < len(rows) else None


def _fill(new, old):
    """Give an object each key that only its last copy has, and the same to the objects in its lists. A row that left the plan does not come back."""
    for key, value in old.items():
        if key in ("answers", "readers"):  # the answers have a file of their own, and only the copy holds the readers
            continue
        if key not in new:
            new[key] = copy.deepcopy(value)
        elif isinstance(value, dict) and isinstance(new[key], dict):
            _fill(new[key], value)
        elif isinstance(value, list) and isinstance(new[key], list):
            for k, row in enumerate(new[key]):
                if isinstance(row, dict) and isinstance(held := _same_row(value, row, k), dict):
                    _fill(row, held)
    for row in new.get("outputs") or () if isinstance(new.get("outputs"), list) else ():
        if isinstance(row, dict):
            row.pop("readers", None)


def _last_value(new, old, path):
    """Put the value of the last copy into the place `path`, such as `task[0].criteria`, and say whether the copy has one."""
    *steps, last = re.findall(r"(\w+)(?:\[(\d+)\])?", path)
    for name, k in steps:
        name = "tasks" if name == "task" else name
        rows, held = (obj.get(name) if isinstance(obj, dict) else None for obj in (new, old))
        if k:
            new = rows[int(k)] if isinstance(rows, list) and int(k) < len(rows) else None
            old = _same_row(held, new, int(k)) if isinstance(held, list) else None
        else:
            new, old = rows, held
    if last[1] or not isinstance(new, dict) or not isinstance(old, dict) or last[0] not in old:
        return False
    new[last[0]] = copy.deepcopy(old[last[0]])
    return True


def with_last_values(fields, unread, lacks, copies, *, whole):
    """Give the merged `fields`, in place, the last values of each session that has no fields file today, and of each missing field in `lacks`.

    So a text of another file that hangs on them keeps its words. `whole` is False for a call that names a session. Such a call refuses a text that would show a missing
    word itself, so only a missing list is filled there. The result is `(the fields that are still missing, one sentence for each session)`.
    """
    from plan_fields import _session_id, _sessions
    from plan_owed import NEUTRAL_VALUES
    held = {_session_id(one["sprint"], one["session"]): one for one in copies}
    listed, told, rest = {name: session for _at, name, session in _sessions(fields)}, [], []

    def own(rows, name):
        return [row for row in rows or () if isinstance(row, dict) and str(row.get("id")).startswith(f"{name}.")]

    for name in [name for name in unread if name in held and name in listed]:
        _fill(listed[name], held[name]["session"])
        for key in ("facts", "items"):
            if rows := own(held[name]["plan"].get(key), name):
                fields[key] = [*(fields.get(key) or ()), *copy.deepcopy(rows)]
        told.append(f"{fields.get('abbrev')}-fields-{name}.json does not exist, so each text that hangs on the session {name} keeps the words of its last fields copy")
    for key in ("facts", "items"):  # in the order of the sessions, as the readers of the fields files put them
        if told and isinstance(fields.get(key), list):
            places = {name: k for k, name in enumerate(listed, 1)}
            fields[key].sort(key=lambda row: places.get(str(row.get("id")).partition(".")[0], 0) if isinstance(row, dict) else 0)
    for lack in lacks:
        name, path = lack.session, lack.path
        if name in unread and name in held:
            continue
        if name in held and name in listed and (whole or lack.form not in NEUTRAL_VALUES):
            shared = path.startswith(("facts[", "items["))
            new = {key: own(fields.get(key), name) for key in ("facts", "items")} if shared else listed[name]
            if _last_value(new, held[name]["plan"] if shared else held[name]["session"], path):
                told.append(f"the field {path} of the session {name} is missing, so each text that hangs on it keeps the words of the last fields copy")
                continue
        rest.append(lack)
    return rest, told


def with_last_outputs(fields, copies):
    """Give the merged `fields`, in place, the outputs of the last copy for each task whose outputs or their sizes moved since, and return one sentence for each session.

    The write-back takes each size from the copies. A table with the new outputs beside the old sizes would contradict itself.
    """
    from plan_fields import _session_id, _sessions
    held, told = {_session_id(one["sprint"], one["session"]): one["session"] for one in copies}, []

    def sized(rows):
        return [[row.get(key) for key in ("path", "action", "adds_bytes", "moved_from")] for row in rows if isinstance(row, dict)]

    for _at, name, session in _sessions(fields):
        former = {task.get("number"): task for task in held.get(name, {}).get("tasks") or ()}
        moved = [task for task in session.get("tasks") or () if task.get("number") in former
                 and sized(task.get("outputs") or ()) != sized(former[task["number"]].get("outputs") or ())]
        for task in moved:
            task["outputs"] = [{key: value for key, value in row.items() if key != "readers"} for row in copy.deepcopy(former[task["number"]].get("outputs") or [])]
        if moved:
            names = ", ".join(f"{name}-{task['number']:02d}" for task in moved)
            told.append(f"the outputs of {names} changed, and the last fields copy of {name} does not hold that yet. "
                        f"Its old outputs and sizes stay here. Run `fields --session {name}`, and then this command again")
    return told


def _built_ids(copies, plan_dir, known):
    """The ids of the sprints, sessions and tasks that a build wrote once: those of each fields copy on the disk, and those in the paths of the manifest."""
    out, held = set(), [*copies]
    for path in Path(plan_dir).glob("Sprint-*/Session-*/*-Fields.json"):
        with contextlib.suppress(OSError, ValueError, RecursionError):
            held.append(json.loads(path.read_bytes().decode("utf-8")))
    for one in held:
        with contextlib.suppress(AttributeError, KeyError, TypeError, ValueError):  # a copy with another shape names nobody
            name = f"S{one['sprint']['number']:02d}-{one['session']['number']:02d}"
            out |= {name.partition("-")[0], name, *(f"{name}-{task['number']:02d}" for task in one["session"].get("tasks") or ())}
    for rel in known:
        if found := re.search(r"-S(\d{2,})(?:-(\d{2,}))?(?:-(\d{2,}))?(?=[-.])", rel.rpartition("/")[2]):
            parts = [part for part in found.groups() if part]
            out |= {"S" + "-".join(parts[:k]) for k in range(1, len(parts) + 1)}
    return out


def former_texts(ready, bodies_dir, plan_dir, known, render):
    """A function that gives for a path what the last build wrote there, as a `Former` of texts.

    A file whose bytes match the manifest is such a text itself. For another one the last fields copies are rendered, and older values from the record of changed values.
    `ids` of the function holds the ids that a build wrote once, `last(rel)` gives the texts of the last copies alone, and `cut()` says whether the older values were too many. `render(spec, day)` gives the files of a spec with the bodies of today, as a run on this day writes them. A day that stands in no field, no body and no record takes the place of
    the real one, so each place of it in the result is the day of a run, and a typed date stays a typed date. `now(rel)` gives the text of the fields of today in this way, and `carried`
    takes what `new_text` carried, by the path and the old text. A file of a session without a fields copy has no such text, because nobody knows its last fields.
    """
    from plan_build import doc_id
    from plan_fields import _session_id
    from plan_fields_write import file_hash
    from scaffold_plan import SPEC_VALUE_ERRORS
    specs = functools.cache(lambda: former_fields(ready.fields, ready.copies))
    made_now = []

    @functools.cache
    def free_day():
        folder = Path(bodies_dir) if bodies_dir else None
        given = [path.read_bytes().decode("utf-8", errors="replace") for path in folder.iterdir() if path.suffix in (".md", ".json", ".jsonl")] if folder and folder.is_dir() else []
        held = "\n".join([json.dumps([ready.fields, ready.copies], default=str), *given])
        return next(day for year in range(9001, 9999) if (day := f"{year}-01-01") not in held)

    def made(spec):
        return {rel: text.replace(free_day(), DAY_SLOT) for rel, text in render(spec, free_day()).items()}

    def now(rel):
        if not made_now or made_now[0] is not ready.fields:
            made_now[:] = [ready.fields, made(copy.deepcopy(ready.fields))]
        return made_now[1].get(rel)

    def key(rel):
        name = SLOT_RE.sub("Slot", rel.rpartition("/")[2])  # the name of a task file holds two fields
        return doc_id(name) or (re.sub(r"^.*?(?=S\d)", "", name) if name.endswith("-Sprint-Signoff.md") else None)

    def trees(skeletons):
        """The texts of these skeletons by their keys, without the files of a session that has no copy."""
        with_copy = {_session_id(one["sprint"], one["session"]) for one in ready.copies}
        return [{name: text for rel, text in skeleton.items() if (name := key(rel)) and (not (found := re.match(r"S\d+-\d+", name)) or found[0] in with_copy)} for skeleton in skeletons]

    @functools.cache
    def last():
        out = []
        for spec in specs():
            with contextlib.suppress(OSError, *SPEC_VALUE_ERRORS):  # older values that no render reads any more say nothing
                out.append(made(spec))
        return trees(out)

    @functools.cache
    def older():
        """(the texts of the older values, whether the limit left some out)."""
        changes = record_rows(bodies_dir, ready.fields.get("abbrev"))
        found = older_texts(specs()[0], _recorded(ready.fields, ready.copies, changes), made) if specs() else _Texts()
        return trees(found), found.cut

    def former(rel):
        data = (Path(plan_dir) / rel).read_bytes()
        if known.get(rel) == file_hash(data):
            return Former([data.decode("utf-8")], [])
        return Former(former.last(rel), [tree[key(rel)] for tree in older()[0] if key(rel) in tree])

    former.ids, former.cut = _built_ids(ready.copies, plan_dir, known), lambda: older.cache_info().currsize > 0 and older()[1]
    former.now, former.carried = now, {}
    former.last = lambda rel: [tree[key(rel)] for tree in last() if key(rel) in tree]
    return former
