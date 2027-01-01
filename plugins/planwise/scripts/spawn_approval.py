"""The slot `approval` of the spawn prompt, for `spawn_clauses.py`: when a prompt may tell a runner that the user approved a step.

An approval is a text that this script reads whole. Each other text stops the prompt with `EmptySlot`, whose message quotes the words that nobody can read and gives the words to write.

    answer    = outcome [gap caps] ["."]      a cell Answer
              | pointer [gap caps] ["."]      the Answer of the gate row, when question rows hold the answers
    rationale = "" | "-" | "none given" | answer | caps
    caps      = cap {gap cap}                 one cap for each unit and each of `per launch` and `in total`
    cap       = ["at most "] number " " unit [" per launch" | " in total"]      without its last words a cap in total
    gap       = ", " | "; " | ": " | ". " | " and " | ", and "                  no "and" stands behind an outcome or a pointer
    approved  = entry {"; " entry} ["; " caps]      the cell Approved Caps
    entry     = task " " effect " [check " word "]: " ("no cost" | cap per launch gap cap in total)
    outcome   = a typed `value` of the gate, the longest one that fits
    pointer   = "see the question rows below"
    effect    = "step N, kind, target", as the table of the costs in the Orchestration shows it, with the recorded value in place of a `{census:...}`
    word      = six signs that the script makes from all that the runner reads. The messages give each entry whole
    person    = "the user", the cell Answered By of a question row

An entry and an outcome stand in a message as a table can hold them, with `_` for a sign such as a bar or a `<`. The script reads a cell by the same function, `_plain`. The word holds the exact text.

The word covers the whole task file as it stands on the disk, the fields of the task, the facts that they cite, and the values of the line `Census:` of its prompt. So any change of them ends the approval.
Only what moves without a decision stays out: the mark of a box, the line ends, the size figures of the write-back, the growth and the limit of an output that the build computed from other files, the row
of a file that the task creates, the costs, which the numbers of the entry hold, and in the fields copy the samples of the lint and the answers of the planner, which no runner sees. The
output carries the mark `typed_growth` of the build, and what it holds counts, such as `90 lines`. A value that nobody recorded counts as `pending`, so the approval ends when the value comes.

Case and repeated spaces do not count, except in an entry. A unit is one of the typed costs behind the gate, with or without its last `s`.

* `approval(call)`: the lines of the slot, or "". `call` is the one that `spawn_slots.py` describes.
* `gate_rows(text, gate, others=(), render=None)`: (the gate rows, the question rows) of a gate in the text of a Recovery file, as dicts by column. `others` holds the ids of the other gates of the
  session, and `render` gives the text of the file as the build writes it.
* `read_answer(text, outcomes, units)`, `read_caps(text, units)`, `read_approved(text, labels, units)`: the grammar. Each one returns the words that it cannot read as its last value.

The last row of a gate decides, and so does the last row of each question. Each question needs an approval of its own.
The caps hold for the gate and not for the task. The typed costs of all tasks behind the gate have to fit into them, so the lines of a prompt show the typed costs.

The section of the gate holds only what this script can place: a blank line, `---`, the fixed text of `templates/recovery.md`, its `from` comments, and the two tables with their rows. Each
other line stops the prompt and is quoted: another comment, a fence, a heading, a text, a row without a table, and a row whose cell Gate is no gate of the session. A `<!--` opens a comment
wherever it stands, but not in a code span or a fence, where it is a text. No comment and no fence is ever an answer.
In the rest of the file each line that names the gate stops the prompt: a row with any number of cells, a heading, a quote, an item of a list and a text. A normal run names a gate in two places of its own
words, which stay free: an item or a text below `Key Findings` and `Files Modified`, up to the next heading of level 1 or 2 or the next line that only separates, and the line `**Last Updated:**`. Two lines count for nothing: `GATE_PENDING: <gate>` that the run handler logs, and a line that
equals one of the rendered Recovery file, text for text and one for one. The id of a gate in front of an effect holds a digit and stands in no name of the plan, by `gate_id_fault` of `plan_step_rules.py`,
so the log of a run does not name it by chance. An older plan with another id gets a message that says to rename the gate.
A gate can have an id without a digit, such as `approaches`, when no effect names it and none that needs an approval stands in its task or behind it. Only a cell that equals such an id names the gate.
So this looser rule never holds for a task with a paid step.

What it cannot see: whether the words in the Recovery file are the ones of the user, a question whose yes means that the step waits, which the prompt shows to the runner,
an answer that somebody writes into the words of a runner below `Key Findings` or `Files Modified`, or behind the date, a limit of one file in an output that names several, the content of a file or a program that a command names, and the commit behind a `{base}` of a command.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import sys
import unicodedata
from collections import Counter, namedtuple
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from dispatch_preflight import _FENCE_OPEN_RE, _HEADING_RE, normalise, section_name
from markdown_parser import PLAN_TIME_FLAG, split_row_cells
from spawn_slots import (
    PENDING,
    EmptySlot,
    _census,
    _cited_facts,
    _written,
    claim_value,
    fact_value,
    task_call,
)

# An effect behind a gate: whether this task has it, its words in the cell Approved Caps in front of the word of the check, that word, its words in the prompt,
# its typed costs, and what a target without a recorded value waits for. `unit` is None for an effect without a cost.
Step = namedtuple("Step", "own label word name launch total unit waits")
_SECTION = "User-Action Gate"
_POINTER = "see the question rows below"  # `templates/recovery.md` tells a person to write it
_NO_REASON = {"", "-", "none given"}  # the last one is a phrase of `templates/recovery.md` too
_NO_ANSWER = {"", "-", "pending", "deferred", "no answer", "none", "n/a"}
_COLUMNS = {"status": {"gate", "status", "date asked", "answer", "approved caps"}, "question": {"gate", "question", "answer", "answered by", "date", "rationale"}}
_SEPARATOR_RE = re.compile(r"\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*")
_PAIR_RE = re.compile(r" {0,3}<!-- /?from: [\w-]+ -->\s*")  # the comments that the build writes around a table
_MARK_RE = re.compile(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)|<!--")  # a code span, or the start of a comment
_LEAD_RE = re.compile(r"^[\s>]*(?:#{1,6}\s+|(?:[-*+]|\d+[.)])\s+(?:\[.\]\s+)?)?")  # the marks in front of a heading, a quote and an item
_HEAD_LIKE_RE = re.compile(r"(?P<within>(?:[-*+>]\s*|\d+[.)]\s+)*)(?P<hashes>#+)(?P<apart>\s|$)?|</?h(?P<level>[1-6])\b|(?P<line><hr\b)", re.IGNORECASE)
_SEPARATES_RE = re.compile(r"(?:[-_*]\s*){3,}|={3,}")
_FREE = {"key findings", "files modified"}  # the run handler copies the words of the runners there
_RULE_RE = re.compile(r" {0,3}-{3,}\s*")
_HIDDEN = "\0"  # stands for a comment or a line of a fence
_SLOT_RE = re.compile(r"\{run:\w+\}")
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?Z?)?")
_PERSON = "the user"  # `templates/recovery.md` tells a person to write it
_BOX_RE = re.compile(r"(?m)^(\s*(?:> ?)*[-*+] )\[[ xX]\](?= )")
_FIGURE_RE = re.compile(r"~?\d[\d.,]*(?:K\b)?")
_FOOTER_RE = re.compile(r"(\*\*Measured:\*\*) \d{4}-\d{2}-\d{2}( by .*) [\d./ ]+ B/tok$")
_MARKS_RE = re.compile(r"\u26a0 (?:PAGED \u2265\d+K [a-z]+-tok|REFACTOR \u2265\d+ KiB)(?= )")
_CODE_PATH_RE = re.compile(r"`([^`]+)`(?: \u2014 run)?$")
_COST_WORDS = ("expected", "per launch", "in total")  # as the line of an effect in a task file has them
_OPEN_SLOT_RE = re.compile(r"\{(?:census|run|writeback|prompt):[^{}]*\}|\{plugin_root\}|\bUNVERIFIED \(")
_CITED_RE = re.compile(r"(?<!\{)\{((?:fact|claim):\s*[^{}]+?)\s*\}(?!\})")
_GAP_RE = re.compile(r",? and (?=\S)|[,;:] (?=\S)|\.(?: |$)", re.IGNORECASE)
_FIRST_GAP_RE = re.compile(r"[,;:] (?=\S)|\.(?: |$)")


# ---------------------------------------------------------------- the grammar

def _flat(text):
    return " ".join(text.split())


def _key(unit):
    """A unit without its case and its last `s`, so that `1 credit` and `5 credits` count together."""
    return unit.lower().removesuffix("s") or unit.lower()


def _cap_re(units, tail=""):
    words = sorted({word for unit in units for word in (_key(unit), f"{_key(unit)}s")}, key=len, reverse=True)
    if not words:
        return re.compile(r"(?!)")
    return re.compile(rf"(?:at most )?([0-9]+(?:\.[0-9]+)?) ({'|'.join(map(re.escape, words))}){tail or '(?: (per launch|in total))?'}(?=$|[\s,;:.])", re.IGNORECASE)


def read_caps(text, units):
    """({(scope, unit): number}, the words that are no cap)."""
    caps, at, cap = {}, 0, _cap_re(units)
    while at < len(text):
        match = cap.match(text, at)
        key = match and ("launch" if (match[3] or "").lower() == "per launch" else "total", _key(match[2]))
        if not match or key in caps:
            return caps, text[at:].strip()
        caps[key], at = Decimal(match[1]), match.end()
        if at < len(text):
            if not (gap := _GAP_RE.match(text, at)):
                return caps, text[at:].strip()
            at = gap.end()
    return caps, ""


def _plain(text):
    """A text as the cell of a table can hold it: one line, with `_` for each character that a table, a comment or a message of this script would take for itself. Each place keeps its number."""
    return "".join("_" if char in "`|\\<>*[]{}" or unicodedata.category(char)[0] == "C" else char for char in _flat(text))


def _opening(text):
    """An outcome, or an answer, without the marks of a code span, a strong text or a quotation around it."""
    return _flat(text.strip(" `*\"'"))


def read_answer(text, outcomes, units):
    """(the typed outcome, `_POINTER` or None, the caps, the words that nobody can read)."""
    raw = _opening(text)
    said = _plain(raw)
    openings = [(_plain(_opening(row["value"])), row) for row in outcomes] + [(_POINTER, _POINTER)]
    word, opening = max(((word, row) for word, row in openings if word and re.match(rf"{re.escape(word)}(?!\w)", said, re.IGNORECASE)), key=lambda pair: len(pair[0]), default=("", None))
    if opening is None:
        return None, {}, raw
    at = len(re.match(re.escape(word), said, re.IGNORECASE)[0])
    if at == len(said):
        return opening, {}, ""
    if not (gap := _FIRST_GAP_RE.match(raw, at)):
        return opening, {}, raw[at:].strip()
    caps, unread = read_caps(raw[gap.end():], units)
    return opening, caps, unread


def read_approved(text, labels, units):
    """({(label, its word or ""): (per launch, in total, unit) or None for no cost}, the caps behind them, the words that nobody can read). A label counts as often as `labels` holds it."""
    said, found, at, check = _flat(text), {}, 0, re.compile(r"(?: \[check ([0-9a-f]{6})\])?: ")
    costs = re.compile(rf"{_cap_re(units, ' per launch').pattern}(?:, (?:and )?| and ){_cap_re(units, ' in total').pattern}", re.IGNORECASE)
    while at < len(said):
        label = max((label for label in labels if said.startswith(label, at) and check.match(said, at + len(label))), key=len, default=None)
        if label is None:
            return found, *read_caps(said[at:], units)
        start = (word := check.match(said, at + len(label))).end()
        match = costs.match(said, start) or re.compile(r"no cost(?=$|;)").match(said, start)
        if not match or (label, word[1] or "") in found or sum(one == label for one, _word in found) >= labels.count(label) or (match.lastindex and _key(match[2]) != _key(match[4])):
            return found, {}, said[at:]
        found[label, word[1] or ""], at = (Decimal(match[1]), Decimal(match[3]), _key(match[2])) if match.lastindex else None, match.end()
        if at < len(said):
            if not said.startswith("; ", at):
                return found, {}, said[at:]
            at += 2
    return found, {}, ""


# ---------------------------------------------------------------- the tables

def _seen(text):
    """[(line, what a reader sees of it)]. `_HIDDEN` stands for each comment and for each line of a fence. A comment without its end stays as it is typed."""
    found, fence, opened, is_hidden = [], None, 0, False
    for line in text.replace(_HIDDEN, "\ufffd").splitlines():
        edge, shown, at = _FENCE_OPEN_RE.match(line), _HIDDEN if is_hidden else "", 0
        if fence:
            fence = None if edge and edge[1][0] == fence[0] and len(edge[1]) >= len(fence) and not edge[2].strip() else fence
            found.append((line, _HIDDEN))
            continue
        if not is_hidden and edge and not (edge[1][0] == "`" and "`" in edge[2]):
            fence = edge[1]
            found.append((line, _HIDDEN))
            continue
        while True:
            if is_hidden:
                if (end := line.find("-->", at)) < 0:
                    break
                is_hidden, at = False, end + 3
            mark = next((mark for mark in _MARK_RE.finditer(line, at) if mark[0] == "<!--"), None)
            shown += line[at:mark.start() if mark else None]
            if not mark:
                break
            shown, is_hidden, at, opened = shown + _HIDDEN, True, mark.start() + 2, len(found)  # `<!-->` is a whole comment
        found.append((line, shown))
    if is_hidden:
        found[opened] = found[opened][0], found[opened][0]
    return found


@lru_cache(maxsize=1)
def _fixed_texts():
    """The lines of text that the template gives the section of the gate."""
    template = Path(__file__).resolve().parent.parent / "templates" / "recovery.md"
    lines = template.read_text(encoding="utf-8-sig").splitlines()  # the headings stand in a fence there
    start = next(k for k, line in enumerate(lines) if line.startswith(f"## {_SECTION}"))
    end = next(k for k in range(start + 1, len(lines)) if lines[k].startswith("## "))
    return {_flat(line) for line, shown in _seen("\n".join(lines[start + 1:end])) if shown.replace(_HIDDEN, "").strip() and not shown.startswith("|")}


def _table_at(lines, k):
    """The cells of the header when a table with its separator line starts here, or None."""
    if k + 1 >= len(lines) or "|" not in lines[k][1] or _HIDDEN in lines[k][1] or not _SEPARATOR_RE.fullmatch(lines[k + 1][1]):
        return None
    header = [_flat(cell.strip(" `*")).lower() for cell in split_row_cells(lines[k][1])]
    return header if len(split_row_cells(lines[k + 1][1])) == len(header) else None


def _is_like(cell, gate):
    """A cell that names a gate in some spelling."""
    loose = r"[\W_]*".join(map(re.escape, re.findall(r"[^\W\d_]+|\d+", gate))) or re.escape(gate)
    return re.search(rf"(?<![^\W_]){loose}(?![^\W_])", cell, re.IGNORECASE) is not None


def _level(shown):
    """The level of a heading with hashes, or 0. More than three spaces in front make a line of code."""
    return len(heading[1]) if (heading := _HEADING_RE.match(re.sub(r"^ {1,3}(?! )", "", shown))) else 0


def _heading_like(text):
    """`head` for a heading of level 1 or 2 in hashes or HTML, also in a quote or an item, `sub` for one of level 3 to 6, which belongs to the section around it, `rule` for a line of HTML, else ""."""
    if not (found := _HEAD_LIKE_RE.match(text)) or (found["within"] and found["apart"] is None):
        return ""
    return "rule" if found["line"] else "sub" if 3 <= (int(found["level"]) if found["level"] else len(found["hashes"])) <= 6 else "head"


def _breaks(lines):
    """For each line what it does to the section that it stands in: `head` for a heading of level 1 or 2, also an underlined one; `rule` for a line that only separates; `sub` for a subheading, which ends nothing;
    else "".

    In doubt a line breaks. A heading in a fence or in a comment is hidden and breaks nothing."""
    bare, kinds = [shown.replace(_HIDDEN, "").strip() for _line, shown in lines], []
    for k, text in enumerate(bare):
        kinds.append(_heading_like(text) or ("rule" if _SEPARATES_RE.fullmatch(text) else ""))
        if re.fullmatch(r"=+|-+", text) and k and bare[k - 1] and not kinds[k - 1]:
            first = k - 1
            while first and bare[first - 1] and not kinds[first - 1]:
                first -= 1
            if not re.match(r"(?:[-*+]|\d+[.)])(?: |$)|[|>]", bare[first]):  # below an item, a row or a quote the line only separates
                kinds[first:] = ["head"] * (k + 1 - first)
    return kinds


def _section_of_the_gate(lines):
    """(the first line of the section of the gate, the line behind it), or (None, None). Only a heading with hashes ends it, because any other line in it has to be one that the script can place."""
    start = next((k for k, (_line, shown) in enumerate(lines) if _level(shown) == 2 and section_name(shown.replace(_HIDDEN, "").strip().lstrip("#")) == normalise(_SECTION)), None)
    return start, start if start is None else next((k for k in range(start + 1, len(lines)) if 0 < _level(lines[k][1]) <= 2), len(lines))


def _own_section(lines, gate, render):
    """The lines of the section of the gate. Raises for each other row that names the gate, and for a further table of answers."""
    names = [k for k, kind in enumerate(_breaks(lines)) if kind in ("head", "sub") and "user-action gate" in normalise(lines[k][1])]
    start, end = _section_of_the_gate(lines)
    rest = lines if start is None else [*lines[:start], ("", ""), *lines[end:]]
    held = [line for k, (line, _shown) in enumerate(rest) if {"gate", "answer"} <= set(_table_at(rest, k) or ())]
    if not held and (held := [line for line, cells in _lines_that_count(rest, gate) if _names_gate(cells, gate)]):
        held = _not_rendered(held, render() if render else "")  # the render takes a second, and hardly a file needs it
    if len(names) > 1 or held:
        raise EmptySlot(f"the Recovery file has a second place with rows for a gate, beside the section `{_SECTION}`: `{_flat(held[0] if held else lines[names[1]][0])}`. Write each answer of the "
                        f"user as a row of the tables in this section, in the order of the answers, and take the id {gate} out of the other place, or the whole table or line. A row that only notes the wait "
                        f"holds `GATE_PENDING: {gate}` and no other word")
    return [] if start is None else lines[start + 1:end]


def _lines_that_count(lines, gate):
    """(the line, its cells) for each line outside of the section that can speak of a gate. A line without a cell of its own is one cell.

    A line in a table, and one that begins with a bar or holds one, is a row. A heading, a quote, an item of a list and a text count too, when the id has a digit. Free is only what a normal run writes in its own words:
    an item or a text in the sections `_FREE`, where the run copies the words of its runners, and the line with the date, which says what changed. Each section is free once, from its heading to the first line
    that breaks it, also behind a subheading. The date is free once, below the title."""
    found, in_table, is_word = [], False, not re.search(r"[0-9]", gate)
    kinds, closed, is_open = _breaks(lines), set(), False
    ends = [kind in ("head", "rule") for kind in kinds]
    title = next((k for k, is_end in enumerate(ends) if is_end), len(lines))
    front = next((k for k in range(title + 1, len(lines)) if ends[k]), len(lines))
    date = next((k for k in range(front) if lines[k][1].startswith("**Last Updated:**")), None)
    for k, (line, shown) in enumerate(lines):
        heading = _HEADING_RE.match(shown.lstrip(" "))
        if ends[k]:
            name = section_name(shown.replace(_HIDDEN, "").strip().lstrip("#")) if shown.startswith("## ") else ""
            is_open = name in _FREE - closed
            closed.add(name)
        in_table = bool(shown.strip()) and not heading and (in_table or _table_at(lines, k) is not None)
        cells = split_row_cells(shown)
        is_free = not ends[k] and not heading and (is_open and not shown.lstrip().startswith(">") or k == date)
        if in_table or len(cells) > 1 or shown.lstrip().startswith("|"):
            found.append((line, cells))
        elif not is_word and not is_free:
            found.append((line, [_LEAD_RE.sub("", shown)]))
    return found


def _names_gate(cells, gate):
    """Whether a row or a line names the gate. The one that the run handler logs in front of the question does not count, and it holds no other word.

    The form of the id decides. One with a digit is named in each spelling. One without a digit, such as `approaches`, is a plain word of a log too, so only a cell that equals it names the gate."""
    if not any(_is_like(cell, gate) if re.search(r"[0-9]", gate) else _flat(cell.strip(" `*")).lower() == gate.lower() for cell in cells):
        return False
    waits = {f"GATE_PENDING: {word}" for word in (gate, f"user-gate-{gate}")}
    words = [_flat(cell.strip(" `*")) for cell in cells]
    return not ({"GATE_PENDING", *waits} & set(words) and all(word in {"GATE_PENDING", gate, f"user-gate-{gate}", *waits} or _DATE_RE.fullmatch(word) or not re.search(r"[^\W\d_]", word) for word in words))


@lru_cache(maxsize=4)
def _render_of(rendered):
    """How often each line stands in the rendered file outside of the section of the gate."""
    rendered = _seen(rendered)
    start, end = _section_of_the_gate(rendered)
    return Counter(line.rstrip() for line, _shown in (rendered if start is None else (*rendered[:start], *rendered[end:])))


def _not_rendered(held, rendered):
    """The lines of `held` that the build did not write. Each line of the render covers one equal line, and nothing else tells them apart."""
    left, found = _render_of(rendered).copy(), []
    for line in held:
        if left[line.rstrip()]:
            left[line.rstrip()] -= 1
        else:
            found.append(line)
    return found


def _rendered(call):
    """The Recovery file of the session as the build writes it today, or "" when the fields give no plan. Then each row counts as written by somebody."""
    from config_loader import find_config_upward
    from plan_fields_command import render_plan
    from scaffold_plan import DEFAULT_TEMPLATES, SPEC_VALUE_ERRORS, load_name_caps
    job = call.job  # `open_task` read its spec, and it opens no session with two folders, so no old copy gets in
    if "rendered" in vars(call):
        return call.rendered
    call.rendered = ""
    try:
        caps, _note = load_name_caps(find_config_upward(job.root, stop_at=job.root))
        skeleton, *_more = render_plan(copy.deepcopy(job.env.typed_plan), job.folder.parent.parent, {}, templates=DEFAULT_TEMPLATES, project_root=job.root, config=call.config, caps=caps)
    except (OSError, *SPEC_VALUE_ERRORS):
        return ""
    call.rendered = next((text for rel, text in skeleton.items() if rel.endswith(f"/{call.recovery.name}")), "")
    return call.rendered


def _stops(line, why):
    return EmptySlot(f"the section `{_SECTION}` of the Recovery file holds the line `{_flat(line)}`, {why}")


def gate_rows(text, gate, others=(), render=None):
    """The gate rows and the question rows of a gate. The module docstring says what stops the prompt."""
    lines, k, found = _own_section(_seen(text), gate, render), 0, {"status": [], "question": []}
    while k < len(lines):
        line, shown = lines[k]
        if (header := _table_at(lines, k)) is None:
            if shown.strip() and not _PAIR_RE.fullmatch(line) and not _RULE_RE.fullmatch(shown) and _flat(line) not in _fixed_texts():
                raise _stops(line, "which belongs to no table and is no text of the template, so nobody can say what it means for the gate. A row needs the header and its separator line above it, "
                                   "without a gap. Ask the user about any other text, write the answer as a new row, and take the line out of this section")
            k += 1
            continue
        kind = next((kind for kind in _COLUMNS if kind in header), None)
        if kind is None or not {"gate", "answer"} <= set(header) or len(set(header)) < len(header):
            raise _stops(line, "which is the header of no table of the template. Write each answer below a header of the template, and take this table out of the section")
        k += 2
        while k < len(lines) and lines[k][1].strip() and not _PAIR_RE.fullmatch(lines[k][0]) and not _RULE_RE.fullmatch(lines[k][1]):
            if row := _row(*lines[k], header, kind, gate, others):
                before = [old["date"] for old in found[kind] if kind == "status" or _flat(old["question"]).lower() == _flat(row["question"]).lower()]
                if row["date"] and any(old > row["date"] for old in before):
                    raise _stops(lines[k][0], f"which stands below a row of the gate {gate} with a later date, so nobody can say which answer is the last one. Put the rows in the order of the answers")
                found[kind].append(row)
            k += 1
    return found["status"], found["question"]


def _row(line, shown, header, kind, gate, others):
    """One row as a dict by column, with its date as `date`, or None for a row of another gate and for the example row of the template."""
    cells = split_row_cells(shown)  # a line without a pipe behind a row is a row too
    if _HIDDEN in shown or len(cells) != len(header):
        raise _stops(line, f"which belongs to no table as it stands: a row has {len(header)} cells here, and no comment and no line break. Correct the row, and leave no answer out")
    row = dict(zip(header, cells, strict=True))
    name = _flat(row["gate"].strip(" `*"))
    if all(_SLOT_RE.fullmatch(cell) or (kind == "status" and (key, cell) in (("status", "OPEN"), ("approved caps", "-"))) for key, cell in row.items()):
        return None  # nobody filled the example row of the template
    if name != gate and name not in others:
        raise _stops(line, f"whose cell Gate is no gate of this session. The gates are {', '.join(sorted({gate, *others}))}. Write the id of its gate alone in the cell Gate. The example "
                           "row of the template counts for nothing only while each cell keeps its slot, so take any other example row out")
    if more := next((f"{key}: {cell}" for key, cell in row.items() if key not in _COLUMNS[kind] and cell not in ("", "-")), ""):
        raise _stops(line, f"with the words `{more}` in a column that the template does not have. Ask the user what they mean for the gate {name}, and write the answer into the cell Answer")
    if name != gate:
        return None
    key = "date asked" if kind == "status" else "date"
    date = row.get(key, "").strip(" `*")
    if date not in ("", "-") and not _DATE_RE.fullmatch(date) and not _SLOT_RE.fullmatch(date):
        raise _stops(line, f"whose cell for the date holds `{date}`. Write a date such as `2030-01-15` alone, and ask the user about any other word")
    return {**row, "date": date[:10] if _DATE_RE.fullmatch(date) else ""}


# ---------------------------------------------------------------- the steps behind a gate

def _values(call, task, own):
    """A function that gives (a text with the values of the plan and of the Recovery file, what it still waits for). In front of the first value the text keeps the words of the plan."""
    from render_tables import _told
    from scaffold_plan import _cited, _has, _is_text
    up, plan = {**call.job.up, "task": task}, call.job.env.typed_plan

    def resolved(text, what):
        held, waits = [], []

        def value(match):
            kind, _colon, key = match[1].partition(":")
            key = key.strip()
            row = _cited(f"{kind}:{key}", up, task) or {}
            if not row or row.get("kind") == "words" or _has(row, "unverified"):
                return match[0]
            if kind == "claim" and not _has(row, "on_drift") and (row.get("value") not in (None, "", []) or not _has(row, "command")):
                return match[0]  # its value, or its statement
            given, is_recorded = fact_value(call, key, row) if kind == "fact" else (claim_value(call, task, key)[0], True)
            if given is not None and not is_recorded:  # the typed value
                return _CITED_RE.sub(value, row["value"]) if row.get("kind") == "text" and isinstance(row["value"], str) else match[0]
            try:
                known = _written(given, call, f"the {kind} {key}, which {what} of {own} cites. A user can approve only a target that is known")
            except EmptySlot as exc:
                waits.append(str(exc))
                return match[0]
            waits.extend(["pending"] if known == PENDING else [])
            held.append(known)
            return f"\ue000{len(held) - 1}\ue001"  # a value is no template

        if not _is_text(text):
            return "", ""
        shown = _told(_CITED_RE.sub(value, text), plan, f"{own}, {what}", call.job.root, task)
        for k, known in enumerate(held):
            shown = shown.replace(f"\ue000{k}\ue001", known)
        return shown, next(iter(waits), "")
    return resolved


def _typed_size(out):
    """An output as its author typed it: the mark `typed_growth` of the build gives back what the build replaced, and the limit goes. A size without the mark is a typed one."""
    row = {key: value for key, value in out.items() if key not in ("limit", "typed_growth")}
    if isinstance(typed := out.get("typed_growth"), dict):
        row = {**{key: value for key, value in row.items() if key not in ("adds_bytes", "size_from")}, **typed}
    return row


def _without_sizes(text, outputs, typed):
    """The task file without the computed sizes of its outputs: each one goes where the file shows exactly the text that the fields give."""
    from render_rows import output_text

    def shown(out):
        return output_text({"path": "", "action": "-", "adds_bytes": out.get("adds_bytes"), "size_from": out.get("size_from")})[6:-1]

    lines = text.split("\n")
    for out, row in zip(outputs, typed, strict=True):
        limit = out.get("limit") if isinstance(out.get("limit"), dict) and not out.get("cap") else {}
        figures = [(shown(out), shown(row), "**Output:**")] if isinstance(out.get("typed_growth"), dict) else []
        if limit.get("unit") == "bytes":
            more = limit.get("room")
            figures += [(f"--max-bytes {limit.get('size') if more is None else f'{more:+d}'} ", "--max-bytes computed ", "> python -B "),
                        (f"limit: {limit.get('size')} bytes;" if more is None else f"limit: <= the Before value {'-' if more < 0 else '+'} {abs(more)} bytes;", "limit: computed;", "> # size ")]
        for old, new, front in figures:
            at = next((k for k, line in enumerate(lines) if line.startswith(front) and old in line), None)
            if at is not None:
                lines[at] = lines[at].replace(old, new, 1)
    return "\n".join(lines)


def _without_samples(criteria):
    """The criteria without the samples that the build takes from a file for its own lint. No file shows them."""
    return [{**criterion, "checks": [{key: value for key, value in check.items() if key not in ("passes_on", "literal_from")} for check in criterion["checks"]]}
            if isinstance(criterion.get("checks"), list) and all(isinstance(check, dict) for check in criterion["checks"]) else criterion for criterion in criteria]


def _runner_text(call, task, sizes):
    """What the runner of a task gets, as one text: its file on the disk, its fields, the facts that they cite, and its recorded values. The module docstring names what stays out."""
    from plan_fields_command import _figure_rows, mask_figures
    from plan_writeback import pair_names
    from read_limits import ALLOW_LARGE_MIN_CLI, read_routes_advice
    from render_tables import _told
    from render_window import ADDEND_WORDS, WORK_WORDS
    from scaffold_plan import COST_KEYS, _rows
    own = task_call(call, task)
    if not own.job.file.is_file():
        return ""  # the file of another task, which has no prompt without it
    text = _BOX_RE.sub(r"\1[ ]", own.job.file.read_text(encoding="utf-8-sig"))
    for effect in _rows(task, "effects"):  # the entry compares the costs by themselves, and a line with other costs than the fields stays as it is
        costs = [(word, _told(effect.get(key), call.job.env.typed_plan, f"{own.job.task_id}, `{key}`", call.job.root, task)) for word, key in zip(_COST_WORDS, COST_KEYS, strict=True)]
        shown = " ".join(", ".join(f"{word} {cost}" for word, cost in costs if cost).split())
        text = re.sub(rf"(?m)^(\*\*Effect:\*\* step {re.escape(str(effect.get('step')))}, .*?; ){re.escape(shown)}(?=;|$)", r"\1", text, count=1)
    typed = [_typed_size(out) for out in _rows(task, "outputs")]
    text = _without_sizes(text, _rows(task, "outputs"), typed)
    lines, masked = text.split("\n"), mask_figures(text, sizes)
    for k, line in enumerate(lines):  # a word beside a figure is no figure
        if line.startswith("**Measured:**"):
            masked[k] = _FOOTER_RE.sub(r"\1\2", line)
        elif line.startswith("**Context subtotal:**"):  # a large file adds a further addend, so the words of the build go too
            masked[k] = re.sub(r"[^\w]+", " ", re.sub("|".join(map(re.escape, (*ADDEND_WORDS.values(), *ADDEND_WORDS, *WORK_WORDS.values(), "rules", "output", " x "))), " ", _FIGURE_RE.sub("", line)))
    advice = {read_routes_advice(""), read_routes_advice(ALLOW_LARGE_MIN_CLI)}
    made = {str(out.get("path")) for out in _rows(task, "outputs") if out.get("action") == "create"}
    checks = {f"check {check.get('id')}" for criterion in _rows(task, "criteria") for check in _rows(criterion, "checks")}
    gone = set()  # the row of a file that the task itself creates stands there only when the file does
    for k, pair, header, cells in _figure_rows(lines, pair_names(lines)):
        row = dict(zip(header, cells, strict=True))
        if any(not _FIGURE_RE.fullmatch(row[name]) for name in ("kib", "~tokens") if row.get(name) not in (None, "", "-")) or (
                "\u26a0" in row.get("purpose", "") and not (any(one in row["purpose"] for one in advice) and len(_MARKS_RE.findall(row["purpose"])) == row["purpose"].count("\u26a0"))):
            masked[k] = lines[k]
        elif pair == "reads" and row.get("role", "").removesuffix(f" {PLAN_TIME_FLAG}") == "CREATE" and (path := _CODE_PATH_RE.match(row.get("file", ""))) and path[1] in made and set(row.get("purpose", "").split("; ")) <= checks:
            gone.add(k)
    masked = [line for k, line in enumerate(masked) if k not in gone]
    fields = {**{key: value for key, value in task.items() if key != "answers"}, "outputs": typed, "criteria": _without_samples(_rows(task, "criteria")), "effects": [{key: value for key, value in effect.items() if key not in COST_KEYS} for effect in _rows(task, "effects")]}
    try:
        values = _census(SimpleNamespace(**{**vars(own), "dry_run": True}))
    except EmptySlot as exc:
        values = str(exc)
    return json.dumps([masked, fields, _cited_facts(own), values], ensure_ascii=False, sort_keys=True)


def _steps(call, name):
    """[Step] of each effect of the session that waits for a gate."""
    from plan_fields_command import size_forms
    from render_rows import printed_ids
    from scaffold_plan import _cost_unit, _costs_none, _numbered_id, _rows
    env, found, sizes = call.job.env, [], None
    for task in _rows(env.typed_session, "tasks"):
        up, text, earlier = {**call.job.up, "task": task}, None, []
        own = printed_ids(_numbered_id(up, task), env.typed_plan)
        resolved = _values(call, task, own)
        for effect in _rows(task, "effects"):
            if str(effect.get("approval") or "").strip() != name:
                continue
            target, waits = resolved(effect.get("target"), f"the target of step {effect.get('step')}")
            shown = _flat(f"step {effect.get('step')}, {effect.get('kind')}, {target}")
            if not waits and _OPEN_SLOT_RE.search(shown):
                waits = f"nobody knows the target of step {effect.get('step')} of {own}, which reads `{shown}`. A user can approve only a target that is known. Record its value first"
            launch, total = (_cost(effect.get(key)) for key in ("cost_per_launch", "cost_total"))
            if _is_paid(effect):
                units = [_cost_unit(effect.get(key)) for key in ("cost_per_launch", "cost_total")]
                if None in units or _key(units[0]) != _key(units[1]) or _costs_none(effect):
                    raise EmptySlot(f"{own}, {shown}: `cost_per_launch` and `cost_total` give no two costs in one unit, such as `3 USD`, so nobody can approve them. Type both")
            sizes = size_forms(env.typed_plan, call.job.root) if sizes is None else sizes
            text = text or _runner_text(call, task, sizes)
            earlier.append(shown)
            word = hashlib.sha256(json.dumps([shown, earlier.count(shown), text], ensure_ascii=False).encode("utf-8", "surrogatepass")).hexdigest()[:6]
            found.append(Step(task is call.job.typed, _plain(f"{own} {shown}"), word, shown, launch, total, _plain(units[1]) if _is_paid(effect) else None, waits))
    return found


def _entries(steps):
    """What the cell Approved Caps holds for these steps."""
    return "; ".join(f"{step.label} [check {step.word}]: {_shown(step)}" for step in steps)


def _cost(text):
    from scaffold_plan import _cost_unit
    return Decimal(text.split()[0]) if _cost_unit(text) else None


def _is_paid(effect):
    from scaffold_plan import COST_KEYS
    return effect.get("kind") in ("paid", "live") or any(_cost(effect.get(key)) is not None for key in COST_KEYS)


def _shown(step):
    return f"{step.launch:f} {step.unit} per launch, {step.total:f} {step.unit} in total" if step.unit else "no cost"


def _unread(words, cell, to_write):
    return EmptySlot(f"{cell} holds the words `{words}`, and an approval is only what this script can read whole. Ask the user whether the task may start now, and under which caps. "
                     f"Write the answer in this form, with no other word: `{to_write}`")


def _check_caps(call, steps, rows, caps, name):
    """Raises unless the approved caps of the gate row and of the answers hold the typed costs of each step behind the gate."""
    cell, units = f"the cell Approved Caps of the gate {name} in the Recovery file", {step.unit for step in steps if step.unit}
    text = rows[-1].get("approved caps", "")
    again = f"It names what the user saw at the gate. When the user approved exactly these steps, targets and costs, write `{_entries(steps)}`. Else ask the user again"
    found, more, unread = ({}, {}, "") if text in ("", "-") else read_approved(text, [step.label for step in steps], units)
    if steps and text in ("", "-"):
        raise EmptySlot(f"{cell} is empty. {again}")
    if unread:
        raise EmptySlot(f"{cell} holds the words `{unread}`, which name no step behind the gate as the plan has it today, or no cost that a script can read. "
                        f"{again if steps else 'Nothing with a cost waits for this gate, so the cell reads `-`. Ask the user what the words mean'}")
    for step in (step for step in steps if step.own):
        if (step.label, step.word) not in found:
            word = next((word for label, word in found if label == step.label), None)
            if word is None:
                raise EmptySlot(f"{cell} does not name `{step.label}`, so the user did not approve it. {again}")
            why = f"names `{step.label}` with the word `{word}`, and the task changed since this approval" if word else f"names `{step.label}` without its word `[check ...]`, so nobody can say what the user approved"
            raise EmptySlot(f"{cell} {why}. The word covers the whole task file {call.job.file.name}, the fields of the task and its recorded values. Show the user this file, and ask again. When the "
                            f"user approves exactly these steps, targets and costs, write `{_entries(steps)}`")
        costs = found[step.label, step.word]
        if step.unit and (costs is None or costs[2] != _key(step.unit) or step.launch > costs[0] or step.total > costs[1]):
            raise EmptySlot(f"{cell} allows less than the typed cost of `{step.label}`, which is {_shown(step)}. Type the lower cost in the plan, or ask the user again")
        if step.unit and (low := min((given["launch", _key(step.unit)] for given in (more, *caps) if ("launch", _key(step.unit)) in given), default=step.launch)) < step.launch:
            raise EmptySlot(f"the user allows {low:f} {step.unit} per launch at the gate {name}, and the typed cost of `{step.label}` is {_shown(step)}. Type the lower cost in the plan, or ask the user "
                            "again")
    for unit in sorted(units):
        typed = sum(step.total for step in steps if step.unit and _key(step.unit) == _key(unit))
        limits = [sum(costs[1] for costs in found.values() if costs and costs[2] == _key(unit)), *(given["total", _key(unit)] for given in (more, *caps) if ("total", _key(unit)) in given)]
        if typed > min(limits):
            raise EmptySlot(f"the steps of all tasks behind the gate {name} cost up to {typed:f} {unit} in total, and the user approved {min(limits):f} {unit}. No task behind this gate starts. "
                            "Type lower costs in the plan, or ask the user again")


# ---------------------------------------------------------------- the slot

def _needs_approval(effect):
    from scaffold_plan import RUN_KINDS
    return effect.get("kind") in (*RUN_KINDS, "outside write") or _is_paid(effect)


def _is_open(text):
    return text.strip(" `*").lower() in _NO_ANSWER or re.fullmatch(r"\{[^{}]*\}", text.strip()) is not None


def _check_id(call, name):
    """Raises for a gate of an older fields copy whose id the lint refuses today."""
    from scaffold_plan import gate_id_fault
    if fault := gate_id_fault(name, {**call.job.up, "plan": call.job.env.typed_plan, "session": call.job.env.typed_session}):
        raise EmptySlot(f"the gate `{name}` has a wrong id: {fault}. Do this in the fields, run `scaffold_plan.py fields` for this session, and ask the user")


def _one_gate(call, name, gate, gates):
    """The lines of one gate."""
    from scaffold_plan import _is_text, _rows
    _check_id(call, name)
    outcomes = [row for row in _rows(gate, "outcomes") if _is_text(row.get("value"))]
    rows, asked = gate_rows(call.recovered, name, {other for other in gates if other != name}, lambda: _rendered(call))
    words = [_plain(_opening(row["value"])).lower() for row in outcomes]
    if same := next((row["value"] for row, word in zip(outcomes, words, strict=True) if row.get("allows") == "yes" and (words.count(word) > 1 or word == _POINTER or _is_open(word))), None):
        raise EmptySlot(f"the outcome `{same}` of the gate {name} reads like another outcome or like no answer, as the cell of a table can hold it. Type other words for it in the plan")
    latest = {_flat(row["question"]).lower(): row for row in asked}  # the place of the first row, the answer of the last one
    status = rows[-1].get("status", "").strip(" `*") if rows else ""
    answer = rows[-1]["answer"] if rows else ""
    is_open = _is_open(answer) or any(_is_open(row["answer"]) for row in latest.values())
    if call.dry_run and (not rows or is_open or status == "OPEN"):
        return [f"Approval {name}: pending"]
    steps, entries = _steps(call, name), ""
    if steps and not any(step.own and step.waits for step in steps) and status in ("", "OPEN", "RATIFIED"):
        entries = f". When the user approves these steps, the cell Approved Caps reads `{_entries(steps)}`"
    if status != "RATIFIED":
        raise EmptySlot(f"the Recovery file has {f'the status {status or None} for' if rows else 'no row for'} the gate {name}. The task starts only behind an answer of the user{entries}")
    if is_open:
        raise EmptySlot(f"the gate {name} has no answer of the user in the Recovery file{entries}")
    if waits := next((step.waits for step in steps if step.own and step.waits), ""):
        if call.dry_run:
            return [f"Approval {name}: pending"]
        raise EmptySlot(waits)
    units, allowed = {step.unit for step in steps if step.unit}, next((_plain(_opening(row["value"])) for row in outcomes if row.get("allows") == "yes"), "yes")
    costs = []
    for unit in dict.fromkeys(_key(step.unit) for step in steps if step.unit):
        paid = [step for step in steps if step.unit and _key(step.unit) == unit]
        costs.append(f"at most {max(step.launch for step in paid):f} {paid[0].unit} per launch and {sum(step.total for step in paid):f} {paid[0].unit} in total")
    to_write = ", ".join([allowed, *costs])
    caps, thens, lines = [], [], []

    def read(text, cell, takes_pointer=False, takes_caps=False):
        cell = f"the cell {cell} of the gate {name} in the Recovery file"
        opening, found, unread = read_answer(text, outcomes, units)
        if opening is None and takes_caps:
            found, unread = read_caps(_flat(text), units)
        if unread or (opening is None and not takes_caps) or (opening == _POINTER and not takes_pointer):
            raise _unread(unread or _flat(text), cell, to_write)
        if opening not in (None, _POINTER):
            if opening.get("allows") != "yes":
                raise EmptySlot(f"the answer of the user to the gate {name} does not allow this task")
            thens.append(_text(call, opening.get("then"), f"gate {name}: `then`"))
        caps.append(found)
        return opening

    pointed = read(answer, "Answer", takes_pointer=True) == _POINTER
    if pointed and not latest:
        raise EmptySlot(f"the gate {name} has no answer of the user in the Recovery file, because no question row stands there")
    for question, row in latest.items():
        if _is_open(question):
            raise EmptySlot(f"a question row of the gate {name} in the Recovery file holds no question, so nobody knows what the user answered. Write the question as asked")
        read(row["answer"], f"Answer of the question `{_flat(row['question'])}`")
        person = _flat(row.get("answered by", "").strip(" `*"))
        if person.lower() != _PERSON:
            raise EmptySlot(f"the cell Answered By of the question `{_flat(row['question'])}` of the gate {name} in the Recovery file holds `{person}`. When the user gave this answer, write "
                            f"`{_PERSON}` and no other word. Else ask the user")
        reason = row.get("rationale", "").strip(" `*\"'")
        if reason.lower() not in _NO_REASON:
            read(reason, f"Rationale of the question `{_flat(row['question'])}`", takes_caps=True)
        beside = f', and beside it "{_flat(reason)}"' if reason.lower() not in _NO_REASON else ""
        lines.append(f'- question "{_flat(row["question"])}": "{_flat(row["answer"])}"{beside}')
    _check_caps(call, steps, rows, caps, name)
    then = "; ".join(dict.fromkeys(filter(None, thens)))
    head = f"Approval {name}: the user answered \"{_flat(answer)}\".{f' After this answer: {then}' if then else ''}"
    own = [step for step in steps if step.own]
    lines += [f"- {step.name}: {f'at most {min(step.launch, step.total):f} {step.unit} per launch and {step.total:f} {step.unit} in total' if step.unit else 'no cost'}" for step in own]
    for unit in sorted({_key(step.unit) for step in own if step.unit}):
        paid = [step for step in own if step.unit and _key(step.unit) == unit]
        if len(paid) > 1:
            lines.append(f"- together at most {sum(step.total for step in paid):f} {max((step.unit for step in paid), key=len)}")
    return [head, *lines]


def _text(call, text, place):
    from render_tables import _told
    return _told(text, call.job.env.typed_plan, f"{call.job.task_id}, {place}", call.job.root, call.job.typed)


def approval(call):
    """The lines on each gate in front of the task and behind its effects, or "". The module docstring describes them."""
    from scaffold_plan import _numbered_id, _rows
    job, out = call.job, []
    effects = _rows(job.typed, "effects")
    if bare := next((effect for effect in effects if _needs_approval(effect) and not str(effect.get("approval") or "").strip()), None):
        raise EmptySlot(f"the {bare.get('kind')} effect of step {bare.get('step')} names no gate in `approval`, so no answer of the user covers it. Type the gate, and ask the user there")
    gates = {str(gate.get("id")).strip(): gate for gate in _rows(job.env.typed_session, "gates")}
    named = [name for name, gate in gates.items() if str(gate.get("before")).strip() in (_numbered_id(job.up, job.typed), job.task_id)]
    named += [name for effect in effects if (name := str(effect.get("approval") or "").strip())]
    for name in gates if any(map(_needs_approval, effects)) else ():  # a gate in front of an earlier task holds this one back too
        if not re.search(r"[0-9]", name):
            _check_id(call, name)
    for name in dict.fromkeys(named):
        if name not in gates:
            raise EmptySlot(f"an effect waits for the gate {name}, and the session has no gate of this name")
        out += _one_gate(call, name, gates[name], gates)
    if out and any(str(effect.get("approval") or "").strip() for effect in effects):
        out.append("Do nothing paid, live or outside the repository beyond these lines, and stop before a launch that can pass a cap.")
    return "\n".join(out)
