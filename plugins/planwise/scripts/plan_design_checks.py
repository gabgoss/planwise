#!/usr/bin/env python3
"""The check `design-agree` of `plan_checks.py`: a design file that says something else than the plan. It warns of six differences.

1. A number of sprints, sessions or tasks. A number of a named sprint or session is compared with that part.
2. The id of a session or a task beside an item, a backlog id or a test that another task covers, an id that the plan does not hold, and a label
   that is the title of another id.
3. A signature, a name or a command that a fact or a change writes in another way, and a named value beside another number.
4. A list of a fact with another member, or in another order where the design states an order: numbered entries, or a word such as `then`.
5. Two values for one thing in one design file.
6. A folder, a commit or a next free id that differs from the outputs or the facts, and a sentence about the writer of a file that the fields deny.

The readers are `typed_figures`, `typed_copies` and `typed_lists`, `undefined_ids`, and `typed_owner_in`. From their messages only a difference
counts, because a design may repeat a value that is right.

Functions for the other checks on a plan:

* `design_texts(plan, code=False)`: the `Text` records of each design file, without the sections about its history. A file that cannot be read leaves the running check undone.
* `logged(text)`: the numbers of the lines in a section such as `## Change Log`, with its subsections. `## Order history` is about a feature, and is none.
* `sizes(plan, gone=())`: {sprint number: {session number: number of tasks}}, with the sessions of version 1. `gone` holds plan files that count no more.
* `counts(text)`: a `Count` for each number of sprints, sessions or tasks in a sentence. `whole` says that the sentence speaks of the whole plan.
* `is_past(text, start, end)`: the words around a name say that it is an old one.

What it cannot see: a design in a table whose cells hold a bare session number, a text for a decision in other words, two values that stand in
one sentence or under two names, and a small number such as `two tasks` in a sentence that does not name the plan. It edits no file.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import os
import posixpath
import re
from collections import namedtuple
from pathlib import Path

from lint_verification_gates import SEVERITY_WARNING
from plan_texts import (
    TEXT_MOMENTS,
    code_of,
    sample,
    texts_of,
    told,
    unmarked,
    words,
)

Count = namedtuple("Count", "number noun said whole start")

# A heading that is a change log as a whole, also with a number in front and a remark in round brackets or a date behind.
_LOG = r"(?:change[ -]?logs?|(?:(?:revision|version|change|document|design|plan|file|edit)[ -])?history|history of (?:changes|revisions|versions|(?:the|this) (?:document|design|plan|file))|(?:document )?revisions?|(?:revision|change) (?:records?|table)|(?:earlier|previous|older) versions?)"
HISTORY = re.compile(rf"(?:(?:(?:appendix|annex|part|section)\s+)?\u00a7?\s*(?:\d+|[a-z]|[ivx]+)(?:\.\d+)*[.):]?\s+(?:[-\u2013\u2014:]\s*)?)?(?:the )?{_LOG}(?:\s*(?:,|&|/|\band\b)\s*{_LOG})*\s*(?:\([^()]*\))?(?:[,:]?\s*\d{{4}}-\d\d-\d\d)?\s*:?", re.IGNORECASE)
NUMBERS = {word: n for n, word in enumerate(("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"), 1)}
_N = rf"\d{{1,4}}|{'|'.join(NUMBERS)}"
COUNT = re.compile(rf"(?<![\w.,/:#$%-])(?P<n>{_N})[ -](?:(?:work|build|delegated|separate|planned) )?(?P<noun>sprint|session|task)(?P<many>s?)(?![\w-])", re.IGNORECASE)
LABEL = re.compile(r"(?:^|\||\btotal|\bnumber of)[*`\s]*(?P<noun>sprint|session|task)s\b[*`]*\s*[:=|][*`\s]*(?P<n>\d{1,4})(?=\s*(?:[.|*,;(]|$))", re.IGNORECASE)
# The sizes in such a sentence are those of another plan, or factors.
OTHER_PLAN = re.compile(r"fixtures?\b|\b(?:samples?|examples?|another|real|abbreviation|shape)\b|\u00d7|^\|", re.IGNORECASE)
PART_BEFORE = re.compile(r"\b(?:from|had|was|were|other|remaining|these|those|first|last|next|previous|final|newest|latest|oldest|recent|only|more|another|extra|than|of (?:its|their)|its|their|to|into another|same|any|both|step)\s+$", re.IGNORECASE)
PART_BEHIND = re.compile(r"\s*(?:later|earlier|before|after|ahead|ago|at (?:a|the same) time|in parallel|at once|open|per|each|that|which|or (?:more|fewer|less))\b", re.IGNORECASE)
WHOLE = re.compile(r"\b(?:the|this|our|whole|entire|total|a|[\w-]+-(?:sprint|session|task))\s+(?:plan|design|work|project|effort)\b|\bin (?:all|total)\b|\baltogether\b|\boverall\b|\btotal\b", re.IGNORECASE)
PLAN_CLAIM = re.compile(r"\b(?:has|have|holds?|needs?|takes?|spans?|contains?|consists? of|covers?|split into|divided into|made of|comes? to|in (?:all|total)|total|altogether|overall)\b", re.IGNORECASE)

PAST_BEFORE = re.compile(r"\b(?:formerly|previously|once|old(?: (?:task|id|name|file|session))?|(?:renamed|moved|changed|split|merged) from|replaces|instead of|dropped|removed|was called|used to be|no longer)\W*$", re.IGNORECASE)
PAST_BEHIND = re.compile(r"\W*(?:became|becomes|has become|no longer|(?:is|was|got|has been) (?:now |since )?(?:renamed|merged|dropped|removed|split|replaced|moved|called|gone))\b", re.IGNORECASE)

SPRINT_NUMBER = re.compile(r"\bsprint[ -]?(\d+)\b", re.IGNORECASE)
SESSIONS = re.compile(r"(?:\bsprint[ -]?(?P<sprint>\d+)(?:'s)?[,:]?\s+)?\bsessions?[ -]?(?P<list>\d{1,2}(?:(?:\s*(?:,|-|\u2013|/)\s*(?:and\s+)?|\s+(?:and|or|to)\s+)\d{1,2})*)(?![\w-]|\.\w)", re.IGNORECASE)
PLACE_ID = re.compile(r"(?<![\w-])(?:(?P<abbrev>[A-Z][A-Z0-9]*(?:-META)?)-)?S(?P<sprint>\d{2,})-(?P<session>\d{2,})(?:-(?P<task>\d{2,}))?(?![\w]|-\d)")
NOT_BESIDE = re.compile(r"\b(?:after|before|until|since|behind|unlike|not|from|than|for|by the end of|once)\s+(?:the\s+)?(?:tasks?\s+)?(?:sprint \d+,?\s+)?[`(]*$", re.IGNORECASE)
NEAR = 100  # the most signs between an id and the item, backlog id or test beside it
NEGATED = words("not", "no longer", "never", "without", "neither", "nor", "instead of", "rather than", "cannot")
TEST_NAME = re.compile(r"(?<![\w./-])(?:[\w.-]+/)*(test_\w+(?:\.\w+)?|Test[A-Z]\w+|\w+(?:_test|\.test|\.spec)\.\w+)(?![\w-])")

CALL = re.compile(r"(?<![\w.])([A-Za-z_][\w.]*)\(([^()`]*)\)")
TODAY = words("today", "now", "currently", "old", "former", "formerly", "previous", "was", "had", "used to", "before", "earlier", "no longer", "so far", "until now", "instead of")
RENAMING = re.compile(r"\b(?:renam\w+|becomes?|is called|new name)\b", re.IGNORECASE)
IN_ORDER = re.compile(r"\border(?:ed)?\b|\bthen\b|\bsequence\b|\bone after (?:the other|another)\b|\s->\s", re.IGNORECASE)
UNORDERED = re.compile(r"\b(?:any|no(?: fixed| particular)?) order\b", re.IGNORECASE)

_VALUE = r"(?P<value>`[^`\n]+`|\d[\d,]*(?:\.\d+)?(?:\s?(?:%|[A-Za-z]+))?)"
NAMED_VALUE = re.compile(rf"(?<![\w.-])`?(?P<name>[A-Za-z][A-Za-z0-9]*(?:[_-][A-Za-z0-9]+)*_[A-Za-z0-9]+)`?\s*(?:=|:|\bis\b|\bof\b|\bat\b|\bto\b)\s*{_VALUE}")
SAID_VALUE = re.compile(rf"^(?:[Tt]he|[Oo]ur) (?P<name>[a-z][\w-]*(?: [a-z][\w-]*){{0,2}}) (?:is|equals) (?:set to )?{_VALUE}[.;,]?(?P<rest>.*)$", re.DOTALL)
CONDITION = words("for", "when", "if", "in", "on", "during", "under", "unless", "with", "today", "now", "currently", "old", "new", "was", "had", "example", "e.g.", "test", "tests", "option", "alternative", "or",
                  "instead", "raise", "lower", "at first", "later", "until", "after", "before", "about", "at most", "at least", "between", "per")
UNITS = {"seconds": "s", "second": "s", "sec": "s", "minutes": "min", "minute": "min", "hours": "h", "hour": "h", "percent": "%"}
COMMON_FILES = re.compile(r"(?:readme|index|__init__|main|conftest|makefile|package|config|settings|setup|changelog|license)(?:\.\w+)?", re.IGNORECASE)


# ---- the design files

def logged(text):
    found, level = set(), 0
    lines = text.replace("\r\n", "\n").split("\n")
    fenced = code_of(lines)
    for k, line in enumerate(lines):
        heading = re.match(r"(#{1,6})[ \t]+(.*)", line) if k not in fenced else None
        if heading and (not level or len(heading[1]) <= level):
            words_of = re.sub(r"<!--.*?-->|[*_`]|[ \t]#+[ \t]*$", "", heading[2]).strip()
            level = len(heading[1]) if HISTORY.fullmatch(words_of) else 0
        if level:
            found.add(k + 1)
    return found


def design_texts(plan, code=False):
    texts, lost = plan._once(f"design texts {code}", lambda: _read_designs(plan, code))
    for why in lost:  # each check that asks, and not the first one only
        plan.incomplete(why)
    return texts


def _read_designs(plan, code):
    from scaffold_plan import _is_text
    design, seen = plan.spec.get("design") if isinstance(plan.spec, dict) else None, set()
    texts, lost = [], []
    for entry in design if isinstance(design, list) else [design]:
        if not _is_text(entry) or re.match(r"\s*none\b", entry, re.IGNORECASE):
            continue
        name = posixpath.normpath(re.split(r"\s*#", entry.strip().strip("`"), maxsplit=1)[0].strip().replace("\\", "/"))
        path = Path(os.path.abspath(plan.root / os.path.expanduser(name)))
        name = path.relative_to(plan.root).as_posix() if path.is_relative_to(plan.root) else path.as_posix()
        if name in seen:
            continue
        seen.add(name)
        try:
            text = path.read_bytes().decode("utf-8-sig").replace("\r\n", "\n")
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            lost.append(f"{name}, a file of `design`, cannot be read, so nobody compared it with the plan: {type(exc).__name__}")
            continue
        old = logged(text)
        texts += [record for record in texts_of(name, text, code=code) if record.line not in old]
    return texts, lost


def is_past(text, start, end):
    return bool(PAST_BEFORE.search(text[:start]) or PAST_BEHIND.match(text[end:]))


# ---- 1. a number of sprints, sessions or tasks

def sizes(plan, gone=()):
    from plan_checks import SESSION_FILE_RE, TASK_FILE_RE
    from scaffold_plan import _rows
    found = {}
    for session in plan.sessions:
        if session.copy not in gone:
            sprint, number = map(int, session.id[1:].split("-"))
            found.setdefault(sprint, {})[number] = len(_rows(session.data, "tasks"))
    old = {}
    for name in plan.tree.names:
        place = SESSION_FILE_RE.fullmatch(name)
        if place and name not in gone and f"S{int(place[2]):02d}-{int(place[3]):02d}" in plan.old:
            tasks = old.setdefault((int(place[2]), int(place[3])), set())
            if task := TASK_FILE_RE.fullmatch(place[4]):
                tasks.add(int(task[1]))
    for (sprint, number), tasks in old.items():
        found.setdefault(sprint, {})[number] = len(tasks)
    return found


def counts(text):
    from plan_value_checks import (
        LIMIT_BEFORE,
        LIMIT_BEHIND,
        NAMES_ONE,
        ROUGH,
        clean_text,
    )
    clean, found = clean_text(text), []
    for hit in COUNT.finditer(clean):
        before, behind, written = clean[:hit.start()], clean[hit.end():], hit["n"].casefold()
        if LIMIT_BEFORE.search(before) or NAMES_ONE.search(before) or ROUGH.search(before) or PART_BEFORE.search(before) or LIMIT_BEHIND.match(behind) or PART_BEHIND.match(behind):
            continue
        adjective = re.match(r"\w+-", hit[0]) is not None
        if not hit["many"] and written not in ("1", "one") and not adjective:
            continue  # `twelve task files`
        if adjective and not (re.match(r"[ ,]*(?:plan|design|project)\b", behind) and re.search(r"(?:^|\bis )an? $", before, re.IGNORECASE)):
            continue  # `a fixture for a 9-session plan`
        clause = re.split(r"[;:]\s|, (?:and|but|while|where) ", before)[-1] + hit[0] + re.split(r"[;:]\s|, (?:and|but|while|where) ", behind)[0]
        near = OTHER_PLAN.search(clean) or re.match(r"\s*(?:of|in) (?:the|this|our) (?:plan|design|work)\b", behind)  # `three tasks of the plan write` counts a part
        whole = bool(WHOLE.search(clause) and not near and (PLAN_CLAIM.search(clause) or re.match(r"-\w+ (?:plan|design|project)\b", hit[0][len(hit["n"]):] + behind)))
        found.append(Count(NUMBERS.get(written) or int(written), hit["noun"].casefold(), hit[0], whole, hit.start()))
    # A label is judged behind the rule for two nouns, because a table row holds many of them.
    found += [Count(int(hit["n"]), hit["noun"].casefold(), " ".join(hit[0].split()), True, hit.start()) for hit in LABEL.finditer(clean)]
    if len({count.noun for count in found}) > 1 and not OTHER_PLAN.search(clean):  # `3 sessions and 12 tasks` speaks of a plan
        found = [count._replace(whole=True) for count in found]
    return found


def _plural(number, noun):
    return f"{number} {noun}{'' if number == 1 else 's'}"


def _numbers(record, held):
    totals = {"sprint": len(held), "session": sum(map(len, held.values())), "task": sum(sum(rows.values()) for rows in held.values())}
    parts = {"sprint": set(), "session": {len(rows) for rows in held.values()}, "task": {n for rows in held.values() for n in (*rows.values(), sum(rows.values()))}}
    for count in counts(record.text):
        named = {int(number) for number in SPRINT_NUMBER.findall(record.text)} if count.noun != "sprint" else set()
        sessions = [hit for hit in SESSIONS.finditer(record.text)] if count.noun == "task" else []
        if is_past(record.text, count.start, count.start + len(count.said)) or count.number == totals[count.noun] or sessions or PLACE_ID.search(record.text) and not count.whole:
            continue
        beside = re.search(r"\bsprint[ -]?\d+\b[^.;,(]{0,25}$", record.text[:count.start], re.IGNORECASE)
        if len(named) == 1 and beside and (rows := held.get(next(iter(named)))):
            own = len(rows) if count.noun == "session" else sum(rows.values())
            if count.number != own and (count.noun == "session" or count.number not in rows.values()):
                yield f"'{count.said}' differs from the plan, in which sprint {next(iter(named))} has {_plural(own, count.noun)}"
        elif not named and (count.whole or (count.noun == "session" and count.number > 2 and count.number not in parts["session"] and re.match(r"\W*$", record.text[:count.start]))):
            yield f"'{count.said}' differs from the plan: the plan has {_plural(totals[count.noun], count.noun)}"


# ---- 2. an id beside the work of another task

class _Work:
    """Which task covers an item, a backlog id or a test, and which texts each task holds."""

    def __init__(self, plan):
        from plan_resolve_rules import ITEM_RE
        from scaffold_plan import _rows, _spec_strings
        self.plan, self.owners, self.texts, self.held = plan, {}, {}, sizes(plan)
        self.own = f"{plan.spec.get('abbrev')}{'-META' if plan.spec.get('meta') else ''}"
        self.item_re = ITEM_RE
        items = _rows(plan.spec, "items")
        for _where, up, task in plan.tasks:
            name, place = plan.task_id(up), tuple(map(int, plan.session_of(up)[1:].split("-")))
            strings = list(_spec_strings(task, skip=None))
            self.texts[name] = place, "\n".join(strings)
            covered = {one.strip() for key in ("steps", "criteria") for row in _rows(task, key) for one in _spec_strings(row.get("covers"))}
            for item in items:
                acts = [one.split(" step ")[0].strip() for one in _spec_strings(item.get("tasks"))]
                if item.get("id") in covered or name in acts:
                    source = item["source"] if isinstance(item.get("source"), dict) else {}
                    for subject in (str(item.get("id")), *(self.normal(one) for one in ITEM_RE.findall(self._base(source)))):
                        self._add(subject, name)
            made = [text for out in _rows(task, "outputs") for text in (out.get("path"), *(row.get("name") for row in _rows(out, "holds")))]
            made += [text for change in _rows(task, "changes") for text in (change.get("new") if change.get("kind") in ("add", "move", "copy") else None, *(case.get("test") for case in _rows(change, "cases")))]
            for subject in {hit for text in made if isinstance(text, str) for hit in TEST_NAME.findall(text.replace("\\", "/"))}:
                self._add(subject, name)

    @staticmethod
    def normal(name):
        """One spelling of a backlog id, whatever zeros it opens with."""
        letters, _dash, number = name.partition("-")
        return f"{letters}-{int(number)}"

    @staticmethod
    def _base(source):
        """The end of the path of a source, with its ending and the title behind the number cut off."""
        path = str(source.get("path") or "").replace("\\", "/")
        named = re.match(r"(?:BB|BLI)-\d+", posixpath.basename(path))
        return named[0] if named else str(source.get("part") or "") if re.search("backlog", path, re.IGNORECASE) else ""

    def _add(self, subject, name):
        if name not in self.owners.setdefault(subject, []):
            self.owners[subject].append(name)

    def places(self, text):
        """[(the text of an id, {(sprint, session, task or None)}, whether the sentence only orders the work by it, its place)]."""
        found = []
        for hit in PLACE_ID.finditer(text):
            if hit["abbrev"] in (None, self.own):
                spot = int(hit["sprint"]), int(hit["session"]), int(hit["task"]) if hit["task"] else None
                found.append((hit[0], {spot}, bool(NOT_BESIDE.search(text[:hit.start()])) or is_past(text, *hit.span()), hit.span()))
        for hit in SESSIONS.finditer(text):
            numbers = {int(number) for number in re.findall(r"\d+", hit["list"])}
            for first, last in re.findall(r"(\d+)\s*(?:-|\u2013|to)\s*(\d+)", hit["list"]):
                numbers.update(range(int(first), min(int(last), int(first) + 99) + 1))
            sprints = [int(hit["sprint"])] if hit["sprint"] else [int(number) for number in SPRINT_NUMBER.findall(text)] or list(self.held)
            found.append((hit[0], {(sprint, number, None) for sprint in sprints for number in numbers}, bool(NOT_BESIDE.search(text[:hit.start()])) or is_past(text, *hit.span()), hit.span()))
        return found

    def has(self, spot):
        sprint, session, task = spot
        rows = self.held.get(sprint, {})
        return session in rows and (task is None or not self._tasks(sprint, session) or task in self._tasks(sprint, session))

    def _tasks(self, sprint, session):
        return {int(name.rsplit("-", 1)[1]) for name, (place, _text) in self.texts.items() if place == (sprint, session) and name.rsplit("-", 1)[1].isdigit()}

    def holds(self, spot, subject):
        """A task of this place names the subject, or nobody can read it."""
        sprint, session, task = spot
        tasks = [(name, text) for name, (place, text) in self.texts.items() if place == (sprint, session) and (task is None or name.endswith(f"-{task:02d}"))]
        known = {subject, *([hit for _name, text in tasks for hit in self.item_re.findall(text) if self.normal(hit) == subject])}
        return not tasks or any(name in self.owners[subject] or any(re.search(rf"(?<![\w-]){re.escape(one)}(?![\w-])", text) for one in known) for name, text in tasks)


def _placed(record, work):
    text = record.text
    places = work.places(text)
    if not places:
        return
    unknown = next((name for name, spots, _late, span in places if not any(map(work.has, spots)) and not is_past(text, *span)), None)
    if unknown:
        yield f"the plan does not hold {unknown}"
        return
    beside = [(name, span) for name, _spots, late, span in places if not late]
    if not beside or NEGATED.search(unmarked(text)):
        return
    subjects = {name: hit.start() for name in work.owners if (hit := re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-]|\.\w)", text))}
    for hit in work.item_re.finditer(text):
        if (name := work.normal(hit[0])) in work.owners:
            subjects.setdefault(name, hit.start())
    for subject, at in subjects.items():
        name = next((name for name, (start, end) in beside if -NEAR < at - end and start - at < NEAR and at - end < NEAR), None)
        if name and not any(work.holds(spot, subject) for _name, spots, _late, _span in places for spot in spots if work.has(spot)):
            yield f"the design gives {subject} to {name}, and the plan gives it to {', '.join(work.owners[subject])}"


# ---- 3. a signature, a name or a command

def _flat(text):
    return re.sub(r"\s+", "", text).rstrip(":;")


def _spelled(plan):
    """({name of a function: its signatures}, [(old name, new name)], [(id, command)]) that the facts and the changes give."""
    from plan_fields import _plain
    from scaffold_plan import _is_text, _rows
    calls, renames = {}, []
    texts = [str(fact.get("value")) for fact in _rows(plan.spec, "facts") if fact.get("kind") == "name"]
    for _where, up, task in plan.tasks:
        for change in _rows(task, "changes"):
            if _is_text(change.get("new")):
                new = _plain(change["new"], up).strip().strip("`")
                if change.get("kind") in ("add", "change signature", "design"):
                    texts += [new] if change["kind"] == "change signature" else re.findall(r"^\s*(?:async )?def [^\n]+", new, re.MULTILINE)
                elif change.get("kind") == "rename" and _is_text(change.get("old")):
                    old = _plain(change["old"], up).strip().strip("`")
                    if re.fullmatch(r"[\w.-]+", old) and re.fullmatch(r"[\w.-]+", new):
                        renames.append((old, new))
    for text in texts:
        if hit := CALL.search(text):
            calls.setdefault(hit[1].rpartition(".")[2], []).append(hit[0])
    return calls, renames, [(str(fact.get("id")), fact["command"]) for fact in _rows(plan.spec, "facts") if _is_text(fact.get("command")) and "{" not in fact["command"]]


def _named(record, spelled):
    from plan_name_checks import SPAN
    calls, renames, commands = spelled
    spans = [span[1] for span in SPAN.finditer(record.text)]
    if TODAY.search(unmarked(record.text)):
        return
    for span in spans:
        for hit in CALL.finditer(span):
            own = calls.get(hit[1].rpartition(".")[2], ())
            if own and hit[2].strip() and not any(_flat(hit[0]).endswith(_flat(one)) or _flat(one).endswith(_flat(hit[0])) for one in own):
                yield f"`{hit[0]}` differs from the plan, which writes `{own[0]}`"
                break
    for old, new in renames:
        if RENAMING.search(record.text) and _stands(old, record.text) and not _stands(new, record.text):
            yield f"the plan renames {old} to {new}"
    for name, command in commands:
        if len(name) > 3 and _stands(name, record.text) and not any(" ".join(span.split()) == " ".join(command.split()) for span in spans):
            other = next((span for span in spans if " " in span.strip() and span.split()[0] == command.split()[0]), None)
            if other:
                yield f"`{other}` differs from the command of the fact {name}, which is `{command}`"


def _stands(name, text):
    return bool(re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", text))


# ---- 4. a list

def _orders(texts, spec, lines_of):
    """The lists that hold the members of a list fact in another order, where the design states one."""
    from plan_value_checks import _facts, _members, enumerations
    lists = [(name, [str(one) for one in members]) for name, fact in _facts(spec, "") if len(members := _members(fact) or []) > 2 and fact.get("kind") != "words"]
    for record, members in enumerations(texts) if lists else ():
        for name, own in lists:
            if members != own and sorted(members) == sorted(own) and not UNORDERED.search(record.text) and (
                    re.match(r"\s*\d+[.)]\s", lines_of(record)) if record.kind == "item" and "," not in record.text else IN_ORDER.search(unmarked(record.text))):
                yield record, f"the order differs from the fact {name}, which is {', '.join(own)}"
                break


# ---- 5. two values for one thing

def _values(record):
    """[(the thing, its value in one spelling, the value as written)] of a sentence or a table row."""
    from markdown_parser import split_row_cells
    if record.kind == "row":
        cells = [cell.strip().strip("`*") for cell in split_row_cells(record.text)]
        form = re.fullmatch(_VALUE, cells[1]) if len(cells) == 2 and re.fullmatch(r"\w+_\w+", cells[0]) else None
        return [(cells[0].casefold(), _one(cells[1]), cells[1])] if form else []
    if re.search(r"\u2192|->", record.text) or CONDITION.search(re.sub(r"\b(?:is|equals) (?:set )?to\b", "", unmarked(record.text))):
        return []
    found = [(hit["name"].casefold(), _one(hit["value"]), hit["value"]) for hit in NAMED_VALUE.finditer(record.text)]
    if (hit := SAID_VALUE.match(record.text)) and not hit["rest"].strip():
        found.append((hit["name"].casefold(), _one(hit["value"]), hit["value"]))
    return found


def _one(value):
    """(the number, its unit), or the text of a value."""
    text = value.strip().strip("`").strip()
    number = re.fullmatch(r"(\d[\d,]*(?:\.\d+)?)\s?(%|[A-Za-z]*)", text)
    return (float(number[1].replace(",", "")), UNITS.get(number[2].casefold(), number[2].casefold())) if number else text


def _doubles(texts):
    first = {}
    for record in texts:
        for thing, value, written in _values(record):
            before = first.setdefault((record.file, thing), (record, value, written))
            # Two units may give one length, so only one unit is compared.
            if before[0] is not record and type(value) is type(before[1]) and value != before[1] and (isinstance(value, str) or value[1] == before[1][1] or not (value[1] and before[1][1])):
                yield before[0], f"the design gives {thing} two values: {before[2].strip('`')} here, and {written.strip('`')} in line {record.line}"


# ---- 6. a folder, a commit or a next free id

def _folders(plan):
    """{the last part of a path: its paths} of the outputs, and each path that a task names."""
    from plan_edges import paths_of
    from scaffold_plan import _file_key, _is_text, _rows
    written, named = {}, set()
    for _where, up, task in plan.tasks:
        for out in _rows(task, "outputs"):
            for path in paths_of(out["path"], up) if _is_text(out.get("path")) else ():
                written.setdefault(posixpath.basename(path.replace("\\", "/").rstrip("/")), {})[_file_key(path, up)] = None
            if _is_text(out.get("moved_from")):
                named.add(_file_key(out["moved_from"], up))
        named |= {_file_key(path, up) for step in _rows(task, "steps") for read in _rows(step, "reads") if _is_text(read.get("path")) for path in paths_of(read["path"], up)}
    return written, named


def _moved(plan, record, folders):
    from plan_path_checks import masked
    written, named = folders
    for path in dict.fromkeys(masked(record.text)[1]):
        path = path.replace("\\", "/")
        base, key = posixpath.basename(path), posixpath.normpath(path)
        own = written.get(base)
        if not own or "/" not in key or COMMON_FILES.fullmatch(base) or key in named or any(one == key or one.endswith(f"/{key}") for one in own) or path.startswith(("/", "~", "..")) or ":" in path:
            continue
        if not (plan.root / key).exists() and not is_past(record.text, record.text.find(base), record.text.find(base) + len(base)):
            yield f"`{path}` differs from the outputs, which hold {', '.join(f'`{one}`' for one in own)}"


def _known(plan):
    """(the commits, the ids with a number) that the facts and claims hold."""
    from plan_texts import Text
    from plan_value_checks import _claims, _facts
    whole = Text("", 1, "", "", "", "", "", None, None)
    values = [str(row.get("value")).strip() for _name, row in (*_facts(plan.spec, ""), *_claims(plan.spec, whole)) if isinstance(row.get("value"), (str, int))]
    return [value for value in values if re.fullmatch(r"(?=.*\d)[0-9a-f]{7,40}", value) and re.search("[a-f]", value)], [value for value in values if re.fullmatch(r"[A-Z]{1,8}-?\d+", value)]


def _from_copies(message, commits, ids):
    """The differences in a message of `typed_copies`."""
    for said, cite, value in re.findall(r"'([^']*)' differs from \{\w+:([^}]+)\}, which is (.+?)\. Write \{", message):
        yield f"'{said}' differs from {cite}, which is {value}"
    for commit in re.findall(r"no fact and no claim gives the commit ([0-9a-f]+)", message):
        if commits and not any(one.startswith(commit) or commit.startswith(one) for one in commits):
            yield f"the commit {commit} differs from the facts, which give {', '.join(dict.fromkeys(commits))}"
    for free in re.findall(r"no fact and no claim gives (\S+) as the next free id", message):
        same = [one for one in ids if one.rstrip("0123456789") == free.rstrip("0123456789")]
        if same:
            yield f"the next free id {free} differs from the facts, which give {', '.join(dict.fromkeys(same))}"


# ---- the check

def _differences(plan, texts):
    """[(the `Text`, what differs)] in the order of the six differences."""
    from plan_name_checks import undefined_ids
    from plan_path_checks import typed_owner_in
    from plan_value_checks import typed_copies, typed_figures, typed_lists
    held, work, spelled, folders, (commits, ids), files = sizes(plan), _Work(plan), _spelled(plan), _folders(plan), _known(plan), {}

    def line_of(record):
        if record.file not in files:
            files[record.file] = Path(plan.root / record.file).read_bytes().decode("utf-8-sig").replace("\r\n", "\n").split("\n")
        return files[record.file][record.line - 1]

    for record in texts:
        for said in (*_numbers(record, held), *_placed(record, work), *_named(record, spelled), *_moved(plan, record, folders)):
            yield record, said
    for record, message in typed_figures(texts, plan.spec):
        if re.search(r"differs from the fact ", message) and not TODAY.search(record.text):
            yield record, message.split(". Write ")[0]
    for record, message in undefined_ids(texts, plan.spec):
        yield from ((record, said) for said in re.findall(r"\S+ has the title '.*?', and the text calls it '[^']*'", message))
    for record, message in typed_copies(texts, plan.spec):
        if not TODAY.search(unmarked(record.text)):
            yield from ((record, said) for said in _from_copies(message, commits, ids))
    for record, message in typed_lists(texts, plan.spec):
        yield record, message.split(". Write ")[0].split(". Name each")[0]
    yield from _orders(texts, plan.spec, line_of)
    yield from _doubles(texts)
    for record, message in typed_owner_in(plan, texts):
        yield record, message.split(". Correct the sentence")[0]


def _design_agree(plan):
    texts, seen = design_texts(plan), set()
    if not texts or not plan.tasks:
        return
    found = sorted(_differences(plan, texts), key=lambda row: texts.index(row[0]))
    for record, said in found:
        if (record.file, record.line, said) not in seen:
            seen.add((record.file, record.line, said))
            yield told(plan, record, f"{said}. Correct the design when the plan is right, or dismiss the hit with a reason that names the item in place of the sentence")


# ---- the list

_SESSION = sample({"steps": [{"text": "Write the test."}], "outputs": [{"path": "tests/test_rows.py", "action": "create"}]}, design=["docs/design.md"])
CHECKS = ({"id": "design-agree", "versions": (2,), "moments": TEXT_MOMENTS, "severity": SEVERITY_WARNING, "run": _design_agree,
           "bad": {**_SESSION, "files": {"docs/design.md": "# Rows\n\nThe plan has three sessions.\n"}},
           "good": {**_SESSION, "files": {"docs/design.md": "# Rows\n\nThe plan has one session. Session 01 writes `tests/test_rows.py`.\n"}}},)
