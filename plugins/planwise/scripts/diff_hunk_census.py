#!/usr/bin/env python3
"""Hunk census of a candidate file against its control.

Usage:
    python -B diff_hunk_census.py <control> <candidate>
    python -B diff_hunk_census.py --allowed COPY --task ID <control> <candidate>
    python -B diff_hunk_census.py --part "<heading>" [--new-heading] <control> <candidate>

Reads both files as bytes and splits them into lines that keep their
endings. Runs difflib over those lines, so git's autocrlf view plays no
part. Classifies each hunk as a (added), d (deleted) or c (changed).
Prints one line per d and c hunk, then a summary line:

    d=<n> c=<n> a=<n>

With `--allowed` or `--part` the script looks for lost lines instead, in any
hunk. It prints each one with its number in the control, and then their number:

    lost control:<line> <text>
    lost=<n>

Line ends, blank lines, a byte order mark and the separator row of a table
never count. Three more forms are no loss, in both options:
  - An entry of a numbered list with another number. The lines below the entry
    may move with the width of the number.
  - A heading with another number, such as `## 3. Rows` for `## 2. Rows`.
  - A row of a table whose cells all stand in one row of a table of the
    candidate, in the same order. A new column gives such rows.
A number or a pipe inside a fence is text, and a number in a wrapped sentence
is too. Each other line that differs is a lost line.

`--allowed COPY --task ID` reads the changes of one task from the fields copy
of its session. `ID` is the full task id. A line that went is accepted when
`old` of a change holds it, or when the line with `old` replaced by `new` stands
in the candidate. A line that only moved is not lost. Details:
  - Each line of the candidate answers for one line of the control, so a line
    that stood twice and now stands once is one lost line. That also holds for
    an entry with another number and for a row with more cells.
  - `old` can start and end inside a line and run over line breaks. Any run of
    blanks in it matches any other one. Backticks or quotes around the whole
    of `old` can be absent in the file. What stays of a line that `old` holds
    can be the mark of a list, a quote or a heading.
  - `old` of a `remove` or a `move` that is a heading or the name of a
    definition holds the whole section or definition. A heading is found
    by its level and its words, whatever marks stand around them.
  - A change of the kind `add`, `copy` or `design` takes no line away. A line
    into which an `add` put the words of its `new` is not lost.

`--part "<heading>"` takes one section of the control, up to the next heading
of the same or a higher level. Each line of it must stand in the candidate, in
the same order, and a changed line is lost, apart from the three forms above.
`## Rows` names the level too, and `Rows` any level. No such heading, or two of them, is an error.

`--new-heading` beside `--part` says that the copy has a heading of its own.
The heading line of the section then does not count, and a heading below it
may stand at another level. Nobody checks the new heading.

What it cannot see: which file a change is for, so `--allowed` takes each change
of the task; whether `new` landed where `old` went as a whole; a change to the
result of another change; a fact whose value moved after the copy; a wrong number
of a list entry or a heading; and two rows that differ only in a cell that the edit put in.

Exit codes: without an option 0 when d=0 and 1 when d>0; with one 0 when no
line is lost and 1 otherwise. 2 on a usage error, a missing path, a copy that
does not hold the task, or a heading that names no single section.
"""

import argparse
import difflib
import json
import re
import sys
from bisect import bisect_left, bisect_right
from collections import Counter
from itertools import combinations

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

OPTIONS = ("--allowed", "--task", "--part", "--new-heading")
NO_CUT = ("add", "copy", "design")
WHOLE_PART = ("remove", "move")
MARK_RE = re.compile(r"\s*(?:>\s*)*(?:[-*+]|\d+[.)]|#{1,6}|//|#)?\s*")
ENTRY_RE = re.compile(r" *(\d{1,9})([.)]) +(?=\S)")
# A plain whole number, such as a year, is no number of a heading.
TITLE_RE = re.compile(r"(#{1,6})\s+(?:\d+[.)]|\d+(?:\.\d+)+[.)]?)\s+(?=\S)")
QUOTES_RE = re.compile(r"(?:\s*>\s?)*")
SEPARATOR_RE = re.compile(r"\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*")
SEPARATOR = ("separator",)
MOST_EDITS = 8  # more edits on one line are tried together and by change, not in each combination


class CensusError(Exception):
    """The copy, the task or the heading cannot be used."""


def read_lines(path):
    with open(path, "rb") as handle:
        return handle.read().splitlines(keepends=True)


def census(control, candidate):
    """Return (rows, counts) for two lists of byte lines."""
    matcher = difflib.SequenceMatcher(None, control, candidate, autojunk=False)
    counts = {"a": 0, "d": 0, "c": 0}
    rows = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        kind = {"insert": "a", "delete": "d", "replace": "c"}[tag]
        counts[kind] += 1
        if kind in ("d", "c"):
            rows.append(
                f"{kind} control:{i1 + 1}-{i2} candidate:{j1 + 1}-{j2}"
                if kind == "c"
                else f"{kind} control:{i1 + 1}-{i2}"
            )
    return rows, counts


def text_of(path):
    """The lines of a file as text without their ends. A byte that is no UTF-8 survives as it is."""
    with open(path, "rb") as handle:
        data = handle.read().removeprefix(b"\xef\xbb\xbf")
    return [line.decode("utf-8", "surrogateescape") for line in data.splitlines()]


def _flat(line):
    return " ".join(line.split())


# ---- the changes of a task

def _task_in(path, task_id):
    """(the levels above the task, the task) of a fields copy."""
    from scaffold_plan import _numbered_id
    try:
        with open(path, "rb") as handle:
            data = json.loads(handle.read().decode("utf-8-sig"))
    except ValueError as exc:
        raise CensusError(f"{path} is no fields copy: {exc}") from exc
    up = {key: data.get(key) for key in ("plan", "sprint", "session")} if isinstance(data, dict) else {}
    tasks = up["session"].get("tasks") if up and all(isinstance(value, dict) for value in up.values()) else None
    if not isinstance(tasks, list):
        raise CensusError(f"{path} is no fields copy: it holds no plan, sprint and session with tasks")
    # A task file of a Meta plan prints its id without the mark that the copy has.
    named = {_numbered_id(up, task).replace("-META-", "-"): task for task in tasks if isinstance(task, dict)}
    task = named.get(task_id.replace("-META-", "-"))
    if task is None:
        raise CensusError(f"{path} holds no task {task_id}. It holds {', '.join(named) or 'none'}")
    return up, task


def added_of(path, task_id):
    """The lines of `new` of each `add` of a task, also without the marks around the whole of it."""
    up, task = _task_in(path, task_id)
    texts = [_shown(change["new"], up, task) for change in task["changes"] if isinstance(change, dict) and change.get("kind") == "add" and isinstance(change.get("new"), str)
             ] if isinstance(task.get("changes"), list) else []
    return list(dict.fromkeys(line for text in texts for form in (text, _bare(text)) for form in (form, form.replace("{{", "{").replace("}}", "}")) for line in form.splitlines() if line.strip()))


def changes_of(path, task_id):
    """`(kind, [(old, new), ...], old)` for each change of a task in a fields copy that takes text away. The pairs are the spellings of `old`."""
    (up, task), found = _task_in(path, task_id), []
    for change in task["changes"] if isinstance(task.get("changes"), list) else []:
        if not isinstance(change, dict) or change.get("kind") in NO_CUT or not isinstance(change.get("old"), str) or not change["old"].strip():
            continue
        old, new = (_shown(change[key], up, task) if isinstance(change.get(key), str) else "" for key in ("old", "new"))
        pairs = [(old, new)]
        pairs += [(a.replace("{{", "{").replace("}}", "}"), b.replace("{{", "{").replace("}}", "}")) for a, b in pairs]
        pairs += [(_bare(a), _bare(b)) for a, b in pairs]
        found.append((change.get("kind"), [pair for pair in dict.fromkeys(pairs) if pair[0].strip()], pairs[1][0].strip()))
    return found


def _shown(text, up, task):
    """A text with the value of each fact and claim that the copy knows."""
    from scaffold_plan import _cited

    def value(match):
        given = (_cited(match[1], up, task) or {}).get("value")
        return ", ".join(map(str, given)) if isinstance(given, list) and given else match[0] if given in (None, "", []) else str(given)
    return re.sub(r"(?<!\{)\{((?:fact|claim):[^{}]+)\}(?!\})", value, text)


def _bare(text):
    """A text without the backticks or the quotes around the whole of it."""
    form = re.fullmatch(r"\s*([`\"'])([^`\"']+)\1\s*", text)
    return form[2] if form else text


# ---- the lines that went

def lost_lines(control, candidate, changes, path=None, added=()):
    """`[(number, text)]` of each line of `control` that `candidate` lacks and that no change explains.

    Both are lists of lines, and `changes` comes from `changes_of`. `path` is the file of the control, which a `remove` of a whole
    section or definition reads. `added` holds the lines of `new` of each `add`.
    """
    if added:
        # Each line of a candidate answers for one line, so each of these results is a whole one, and the shortest says how few lines went.
        forms = (candidate, *(without_added(control, candidate, added, strict) for strict in (True, False)))
        return min((lost_lines(control, lines, changes, path) for lines in forms), key=len)
    text, starts = "\n".join(control), [0]
    for line in control[:-1]:
        starts.append(starts[-1] + len(line) + 1)
    edits, gone = _edits(control, text, starts, changes, path)
    left, lost, forms = Pool(candidate), [], forms_of(control)
    groups = _groups(edits, starts)
    grouped = {k for first, last, _own in groups for k in range(first, last + 1)}
    alone = [k for k, line in enumerate(control)
             if k not in grouped and k not in gone and line.strip() and forms[k] != SEPARATOR and not left.take_exact(line)]
    ends = [start + len(line) for start, line in zip(starts, control, strict=False)]
    groups = [(first, last, own) for first, last, own in groups
              if not any(left.take_all(_applied(text, starts[first], ends[last], chosen)) for chosen in _choices(own))]
    if not alone and not groups:
        return []
    rest = Rest(candidate, left.places_left(candidate))
    for first, last, own in groups:
        if any(rest.take(_needs(control, first, last, _applied(text, starts[first], ends[last], chosen))) for chosen in _choices(own)):
            continue
        for k in range(first, last + 1):
            held = k in gone or any(a <= starts[k] + len(MARK_RE.match(control[k])[0]) and b >= starts[k] + len(control[k].rstrip()) for a, b, _new, _c in own)
            if not rest.take(_needs(control, k, k, control[k])) and not held:
                lost.append(k)
    lost += [k for k in alone if forms[k] is None or not rest.take([(None, forms[k])])]
    lost.sort()
    return [(k + 1, control[k]) for k in lost]


def without_added(control, candidate, added, strict):
    """The candidate without the words of each `add` in the lines that the control does not hold. A line that then says what a control line says takes its form.

    With `strict` each other line stays. Without it the words go there too, because a second edit can stand in the line.
    """
    def packed(text):  # an entry can have another number
        number = ENTRY_RE.match(text)
        return "".join(text[number.end() if number else 0:].split())

    known, held, out = {}, set(control), []
    for line in control:
        known.setdefault(packed(line), []).append(line)
    for line in candidate:
        spots = [m.span() for new in added for m in re.finditer(re.escape(new.strip()), line)] if line not in held else []
        if spots:
            bare = line
            for new in added:
                bare = re.sub(rf"(?<=\s){re.escape(new.strip())}\s+|{re.escape(new.strip())}", "", bare)
            forms = [*(line[:start] + line[end:] for start, end in spots), bare]
            form = next((form for form in forms if packed(form) and packed(form) in known), None)

            def distance(one, form=form):
                """How far a control line is from the form: other words with their number, an entry against a plain line, and then the indent."""
                return one.split() != form.split(), bool(ENTRY_RE.match(one)) != bool(ENTRY_RE.match(form)), abs(len(one) - len(one.lstrip()) - len(form) + len(form.lstrip()))

            line = min(known[packed(form)], key=distance) if form is not None else line if strict else bare.rstrip()
        out.append(line)
    return out


def _needs(control, first, last, text):
    """[(words, form)] of each line of a text that stands in place of some lines of the control."""
    lines = text.split("\n")
    forms = forms_of([*control[:first], *lines, *control[last + 1:]])[first:first + len(lines)]
    return [(_flat(line), form) for line, form in zip(lines, forms, strict=True) if not MARK_RE.fullmatch(line) and form != SEPARATOR]


class Pool:
    """The lines of the candidate that answer for no line of the control yet."""

    def __init__(self, lines):
        self.left, self.spelled = Counter(line for line in lines if line.strip()), {}
        for line in self.left:
            self.spelled.setdefault(_flat(line), []).append(line)

    def take_exact(self, line):
        if self.left[line] < 1:
            return False
        self.left[line] -= 1
        return True

    def take_all(self, text):
        """Take each line of a text, whatever its blanks, or none of them."""
        wanted = Counter(_flat(line) for line in text.split("\n") if not MARK_RE.fullmatch(line))
        if any(sum(self.left[line] for line in self.spelled.get(words, [])) < number for words, number in wanted.items()):
            return False
        for words in wanted.elements():
            self.take_exact(next(line for line in self.spelled[words] if self.left[line]))
        return True

    def places_left(self, lines):
        """The indexes of the lines that still answer for nothing."""
        left = Counter(self.left)
        found = []
        for k, line in enumerate(lines):
            if left[line] > 0:
                left[line] -= 1
                found.append(k)
        return found


class Rest:
    """Lines of the candidate by their words and their form. Each one answers for one need, a pair `(words or None, form or None)`."""

    def __init__(self, lines, places):
        self.words, self.forms, self.cells, self.rows, self.taken = {}, {}, {}, {}, {}
        forms = forms_of(lines)
        for k in places:
            self.words.setdefault(_flat(lines[k]), []).append(k)
            if forms[k]:
                self.forms.setdefault(forms[k], []).append(k)
            if forms[k] and forms[k][0] == "row":
                self.rows[k] = forms[k][1]
                for cell in set(forms[k][1]):
                    self.cells.setdefault(cell, []).append(k)

    def fitting(self, need):
        """The indexes of the lines that can answer for a need."""
        words, form = need
        found = [*self.words.get(words, []), *(self.forms.get(form, []) if form else [])]
        if form and form[0] == "row" and form[1]:
            fewest = min((self.cells.get(cell, []) for cell in form[1]), key=len)
            found += [k for k in fewest if _in_order(form[1], self.rows[k])]
        return dict.fromkeys(found)

    def take(self, needs):
        """Find a line for each need, or take none. A line that an earlier need took may move to another one."""
        before = dict(self.taken)
        for need in needs:
            if not self._place(need):
                self.taken = before
                return False
        return True

    def _place(self, need):
        came, queue = {}, [(None, need)]
        for at, wanted in queue:
            for k in self.fitting(wanted):
                if k in came:
                    continue
                came[k] = at
                if k in self.taken:
                    queue.append((k, self.taken[k]))
                    continue
                while came[k] is not None:
                    self.taken[k] = self.taken[came[k]]
                    k = came[k]
                self.taken[k] = need
                return True
        return False


def _in_order(cells, row):
    """The cells stand in the row in their order, with or without others between them."""
    others = iter(row)
    return all(cell in others for cell in cells)


def forms_of(lines):
    """What makes a line the same one after an insertion, for each line: `SEPARATOR`, `("row", cells)`, `("entry", ...)` without the number,
    `("below", ...)` for a line below a numbered entry without the indent of the entry, or None for each other line."""
    from markdown_parser import fenced_lines
    fenced = fenced_lines(lines)
    tables, found = _tables(lines, fenced), []
    indents, listed, fresh, depth = [], False, True, 0  # the open entries, a list is open, a list can start here, the marks of a quote
    for k, line in enumerate(lines):
        quote = QUOTES_RE.match(line)[0]
        body, marks = line[len(quote):].expandtabs(4), quote.count(">")
        if marks != depth:
            indents, listed, fresh, depth = [], False, True, marks
        if k in tables or not body.strip():
            found.append(tables.get(k))
            fresh = k not in tables
            continue
        if k not in fenced:
            indent, open_before = len(body) - len(body.lstrip()), len(indents)
            while indents and indent < indents[-1]:
                indents.pop()
            entry = ENTRY_RE.match(body)
            # Behind other text only the number 1 starts a list, so `2024. Then` in a wrapped sentence is no entry.
            if entry and (fresh or int(entry[1]) == 1 or (listed and (len(indents) < open_before or not indents))):
                indents.append(entry.end())
                listed, fresh = True, False
                found.append(("entry", marks, entry[2], _flat(body[entry.end():])))
                continue
            title = re.match(r"#{1,6}\s", body) is not None
            if numbered := TITLE_RE.match(body):
                found.append(("title", marks, numbered[1], _flat(body[numbered.end():])))
                listed, fresh = bool(indents), True
                continue
            listed = bool(indents) or (listed and not fresh and not title)
            fresh = title
        base = indents[-1] if indents else 0
        found.append(("below", marks, body[base:] if not body[:base].strip() else body.lstrip()) if base else None)
    return found


def _tables(lines, fenced):
    """{index: form} of the lines of each table: a header, its separator with as many cells, and the lines with a pipe behind them."""
    from markdown_parser import split_row_cells

    def cells(k):
        body = lines[k][len(QUOTES_RE.match(lines[k])[0]):]
        return tuple(map(_flat, split_row_cells(body))) if "|" in body and k not in fenced else ()

    found = {}
    for k in range(1, len(lines)):
        if k in found or "|" not in lines[k] or k in fenced or not SEPARATOR_RE.fullmatch(lines[k][len(QUOTES_RE.match(lines[k])[0]):]):
            continue
        if len(cells(k - 1)) != len(cells(k)):
            continue
        found[k - 1], found[k] = ("row", cells(k - 1)), SEPARATOR
        for below in range(k + 1, len(lines)):
            if not cells(below):
                break
            found[below] = ("row", cells(below))
    return found


def _edits(control, text, starts, changes, path):
    """([(start, end, new, number of the change)] for each place of `old`, the indexes of the lines that go without a place)."""
    from plan_part_rules import words_form
    edits, gone = set(), set()
    for number, (kind, pairs, name) in enumerate(changes):
        places = {(m.start(), m.end(), new, number) for old, new in pairs for m in re.finditer(words_form(old), text)}
        edits |= places
        if not places:  # `old` differs from the file somewhere, and still holds the lines that it quotes
            quoted = {_flat(line) for old, _new in pairs for line in old.splitlines()} - {""}
            gone |= {k for k, line in enumerate(control) if _flat(line) in quoted} | _heading_lines(control, name)
        if kind in WHOLE_PART and path is not None:
            gone |= _whole_part(control, name, path)
    return sorted(edits), gone


def _heading_lines(control, name):
    """The indexes of the headings with the level and the words of `name`, or an empty set when it is no heading."""
    from markdown_parser import fenced_lines
    from plan_change_rules import HEADING_RE, _headings
    if not HEADING_RE.fullmatch(name):
        return set()
    wanted = _headings([name], ())[0][1:]
    return {k for k, *title in _headings(control, fenced_lines(control)) if tuple(title) == wanted}


def _whole_part(control, name, path):
    """The indexes of the lines of the section or the definition that `name` is, or an empty set."""
    from plan_change_rules import HEADING_RE
    from plan_part_rules import SYMBOL_RE, _defined_at, part_span
    name = _bare(name)
    symbol = SYMBOL_RE.fullmatch(name)
    if not HEADING_RE.fullmatch(name) and not symbol:
        return set()
    span = part_span(path, name)
    if not span or (symbol and not _defined_at(control[span[0] - 1:span[0]], re.split(r"::|\.", symbol[1])[-1])):
        return set()
    return set(range(span[0] - 1, span[1]))


def _groups(edits, starts):
    """[(first line, last line, edits)]: the edits that share a line stand together."""
    groups = []
    for edit in edits:
        first, last = bisect_right(starts, edit[0]) - 1, bisect_right(starts, edit[1] - 1) - 1
        if groups and first <= groups[-1][1]:
            groups[-1][1] = max(last, groups[-1][1])
            groups[-1][2].append(edit)
        else:
            groups.append([first, last, [edit]])
    return groups


def _choices(edits):
    """The sets of edits to try, the largest first."""
    if len(edits) <= MOST_EDITS:
        return [chosen for size in range(len(edits), 0, -1) for chosen in combinations(edits, size)]
    numbers = sorted({edit[3] for edit in edits})
    return [edits, *([edit for edit in edits if edit[3] != number] for number in numbers),
            *([edit for edit in edits if edit[3] == number] for number in numbers)]


def _applied(text, begin, end, edits):
    """The text between two places with each edit made. An edit that starts inside an earlier one is left out."""
    out, at = [], begin
    for start, stop, new, _number in edits:
        if start >= at:
            out += [text[at:start], new]
            at = stop
    return "".join(out) + text[at:end]


# ---- a section that must stand whole

def section_of(lines, heading):
    """(first index, index behind the last) of the one section with a heading."""
    from markdown_parser import fenced_lines
    from plan_change_rules import HEADING_RE, _headings
    from scaffold_plan import _heading_words
    form, titles = HEADING_RE.fullmatch(heading.strip()), _headings(lines, fenced_lines(lines))
    words = _heading_words(form[2] if form else heading)
    hits = [title for title in titles if words and title[2] == words and (not form or title[1] == len(form[1]))]
    if len(hits) != 1:
        where = f"it stands in lines {', '.join(str(k + 1) for k, _level, _words in hits)}" if hits else "no heading has these words"
        raise CensusError(f"--part {heading!r} names no single section of the control: {where}")
    first, level, _words = hits[0]
    return first, next((k for k, other, _words in titles if k > first and other <= level), len(lines))


def without_levels(lines):
    """The lines with one level for each heading outside a fence."""
    from markdown_parser import fenced_lines
    from plan_change_rules import HEADING_RE
    fenced = fenced_lines(lines)
    return [f"# {form[2]}" if k not in fenced and (form := HEADING_RE.match(line)) else line for k, line in enumerate(lines)]


def out_of_order(control, first, last, candidate):
    """`[(number, text)]` of the lines of a section that are not in the longest run of lines that both files hold in one order."""
    forms, rest = forms_of(control), Rest(candidate, range(len(candidate)))
    counted = [k for k in range(first, last) if control[k].strip() and forms[k] != SEPARATOR]
    places = {}
    for k, line in enumerate(candidate):
        places.setdefault(line, []).append(k)
    ends, chain = [], []  # chain: (index in the control, place in the candidate, the link before)
    tops = []
    for k in counted:
        for place in sorted({*places.get(control[k], []), *rest.fitting((None, forms[k]))}, reverse=True):
            at = bisect_left(ends, place)
            chain.append((k, place, tops[at - 1] if at else None))
            ends[at:at + 1], tops[at:at + 1] = [place], [len(chain) - 1]
    kept, link = set(), tops[-1] if tops else None
    while link is not None:
        kept.add(chain[link][0])
        link = chain[link][2]
    return [(k + 1, control[k]) for k in counted if k not in kept]


class _Once(argparse.Action):
    """Store a value, and refuse the option when it stands twice."""

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error(f"{option_string} stands twice")
        setattr(namespace, self.dest, values)


def lost_main(argv):
    """Run `--allowed` or `--part`."""
    parser = argparse.ArgumentParser(prog="diff_hunk_census.py", allow_abbrev=False, description="Find the lines that an edit dropped.")
    parser.add_argument("--allowed", action=_Once, metavar="COPY", help="the fields copy of the session")
    parser.add_argument("--task", action=_Once, metavar="ID", help="the full id of the task whose changes are allowed")
    parser.add_argument("--part", action=_Once, metavar="HEADING", help="the section of the control that must stand whole in the candidate")
    parser.add_argument("--new-heading", action="store_true", help="the copy has another heading, so the one of the section does not count")
    parser.add_argument("control")
    parser.add_argument("candidate")
    args = parser.parse_args(argv)
    if args.part is not None and (args.allowed is not None or args.task is not None):
        parser.error("--part accepts no changed line, so leave out --allowed and --task")
    if args.part is None and args.new_heading:
        parser.error("--new-heading needs --part")
    if args.part is None and args.task is None:
        parser.error("--allowed needs --task")
    if args.part is None and args.allowed is None:
        parser.error("--task needs --allowed")
    try:
        control, candidate = text_of(args.control), text_of(args.candidate)
        if args.part is not None:
            first, last = section_of(control, args.part)
            if args.new_heading:
                lost = [(number, control[number - 1]) for number, _text in out_of_order(without_levels(control), first + 1, last, without_levels(candidate))]
            else:
                lost = out_of_order(control, first, last, candidate)
        else:
            lost = lost_lines(control, candidate, changes_of(args.allowed, args.task), args.control, added_of(args.allowed, args.task))
    except (OSError, CensusError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    lines = [*(f"lost control:{number} {text}" for number, text in lost), f"lost={len(lost)}"]
    sys.stdout.buffer.write(("\n".join(lines) + "\n").encode("utf-8", "surrogateescape"))
    sys.stdout.flush()
    return 1 if lost else 0


def main(argv):
    if any(arg.split("=")[0] in OPTIONS for arg in argv):
        return lost_main(argv)
    if len(argv) != 2:
        print("usage: diff_hunk_census.py <control> <candidate>", file=sys.stderr)
        return 2
    try:
        control = read_lines(argv[0])
        candidate = read_lines(argv[1])
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    rows, counts = census(control, candidate)
    for row in rows:
        print(row)
    print(f"d={counts['d']} c={counts['c']} a={counts['a']}")
    return 1 if counts["d"] > 0 else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
