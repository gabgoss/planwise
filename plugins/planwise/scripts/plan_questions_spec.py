"""The questions about the spec of a plan: its sources and its risk. `plan_questions.py` holds the whole list."""

from __future__ import annotations

import json
import re
import sys
from bisect import bisect_left
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode = True

from file_checks import has_ending
from markdown_parser import split_row_cells
from plan_question_types import (
    FILE_NAME,
    REASON,
    WORD_ENDS,
    WORD_STARTS,
    Design,
    Hit,
    Part,
    Question,
    Subject,
    TaskAt,
    all_tasks,
    answers_to,
    blank,
    design_files,
    exact_text,
    full_path,
    hit_of,
    is_new,
    is_text,
    known_task,
    lacking,
    needs_reason,
    new_tasks,
    one_word,
    parse_design,
    part_of,
    plain,
    read_lines,
    rows_of,
    sample,
    section_of,
    text_of,
    texts_of,
    titles_of,
    within,
    without_answers,
    words_of,
)

# A code output whose design part or present text holds one of these words may destroy data.
DESTRUCTIVE_WORDS = ("delete", "remove", "unlink", "overwrite", "truncate", "prune", "purge", "drop", "migrate", "rm", "mv")
# A quote that holds one of these words says more than a statement without it.
LIMITING_WORDS = ("may", "must", "only", "unless", "unverified", "never", "not", "except")
BRANCH_WORDS = ("if", "unless", "when", "otherwise", "fallback")
STATE_WORDS = ("until", "while", "after", "hold")
NUMBER_WORDS = {word: str(n) for n, word in enumerate(
    ("two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"), 2)}


# --- Reading a source ---

def _unit(text: str) -> tuple[str, str, str]:
    """(file, heading, quoted words) of a text such as `docs/guide.md ## Rows` or `docs/guide.md "one row"`."""
    from scaffold_plan import UNIT_RE

    form = UNIT_RE.fullmatch(text.strip())
    return (form["path"], form["heading"] or "", form["words"] or "") if form else ("", "", "")


def _units(text: str, kind: str) -> dict[str, str]:
    """The requirement items of a text by their words, and each id in the first column of a table that no item holds."""
    from release_review import requirement_items

    units = {words: item for item in requirement_items(kind, text) if (words := words_of(item))}
    body = False
    for line, _fenced in read_lines(text):
        cells = split_row_cells(line) if "|" in line else []
        name = plain(cells[0]) if cells else ""
        body = bool(cells) and (body or all(re.fullmatch(r":?-+:?", cell) for cell in cells))
        if body and re.fullmatch(r"[A-Za-z][\w.-]*\d[\w.-]*", name) and not any(within(words_of(name), unit) for unit in units):
            units[words_of(name)] = name
    return units


def _quote(item: dict) -> tuple[str, str]:
    """(file, quoted words) of the source of an item. The words are empty when the source names a heading or the whole file."""
    source = item.get("source") if isinstance(item.get("source"), dict) else {}
    path, part = text_of(source, "path"), part_of(source)
    return path, "" if part.lstrip().startswith("#") else part.strip().removeprefix('"').removesuffix('"')


_WORD = re.compile(r"[^\W_]+")
# The quote signs that may stand around the name of a design part.
_QUOTES = "\"'\u201c\u201d\u2018\u2019"


def _heading_marks(text: str, strict: bool) -> list[tuple[int, int]]:
    """The place of each run of `#` that opens a heading in a text from a source, so that of `C#` is none.

    It stands at the start, behind a blank or a backtick, or directly behind the path of a file. With `strict` a blank follows it, except
    behind a path.
    """
    files = {name.end() for name in FILE_NAME.finditer(text)}
    return [mark.span() for mark in re.finditer(r"#+", text) if mark.start() in files
            or (not mark.start() or re.match(r"[\s`]", text[mark.start() - 1])) and (not strict or re.match(r"\s", text[mark.end():mark.end() + 1]))]


def _named_part(text: str, names: list[str], marks: list[tuple[int, int]]) -> tuple[str, str]:
    """(the words in front of it, the name) of the part that a text names, as a whole or behind one of the marks.

    `names` holds the headings that may be meant. The name is empty when the text names none of them. A text that starts with a `#`
    names a part only when this `#` is a mark.
    """
    known: dict[str, str] = {}
    for name in names:
        known.setdefault(words_of(name), name)
    sizes = {len(_WORD.findall(name)) for name in known.values()} - {0}
    starts, tried = [word.start() for word in _WORD.finditer(text)], set()
    for start, end in [*([] if text.lstrip(" `").startswith("#") else [(0, 0)]), *marks]:
        size = len(starts) - bisect_left(starts, end)
        if size not in sizes or size in tried:
            continue
        tried.add(size)  # two marks in front of the same words name the same part
        if name := known.get(words_of(text[end:]), ""):
            return text[:start].strip(f" `*{_QUOTES}"), name
    return "", ""


def _part_in_source(text: str, names: list[str], strict: bool) -> str:
    """The heading that the part of a source names. A text in quotes holds words of the source and names none."""
    quoted = text.lstrip(" `").startswith(('"', "\u201c"))
    return "" if quoted else _named_part(text, names, _heading_marks(text, strict))[1]


def _part_in_design(text: str, names: list[str]) -> tuple[str, str]:
    """(the words in front of it, the name) of the part in `changes[].design`. This field holds no prose, so each `#` and each quote sign may open the name."""
    return _named_part(text, names, [mark.span() for mark in re.finditer(rf"[#{_QUOTES}]+", text)])


def _statement(subject: Subject, item: dict) -> str:
    """The statement of an item. Without one the build copies the paragraph around the quoted words, so that is the text."""
    if is_text(item.get("statement")):
        return item["statement"]
    path, quote = _quote(item)
    paragraphs = re.split(r"\n\s*\n", subject.text(path) or "") if quote else []
    return next((text for text in paragraphs if within(words_of(quote), words_of(text))), quote)


# --- The questions about the sources ---

def _covered(units: dict[str, str], quote: str) -> set[str]:
    """The units that a quote cites: the one that it equals or stands in, else those that stand in the quote."""
    words = words_of(quote)
    around = [unit for unit in units if within(words, unit)]
    if words in units:
        return {words}
    return set(around if len(around) == 1 else () if around else (unit for unit in units if within(unit, words)))


def _uncovered_source(subject: Subject) -> list[Hit]:
    spec = subject.spec
    if not is_new(spec):
        return []
    qid, hits = "uncovered-source", []
    request = spec.get("requirements")
    rows = [row for sprint in rows_of(spec, "sprints") for row in rows_of(sprint, "sources") if is_text(row.get("path"))]
    sources = [(request, "request")] if is_text(request) and not re.match(r"\W*none\b", request, re.IGNORECASE) else []
    sources += [(path, "design") for path in (*design_files(spec), *(row["path"] for row in rows)) if is_text(path)]
    made = {full_path(out["path"]) for task, _ in all_tasks(spec) for out in rows_of(task.row, "outputs") if is_text(out.get("path"))}
    named = [(about, *_unit(about)) for about, _place_of, _text in answers_to(spec, qid)]
    seen = set()
    for path, kind in sources:
        if full_path(path) in seen:
            continue
        seen.add(full_path(path))
        text = subject.text(path)
        if text is None:
            if full_path(path) not in made:
                hits.append(hit_of(spec, qid, path, {"unit": f"{path}, no such file stands in the project"}, needs_reason))
            continue
        design = parse_design(text, path)[0]
        text = without_answers(text) if kind == "design" else text
        units = _units(text, kind)
        known = set(units)

        def below(heading, text=text, kind=kind, units=units):
            """The units of one section."""
            return units.keys() & _units(section_of(text, heading), kind).keys()

        for item in rows_of(spec, "items"):
            source, quote = _quote(item)
            if source and design.stands_for(source):
                for unit in _covered(units, quote or str(item.get("statement") or "")):
                    del units[unit]
        answered = set()
        for about, file, heading, words in named:
            if file and full_path(file) == full_path(path) and (left := below(heading) if heading else _covered(units, words) if words else ()):
                texts = [units[unit] for unit in units if unit in left]
                more = f" and {len(texts) - 1} more" if len(texts) > 1 else ""
                hits.append(hit_of(spec, qid, about, {"unit": f"{texts[0]}{more}"}, needs_reason))
                answered |= set(left)

        def named_by(part, text=text, units=units, known=known, below=below):
            """The units of a part: the one that it equals, those of a heading, or those of the quoted words."""
            part = part.strip()
            marked = part.lstrip(" `").startswith("#")
            if not marked and words_of(part) in known:
                return units.keys() & {words_of(part)}
            if heading := _part_in_source(part, titles_of(text), strict=True):
                return below(heading)
            return set() if marked else _covered(units, part.removeprefix('"').removesuffix('"'))

        left_to = {unit: row["left_to"] for row in rows if is_text(row.get("left_to")) and full_path(row["path"]) == full_path(path)
                   for unit in (named_by(part_of(row)) if part_of(row) else units)}
        hits += [hit_of(spec, qid, f'{path} "{text}"', {"unit": text}, needs_reason, left_to.get(unit, ""))
                 for unit, text in units.items() if unit not in answered]
    return hits


def _limits(text: str) -> list[str]:
    """The numbers and the limiting words of a text. The number of a list item and that of a name such as W1 do not count."""
    text = re.sub(r"^\s*(?:\d+[.)]|[-*+])\s+", "", text)
    found = re.findall(r"(?<![\w.-])\d+(?:[.,]\d+)*(?![\w-])|[a-z]+", text.lower())
    found = [NUMBER_WORDS.get(word, word) for word in found]
    return list(dict.fromkeys(word for word in found if word[0].isdigit() or word in LIMITING_WORDS))


def _reason_stands(subject: Subject, item: dict) -> bool:
    """True when the source holds the reason of an item, or the item calls it its own judgment."""
    reason, origin = item.get("reason"), item.get("reason_from") if is_text(item.get("reason_from")) else ""
    if not is_text(reason) or one_word(origin) == "own judgment":
        return True
    file, _heading, quoted = _unit(origin)
    path = file or _quote(item)[0]
    return not path or within(words_of(quoted or reason), words_of(subject.text(path) or ""))


def _own_conclusion(answer: str) -> list[str]:
    return [] if re.match(rf"\W*own conclusion{REASON}", answer, re.IGNORECASE) else ["`own conclusion because ...`, or a corrected item"]


def _source_says(subject: Subject) -> list[Hit]:
    hits = []
    for n, item in enumerate(rows_of(subject.spec, "items") if is_new(subject.spec) else []):
        path, quote = _quote(item)
        held = _limits(item["statement"]) if is_text(item.get("statement")) else _limits(quote)
        lacks = [word for word in _limits(quote) if word not in held]
        if lacks or not _reason_stands(subject, item):
            hits.append(hit_of(subject.spec, "source-says", f"items[{n}]", {
                "quote": quote or path, "words": ", ".join(f"`{word}`" for word in lacks) or "no number and no limiting word"}, _own_conclusion))
    return hits


def _meets(form: str, record: dict) -> bool | None:
    """Whether a run record meets a form of `expect`. None for a form that needs another value than the record holds."""
    output, exit_code = str(record.get("output") or "").strip(), str(record.get("exit"))
    if form.startswith("exit "):
        return exit_code == form.removeprefix("exit ")
    if form == "empty":
        return not output
    if text := re.fullmatch(r'(has|not) "(.+)"', form, re.DOTALL):
        return (text[2] in output) == (text[1] == "has")
    limit = re.fullmatch(r"(=|>=|<=) (-?\d+(?:\.\d+)?)", form)
    if not limit:
        return None
    if not re.fullmatch(r"-?\d+(?:\.\d+)?", output):
        return False
    value, wanted = float(output), float(limit[2])
    return value == wanted if limit[1] == "=" else value >= wanted if limit[1] == ">=" else value <= wanted


_FACT = r"\{fact:[^{}]+\}"
# What joins two facts to one subject. A remark in parentheses may stand behind the first one.
_JOINED = r"(?:[\s`]*\([^(){}]*\))?[\s`]*(?:,(?:\s*(?:and|or)\b)?|(?:and|or|plus)\b|as well as\b|&)(?:\s*also\b)?[\s`]*"
# A fact that an answer cites for another reason than its result.
_ASIDE = re.compile(rf"\bsee[\s`]*{_FACT}(?:{_JOINED}{_FACT})*|{_FACT}`?\s+is\s+(?:only|just)\b", re.IGNORECASE)


def _results(answer: str) -> list[tuple[list[str], str, tuple[int, int]]]:
    """(the facts in front of it, the form of `expect`, the place of that form) for each `holds when` of an answer. The form is empty when it is none.

    A result speaks of the joined facts of its own sentence.
    """
    from scaffold_plan import EXPECT_RE

    says = re.compile(r"\bholds when\s+")
    found, start, match = [], 0, says.search(answer)
    while match:
        behind = says.search(answer, match.end())
        # A quoted text may run over the next result, and `same as {fact:<id>}` may stand in front of one.
        form = EXPECT_RE.match(answer, match.end(), behind.start() if behind else len(answer)) or EXPECT_RE.match(answer, match.end())
        end = form.end() if form else match.end()
        front = answer[start:match.start()]
        facts, ids = list(re.finditer(_FACT, front)), []
        if facts and re.fullmatch(r"(?:\s*\([^(){}]*\))?(?:(?![.!?]\s|\n\s*\n)[^{};])*", front[facts[-1].end():]):
            ids = [facts[-1][0]]
            for one, other in pairwise(reversed(facts)):
                if not re.fullmatch(_JOINED, front[other.end():one.start()]):
                    break
                ids.append(other[0])
        found.append(([fact[6:-1] for fact in reversed(ids)], form[0] if form else "", (match.end(), end)))
        start, match = end, says.search(answer, end) if form else behind
    return found


def _open_facts(answer: str, places: list[tuple[int, int]]) -> set[str]:
    """The facts of an answer that need a result of their own. `places` holds the place of the form of each result.

    A fact in an earlier sentence than a result, behind `see`, in front of `is only`, behind another label or inside a form needs none.
    """
    said = answer
    for start, end in places:
        said = f"{said[:start]}{'x' * (end - start)}{said[end:]}"
    ends = [mark.end() for mark in re.finditer(r"(?<!e\.g)(?<!i\.e)[.!?]\s+(?=[A-Z`\"'({\[\d])|\n\s*\n", said)]
    last, found = max((start for start, _end in places), default=-1), set()
    for start, end in zip([0, *ends], [*ends, len(said)], strict=True):
        if end <= last and not any(start <= place < end for place, _end in places):
            continue
        # The text behind another label, such as `ends:`, does not speak of a result.
        parts = [re.search(r"(.*\bholds when\b)?(.*)", part, re.DOTALL).groups("") for part in said[start:end].split(";")]
        sentence = ";".join(front + re.split(r"(?<!\{)\b\w+:(?=\W)", rest, maxsplit=1)[0] for front, rest in parts)
        # With such a word directly in front of it, a result speaks of each fact of the sentence.
        shared = max((word.end() for word in re.finditer(r"\b(?:each|both|all)\s+holds when\b", sentence, re.IGNORECASE)), default=-1)
        aside = _ASIDE.sub(lambda text, shared=shared: text[0] if text.end() <= shared else " ", sentence)
        found |= set(re.findall(r"\{fact:([^{}]+)\}", aside))
    return found


def _branch_lacks(subject: Subject, item: dict, facts: list[dict], branch: bool, state: bool) -> Callable[[str], list[str]]:
    """What an answer about a condition lacks. `branch` stands for a condition and `state` for a state that lasts."""
    def lacks(answer: str) -> list[str]:
        problems = []
        if branch:
            if not re.search(r"\bstop\b", answer, re.IGNORECASE) and not known_task(subject.spec, answer):
                problems.append("a task of the plan that acts when the condition does not hold, or `stop`")
            results = _results(answer)
            own = {fact["id"]: [form for ids, form, _place in results if fact["id"] in ids] for fact in facts}
            # A result without a fact in front of it holds for each fact that has none of its own.
            forms = {fact: given or [form for ids, form, _place in results if not ids] for fact, given in own.items()}
            stated = [form for given in forms.values() for form in given]
            if not facts and not re.search(rf"\bno fact{REASON}", answer, re.IGNORECASE):
                problems.append("the measured fact that tests the condition, as `{fact:<id>} holds when <result>`, or `no fact because ...`")
            elif facts and (not stated or not all(stated)):
                problems.append("the result with which the condition holds, as `holds when <result>` in a form of `expect`")
            elif silent := sorted({fact for fact in forms if not forms[fact]} & _open_facts(answer, [place for _ids, _form, place in results])):
                problems.append("the result of " + ", ".join(f"`{{fact:{fact}}}`" for fact in silent) + ", as `{fact:<id>} holds when <result>`, or the fact behind "
                                "`see` when it does not test the condition")
            elif facts and not (item.get("owed_to") and item.get("owed_when")) and item.get("tasks"):
                met = [_meets(form, record) for fact in facts if (record := _record(subject, fact)) for form in forms[fact["id"]]]
                if False in met and not re.search(rf"\bstill run{REASON}", answer, re.IGNORECASE):
                    problems.append("`owed_to` and `owed_when` in place of `tasks`, because the condition does not hold today, "
                                    "or `its tasks still run because ...`")
        if state:
            problems += [f"`{word}: <event>`, the event that {word.rstrip('s')}s the state" for word in ("starts", "ends")
                         if not re.search(rf"\b{word}\b\W*\w", answer, re.IGNORECASE)]
        return problems
    return lacks


def _record(subject: Subject, fact: dict) -> dict | None:
    """The last run record of a fact."""
    return next((run for run in reversed(subject.runs or []) if isinstance(run, dict) and run.get("id") == fact["id"]), None)


def _measured(spec: dict, text: str) -> list[dict]:
    """The measured facts that a text cites as `{fact:<id>}`."""
    cited = re.findall(r"\{fact:([^{}]+)\}", text)
    return [fact for fact in rows_of(spec, "facts") if fact.get("kind") == "measured" and fact.get("id") in cited]


def _printed(subject: Subject, fact: dict) -> str:
    """The command of a fact with what its run record holds."""
    record = _record(subject, fact)
    if not record:
        return f"`{fact.get('command')}`: not run yet"
    return f"`{fact.get('command')}`: {str(record.get('output') or '').strip() or 'no output'}, exit {record.get('exit')}"


def _other_branch(subject: Subject) -> list[Hit]:
    spec, hits = subject.spec, []
    items = rows_of(spec, "items") if is_new(spec) else []
    holders = [*rows_of(spec, "facts"), *(gate for sprint in rows_of(spec, "sprints") for session in rows_of(sprint, "sessions") for gate in rows_of(session, "gates")),
               *(criterion for task in new_tasks(spec) for criterion in rows_of(task.row, "criteria"))]
    acts = [str(outcome.get("then")) for holder in holders for outcome in rows_of(holder, "outcomes")]
    for n, item in enumerate(items):
        statement, own = _statement(subject, item), item.get("id")
        found = {word for word in words_of(statement).split() if word in (*BRANCH_WORDS, *STATE_WORDS)}
        others = [json.dumps({key: value for key, value in other.items() if key != "id"}, ensure_ascii=False) for other in items if other is not item]
        if not found or own and any(re.search(rf"(?<![\w-]){re.escape(str(own))}(?![\w-])", text) for text in (*acts, *others)):
            continue
        about = f"items[{n}]"
        answers = [text for named, place, text in answers_to(spec, "other-branch") if about in (named, place)]
        facts = _measured(spec, " ".join([json.dumps(item, ensure_ascii=False), *answers]))
        printed = "; ".join(_printed(subject, fact) for fact in facts) or "nothing, because no fact tests this condition"
        hits.append(hit_of(spec, "other-branch", about, {"item": statement, "result": printed},
                         _branch_lacks(subject, item, facts, bool(found & set(BRANCH_WORDS)), bool(found & set(STATE_WORDS)))))
    return hits


# --- The questions about risk ---

# The forms that no ending gives: `overwritten`, and the calls `rmtree`, `rmdir` and `removedirs`.
_MORE_FORMS = {"rm": "(?:tree|dirs?)?", "remove": "|removedirs", "overwrite": "|overwritten"}


def _forms(word: str) -> str:
    """The pattern of a verb in each of its forms: delete, deletes, deleted, deleting. A shell command has one form."""
    if len(word) == 2:
        return word + _MORE_FORMS.get(word, "")
    if word.endswith("e"):
        return f"{word[:-1]}(?:es?|ed|ing){_MORE_FORMS.get(word, '')}"
    return f"{word}(?:s|{word[-1]}?(?:ed|ing))?"


# `delete_rows` and `deleteRows` count, and the `dropDown` of a page does not.
_DESTROYS = re.compile(rf"{WORD_STARTS}(?!(?-i:[dD]ropDown))(?:{'|'.join(f'(?P<w{n}>{_forms(word)})' for n, word in enumerate(DESTRUCTIVE_WORDS))}){WORD_ENDS}",
                       re.IGNORECASE)


def _destroys(text: str) -> list[str]:
    """The members of `DESTRUCTIVE_WORDS` that a text holds."""
    return list(dict.fromkeys(DESTRUCTIVE_WORDS[int(match.lastgroup[1:])] for match in _DESTROYS.finditer(text)))


def _code_outputs(task: TaskAt) -> list[dict]:
    from scaffold_plan import file_kinds

    return [out for out in rows_of(task.row, "outputs") if "code" in file_kinds(out)]


def _present_code(subject: Subject, out: dict) -> list[tuple[str, str]]:
    """(path, text) of each code file that stands today where an output goes, or from where it moves."""
    from scaffold_plan import path_kind

    found = []
    for path in (out["path"], out.get("moved_from")):
        if not is_text(path):
            continue
        if path_kind(path) != "folder":
            found.append((path, subject.text(path) or ""))
            continue
        endings = [ending.lower() for ending in texts_of(out, "endings")]
        files = [file for file in subject.files_below(path) if has_ending(file.lower(), endings)]
        found += [(file, subject.text(file) or "") for file in files if path_kind(file) == "code"]
    return found


def _design_parts(subject: Subject) -> list[tuple[Design, Part]]:
    """(design, part) for each part of the designs that can be read."""
    designs = [parse_design(text, path)[0] for path in design_files(subject.spec) if is_text(path) and (text := subject.text(path)) is not None]
    return [(design, part) for design in designs for part in design.parts]


def _designs_in(front: str, designs: list[Design]) -> list[Design]:
    """The designs that the words in front of a heading name, by a path or by its end. Words that name no file leave all of them open."""
    for name in (front, *FILE_NAME.findall(front)) if front else ():
        if found := [design for design in designs if design.stands_for(name)] or [design for design in designs if design.ends_in(name)]:
            return found
    return [] if FILE_NAME.search(front) else designs


def _parts_of(spec: dict, task: TaskAt, parts: list[tuple[Design, Part]]) -> list[tuple[Design, Part]]:
    """The design parts that a task builds: a change names it in `design`, or an item of the task names or quotes it."""
    names, designs = [part.name for _design, part in parts], [design for design, _part in parts]
    built = [(_designs_in(front, designs), name) for change in rows_of(task.row, "changes")
             for front, name in [_part_in_design(text_of(change, "design"), names)] if name]
    paths = [out["path"] for out in rows_of(task.row, "outputs") if is_text(out.get("path"))]
    items = []
    for item in rows_of(spec, "items"):
        folders = [text.partition(":")[2].strip().rstrip("/") + "/" for text in texts_of(item, "tasks") if text.startswith("writes:")]
        if task.id in texts_of(item, "tasks") or any(path.startswith(folder) for path in paths for folder in folders):
            items.append(item)
    found = []
    for design, part in parts:
        named = any(words_of(name) == words_of(part.name) and design in meant for meant, name in built)
        for item in items:
            source, quote = _quote(item)
            if source and design.stands_for(source):
                heading = _part_in_source(text_of(item["source"], "part"), [part.name], strict=False)
                named = named or bool(heading) or within(words_of(quote), words_of(part.text))
        if named:
            found.append((design, part))
    return found


def _destructive_lacks(spec: dict) -> Callable[[str], list[str]]:
    def lacks(answer: str) -> list[str]:
        if re.match(rf"\W*no{REASON}", answer, re.IGNORECASE):
            return []
        yes = re.match(r"\W*yes\s*:([^;]*)", answer, re.IGNORECASE)
        if not yes:
            return ["`yes: <branch>; review: <task>; fix: <task>; second review: <task>`, or `no because ...`"]
        fields = {label.strip().lower(): text for label, colon, text in (part.partition(":") for part in answer.split(";")[1:])}
        return (["the branch behind `yes:`"] if blank(yes[1]) else []) + [
            f"`{label}:` with a task of the plan" for label in ("review", "fix", "second review") if not known_task(spec, fields.get(label, ""))]
    return lacks


def _destructive(subject: Subject) -> list[Hit]:
    spec, hits, parts = subject.spec, [], _design_parts(subject)
    for task in new_tasks(spec):
        outputs = _code_outputs(task)
        texts = [(f"{design.path}#{part.name}", f"{part.name}\n{part.text}") for design, part in _parts_of(spec, task, parts)] if outputs else []
        texts += [pair for out in outputs for pair in _present_code(subject, out)]
        found = [f"{', '.join(words)} in {where}" for where, text in dict(texts).items() if (words := _destroys(text))]
        if found:
            hits.append(hit_of(spec, "destructive", task.at, {"found": "; ".join(found)}, _destructive_lacks(spec)))
    return hits


def _no_gate(subject: Subject) -> list[Hit]:
    paths = [out["path"] for task in new_tasks(subject.spec) for out in _code_outputs(task)]
    if not paths:
        return []
    from scaffold_plan import _repo_of

    config = subject.settings()
    commands = config.get("build_commands") if isinstance(config.get("build_commands"), dict) else {}
    around = {"site": SimpleNamespace(root=Path.cwd()), "config": config}
    repos = {found[0] if found else None: found[1] if found else {} for path in paths for found in (_repo_of(path, around),)}
    lacking, candidates = [], []
    for repo in repos.values():
        folder = repo.get("path") or "."
        offered = subject.commands_in(folder)
        kinds = {kind for kind in ("lint", "test") if is_text(commands.get(kind))}
        kinds |= {gate.get("kind") for gate in rows_of(repo, "gates") if is_text(gate.get("command"))}
        kinds |= {row["kind"] for row in offered if row["command"] in texts_of(commands, "verify")}
        absent = [kind for kind in ("lint", "test") if kind not in kinds]
        lacking += [f"no {kind} command for the code in {folder}" for kind in absent]
        candidates += [f"`{row['command']}` ({row['kind']})" for row in offered if row["kind"] in absent]
    if not lacking:
        return []
    return [hit_of(subject.spec, "no-gate", "sprints", {
        "lacking": ", ".join(lacking), "candidates": ", ".join(dict.fromkeys(candidates)) or "none found"}, needs_reason)]


def _is_settled(change: dict) -> bool:
    """True for a change with nothing left to write: exact texts, or a test for each case."""
    cases = rows_of(change, "cases")
    return exact_text(change) or bool(cases) and all(is_text(case.get("test")) for case in cases)


def _agent_tier(subject: Subject) -> list[Hit]:
    from scaffold_plan import file_kinds

    hits = []
    for task in new_tasks(subject.spec):
        agent, changes = task.row.get("agent"), rows_of(task.row, "changes")
        edited = [out["path"] for out in rows_of(task.row, "outputs") if out.get("action") == "edit" and is_text(out.get("path"))
                  and ("text" in file_kinds(out) or ".claude/rules/" in f"{out['path']}/".replace("\\", "/"))]
        if agent in ("Haiku", "Sonnet") and edited:
            found = f"{agent} edits {', '.join(edited)}"
        elif agent == "Opus" and changes and all(map(_is_settled, changes)):
            found = "Opus, and each change has its exact text or a test for each case"
        else:
            continue
        typed = task.row["agent_reason"] if is_text(task.row.get("agent_reason")) else ""
        hits.append(hit_of(subject.spec, "agent-tier", f"{task.at}.agent_reason", {"found": found}, typed=typed))
    return hits


# --- The questions ---

def _about_spec(qid: str, condition: Callable[[Subject], list[Hit]], words: str, goes_to: str, owes: Subject, owes_not: Subject) -> Question:
    return Question(qid, "spec", "planner", condition, words, goes_to, owes, owes_not, lacking)


_REQUEST = {"docs/request.md": "1. Print each invoice.\n2. Sort the invoices.\n"}
_FIRST = {"id": "D1", "kind": "requirement", "statement": "Print each invoice.", "source": {"path": "docs/request.md", "part": "Print each invoice."}}
_SCRIPT = {"agent": "Opus", "outputs": [{"path": "tools/clean_invoices.py", "action": "edit"}]}

SPEC_QUESTIONS: tuple[Question, ...] = (
    _about_spec(
        "uncovered-source", _uncovered_source,
        "No plan item cites this text: {unit}. Which item holds it, or why does the plan leave it out? One answer may name a "
        "whole section.",
        "`items[]`, a `deferral`, or `plan.answers`",
        owes=sample(requirements="docs/request.md", items=[_FIRST], files=_REQUEST),
        owes_not=sample(requirements="docs/request.md", items=[_FIRST], files={"docs/request.md": "1. Print each invoice.\n"})),
    _about_spec(
        "source-says", _source_says,
        "The source says: {quote}. The item lacks {words}, or gives a reason that the source does not state. Correct the item, or "
        "write `own conclusion because ...`.",
        "`items[].statement`, `items[].reason` or `plan.answers`",
        owes=sample(items=[{**_FIRST, "source": {"path": "docs/request.md", "part": "Print only 5 invoices."}}]),
        owes_not=sample(items=[_FIRST])),
    _about_spec(
        "other-branch", _other_branch,
        "Which task acts when this condition does not hold? Name the task, or write `stop`. Which fact tests the condition, and "
        "with which result does it hold? It gave {result}. For a state that lasts: which event starts it, and which one ends it?",
        "`outcomes[].then` or `plan.answers`",
        owes=sample(items=[{**_FIRST, "statement": "Print the invoice when it is paid."}]),
        owes_not=sample(items=[_FIRST])),
    _about_spec(
        "destructive", _destructive,
        "Does this task add or widen a branch that deletes, overwrites or migrates data? Write `yes: <branch>; review: <task>; "
        "fix: <task>; second review: <task>`, or `no because ...`.",
        "`plan.answers`",
        owes=sample(_SCRIPT, files={"tools/clean_invoices.py": "os.unlink(path)\n"}),
        owes_not=sample(_SCRIPT, files={"tools/clean_invoices.py": "print(path)\n"})),
    _about_spec(
        "no-gate", _no_gate,
        "Which of these commands tests or lints this code: {candidates}? Name one, or say why none applies.",
        "`repos` or `build_commands` of the config, or `plan.answers`",
        owes=sample(_SCRIPT),
        owes_not=sample(_SCRIPT, config={"build_commands": {"lint": "ruff check", "test": "pytest"}})),
    _about_spec(
        "agent-tier", _agent_tier,
        "Which sentence can this agent change wrongly without a failing check, and why is this model enough?",
        "`task.agent_reason`",
        owes=sample({"agent": "Sonnet", "outputs": [{"path": "docs/invoices.md", "action": "edit"}]}),
        owes_not=sample({"agent": "Opus", "outputs": [{"path": "docs/invoices.md", "action": "edit"}]})),
)
