"""How a plan file splits into generated and typed text, and its new text after a changed field.

The module writes nothing, and it holds no list of pairs: each name comes from the render or from the template.

* `find_pairs(lines, names)`: `(pairs, faults)`. A `Pair(name, scope, start, end)` runs from its opening comment to its closing one. Both are whole
  lines outside of a code block. `scope` is the heading in front of the pair. A fault is a sentence about a pair that is nested or not closed.
* `outside(lines, pairs)`: the lines with an empty line in place of each line of a pair.
* `new_text(old, skeleton, filled, template, *, started=False, only_pairs=False, former=None, ids=None)`: `Result(text, faults, notes)` for one plan file of version 2. `old` is the text on the
  disk, `skeleton` what the render gave, `filled` the same text with the bodies in it, and `template` the body of the template with its pairs. With
  a fault `text` is None. Its attribute `carried` maps the number of each old line that gave a mark or a cell of a run to a new line to `(the rest of the old line, the new line)`. With `only_pairs` no line outside of a pair changes. `started` says whether the session of the file has started, or it is a function that says so for a table row, which
  it gets as `{column name: cell}`. `former` is the `Former` of `plan_run_places.py` with the texts of the last build, or a function that gives it. `ids` holds the ids of
  the sprints, sessions and tasks of the fields. Without `former` the call compares a file with its render: an edited line follows the render, and nothing is refused for a filled place.

* `with_pairs(text, source, parts)`: the text with the lines of these pairs as `source` has them.
* `told_pairs(work, cut)`: the sentence for the pairs of a Recovery file that hold a text of nobody.
* `with_run_cells(text, old)`: the render of a Recovery file with what the file has in the places that the render leaves open for a run.

What gets the text of the render:

* the text of each pair, by hand edited or not
* the title and each header line behind it and in front of the first `## `, unless somebody edited it since the last build. An absent one comes in behind the line that the
  render has in front of it, unless the last build wrote it and somebody took it out
* elsewhere the values that the render wrote into a line of the template, such as a file name, while the fixed words of the line are unchanged

What stays, in a pair too: each place that a run or a person filled. `plan_run_places.py` says which places these are, how each one is found again, and when the command refuses.
The `Review` and the `Orchestrator` line and each line in front of the title stay as well. A pair whose new text holds a FILL marker stays whole,
because no field fills it. A `Last Updated` line moves only when another text of the file does. Each other line keeps its bytes, its line end included.

What it cannot see: a line of the template whose fixed words somebody changed, so a name in it stays as it is. A list item that is absent is no fault.
The block of a session that left the sprint stays whole with one note, and its pairs count for no other session.
"""

import functools
import re
import sys
from collections import Counter, namedtuple
from difflib import SequenceMatcher
from types import MappingProxyType

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from plan_run_places import (
    BOX_RE,
    LABEL_RE,
    NOT_ALL,
    PLACE_ID_RE,
    SESSION_ID_RE,
    STATUS_LABELS,
    STATUS_WORD_RE,
    Former,
    Said,
    _shown,
    keep_cells,
    keep_status,
    keep_ticks,
    merged,
    parts_of,
    tables,
    told,
)
from plan_run_places import in_code as _in_code
from render_blocks import COMMENT_RE, OMITTED, block_name, blocks, mark_of
from render_rows import brace_spans, table_row

Pair = namedtuple("Pair", "name scope start end")
MARK_RE = re.compile(r"<!-- (/?)from: (\S+) -->")
FILL_RE = re.compile(r"<!-- FILL: \{.*?\} -->")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
KEPT_LABELS = ("Review", "Orchestrator")  # the review and the run write them
UPDATED = "Last Updated"


# ---------------------------------------------------------------- the pairs

def _heading_key(line):
    """What a heading is found again by: the session id in it, which outlives a new name, else its words."""
    found = SESSION_ID_RE.search(line)
    return found[0] if found else block_name(line)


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


def _matched(wanted, found, faults, sessions):
    """[(pair of the render, its pair on the disk)]. A name that the render writes once stands once in the file, and any other once below its heading."""
    out, times = [], Counter(pair.name for pair in wanted)
    if sessions:  # the block of a session that left the sprint stays, and its pairs belong to nobody
        found = [one for one in found if one.scope in sessions or not SESSION_ID_RE.fullmatch(one.scope)]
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
        name = re.sub(r"^\s*[-*+] \[[^\]]{1,3}\] ", "", name)
    return block.kind, block.level, _heading_key(block.line) if block.kind == "heading" else name


def _structure(lines, filled, old, template, found, faults, notes):
    """Report each heading and callout that the file lacks, and each block of the template that only the file has.

    The lines hold no pair. The result is the place of each block that got a note, as (first line, the line behind it).
    """
    wanted, kept, there = (Counter(map(_block_key, blocks(one))) for one in (lines, filled, old))
    for key, count in wanted.items():
        kind, _level, name = key
        if kind != "item" and there[key] < min(count, kept[key]):  # a section body can take the place of one
            faults.append(f"the {kind} {name!r} of the render is absent")
    could = {_block_key(block) for block in blocks(template) if "{" not in block.line and (block.kind != "item" or ((mark := mark_of(block.line)) and mark["when"]))}
    scopes = {pair.scope for pair in found if SESSION_ID_RE.fullmatch(pair.scope)}  # an own heading that names a session holds no pair
    behind, told = 0, []
    for block in blocks(old):
        key = _block_key(block)
        if block.start >= behind and (key in could or (key[0] == "heading" and key[2] in scopes)) and key not in wanted:
            notes.append(f"the {block.kind} {(block_name(block.line) if key[2] in scopes else key[2])!r} stays, and the render no longer has it")
            behind = next((k for k in range(block.end, len(old)) if old[k].strip()), len(old))
            told.append((block.start, behind))
    return told


# ---------------------------------------------------------------- the lines outside of a pair

def _front(lines):
    """The number of the first `## ` line outside of a code block."""
    return next((k for k, (line, code) in enumerate(zip(lines, _in_code(lines), strict=True)) if not code and line.startswith("## ")), len(lines))


class Result(namedtuple("Result", "text faults notes")):
    """What `new_text` gives. `carried` is no part of the tuple."""

    carried = MappingProxyType({})

    def giving(self, carried):
        self.carried = carried
        return self


class _Before:
    """What the last build gave for one file. The texts are read only when a line of the file differs from the render."""

    def __init__(self, former, names):
        self.former, self.names = former, names

    @functools.cached_property
    def texts(self):
        given = self.former() if callable(self.former) else self.former or Former([], [])
        return Former(*([_Text(text, self.names) for text in part] for part in given))

    def values(self, read):
        return Former(*([read(text) for text in part] for part in self.texts))


class _LazyFormer:
    """A `Former` whose texts are read at the first look at it."""

    def __init__(self, before, read):
        self.before, self.read = before, read

    def __iter__(self):
        return iter(self.before.values(self.read))


class _Text:
    """A text of the last build: its title, its header lines and its pairs."""

    def __init__(self, text, names):
        self.lines = [line.removesuffix("\r") for line in text.split("\n")]
        self.pairs = find_pairs(self.lines, names)[0]
        self.bare = outside(self.lines, self.pairs)

    def inside(self, pair):
        hits = [one for one in self.pairs if one.name == pair.name]
        hits = hits if len(hits) == 1 else [one for one in hits if one.scope == pair.scope]
        return self.lines[hits[0].start + 1:hits[0].end] if len(hits) == 1 else []

    @functools.cached_property
    def titles(self):
        return [self.bare[k].lstrip("\ufeff") for k in _titles(self.bare)]

    def label(self, name):
        return next((line for line in self.bare[:_front(self.bare)] if (label := LABEL_RE.match(line)) and label[1] == name), None)


def _titles(lines):
    """The numbers of the lines in front of the first `## ` that look like a title."""
    end = _front(lines)
    return [k for k, code in enumerate(_in_code(lines[:end])) if not code and lines[k].lstrip("\ufeff").startswith("# ")]


def _title(old, wanted, template, before, said):
    """The number of the title. A line that a person put above it also starts with `# `, so the words of the template and of the last build decide."""
    found = _titles(old)
    if len(found) < 2:
        return found[0] if found else None
    texts = [old[k].lstrip("\ufeff") for k in found]
    forms = [_Form(template[k]) for k in _titles(template)[:1]]
    for test in (lambda text: text == wanted, lambda text: said.strict and text in before.values(lambda one: next(iter(one.titles), None)).every,
                 lambda text: any(form.size and form.values(text) for form in forms)):
        hits = [k for k, text in zip(found, texts, strict=True) if test(text)]
        if len(hits) == 1:
            return hits[0]
    said.faults.append(f"the lines {', '.join(str(k + 1) for k in found)} each look like the title {wanted!r}, and nobody can tell which one it is. Write the others without `# `")
    return None


def _header(new, old, template, edits, added, said, before, started):
    """Plan the edits of the title and the header lines. A line that somebody edited since the last build stays."""
    ends = _front(new), _front(old), _front(template)
    here = next(iter(_titles(new)), None)
    title = None
    if here is not None:
        faults = len(said.faults)
        title = _title(old, new[here], template, before, said)
        if len(said.faults) > faults:
            return
        if title is None:
            said.faults.append(f"the title {new[here]!r} of the render is absent")
            return
        was, mark = old[title].lstrip("\ufeff"), "\ufeff" if old[title].startswith("\ufeff") else ""
        if was != new[here]:
            value, state = merged(was, new[here], before.values(lambda one: next(iter(one.titles), None)) if said.strict else Former([], []))
            told("the title", was, new[here], state, said)
            edits[title] = mark + value
    rows, held, could = ({}, {}, {})
    for lines, end, out in ((new, ends[0], rows), (template, ends[2], could)):
        for k in range(end):
            if label := LABEL_RE.match(lines[k]):
                out.setdefault(label[1], k)
    for k in range(0 if title is None else title + 1, ends[1]):  # what stands in front of the title belongs to a person
        if label := LABEL_RE.match(old[k]):
            held.setdefault(label[1], []).append(k)
    last = title
    for name, k in rows.items():
        many = held.get(name, [])
        at = many[0] if many else None
        if len(many) > 1 and old[at].rstrip() != new[k].rstrip() and said.strict:  # somebody wrote a line of his own beside the generated one
            known = [new[k], *before.values(lambda one, name=name: one.label(name)).every]
            at = next((j for j in many if old[j].rstrip() in known), at)
        if at is not None:
            last = at
        if at is not None and (name in KEPT_LABELS or name == UPDATED or old[at].rstrip() == new[k].rstrip()):
            continue
        was = None if at is None else old[at]
        if was is not None and name in STATUS_LABELS and STATUS_WORD_RE.match(was[LABEL_RE.match(was).end():]):
            line = [new[k]]
            keep_status(line, [was], "", said, started)
            edits[at] = line[0]
            continue
        value, state = merged(was, new[k], before.values(lambda one, name=name: one.label(name)) if said.strict else Former([], []))
        told(f"the line `**{name}:**`", was, new[k], state, said)
        if at is not None:
            edits[at] = value
        elif value is not None:
            if last is None:
                last = 0
            added.setdefault(last, []).append(value)
    for name in could:
        if name in held and name not in rows and name not in _labels_in_pairs(template):
            said.notes.append(f"the line `**{name}:**` stays, and the render no longer has it")


def _labels_in_pairs(template):
    pairs, _faults = find_pairs(template, _names(template))
    return {label[1] for pair in pairs for line in template[pair.start:pair.end] if (label := LABEL_RE.match(line))}


class _Form:
    """A line of the template: its fixed texts, and the names of the slots between them. Slots without a blank or a mark between them are one name."""

    def __init__(self, line):
        self.slots, parts, at = [], [], 0
        box = BOX_RE.fullmatch(line)
        if box:
            parts, at, self.slots = [line[:len(box[1])]], len(box[1]) + len(box[2]), [None]  # the tick is a slot that the person fills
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


def _named_lines(new, old, template, edits, notes, said):
    """Plan the edits of the lines that hold a name, a link or another value of the render, and hand on each line that gave the mark of its box."""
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
                if form.slots[0] is None and was[0].strip():  # the mark of a box, and nothing else of a line, comes from a run
                    said.carry(j, form.filled([" ", *was[1:]]), line)


# ---------------------------------------------------------------- the whole file

def _raw(new, old, end):
    """The new lines of a pair, where each line that stays keeps its bytes. `end` is the line end of the opening comment."""
    bare, out = [line.removesuffix("\r") for line in old], []
    for kind, a, b, c, d in SequenceMatcher(None, bare, new, autojunk=False).get_opcodes():
        out += old[a:b] if kind == "equal" else [line + end for line in new[c:d]]
    return out


def new_text(old, skeleton, filled, template, *, started=False, only_pairs=False, former=None, ids=None):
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
    matched = _matched(wanted, found, faults, {name[0] for line in render if line.startswith("#") and (name := SESSION_ID_RE.search(line))})
    texts = {(pair.name, pair.scope): full[pair.start + 1:pair.end] for pair in full_pairs}
    plain, bare = outside(render, wanted), outside(lines, found)
    shape = outside(form, find_pairs(form, names)[0])
    told = _structure(plain, outside(full, full_pairs), bare, shape, found, faults, notes)
    edits, added = {}, {}
    own = SESSION_ID_RE.search("\n".join(render[:_front(render)]))
    said = Said(notes, faults, ids if ids is not None else set(PLACE_ID_RE.findall(skeleton)), own[0] if own else "", strict=former is not None)
    before = _Before(former, names)
    if not only_pairs:
        _header(plain, bare, form, edits, added, said, before, has_started)
    if faults:
        return Result(None, faults, [])
    notes += [f"the pair `{pair.name}` stays, and the render no longer has it" for pair in found
              if pair.name not in made and not any(start <= pair.start < end for start, end in told)]
    if not only_pairs:
        _named_lines(plain, bare, shape, edits, notes, said)
    inside = {}
    for pair, there in matched:
        where, text = f"the pair `{pair.name}`", list(texts.get((pair.name, pair.scope), render[pair.start + 1:pair.end]))
        was = lines[there.start + 1:there.end]
        if any(FILL_RE.search(line) for line in text):
            continue
        said.offset = there.start + 1
        keep_ticks(text, was, where, said)
        keep_cells(text, was, _LazyFormer(before, lambda one, pair=pair: one.inside(pair)), where, said, has_started)
        keep_status(text, was, f"{where}: ", said, has_started)
        inside[there.start] = there.end, text
    if faults:
        return Result(None, list(dict.fromkeys(faults)), [])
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
    return Result(text, [], list(dict.fromkeys(notes))).giving(said.carried)


def _date(old, new, edits):
    """Give the `Last Updated` line of a changed file the date of the render."""
    at = [next((k for k in range(_front(lines)) if (label := LABEL_RE.match(lines[k])) and label[1] == UPDATED), None) for lines in (old, new)]
    if None not in at and (day := DATE_RE.search(new[at[1]])):
        edits[at[0]] = DATE_RE.sub(day[0], old[at[0]], count=1) if DATE_RE.search(old[at[0]]) else new[at[1]]


# ---------------------------------------------------------------- the pairs of a Recovery file

def with_pairs(text, source, parts):
    """The text with the lines of these pairs as `source` has them."""
    lines, others = text.split("\n"), source.split("\n")
    bare, theirs = ([line.removesuffix("\r") for line in one] for one in (lines, others))
    names = _names(bare) | _names(theirs)
    inner = {part: others[pair.start + 1:pair.end] for part, pair in parts_of(theirs, names).items()}
    for part, pair in reversed(parts_of(bare, names).items()):
        if part in parts and part in inner:
            lines[pair.start + 1:pair.end] = inner[part]
    return "\n".join(lines)


def told_pairs(work, cut):
    """The sentence for the pairs of a Recovery file that hold a text of nobody."""
    spots = "; ".join(f"the pair `{name}` stays as it is: {_shown(line) if line else 'a line less'}" for (name, _number), line in work.items())
    return (f"{spots}. No build and no recorded value of a field gives that, so the session counts as started, although its status says that it has not.{NOT_ALL if cut else ''} "
            "To let a pair follow its fields, take the other text out")


OPEN_CELL = re.compile(r"-|\u2014||PENDING|OPEN|pending|not pushed|[^|]*\{run:[^{}]*\}[^|]*")  # what the render writes into the cell of a Recovery file that a run fills
OPEN_SLOT = re.compile(r"(.* = )\((.*); pending\)")


def with_run_cells(text, old):
    """The render of a Recovery file with what the file `old` has in the cells and the slots that the render leaves open for the run. A gate that was asked again has a row more."""
    lines, held = text.split("\n"), old.replace("\r\n", "\n").split("\n")
    here, there = (parts_of(one, _names(one)) for one in (lines, held))
    for part, pair in reversed(here.items()):
        if part not in there:
            continue
        new, was = lines[pair.start + 1:pair.end], held[there[part].start + 1:there[part].end]
        out, slots = [[line] for line in new], {k: slot for k, line in enumerate(new) if (slot := OPEN_SLOT.fullmatch(line))}
        fronts = Counter(slot[1] for slot in slots.values())
        used = {j for j, one in enumerate(was) if OPEN_SLOT.fullmatch(one)}  # each filled line counts once
        for named in (True, False):  # first the lines that name their place, then those without one, in their order
            for k, slot in slots.items():
                for j, one in enumerate(was) if out[k] == [new[k]] and new[k] not in was else ():
                    if j not in used and one.startswith(slot[1]) and (one.endswith(f"({slot[2]})") if named else fronts[slot[1]] == 1 or not one.endswith(")")):
                        out[k] = [one]
                        used.add(j)
                        break
        fresh = tables(new)
        for table in fresh:
            before = next((one for one in tables(was, [table.header]) if one.header == table.header), None)
            left = list(before.rows) if before else []
            for row in table.rows if before else ():
                found = []
                for one in [one for one in left if one.key == row.key][:None if table.header[0] == "gate" else 1]:
                    left.remove(one)
                    cells = [theirs if OPEN_CELL.fullmatch(mine) else mine for mine, theirs in zip(row.cells, one.cells, strict=True)]
                    found.append(was[one.line] if cells == one.cells else table_row(table.header[0], table.header, cells))
                out[row.line] = found or out[row.line]
        lines[pair.start + 1:pair.end] = [line for rows in out for line in rows]
    return "\n".join(lines)
