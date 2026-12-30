"""Read a plan's producer and consumer pairs, and write them into the three Depends On layers.

A pair comes from a `## Contract Keys` row of the Master Plan or a Master Plan Part (its Defining
Task to each task id in its Consuming Tasks cell), or from a `## Consumes` row of a Sprint Plan
(its Producing Task to its Consuming Task). The write-back derives the cross-session and
cross-sprint entries from these rows, so no author or agent types them. The order inside a
session stays with the spec, which also derives the Orchestration's dispatch layers from it.

The three layers are the task file's `**Depends On:**` header, the Orchestration
`## Session Task List` cell and the Sprint Plan `## Session Details` cell. `dependency_set` is the
one reading of such a cell, so the write-back and the lint that compares the layers agree.

A register cell writes each task id in full. `register_gaps` names the cells that write a range or a
short number instead, because no reader of these rows can tell which tasks such a cell means.

Pure: every function reads only the text it is given.
"""

import posixpath
import re

from markdown_parser import (
    data_rows,
    fenced_lines,
    pad_cell,
    retried_cells,
    section_span,
    split_row_cells,
    split_row_raw,
)

_NO_DEPENDENCY = frozenset({"", "-", "–", "—", "∅", "none", "n/a"})
_PREFIXED_RE = re.compile(r"(cross-sprint|cross-session)\s*:\s*(.+)", re.IGNORECASE)
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->")
_BRACKETED_RE = re.compile(r"\([^()]*\)")
# The task number that opens a same-session entry, whatever note follows it.
ENTRY_NUMBER_RE = re.compile(r"(?:task\s+)?0*([0-9]+)(?![\w-])", re.IGNORECASE)
_TASK_ID_RE = re.compile(r"-S(\d{2})-(\d{2})-(\d{2})$")
_TASK_ID_HEADER = "**Task ID:**"
_DEPENDS_HEADER_RE = re.compile(r"(\*\*Depends On:\*\*)(.*?)((?:\s*<!--.*?-->)?\s*)$")
MASTER_FILE_RE = re.compile(r"-Master-Plan(?:-Part-[^/]*)?\.md$")
_SPRINT_FILE_RE = re.compile(r"(?:-(S\d+))?-Sprint-Plan\.md$")
# (section, producer column, consumer column, their positions in the template's table)
_KEYS_TABLE = ("## Contract Keys", "Defining Task", "Consuming Tasks", (4, 5))
_CONSUMES_TABLE = ("## Consumes", "Producing Task", "Consuming Task", (2, 5))

# The shapes of an id in a register cell, and the signs that continue a list or a range there.
_ID = r"[A-Za-z0-9]+(?:-META)?-S\d+-\d+"
_NAMED_SESSION_RE = re.compile(rf"(?<![\w-]){_ID}(?:-\d+[A-Za-z]?)?(?!\w)")
_ELLIPSIS = r"(?:…|\.{2,3})"
_RANGE_WORD = rf"(?:{_ELLIPSIS}|\b(?:to|through|thru|until)\b)"
_RANGE = rf"(?:{_RANGE_WORD}|[–—-])"
_JOIN = r"(?:[,;&+/]|\b(?:and|or)\b)"
_ENTRY_START_RE = re.compile(rf"\A|{_JOIN}", re.IGNORECASE)
_GROUPED_NUMBER_RE = re.compile(r"(?<![\w-])[1-9]\d{0,2}(?:,\d{3})+(?!\d)")  # `1,200`
_COUNT = r"S?\d{1,3}[a-z]?"
_RUN = rf"{_COUNT}(?:\s*(?:{_RANGE}|{_JOIN})\s*(?:{_JOIN}\s*)?(?!{_ID}){_COUNT})*"
# The end of a run of numbers that name tasks: the end of the cell, an id, or a join sign with no number after it.
# The `/` of a path is no such sign.
_RUN_END = (
    rf"(?=[\s.]*(?:\Z|(?!/(?!{_ID})[A-Za-z]){_JOIN}"
    rf"(?!\s*(?:{_JOIN}\s*)?(?!{_ID})S?\d+[a-z]?(?!\w|-[A-Za-z]|-\d+-)))|\s*{_RANGE}\s*{_ID})"
)
# A task named without its id, in a cell that holds an id: `task 3`, `#03`, `S01-02`, a run of numbers such as `2` or
# `3 to 5`, or a zero-padded number before any word. A run may go on to a mark or a word that is no noun (`2: the
# shelf`, `3 others`). Before another word, as in `2 columns`, it is prose, and so is the number of a file name. A
# whole id is no short form, also when its abbreviation opens with a digit.
_SHORT = (
    rf"(?!\s*{_ID})\s*(?:tasks?[\s#-]*\d|#\s*\d{{1,3}}(?!\d)|S\d+-\d|[–-]?\s*{_RUN}(?:{_RUN_END}"
    rf"|\s*(?:\[|\?|:(?!\d))|\s+[–—-]\s+(?!{_COUNT}\b)|\s+(?:as|complete|done|inclusive|more|only|others?|too)\b)"
    r"|[–-]?\s*S?0\d(?!\w*[-_./][A-Za-z]))"
)
_SHORT_RE = re.compile(_SHORT, re.IGNORECASE)
# A range sign after an id. A dash with a space beside it can also open prose, as in `{id} - 3 rows`.
_ID_GOES_ON_RE = re.compile(
    rf"\s*(?:{_RANGE}|,?\s*{_ELLIPSIS}\s*,?)\s*(?:(?P<to>{_ID}(?:-\d+[A-Za-z]?)?)|(?:Session|Sprint)[\s-]*\d|{_SHORT})"
    rf"|\s*{_RANGE_WORD}\s*S?\d|[–—-]S?\d|\s*,?\s*{_ELLIPSIS}", re.IGNORECASE
)
# A whole cell that is a list of tasks with no id in it: `02, 03`, `tasks 3 and 4`, `S01-01-02, S01-01-03`.
_BARE_TASK = r"(?:tasks?[\s#-]*)?(?:S\d{1,2}-\d{1,2}(?:-\d{1,3}[a-z]?)?|\d{1,3}[a-z]?)"
_BARE_LIST_RE = re.compile(
    rf"\s*{_BARE_TASK}(?:\s*(?:{_RANGE}|{_JOIN})\s*(?:{_JOIN}\s*)?{_BARE_TASK})*[\s.]*", re.IGNORECASE
)


def dependency_set(cell) -> frozenset:
    """One ``Depends On`` cell as a set of comparable entries. Backticks, bold markers and
    HTML comments are dropped, and the cell is split on commas. ``-``, ``None`` and an
    empty cell are the empty set. A bare number compares as an integer, so ``01`` equals
    ``1``. A ``cross-sprint:`` or ``cross-session:`` entry compares as the pair of its
    prefix and its full Task ID."""
    text = _HTML_COMMENT_RE.sub("", cell).replace("`", "").replace("**", "").strip()
    entries = set()
    for part in text.split(","):
        part = part.strip()
        if part.lower() in _NO_DEPENDENCY:
            continue
        prefixed = _PREFIXED_RE.fullmatch(part)
        if prefixed:
            entries.add((prefixed.group(1).lower(), prefixed.group(2).strip()))
        elif part.isdigit():
            entries.add(("", int(part)))
        else:
            entries.add(("", part))
    return frozenset(entries)


def _without_notes(cell) -> str:
    """`cell` with each bracketed note dropped, a note inside a note included."""
    while (bare := _BRACKETED_RE.sub("", cell)) != cell:
        cell = bare
    return cell


def stated_entries(cell) -> frozenset:
    """``dependency_set`` of ``cell`` with each bracketed note dropped first, for the check that a
    producer is listed. A comma inside a note then cuts off no piece that reads as an entry."""
    return dependency_set(_without_notes(cell))


def describe(entries) -> str:
    """A dependency set as the text a reader would write in the cell."""
    texts = sorted(f"{prefix}: {body}" if prefix else str(body) for prefix, body in entries)
    return ", ".join(texts) or "-"


def document_abbrev(rel):
    """The abbreviation that the task ids of a plan document carry, from its file name, or None.

    `rel` names a Master Plan, a Master Plan Part or a Sprint Plan. The `Meta-` or `-META` marker of a Meta
    plan's document is dropped, because its task ids may leave it out."""
    name = posixpath.basename(rel.replace("\\", "/"))
    kind = MASTER_FILE_RE.search(name) or _SPRINT_FILE_RE.search(name)
    return name[:kind.start()].removeprefix("Meta-").removesuffix("-META") or None if kind else None


def _id_re(abbrev):
    """A whole task id of the plan `abbrev`, or of any plan when `abbrev` is None."""
    prefix = re.escape(abbrev) if abbrev else r"[A-Za-z][A-Za-z0-9]*"
    return re.compile(rf"(?<![\w-]){prefix}-S\d{{2}}-\d{{2}}-\d{{2}}(?![\w-])")


def _header_cells(lines, rows, span):
    """The column names of the table whose data rows are `rows`."""
    return split_row_cells(lines[rows[0] - 2]) if rows[0] - 2 > span[0] else []


def _register_cells(files):
    """(path, line index, producer cell, consumer cell, source) of every register row in `files`.

    `files` maps a relative path to its text. `source` names the row for a reader."""
    for rel in sorted(files):
        name = rel.replace("\\", "/")
        if MASTER_FILE_RE.search(name):
            heading, producer_name, consumer_name, default = _KEYS_TABLE
        elif _SPRINT_FILE_RE.search(name):
            heading, producer_name, consumer_name, default = _CONSUMES_TABLE
        else:
            continue
        lines = files[rel].split("\n")
        span = section_span(lines, heading)
        rows = data_rows(lines, span) if span else None
        if rows is None:
            continue
        header = _header_cells(lines, rows, span)
        named = {cell: k for k, cell in enumerate(header)}
        at = named.get(producer_name, default[0]), named.get(consumer_name, default[1])
        for i in range(*rows):
            cells = retried_cells(lines[i], split_row_cells(lines[i]), len(header))  # a `|` in a code span
            if max(at) >= len(cells):
                continue
            source = f"the {heading[3:]} row {cells[0]} of {posixpath.basename(name)}"
            yield rel, i, cells[at[0]], cells[at[1]], source


def register_pairs(files, abbrev=None):
    """(producer id, consumer id, source) for every register row of the plan documents in `files`.

    `files` maps a relative path to its text. A cell that holds no whole task id, such as
    `external` or an unfilled placeholder, gives no pair. `source` names the row for a reader.
    A range or a short number gives no pair for the tasks it leaves out: see `register_gaps`.
    """
    ids = _id_re(abbrev)
    return [(producer, consumer, source) for _rel, _i, made, used, source in _register_cells(files)
            for producer in ids.findall(made) for consumer in ids.findall(used)]


def _cuts(cell):
    """([(first id, last id, whether the cut is a short form that opens an entry)], the ids `cell` names).

    `register_cuts` says what each part means."""
    text = _without_notes(_HTML_COMMENT_RE.sub(" ", cell.replace("`", "").replace("**", "")))
    text = _GROUPED_NUMBER_RE.sub(lambda m: m.group(0).replace(",", ""), text)
    named, cuts = list(_NAMED_SESSION_RE.finditer(text)), []
    if not named:
        return [(None, None, True)] if _BARE_LIST_RE.fullmatch(text) else [], []
    for m in named:
        if goes_on := _ID_GOES_ON_RE.match(text, m.end()):
            last = goes_on["to"]
            cuts.append((m.group(0), last if last and _NAMED_SESSION_RE.fullmatch(last) else None, False))
    ends = {m.end() for m in named}
    for start in _ENTRY_START_RE.finditer(text):
        at = start.start()
        if start.group(0) == "/" and at not in ends and not text[:at][-1:].isspace():
            continue
        if _SHORT_RE.match(text, start.end()):
            before = [m for m in named if m.end() <= at] or named[:1]
            cuts.append((before[-1].group(0), None, True))
    return cuts, [m.group(0) for m in named]


def register_cuts(cell):
    """[(first id, last id)] for each place of a register cell that names tasks without writing their ids.

    A range after an id gives that id, and the id the range ends at or None. An entry that opens with a short
    form gives the nearest id before it, else the first id of the cell, and None as its last id. A `/` opens an
    entry only after an id or a space, because any other `/` is part of a path or a date. A cell with no id gives
    one (None, None) when the whole cell is a list of short forms, because a number beside prose may count anything."""
    return [(first, last) for first, last, _short in _cuts(cell)[0]]


def _is_cut(cell, abbrev):
    """Whether `cell` names a task by a range or a short number, beside an id of `abbrev` or beside no id.

    The short number need not follow an id. A number with a word after it is prose. In a cell with ids of
    `abbrev` and of another plan, a short number may name a task of either, so it counts. `abbrev` is one
    abbreviation or a set of them."""
    cuts, named = _cuts(cell)
    if not abbrev or not named:
        return bool(cuts)
    own = tuple(f"{name}-" for name in ([abbrev] if isinstance(abbrev, str) else abbrev))
    ours = any(name.startswith(own) for name in named)
    return any(short and ours or first.startswith(own) or (last or "").startswith(own) for first, last, short in cuts)


def register_gaps(files, abbrev=None):
    """(path, line index, message) for each register cell that names tasks without writing their ids.

    Such a cell is `{id} to {id}`, `{id}, 02`, `02, 03` or a like form, so `register_pairs` misses a task of
    it. `files` is the mapping `register_pairs` takes. With `abbrev`, one abbreviation or a set of them, a
    cut in a cell whose ids are all of another plan does not count, nor does a range between two such ids. A
    cut beside no id counts for every plan. A cell that names one session id alone, a task with a letter after
    its number, or a number with a word after it, as in `2 columns`, is not reported.
    """
    why = ("a range or a short number gives no producer and consumer pair. Fix: write the whole id of each task, "
           "separated by commas.")
    return [(rel, i, f"{source} holds {cell!r}, and {why}")
            for rel, i, made, used, source in _register_cells(files) for cell in (made, used) if _is_cut(cell, abbrev)]


def gap_findings(files, abbrev=None):
    """The `register_gaps` rows as finding NOTE lines, each under the doc id of its plan document."""
    found = []
    for rel, _i, message in register_gaps(files, abbrev):
        sprint = _SPRINT_FILE_RE.search(rel)
        found.append(f"NOTE: doc={(sprint and sprint.group(1)) or 'MASTER'} key=depends-on: {message}")
    return found


def _task_header(lines):
    """(task id, index of the Depends On line) of a task file, or (None, None).

    Both lines sit above the first ``## `` heading."""
    task_id, at = None, None
    for i, line in enumerate(lines):
        if line.startswith("## "):
            break
        if line.startswith(_TASK_ID_HEADER):
            task_id = line[len(_TASK_ID_HEADER):].replace("`", "").replace("*", "").strip()
        elif at is None and _DEPENDS_HEADER_RE.match(line):
            at = i
    return (task_id, at) if task_id and at is not None and _TASK_ID_RE.search(task_id) else (None, None)


class _Layer:
    """One place that states a task's Depends On: a header line, or a cell of a task table."""

    def __init__(self, name, rel, line, value, segment=None):
        self.name, self.rel, self.line, self.value, self.segment = name, rel, line, value, segment

    def write(self, lines, value):
        """Put `value` in this place of `lines`, keeping the line's padding and ending."""
        old = lines[self.line]
        if self.segment is None:
            match = _DEPENDS_HEADER_RE.match(old)
            lines[self.line] = f"{match.group(1)} {value}{match.group(3)}"
            return
        body = old.rstrip()
        raw = split_row_raw(body)
        raw[self.segment] = pad_cell(raw[self.segment], value)
        lines[self.line] = "|".join(raw) + old[len(body):]


def _row_layer(name, rel, lines, span, number):
    """The Depends On cell of task `number` in the first table of `span`, or None."""
    rows = data_rows(lines, span)
    if rows is None:
        return None
    header = _header_cells(lines, rows, span)
    if "#" not in header or "Depends On" not in header:
        return None
    number_at, depends_at = header.index("#"), header.index("Depends On")
    for i in range(*rows):
        cells = retried_cells(lines[i], split_row_cells(lines[i]), len(header))
        if len(cells) <= number_at or not cells[number_at].isdigit() or int(cells[number_at]) != number:
            continue
        raw = split_row_raw(lines[i].rstrip())
        # Counted from the right, so a `|` in a description left of the cell does not shift it.
        segment = len(raw) - (raw[-1] == "") - (len(header) - depends_at)
        return _Layer(name, rel, i, raw[segment].strip(), segment) if segment > 0 else None
    return None


def _details_span(lines, session):
    """The `###` subsection of `## Session Details` that names `session`, or None."""
    details = section_span(lines, "## Session Details")
    if details is None:
        return None
    fenced, named = fenced_lines(lines), re.compile(rf"(?<![\w-]){re.escape(session)}(?![\w-])")
    start = next((i for i in range(*details)
                  if i not in fenced and lines[i].startswith("### ") and named.search(lines[i])), None)
    if start is None:
        return None
    stop = next((j for j in range(start + 1, details[1])
                 if j not in fenced and re.match(r"#{1,3}\s", lines[j])), details[1])
    return start, stop


def _layers(files, split, rel, at, task_id):
    """(the places that state the Depends On of `task_id`, the names of the layers with no row).

    A layer whose file is not in `files` is neither."""
    session = task_id.rsplit("-", 1)[0]
    sprint, number = int(_TASK_ID_RE.search(task_id).group(1)), int(task_id.rsplit("-", 1)[1])
    header = _DEPENDS_HEADER_RE.match(split(rel)[at])
    found, missing = [_Layer("the task header", rel, at, header.group(2).strip())], []
    folder = posixpath.dirname(rel)
    orchestration = posixpath.join(folder, f"{session}-Orchestration.md")
    plans = [r for r in files if posixpath.dirname(r) == posixpath.dirname(folder)
             and r.endswith(f"-S{sprint:02d}-Sprint-Plan.md")]
    for name, path, span_of in (
            ("the Orchestration Session Task List", orchestration,
             lambda lines: section_span(lines, "## Session Task List")),
            ("the Sprint Plan Session Details", plans[0] if len(plans) == 1 else None,
             lambda lines: _details_span(lines, session))):
        if path not in files:
            continue
        lines = split(path)
        span = span_of(lines)
        layer = _row_layer(name, path, lines, span, number) if span else None
        if layer:
            found.append(layer)
        else:
            missing.append(name)
    return found, missing


def _names_number(entry, number):
    """Whether `entry` names task `number` of the same session, an annotation allowed."""
    prefix, body = entry
    word = ENTRY_NUMBER_RE.match(str(body))
    return not prefix and (body == number or (word is not None and int(word.group(1)) == number))


def _names_id(text, task_id):
    """Whether `text` holds `task_id`, with or without its plan abbreviation."""
    tail = _TASK_ID_RE.search(task_id).group(0)[1:]  # `S{XX}-{YY}-{##}`, after an abbreviation of any shape
    abbrev = task_id[:-len(tail) - 1]
    return re.search(rf"(?<![\w-])(?:{re.escape(abbrev)}-)?{tail}(?![\w-])", text) is not None


def _additions(consumer, producers, have):
    """(entries to append in id order, finding messages) for one consumer task.

    `producers` maps each producer id to the row that names it, and `have` is the set the task states."""
    add, findings = [], []
    reader = tuple(int(n) for n in _TASK_ID_RE.search(consumer).groups())
    for producer in sorted(producers):
        source = producers[producer]
        writer = tuple(int(n) for n in _TASK_ID_RE.search(producer).groups())
        if writer >= reader:
            findings.append(f"{source} names {producer} as a producer for {consumer}, and {producer} is not "
                            "earlier than its consumer. Fix: correct the row.")
        elif writer[:2] == reader[:2]:
            if not any(_names_number(entry, writer[2]) for entry in have):
                findings.append(f"{source} names {producer} of the same session, and Depends On has no "
                                f"{writer[2]:02d}. The spec owns the order inside a session. Fix: add "
                                f"{writer[2]} to the task's depends_on, or correct the row.")
        else:
            prefix = "cross-sprint" if writer[0] != reader[0] else "cross-session"
            if (prefix, producer) in have:
                continue
            other = sorted(describe([entry]) for entry in have if _names_id(str(entry[1]), producer))
            if other:
                findings.append(f"{source} makes {producer} a producer, and Depends On names it as {other[0]!r}. "
                                f"The form here is '{prefix}: {producer}'. Fix: correct the entry in each layer.")
            else:
                add.append(f"{prefix}: {producer}")
    return add, findings


def depends_writeback(files, abbrev, master=None, pairs=None):
    """Write every missing cross-session and cross-sprint Depends On entry of the plan in `files`.

    Return (new files, NOTE lines, finding NOTE lines). A pair counts when its consumer task file is
    in `files`. Each missing entry is appended in id order after the authored ones, to the header
    and to the Orchestration and Sprint Plan cells whose files are in `files`. A finding writes
    nothing for its task: a producer that is not earlier than its consumer, a same-session pair
    whose number the header lacks, an entry that names the producer in another form, layers that
    disagree before the write, and a consumer id that two task files claim. A register cell with a range
    or a short number is a finding too, and the pairs its row does give are still written. `master` is the
    Master Plan text to read for the pairs instead of the copy in `files`. `pairs` replaces both readings, for
    a caller whose register rows are not the ones in `files`, and that caller reads `gap_findings` itself. A
    second pass over the result changes nothing.
    """
    held = {}

    def split(rel):
        if rel not in held:
            held[rel] = files[rel].split("\n")
        return held[rel]

    tasks = {}
    for rel, text in files.items():
        if rel.endswith(".md") and _TASK_ID_HEADER in text:
            task_id, at = _task_header(split(rel))
            if task_id:
                tasks.setdefault(task_id, []).append((rel, at))
    wanted, notes, findings, changed = {}, [], [], set()
    if pairs is None:
        register = files if master is None else {**files, f"{abbrev}-Master-Plan.md": master}
        pairs = register_pairs(register, abbrev)
        findings = gap_findings(register, abbrev)
    for producer, consumer, source in pairs:
        if consumer in tasks:
            wanted.setdefault(consumer, {}).setdefault(producer, source)
    for consumer in sorted(wanted):
        label = f"NOTE: doc={consumer.split('-', 1)[1]} key=depends-on:"
        if len(tasks[consumer]) > 1:
            names = " and ".join(sorted(rel for rel, _at in tasks[consumer]))
            findings.append(f"{label} {names} both claim the Task ID {consumer}, so the write-back writes neither. "
                            "Fix: give each task file its own Task ID.")
            continue
        layers, missing = _layers(files, split, *tasks[consumer][0], consumer)
        sets = [dependency_set(layer.value) for layer in layers]
        if len(set(sets)) > 1:
            shown = "; ".join(f"{layer.name}: {describe(held_set)}" for layer, held_set in zip(layers, sets))
            findings.append(f"{label} the Depends On layers of {consumer} disagree ({shown}), so the write-back "
                            "writes none of them. Fix: make the layers state one set.")
            continue
        add, messages = _additions(consumer, wanted[consumer], stated_entries(layers[0].value) if layers else sets[0])
        if messages:
            findings.extend(f"{label} {message}" for message in messages)
            continue
        if not add:
            continue
        for name in missing:
            notes.append(f"{label} {name} has no row for {consumer}, so the write-back writes the other layers. "
                         "Fix: restore the row from the template.")
        for layer, held_set in zip(layers, sets):
            value = ", ".join(([layer.value] if held_set else []) + add)
            layer.write(split(layer.rel), value)
            changed.add(layer.rel)
    return {**files, **{rel: "\n".join(held[rel]) for rel in changed}}, notes, findings
