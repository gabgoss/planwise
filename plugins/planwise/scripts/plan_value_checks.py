#!/usr/bin/env python3
"""The checks of `plan_checks.py` on a value that a text repeats in place of its field. Each one warns and names the reference to write.

* typed-figure: a number of two or more beside a size unit or a counted noun such as files, tests or rows, that no fact, claim, `cap` or `items`
  gives. A count beside `all` that differs from a fact of that name, from the steps, criteria, checks and outputs of the task, or from the list that
  follows it is reported too. With one path beside a size, the check measures the file and prints a difference above 5 percent.
* typed-copy: the value of a fact or a claim as text, all members of a list fact, the name of a fact beside another number, and a commit id or a next
  free id that no fact and no claim gives. A plain word counts only in code marks or quotes, and a number under four digits only with its unit.
* typed-list: three or more members of a declared list with one left out or one added. The lists are those of the facts, of `items`, `keeps` and
  `untouched`, and the classes, functions or constants of the one file that the paragraph names.

Functions, also for a file that is no plan file. `texts` is a list of `Text` of `plan_texts.py`, `spec` a merged spec, and `root` the folder in which
the named files stand. Without `root` no file is read. Each one returns [(the `Text`, the message)]. `typed_figures` and `typed_lists` append to the list
`lost` why nobody could read a file that a text names.

* `typed_figures(texts, spec, *, root=None, lost=None)`, `typed_copies(texts, spec)` and `typed_lists(texts, spec, *, root=None, lost=None)`
* `enumerations(texts)`: [(the `Text`, the members)] of each list inside a sentence and of each run of list items.
* `file_bytes(path)`: (the bytes, ""), or (None, the kind of the error) for a file that exists and that nobody can read. For a file that does not exist, a
  folder and a name that the system refuses it is (None, "").

What is left out: the texts that are the home of a value (a claim, the statement of an item, `counted`), the cases, a limit such as `at most 40 rows`,
and a number behind a verb that makes the things, such as `Add 3 rows`.

What it cannot see: a count of things that `NOUNS` does not hold, the right value of a measured fact, which the copy does not hold, a list with two
or more members left out, a nested list, and whether a word that equals a value means it.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import ast
import errno
import functools
import os
import re
from pathlib import Path

from lint_verification_gates import SEVERITY_WARNING
from plan_texts import TEXT_MOMENTS, sample, told, unquoted, words

# A text of these kinds states the value first, or gives an input of a test.
HOME = frozenset({"items.statement", "items.answer", "items.default", "claims.statement", "claims.counted", "claims.unverified", "facts.counted", "cases.given", "callout", "code"})


def _nouns(text):
    return frozenset(text.split())


SIZES = {"byte": 1, "kb": 1000, "kib": 1024, "mb": 1000 ** 2, "mib": 1024 ** 2, "gb": 1000 ** 3, "gib": 1024 ** 3, "token": None, "line": None}
NOUNS = _nouns("""file folder module script test case check gate row column cell line entry record item member key field value function class method constant symbol
caller call hit match occurrence place finding error warning failure commit task session sprint step criterion output section heading paragraph table
rule lesson page link id name type option argument parameter dependency endpoint route query index view fixture sample user package byte token kb kib
mb mib gb gib""")
IRREGULAR = {"criteria": "criterion", "entries": "entry", "dependencies": "dependency", "queries": "query", "indices": "index", "indexes": "index", "matches": "match",
             "classes": "class", "processes": "process", "statuses": "status", "branches": "branch", "boxes": "box"}
PLURALS = sorted({noun if noun[-1] == "b" else f"{noun}s" for noun in NOUNS} | {plural for plural, one in IRREGULAR.items() if one in NOUNS}, key=len, reverse=True)
NUMBER_WORDS = {word: n for n, word in enumerate(("two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"), 2)}
_JOINS = "of|in|per|and|or|to|the|a|an|with|for|is|are|was|were|from|on|at|by|as|that|then|than|times|if|when|into|x"
# A sign stands between the number and its noun, or the noun itself, as in 45KB. So `sixteen rows` and `2nd files` hold no number.
FIGURE = re.compile(rf"(?<![\w.,/:#$^{{~<>=§\u2013-])(?P<n>\d{{1,3}}(?:,\d{{3}})+|\d+(?:\.\d+)?|(?:{'|'.join(NUMBER_WORDS)})\b)(?P<k>K)?(?:[ -]|(?=(?:{'|'.join(PLURALS)})(?![\w-])))(?P<noun>(?:(?!(?:{_JOINS})\b)[A-Za-z][\w/-]*\s+){{0,2}}?(?P<last>{'|'.join(PLURALS)}))(?![\w-])",
                    re.IGNORECASE)
ROUGH = re.compile(r"(?:~|\b(?:about|roughly|around|approximately|nearly|almost|circa))\s*$", re.IGNORECASE)
LIMIT_BEFORE = re.compile(r"(?:\b(?:at (?:most|least)|up to|under|below|over|above|beyond|(?:more|less|fewer|greater|larger|smaller) than|within|maximum|minimum|max|min|limit(?:ed)?(?: (?:of|to|is))?|cap(?: of| is)?|"
                          r"every|each|per|first|last|next|previous|top|budget(?: of)?|either|between(?: [\d,.]+K? and)?|only|exceeds?|another|after|reach(?:es)?)|[≤≥<>+±])\s*(?:the\s+)?$", re.IGNORECASE)
LIMIT_BEHIND = re.compile(r"\s*(?:or (?:fewer|less|more|so)\b|at (?:most|least)\b|maximum\b|minimum\b|per\b|each\b|around\b)", re.IGNORECASE)
# A number behind such a word names one thing, as in `Step 2 quotes the rows`.
NAMES_ONE = re.compile(r"\b(?:step|task|check|sprint|session|layer|phase|part|section|flag|line|row|rule|hook|item|column|option|case|criterion|criteria|version|level|stage|wave|page|table|figure|finding|number|release|no\.?)s?"
                       r"(?:\s+\d[\d.]*(?:\s*,|\s+(?:and|or|to))?)*\s*$", re.IGNORECASE)
EDITED = re.compile(r"\b(?:added|removed|changed|new|deleted|moved|edited|more)\b", re.IGNORECASE)
MAKES = re.compile(r"\b(?:add|append|create|insert|write|make|build|generate|define|draft|invent|plant|introduce)s?\s+(?:(?:the|these|exactly|another)\s+)?$", re.IGNORECASE)
PLANNED = re.compile(r"\b(?:grows?|shrinks?|reach(?:es)?|becomes?|will|would|must|should|may|can|stays?|keeps?|cut|shorten)\b", re.IGNORECASE)
WHOLE = re.compile(r"\b(?:all(?: of)?(?: the| these| those)?|every one of the|each of the)\s*$", re.IGNORECASE)
PATH = re.compile(r"(?<![\w./\\~:-])(?:~?[\w.-]*[\\/])*[\w-][\w.-]*\.[A-Za-z]\w{0,7}(?![\w/\\])")

COMMIT = re.compile(r"(?<![\w./-])(?=[0-9a-f]*\d)(?=\d*[a-f])[0-9a-f]{7,40}(?![\w/-]|\.\w)")
NEXT_ID = re.compile(r"\bnext[ -](?:free|available|open|unused)\b[^.;`\"]{0,40}[`\"]?(?<![\w-])((?:[A-Z]{1,8}-?)?\d+)(?![\w%]|\.\d)")
PARTIAL = words("such as", "for example", "for instance", "e.g.", "including", "among", "like", "except", "all but", "without", "other than", "one of", "two of", "three of", "any of", "some of", "not")

_WORD = r"\w[\w./:$-]*(?:\(\))?"
_MEMBER = rf"(?:\*\*)?(?:`[^`\n]+`|\"[^\"\n]+\"|{_WORD})(?:\*\*)?"
RUN = re.compile(rf"(?<![\w`]){_MEMBER}(?:(?:\s*,\s*(?:(?:and|or)\s+)?|\s+(?:and|or)\s+){_MEMBER})+")
_CUT = re.compile(r"\s*,\s*(?:(?:and|or)\s+)?|\s+(?:and|or)\s+")


@functools.lru_cache(maxsize=16384)
def clean_text(text):
    """`unquoted` of `plan_texts.py`, once for each sentence."""
    return unquoted(text) if re.search("[`\"'\u201c\u2018]", text) else text


# ---- what the plan gives

def _rows(obj, key):
    from scaffold_plan import _rows as rows
    return rows(obj, key) if isinstance(obj, dict) else []


@functools.lru_cache(maxsize=4096)
def _single(word):
    word = word.casefold()
    return IRREGULAR.get(word) or (word[:-1] if word.endswith("s") and not word.endswith("ss") else word)


def _parts(name):
    return [_single(word) for word in re.findall(r"[A-Za-z]+|\d+", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name))]


def _number(value):
    """The number that a value is or opens with, else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    form = re.match(r"\s*((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(?![\w.]|,\d)", str(value))
    return float(form[1].replace(",", "")) if form else None


def _spellings(value):
    """Each spelling of a value that is a number, with and without the commas between its groups. For another value the list is empty."""
    text = str(value).strip()
    if _number(value) is None or not re.fullmatch(r"[\d.,]+", text):
        return []
    whole, dot, rest = text.replace(",", "").partition(".")
    grouped = whole if whole.startswith("0") else re.sub(r"(?<=\d)(?=(?:\d{3})+\Z)", ",", whole)
    found = [text, whole + dot + rest, grouped + dot + rest]
    if dot and not rest.strip("0") and len(whole) > 3:
        found += [whole, grouped]
    return list(dict.fromkeys(found))


def _facts(spec, session):
    """[(the name to cite, the fact)] that a text of this session can cite. A text without a session sees each fact."""
    from plan_fields import SESSION_PREFIX_RE
    found = []
    for fact in _rows(spec, "facts"):
        name = str(fact.get("id") or "").strip()
        own = SESSION_PREFIX_RE.match(name)
        if not name or name == "own_ids" or name.endswith(".own_ids") or (own and session and own[1] != session):
            continue
        found.append((name[own.end():] if own and session else name, fact))
    return found


def _claims(spec, record):
    """[(the name to cite, the claim)] of the task of a text. A text of no task sees those of each task."""
    tasks = [record.task] if record.task else [task for sprint in _rows(spec, "sprints") for session in _rows(sprint, "sessions") for task in _rows(session, "tasks")]
    return [(str(claim.get("id") or f"K{k}"), claim) for task in tasks for k, claim in enumerate(_rows(task, "claims"), 1)]


def _members(fact):
    """The members of a list fact as texts, or None."""
    if fact.get("kind") == "words":
        return [re.sub(r":\s*exit \d+\s*$", "", str(row.get("value"))) for row in _rows(fact, "outcomes")]
    value = fact.get("value")
    return [str(one) for one in value if isinstance(one, (str, int, float))] if isinstance(value, list) else None


class _Given:
    """What one task gives to its texts. `_given` keeps it for the next text of the task."""

    def __init__(self, spec, record):
        self.facts, self.claims = _facts(spec, record.session), _claims(spec, record)
        self.parts = [(name, fact, set(_parts(name))) for name, fact in self.facts]
        self.nouns = set().union(*(parts for _name, _fact, parts in self.parts))
        task = record.task or {}
        values = [row.get("value") for _name, row in (*self.facts, *self.claims)]
        values += [number for out in _rows(task, "outputs") for number in re.findall(r"\d[\d,]*", str(out.get("cap") or ""))]
        self.numbers = {number for number in map(_number, values) if number is not None}
        self.numbers |= {float(len(members)) for _name, fact in self.facts if (members := _members(fact)) is not None}
        self.numbers |= {float(len(row["items"])) for row in _rows(task, "criteria") if isinstance(row.get("items"), list)}
        homes = [row.get("statement") for row in (*_rows(spec, "items"), *(claim for _name, claim in self.claims))]
        self.numbers |= {float(number.replace(",", "")) for text in homes if isinstance(text, str) for number in re.findall(r"(?<![\w.,-])\d[\d,]*(?![\w])", text) if number.strip(",")}
        self.counts = {}
        if record.task:
            criteria = _rows(task, "criteria")
            self.counts = {"step": ("steps", len(_rows(task, "steps"))), "criterion": ("criteria", len(criteria)), "output": ("outputs", len(_rows(task, "outputs"))),
                           "check": ("checks", sum(len(_rows(row, "checks")) for row in criteria))}
        sessions = [session for sprint in _rows(spec, "sprints") for session in _rows(sprint, "sessions")]
        if sessions:
            self.counts.update(session=("sessions", len(sessions)), task=("tasks", sum(len(_rows(session, "tasks")) for session in sessions)))

    def named(self, noun):
        """(the name, the fact, whether each word of the name stands in the noun) of the fact that counts these things, or None."""
        spelled = [_single(word) for word in re.split(r"[\s/_-]+", noun)]
        if self.nouns.isdisjoint(spelled):
            return None
        best = None
        for name, fact, parts in self.parts:
            whole = bool(parts) and parts <= set(spelled)
            if whole or spelled[-1] in parts:
                if whole:
                    return name, fact, True
                best = best or (name, fact, False)
        return best


def _given(spec, record, held):
    key = record.session, id(record.task)
    if key not in held:
        held[key] = _Given(spec, record)
    return held[key]


_ABSENT = {errno.ENOENT, errno.ENOTDIR, errno.EINVAL, errno.ENAMETOOLONG, errno.ELOOP}


def file_bytes(path):
    try:
        return Path(path).read_bytes(), ""
    except ValueError:  # a name with a sign that no path holds
        return None, ""
    except OSError as exc:
        return None, "" if exc.errno in _ABSENT or os.path.isdir(path) else type(exc).__name__


def _found(text, root, lost):
    """[(the path as typed, its bytes)] for each file that a text names and that stands below `root` or the home folder."""
    found = []
    for name in dict.fromkeys(name[0].replace("\\", "/").removeprefix("./") for name in PATH.finditer(text)) if root else ():
        data, why = file_bytes(Path(root) / os.path.expanduser(name))
        if why and lost is not None:
            lost.append(f"{name}, which a text names, cannot be read: {why}")
        if data is not None:
            found.append((name, data))
    return found


# ---- typed-figure

def _measured(noun, number, record, root, lost):
    """(what a file has, the reference) when the sentence names one path and a size, else None."""
    paths = {name[0] for name in PATH.finditer(record.text)}
    if noun not in SIZES or len(paths) != 1 or PLANNED.search(clean_text(record.text)):
        return None
    found = _found(record.text, root, lost)
    if not found:
        return None
    name, data = found[0]
    if noun == "token":
        return "", f"{{size:{name}}}"
    size = float(data.count(b"\n") + (not data.endswith(b"\n") and bool(data)))
    if noun != "line":
        size = min((len(data) / unit for unit in {SIZES[noun], SIZES.get(noun[0] + "ib", SIZES[noun])}), key=lambda one: abs(one - number))
    far = f"{name} has {size:,.10g} {noun}s today, and " if noun in ("line", "byte") else f"{name} has {size:,.1f} {noun.upper().replace('I', 'i')} today, and "
    return far if abs(size - number) > 0.05 * number else "", f"{{lines:{name}}}" if noun == "line" else "{fact:<id>} with a fact that measures the file"


def _beside(clean, hit):
    """The number of members of the list that follows a count in its sentence, or None."""
    behind = clean[hit.end():]
    form = re.match(r"\s*(?::\s+|,?\s*\()(?P<list>[^.;:()]+?)(?:\)|\.?\s*$)", behind)
    if not form:
        return None
    text, plain = form["list"], [one.strip() for one in _CUT.split(form["list"].strip())]
    if "," not in text or not all(plain) or any(len(one.split()) > 3 for one in plain):
        return None
    if any(" " in one for one in plain) and behind.lstrip(" ,").startswith("("):
        return None  # such a bracket can hold a remark
    if any(" " in one for one in plain):  # `read and write` can be one member, so only the commas and the last word count
        plain = re.split(r"\s*,\s*(?:(?:and|or)\s+)?", text.strip())
        return len(plain) + bool(re.search(r"\s(?:and|or)\s", plain[-1])) if len(plain) > 2 else None
    return len(plain)


def _items_below(texts, k):
    """The list items that follow the paragraph of a text, or 0."""
    record, count = texts[k], 0
    if not (record.text.endswith(":") and record.whole.endswith(record.text)):
        return 0
    for other in texts[k + 1:]:
        if other.kind != "item" or (other.file, other.field) != (record.file, record.field):
            break
        count += other.whole.startswith(other.text)
    return count


def typed_figures(texts, spec, *, root=None, lost=None):
    found, held = [], {}
    for k, record in enumerate(texts):
        if record.kind in HOME or record.kind == "cases.result" or not re.search(r"\d|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve", record.text, re.IGNORECASE):
            continue
        clean, given = clean_text(record.text), _given(spec, record, held)
        for hit in FIGURE.finditer(clean):
            word = NUMBER_WORDS.get(hit["n"].casefold())
            number = float(word or hit["n"].replace(",", "")) * (1000 if hit["k"] else 1)
            before, noun = clean[:hit.start()].rstrip("*"), _single(hit["last"])
            said = " ".join(hit[0].split())
            listed = _beside(clean, hit)
            below = _items_below(texts, k)
            if number < 2 or re.match(r"0\d", hit["n"]) or NAMES_ONE.search(before) or LIMIT_BEFORE.search(before) or LIMIT_BEHIND.match(clean[hit.end():]):
                continue
            if (listed and listed != number) or number / 2 <= below < number:
                found.append((record, f"'{said}' stands beside a list of {listed or below}. Correct the count, or type the list as a fact and write {{count:members of <id>}}"))
                break
            size = None if EDITED.search(hit["noun"]) else _measured(noun, number, record, root, lost)
            if ROUGH.search(before) and not (size and size[0]):
                continue
            all_of, fact = bool(WHOLE.search(before)), given.named(hit["noun"])
            members = _members(fact[1]) if fact else None
            wrong = fact and fact[2] and members is not None and len(members) != number
            if wrong and (all_of or not word):
                found.append((record, f"'{said}' differs from the fact {fact[0]}, which lists {len(members)}. Write {{count:members of {fact[0]}}}"))
                break
            counted = given.counts.get(noun) if hit["noun"].casefold() == hit["last"].casefold() else None
            if counted and all_of and counted[1] != number:
                found.append((record, f"'{said}' differs from the plan, which holds {counted[1]}. Write {{count:{counted[0]}}}"))
                break
            if word or MAKES.search(before) or (counted and counted[1] == number) or (number in given.numbers and not (size and size[0])):
                continue
            remedy = size[1] if size else f"{{count:members of {fact[0]}}}" if members is not None else f"{{fact:{fact[0]}}}" if fact else None
            found.append((record, f"{size[0] if size else ''}no fact, claim, `cap` or `items` gives '{said}', so nobody sees when it changes. "
                          + (f"Write {remedy}" if remedy else "Type it as a fact with the command that counts it, and write {fact:<id>}")))
            break
    return found


# ---- typed-copy

def _literal(value):
    """The pattern of a value as a text, or None for a value that is no text or too short."""
    text = str(value).strip()
    if forms := _spellings(value):
        if len(text) < 4:
            return None
        return rf"(?<![\w.,/:-])(?:{'|'.join(map(re.escape, sorted(forms, key=len, reverse=True)))})(?![\w/-]|[.,:]\d)"
    if len(text) < 4 or "\n" in text:
        return None
    if re.fullmatch(r"[a-z]+", text):
        return rf"(?<=[`\"\u201c]){re.escape(text)}(?=[`\"\u201d])"
    return rf"(?<![\w./\\-]){re.escape(text)}(?![\w/\\-]|\.\w)"


def _with_unit(value, name, row):
    """The pattern of a number under four signs beside its unit: a counted noun of the name of the fact or of what it counts."""
    text = str(value).strip()
    if isinstance(value, bool) or not re.fullmatch(r"\d[\d.]{0,2}", text):
        return None
    units = {word for word in (*_parts(name), *map(_single, re.findall(r"[A-Za-z]+", str(row.get("counted") or "").partition(":")[2] or str(row.get("counted") or ""))))
             if word in NOUNS or word in ("minute", "second", "hour", "day", "percent")}
    spelled = {form for unit in units for form in (unit, f"{unit}s", *(plural for plural, one in IRREGULAR.items() if one == unit))}
    return rf"(?<![\w.,/:-]){re.escape(text)}[ -](?:{'|'.join(sorted(spelled, key=len, reverse=True))})(?![\w-])" if spelled else None


def _other_value(name, value):
    """The pattern of the name of a number beside another number."""
    if _number(value) is None or not re.fullmatch(r"[\d.,]+", str(value).strip()):
        return None
    parts = [re.escape(part) for part in re.split(r"[_.\s-]+", name) if part]
    joint, sign = r"[_\s-]", r"\s*(?:is|are|was|equals|=|:)\s*"
    if len(parts) > 1:
        sign = r"\s*(?:is|are|was|equals|=|:|of|at)?\s*"
    return rf"(?<![\w-])`?{joint.join(parts)}`?{sign}`?(\d[\d,]*(?:\.\d+)?)(?![\w-]|[.,]\d)"


def _patterns(spec, record):
    """[(the name to cite, the object, its value, the words of which a hit holds one, the patterns of the value, of the value with its unit, of the name beside a number)]."""
    found = []
    for kind, rows in (("fact", _facts(spec, record.session)), ("claim", _claims(spec, record))):
        for name, row in rows:
            value = row.get("value")
            if isinstance(value, (str, int, float)) and not isinstance(value, bool):
                forms = [form and re.compile(form, re.IGNORECASE if k else 0) for k, form in enumerate((_literal(value), _with_unit(value, name, row), _other_value(name, value)))]
                if any(forms):
                    # What each text with a hit holds, so most texts need no pattern.
                    first = set(_spellings(value)) or {str(value).strip().casefold()}
                    first.add(next(iter(re.split(r"[_.\s-]+", name.casefold().strip("_. -"))), "") if forms[2] else next(iter(first)))
                    found.append((f"{{{kind}:{name}}}", row, str(value).strip(), first, *forms))
    return found


def _known_ids(spec):
    """The values of all facts and claims as one text, in which a commit id or a free id stands."""
    rows = [*_rows(spec, "facts"), *(claim for sprint in _rows(spec, "sprints") for session in _rows(sprint, "sessions") for task in _rows(session, "tasks") for claim in _rows(task, "claims"))]
    return "\n".join(str(row.get(key)) for row in rows for key in ("value", "matches", "statement") if row.get(key) is not None)


def typed_copies(texts, spec):
    found, held, ids = [], {}, _known_ids(spec)
    for record in texts:
        if record.kind in HOME:
            continue
        key = record.session, id(record.task)
        if key not in held:
            held[key] = _patterns(spec, record), [(name, members) for name, fact in _facts(spec, record.session) if len(members := _members(fact) or []) > 2]
        said, text, lower = [], record.text, record.text.casefold()
        for cite, row, value, first, literal, unit, other in held[key][0]:
            if row is record.row or not any(word in lower for word in first):
                continue
            if hit := next((hit for form in (literal, unit) if form and (hit := form.search(text))), None):
                said.append(f"'{hit[0]}' repeats a value. Write {cite}")
            elif other and (hit := other.search(text)) and _number(hit[1]) != _number(value):
                said.append(f"'{hit[0].strip('`')}' differs from {cite}, which is {value}. Write {cite}")
        said += [f"the sentence repeats each member of a list. Write {{fact:{name}}}" for name, members in held[key][1] if all(any(_stands(form, text) for form in _spellings(member) or [member]) for member in members)]
        said += [f"no fact and no claim gives the commit {hit[0]}, so nobody sees when it is no longer right. Type it as a fact and write {{fact:<id>}}"
                 for hit in COMMIT.finditer(text) if hit[0] not in ids]
        if (hit := NEXT_ID.search(text)) and not re.search(rf"(?<![\w-]){re.escape(hit[1])}(?![\w-])", ids):
            said.append(f"no fact and no claim gives {hit[1]} as the next free id, and another writer can take it. Type a fact with the command that prints it, and write {{fact:<id>}}")
        if said:
            found.append((record, ". ".join(dict.fromkeys(said))))
    return found


# ---- typed-list

def _stands(member, text):
    return bool(re.search(rf"(?<![\w-]){re.escape(member)}(?![\w-])", text))


def _bare(member):
    return member.strip().strip("*").strip("`\"").removesuffix("()").rstrip(".,;:").strip()


def enumerations(texts):
    found, group, at = [], [], None

    def flushed():
        if len(group) > 2:
            found.append((group[0][0], [member for _record, member in group]))
        group.clear()

    for record in texts:
        if record.kind in ("callout", "code"):
            continue
        if record.kind == "item" and record.whole.startswith(record.text):
            if at != (record.file, record.field):
                flushed()
            at = record.file, record.field
            lead = re.match(r"(?:\*\*)?`([^`]+)`", record.text)
            member = lead[1] if lead else re.split(r":|\s[-\u2013\u2014]\s|,|\(", record.text)[0]
            group.append((record, _bare(member)))
        elif record.kind != "item":
            flushed()
        if "," in record.text:
            found += [(record, [_bare(member) for member in members]) for run in RUN.finditer(record.text) if len(members := _CUT.split(run[0])) > 2]
    flushed()
    return found


def _declared(spec, record):
    """[(what declares the list, its members, the reference to write or "")]."""
    lists = [(f"the fact {name}", members, f"{{fact:{name}}}") for name, fact in _facts(spec, record.session) if (members := _members(fact))]
    task = record.task or {}
    lists += [(f"`items` of the criterion {row.get('id') or k}", row["items"], "") for k, row in enumerate(_rows(task, "criteria"), 1) if isinstance(row.get("items"), list)]
    lists += [(f"`keeps` of the change {k}", [str(one).split(" -> ")[0] for one in row["keeps"]], "") for k, row in enumerate(_rows(task, "changes"), 1) if isinstance(row.get("keeps"), list)]
    lists.append(("`untouched`", [row.get("path") for row in _rows(task, "untouched")], ""))
    return [(what, list(dict.fromkeys(_bare(str(member)) for member in members if isinstance(member, (str, int)))), cite) for what, members, cite in lists]


def _kinds(data, name):
    """The top names of a file by kind: [(the kind, the names)]."""
    from plan_definitions import names_of
    try:
        names = names_of(data.decode("utf-8-sig"), name)
    except (UnicodeDecodeError, ValueError, SyntaxError, RecursionError):
        return []
    kinds = {}
    nodes = {node.name: type(node) for node in names.tree.body if hasattr(node, "name")} if isinstance(names.tree, ast.Module) else {}
    for top in names.tops:
        if top in nodes:
            kind = "classes" if nodes[top] is ast.ClassDef else "functions"
        else:
            kind = "constants" if top.isupper() else "classes" if top[:1].isupper() else "functions"
        mark = "test " if top.startswith(("Test", "test_")) else "private " if top.startswith("_") else ""
        kinds.setdefault(mark + kind, []).append(top)
    return list(kinds.items())


def _from_file(record, members, root, held, lost):
    """The list of the one file that the paragraph names, when it defines three or more of the members."""
    if not root or not PATH.search(record.whole):
        return []
    files = _found(record.whole, root, lost)
    if len(files) != 1:
        return []
    name, data = files[0]
    if name not in held:
        held[name] = _kinds(data, name)
    return [(f"the {kind} of {name}", tops, "") for kind, tops in held[name] if len(set(tops) & set(members)) > 2]


def typed_lists(texts, spec, *, root=None, lost=None):
    found, declared, files = [], {}, {}
    for record, members in enumerations(texts):
        if record.kind in HOME or PARTIAL.search(clean_text(record.text)):
            continue
        key = record.session, id(record.task)
        if key not in declared:
            declared[key] = _declared(spec, record)
        # The members of a run of list items stand in several paragraphs, and the first one names the file.
        around = "\n".join((record.whole, *members))
        for what, own, cite in (*declared[key], *_from_file(record, members, root, files, lost)):
            hits = [member for member in own if member in members]
            if len(hits) < 3:
                continue
            absent = [member for member in own if member not in members and not _stands(member, around)]
            # A plain word in front of another one may open the next clause, as in `lint, types and then stop`.
            added = [member for member in members if member and member not in own and not re.search(rf"(?<![\w`\"-]){re.escape(member)}\s+\w", record.text)]
            if len(absent) > 1 or len(added) > 1 or not (absent or added):
                continue
            said = " and ".join(filter(None, (f"leaves out {absent[0]}" if absent else "", f"adds {added[0]}" if added else "")))
            found.append((record, f"the list {said}, compared with {what}, which holds {len(own)}. " + (
                f"Write {cite}" if cite else "Name each member, or say in the sentence why one is left out")))
            break
    return found


# ---- the list

def _entry(find, **more):
    def run(plan):
        lost = []
        for record, message in find(plan.texts, plan.spec, **({"root": plan.root, "lost": lost} if more.get("root") else {})):
            yield told(plan, record, message)
        for why in lost:
            plan.incomplete(why)
    return run


def _step(text, **more):
    return sample({"steps": [{"text": text}]}, **more)


_GATES = {"id": "gates", "kind": "set", "value": ["lint", "types", "unit", "docs"], "from": "assumption"}
_LIMIT = {"id": "row_limit", "kind": "value", "value": 4000, "from": "assumption"}

CHECKS = tuple({"id": name, "versions": (2,), "moments": TEXT_MOMENTS, "severity": SEVERITY_WARNING, "run": run, "bad": bad, "good": good} for name, run, bad, good in (
    ("typed-figure", _entry(typed_figures, root=True), _step("Run all 3 gates.", facts=[_GATES]), _step("Run all {count:members of gates} gates.", facts=[_GATES])),
    ("typed-copy", _entry(typed_copies), _step("Stop the import at 4000 rows.", facts=[_LIMIT]), _step("Stop the import at {fact:row_limit} rows.", facts=[_LIMIT])),
    ("typed-list", _entry(typed_lists, root=True), _step("Run lint, types and docs.", facts=[_GATES]), _step("Run {fact:gates}.", facts=[_GATES])),
))
