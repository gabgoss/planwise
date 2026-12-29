"""The questions about the tasks of a plan. `plan_questions.py` holds the whole list.

A condition reads the typed fields and the files that stand today. It cannot see the bodies file of a
session, so a long step text and the Objective of a task file stay unread. A file that an earlier task
makes has no text yet, so its declared parts stand for it.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable
from fnmatch import fnmatch
from functools import cache
from itertools import pairwise
from pathlib import Path

sys.dont_write_bytecode = True

from markdown_parser import split_row_cells
from plan_question_commands import (
    command_of,
    commands_of,
    config_commands,
    has_command,
    is_unknown,
)
from plan_question_types import (
    FILE_NAME,
    HEADING,
    REASON,
    WORD_ENDS,
    WORD_STARTS,
    Hit,
    Question,
    Subject,
    TaskAt,
    all_tasks,
    checks_of,
    criteria_of,
    exact_text,
    files_in,
    hit_of,
    is_new,
    is_text,
    lacking,
    names_nobody,
    needs_reason,
    new_tasks,
    part_of,
    plain,
    read_lines,
    rows_of,
    sample,
    section_of,
    steps_of,
    text_of,
    texts_of,
    titles_of,
    within,
    words_of,
)

NUMBER_WORD = "two|three|four|five|six|seven|eight|nine|ten|eleven|twelve"
LIST_WORDS = re.compile(rf"\b(?:all|each|every|both|no|only|{NUMBER_WORD})\b", re.IGNORECASE)
ITEM_WORDS = re.compile(r"\b(?:each|every|all|no|per session)\b", re.IGNORECASE)
EARLY_WORDS = re.compile(r"\b(?:if|when|unless|already|skip(?:s|ped|ping)?)\b", re.IGNORECASE)
MEASURE_WORDS = re.compile(r"\b(?:record(?:s|ed|ing)?|measur(?:es?|ed|ing)|hash(?:es|ed|ing)?|dry[ -]runs?)\b", re.IGNORECASE)
BEHAVIOR_WORDS = re.compile(r"\b(?:returns|prints|reads|writes|exits|calls|accepts|refuses|ignores)\b", re.IGNORECASE)
STAY_WORDS = re.compile(r"\b(?:unchanged|only|equal to)\b", re.IGNORECASE)
TOTAL_WORDS = re.compile(rf"{WORD_STARTS}(?:total|sum|count)s?{WORD_ENDS}", re.IGNORECASE)
STATE_WORDS = re.compile(rf"{WORD_STARTS}(?:status|state){WORD_ENDS}", re.IGNORECASE)
ORDER_WORDS = re.compile(r"\b(?:before|after|then|afterwards)\b", re.IGNORECASE)
MEMBER_WORDS = re.compile(r"\b(?:all|none|only)\b", re.IGNORECASE)
STATE_NAMES = ("status", "verdict")
WHOLE_READ_TOKENS = 5000

_SPAN = re.compile(r"`([^`\n]+)`")
_URL = re.compile(r"https?://[^\s`\"')>]+")
_DEFINES = re.compile(r"^\s*(?:(?:export|default|public|async)\s+)*(?:def|function|class)\s+(\w+)", re.MULTILINE)
# These keys hold sentences. All other fields are typed.
_PROSE = ("text", "answers", "title", "agent_reason", "why", "if_fails", "reason")


# --- Reading a task ---

def _strings(value) -> list[str]:
    """Each typed text of a field, at any depth."""
    if isinstance(value, dict):
        return [text for key, below in value.items() if key not in _PROSE for text in _strings(below)]
    if isinstance(value, list):
        return [text for below in value for text in _strings(below)]
    return [value] if is_text(value) else []


def _outputs(task: TaskAt) -> list[tuple[str, dict]]:
    return [(f"{task.at}.outputs[{n}]", out) for n, out in enumerate(rows_of(task.row, "outputs")) if is_text(out.get("path"))]


def _statements(task: TaskAt) -> list[tuple[str, str, int]]:
    """(path, text, number of the step or 0) of each text of a task that states something."""
    found = [(f"{at}.{key}", step[key], n) for n, at, step in steps_of(task) for key in ("text", "if_fails") if is_text(step.get(key))]
    return found + [(f"{at}.text", criterion["text"], 0) for at, criterion in criteria_of(task) if is_text(criterion.get("text"))]


def _pieces(text: str) -> tuple[list[str], list[str]]:
    """The sentences and the fenced blocks of a text."""
    prose, blocks, block = [""], [], []
    for line, fenced in [*read_lines(text), ("", False)]:
        if fenced:
            block.append(line)
            continue
        if block:
            blocks.append("\n".join(block))
            block = []
        if not line.strip() or re.match(r"\s*(?:[-*+]|\d+[.)])\s", line):
            prose.append("")
        prose[-1] = f"{prose[-1]} {line.strip()}".strip()
    return [part for text in prose for part in re.split(r"(?<=[.!?])\s+(?=[A-Z`\"'(\[0-9])", text) if part], blocks


def _homes(task: TaskAt, change: dict) -> list[str]:
    """The outputs in which a change is made. `home` may give the end of a path."""
    paths = [out["path"] for _at, out in _outputs(task)]
    named = texts_of(change, "home")
    return [path for path in paths if any(f"/{path}".endswith(f"/{name}") for name in named)] if named else paths


def _changes_of(task: TaskAt, number: int, step: dict) -> list[dict]:
    """The changes that a step makes: `step` names it, or it alone reads each file of `home`."""
    def reads_all(row, homes):
        return bool(homes) and set(homes) <= {text_of(read, "path") for read in rows_of(row, "reads")}

    steps = rows_of(task.row, "steps")
    found = []
    for change in rows_of(task.row, "changes"):
        homes = _homes(task, change)
        alone = len(steps) == 1 or reads_all(step, homes) and sum(reads_all(row, homes) for row in steps) == 1
        if str(change.get("step")) == str(number) if change.get("step") else alone:
            found.append(change)
    return found


def _fact(spec: dict, task: TaskAt, text: str) -> list[dict]:
    """The facts that a text cites as `{fact:<id>}`."""
    cited = re.findall(r"\{fact:([^{}]+)\}", text)
    return [fact for holder in (spec, task.row) for fact in rows_of(holder, "facts") if fact.get("id") in cited]


def _quoted(texts: list[str]) -> str:
    return " / ".join(dict.fromkeys(texts))


# --- Reading a file ---

def _path(text: str) -> str:
    return text.strip().replace("\\", "/").removeprefix("./")


def _symbol(text: str, name: str) -> str | None:
    """The lines of a function, a class or a value, up to the next line that stands as far left."""
    lines = text.splitlines()
    starts = re.compile(rf"(\s*)(?:(?:export|default|public|async|const|let|var|def|function|class)\s+)*{re.escape(name)}\b\s*(?:[(:={{]|extends|$)")
    first = next((n for n, line in enumerate(lines) if starts.match(line)), None)
    if first is None:
        return None
    left = len(starts.match(lines[first])[1])
    last = next((n for n, line in enumerate(lines[first + 1:], first + 1)
                 if line.strip() and len(line) - len(line.lstrip()) <= left and line.strip()[0] not in ")]}"), len(lines))
    return "\n".join(lines[first:last])


def _part_text(text: str, part: str) -> str | None:
    """The text of a part: its heading with what stands below, the paragraphs of its quoted words, or its symbol. None when it does not stand there."""
    part = part.strip()
    if part.startswith("#"):
        title = next((title for title in titles_of(text) if words_of(title) == words_of(part) != ""), None)
        return f"{title}\n{section_of(text, title)}" if title else None
    symbol = re.fullmatch(r"`?([\w.]+)(?:\(.*\))?`?", part)
    if symbol and (found := _symbol(text, symbol[1].rpartition(".")[2])):
        return found
    words, blocks = words_of(part), [(said, block) for block in re.split(r"\n\s*\n", text) if (said := words_of(block))]
    if single := next((block for said, block in blocks if within(words, said)), None):
        return single
    start = f" {' '.join(said for said, _block in blocks)} ".find(f" {words} ") if words else -1
    held, at = [], 0
    for said, block in blocks if start >= 0 else []:
        if at < start + len(words) and start < at + len(said):
            held.append(block)
        at += len(said) + 1
    return "\n\n".join(held) or None


def _table_heads(text: str) -> list[str]:
    """The column names of each table."""
    lines = [split_row_cells(line) if "|" in line else [] for line, _fenced in read_lines(text)]
    return [plain(cell) for head, rule in pairwise(lines)
            if head and rule and all(re.fullmatch(r":?-+:?", cell) for cell in rule) for cell in head]


def _first_cells(text: str) -> list[str]:
    cells = [split_row_cells(line) for line, _fenced in read_lines(text) if "|" in line]
    return [plain(row[0]) for row in cells if row and not re.fullmatch(r":?-*:?", row[0])]


def _speaks_of(text: str, path: str, owner: TaskAt, other: TaskAt | None) -> bool:
    """True when a text of the task `other` names an output of `owner`, or a folder above it.

    A path that starts with `Outputs/` belongs to a session, so another session puts the folder of that session in front.
    Without `other` the text stands in the plan.
    """
    text, path = _path(text), _path(path)
    tail = path[path.index("Outputs/"):] if "Outputs/" in path else ""
    above = [f"{folder.as_posix()}/" for folder in Path(tail or path).parents if folder.as_posix() != "."]
    if text.endswith("/") and not re.search(r"\s", text):
        named = [match for folder in above if (match := re.search(rf"^(.*/)?{re.escape(folder)}$", text))]
    else:
        named = list(re.finditer(rf"(?<![\w.-])([\w./-]*/)?{re.escape(tail or path)}(?![\w-]|\.\w)", text))
    for match in named:
        folder = match[1] or ""
        if not tail:
            if not folder:
                return True
            continue
        marks = re.findall(r"(Sprint|Session)-0*(\d+)", folder)
        numbers = dict(zip(("Sprint", "Session"), owner.id.split("-S")[-1].split("-"), strict=False))
        if marks and all(number.zfill(2) == numbers.get(word) for word, number in marks):
            return True
        if not marks and (other is None or other.at.split(".")[:2] == owner.at.split(".")[:2] or tail != path == f"{folder}{tail}"):
            return True
    return False


# --- Full lists, other endings and judges ---

def _has_list(text: str) -> bool:
    """True for a text with three or more members, such as `a, b and c`. The comma behind a leading clause counts as none."""
    member = r"(?!which\b|who\b|that\b)[^\s,;]+(?:\s[^\s,;]+){0,3}"
    last = r"(?!which\b|who\b|that\b)[^\s,;]+(?:\s(?!and\b|or\b)[^\s,;]+)?"
    for sentence in _pieces(text)[0]:
        rest = re.sub(r"^(?:when|if|unless|after|before|once|while|for|in|on|at|with|without|as)\b[^,]*,\s*", "", sentence, flags=re.IGNORECASE)
        if re.search(rf"{member}, {last},? (?:and|or) \S|{member}, {member}, \S", rest):
            return True
    return False


def _one_thing(answer: str) -> bool:
    return bool(re.match(rf"\W*one thing{REASON}", answer, re.IGNORECASE))


def _proven_by(spec: dict, own: str) -> list[dict]:
    """The criteria that prove an item: those that cover it, and those of a task with a step that covers it."""
    return [criterion for task in new_tasks(spec) for _at, criterion in criteria_of(task)
            if own in texts_of(criterion, "covers") or any(own in texts_of(step, "covers") for step in rows_of(task.row, "steps"))]


def _members_lack(subject: Subject, item: dict) -> Callable[[str], list[str]]:
    """What an answer about the members of an item lacks: each member in the list of a criterion that proves the item."""
    def lacks(answer: str) -> list[str]:
        if names_nobody(answer):
            return ["the members, or the file or command that gives them"]
        if _one_thing(answer):
            return []
        own = str(item.get("id"))
        criteria = _proven_by(subject.spec, own)
        if "`" in answer or "{fact:" in answer or files_in(answer, subject):
            listed = any(criterion.get("items") or criterion.get("items_from") for criterion in criteria)
            return [] if listed else [f"`items_from` or `items` in a criterion that covers {own}"]
        given = [words_of(text) for criterion in criteria for text in texts_of(criterion, "items")]
        members = [part.strip(" .") for part in re.split(r"[,;\n]|\band\b", answer.rpartition(":")[2]) if words_of(part)]
        return [f"`{member}` in `items` of a criterion that covers {own}" for member in members
                if not any(within(words_of(member), text) or within(text, words_of(member)) for text in given)]
    return lacks


def _full_list(subject: Subject) -> list[Hit]:
    spec, hits = subject.spec, []
    for n, item in enumerate(rows_of(spec, "items") if is_new(spec) else []):
        source = item.get("source") if isinstance(item.get("source"), dict) else {}
        text = text_of(item, "statement") or text_of(source, "part")
        if ITEM_WORDS.search(text) and not (item.get("owed_to") and not item.get("tasks")):
            hits.append(hit_of(spec, "full-list", f"items[{n}]", {"text": text}, _members_lack(subject, item), who="planner"))

    def lacks(answer: str) -> list[str]:
        return [] if _one_thing(answer) else ["`items` or `items_from` of the criterion, or `one thing because ...`"]

    for task in new_tasks(spec):
        for at, criterion in criteria_of(task):
            text = text_of(criterion, "text")
            if (LIST_WORDS.search(text) or _has_list(text)) and not criterion.get("items") and not criterion.get("items_from"):
                hits.append(hit_of(spec, "full-list", at, {"text": text}, lacks))
    return hits


def _early_ends(spec: dict, task: TaskAt) -> list[str]:
    """Why the steps of a task can end early."""
    found = []
    for n, _at, step in steps_of(task):
        found += [f"step {n} has `{key}`" for key in ("only_if", "if_absent") if any(read.get(key) for read in rows_of(step, "reads"))]
        if step.get("fail_status") and step["fail_status"] != "BLOCKED":
            found.append(f"step {n} has the fail_status {step['fail_status']}")
        if words := EARLY_WORDS.findall(text_of(step, "text")):
            found.append(f"step {n} says {', '.join(dict.fromkeys(word.lower() for word in words))}")
    lists = [(criterion.get("id") or "a criterion", text_of(criterion, "items_from")) for _at, criterion in criteria_of(task)]
    lists += [(out["path"], text_of(out, "names_from")) for _at, out in _outputs(task)]
    commands = [run["command"] for step in rows_of(task.row, "steps") for run in rows_of(step, "runs") if is_text(run.get("command"))]
    for owner, text in lists:
        facts = _fact(spec, task, text)
        command = any(fact.get("command") for fact in facts) if facts else (
            bool(re.match(r"\W*[a-z][\w-]* +(?!#)\S", text)) and not FILE_NAME.match(text.strip("` ")) or text.strip("` ") in commands)
        if text and command:
            found.append(f"a command gives the list of {owner}")
    return found


def _endings(subject: Subject) -> list[Hit]:
    hits = []
    for task in new_tasks(subject.spec):
        why = _early_ends(subject.spec, task)
        always = [out["path"] for _at, out in _outputs(task) if not out.get("when")]
        for at, criterion in criteria_of(task) if why else []:
            if not criterion.get("outcomes"):
                hits.append(hit_of(subject.spec, "endings", at, {
                    "why": "; ".join(why), "outputs": f"outputs without `when`: {', '.join(always) or 'none'}"}, needs_reason))
    return hits


def _state_in(text: str, part: bool) -> bool:
    """True for a text with a status line or column. A named part may also hold a closed list, as in `one of: open, closed`."""
    names = "|".join(STATE_NAMES)
    return bool(re.search(rf"^\W*(?:{names})\W*:", text, re.IGNORECASE | re.MULTILINE)
                or any(re.fullmatch(rf"(?:\w+ )?(?:{names})", head, re.IGNORECASE) for head in _table_heads(text))
                or part and re.search(r"\bone of\b[^.\n]{0,40}?[\w`]+`?(?:,| or| \|) `?\w", text, re.IGNORECASE))


def _is_state(part: dict) -> bool:
    from scaffold_plan import _gives_verdict

    return _gives_verdict(part) or part.get("kind") == "column" and text_of(part, "name").lower() in STATE_NAMES


def _go_on_values(subject: Subject) -> list[Hit]:
    from scaffold_plan import path_kind

    hits, tasks = [], [task for task, _new in all_tasks(subject.spec)]
    for task in new_tasks(subject.spec):
        earlier = tasks[:tasks.index(task)]
        for _n, at, step in steps_of(task):
            for k, read in enumerate(rows_of(step, "reads")):
                path, part = text_of(read, "path"), part_of(read)
                if not path or read.get("only_if") or read.get("use") in ("run", "copy") or path_kind(path) != "text":
                    continue
                made = [held for other in earlier for _at, out in _outputs(other) if _speaks_of(path, out["path"], other, task)
                        for held in rows_of(out, "holds") if _is_state(held)]
                own = words_of(text_of(read, "for") + " " + part)
                text = subject.text(path) or ""
                held_part = _part_text(text, part) if part else None  # a part that does not stand there may be any one
                if any(not part or within(words_of(text_of(held, "name")), own) for held in made) or _state_in(held_part or text, bool(held_part)):
                    hits.append(hit_of(subject.spec, "go-on-values", f"{at}.reads[{k}]", {"part": f"{path} {part}".strip()}, needs_reason))
    return hits


def _named_in(name: str, text: str) -> bool:
    """True when a text holds this command or path as a whole, and not as a piece of a longer word."""
    return bool(re.search(rf"(?<![\w./\\-]){re.escape(name)}(?![\w-]|[./\\]\w)", text))


def _source_of(task: TaskAt, origin: str) -> tuple[str, bool]:
    """(the source that a `from` names, whether it is a command). A step with one read or command needs no more words."""
    form = re.match(r"\s*step\s+(\d+)\s*(?::\s*(.+))?$", origin, re.DOTALL)
    if not form:
        return origin.strip(), False
    step = next((step for n, _at, step in steps_of(task) if n == int(form[1])), {})
    commands = [run["command"] for run in rows_of(step, "runs") if is_text(run.get("command"))]
    reads = [read["path"] for read in rows_of(step, "reads") if is_text(read.get("path"))]
    if form[2]:
        named = form[2].strip().strip("`").strip()
        return named, any(_named_in(named, command) or _named_in(command, named) for command in commands) and named not in reads
    supply = [*commands, *reads]
    return (supply[0] if len(supply) == 1 else f"step {form[1]}"), bool(commands) and not reads


def _who_judges(subject: Subject) -> list[Hit]:
    hits = []
    for task in new_tasks(subject.spec):
        names = [f"the column {held.get('name')} of {out['path']}" for _at, out in _outputs(task) for held in rows_of(out, "holds")
                 if held.get("kind") == "column" and not _source_of(task, text_of(held, "from"))[1]] if not task.row.get("verdicts") else []
        names += [f"the result of `{check['method']}`" for _at, criterion in criteria_of(task) for check in rows_of(criterion, "checks")
                  if is_text(check.get("method"))]
        if names:
            hits.append(hit_of(subject.spec, "who-judges", task.at, {"names": ", ".join(names)}, needs_reason))
    return hits


def _data_steps(subject: Subject) -> list[Hit]:
    hits = []
    for task in new_tasks(subject.spec):
        for at, out in _outputs(task):
            parts = rows_of(out, "holds")
            sources = list(dict.fromkeys(_source_of(task, part["from"])[0] for part in parts if is_text(part.get("from"))))
            totals = [part["name"] for part in parts if TOTAL_WORDS.search(text_of(part, "name"))]
            found = [f"sources: {', '.join(sources)}"] if len(sources) > 1 else []
            found += [f"totals: {', '.join(totals)}"] if totals else []
            if found:
                hits.append(hit_of(subject.spec, "data-steps", at, {"found": f"{out['path']}, {'; '.join(found)}"}, needs_reason))
    return hits


# --- What the text of a task leaves open ---

def _left_open(subject: Subject) -> list[Hit]:
    hits = []
    for task in new_tasks(subject.spec):
        found = []
        for n, _at, step in steps_of(task):
            if has_command(task, step):
                continue
            changes = _changes_of(task, n, step)
            if not changes or not all(map(exact_text, changes)):
                found.append(f"step {n} has neither a command nor an exact old and new text")
            elif words := MEASURE_WORDS.findall(text_of(step, "text")):
                found.append(f"step {n} says {', '.join(dict.fromkeys(word.lower() for word in words))} and has no command")
        if found:
            hits.append(hit_of(subject.spec, "left-open", task.at, {"found": "; ".join(found)}))
    return hits


def _untyped(subject: Subject, task: TaskAt, step: dict) -> list[str]:
    """The sentences and blocks of a step that name a file, state a behavior or design a function that no field holds."""
    typed = [_path(text) for text in _strings(task.row)]
    changes = [words_of(" ".join(_strings(change))) for change in rows_of(task.row, "changes")]
    reads = [words_of(" ".join(_strings(read) + [text_of(read, "for")])) for row in rows_of(task.row, "steps") for read in rows_of(row, "reads")]
    claims = [words_of(" ".join(_strings(claim))) for claim in rows_of(task.row, "claims")]

    def names_file(text):
        return any(not re.search(rf"(?<![\w.-]){re.escape(_path(file))}(?![\w-]|\.\w)", held) for file in files_in(_URL.sub("", text), subject)
                   for held in ["\n".join(typed)])

    def behaves(text):
        spans = [words_of(span) for span in _SPAN.findall(text) if words_of(span)]
        return (bool(spans) and bool(BEHAVIOR_WORDS.search(_SPAN.sub("", text))) and "{claim:" not in text and "{fact:" not in text
                and not any(all(within(span, held) for span in spans) for held in (*claims, *changes, *reads)))

    sentences, blocks = _pieces(text_of(step, "text"))
    return [text for text in sentences if names_file(text) or behaves(text)] + [
        block for block in blocks if names_file(block) or any(not any(within(words_of(name), held) for held in changes) for name in _DEFINES.findall(block))]


def _untyped_statement(subject: Subject) -> list[Hit]:
    return [hit_of(subject.spec, "untyped-statement", f"{at}.text", {"text": _quoted(found)}, needs_reason)
            for task in new_tasks(subject.spec) for _n, at, step in steps_of(task) if (found := _untyped(subject, task, step))]


def _heading_sizes(text: str, model: str | None) -> str:
    """Each heading of a file, or each definition of a code file, with the size of its text."""
    from read_limits import estimate_tokens

    lines = list(read_lines(text))
    heads = [(n, len(match[1]), line.strip()) for n, (line, fenced) in enumerate(lines) if not fenced and (match := HEADING.match(line))]
    if not heads:
        heads = [(n, 1, match[0].strip()) for n, (line, _fenced) in enumerate(lines) if line[:1].strip() and (match := _DEFINES.match(line))]
    ends = [next((other for other, below, _name in heads if other > n and below <= level), len(lines)) for n, level, _name in heads]
    sizes = [f"{name} ~{estimate_tokens(len(chr(10).join(line for line, _ in lines[n:end]).encode('utf-8')), model)} tokens"
             for (n, _level, name), end in zip(heads, ends, strict=True)]
    return "; ".join(sizes) or "no heading"


def _names_in(text: str) -> list[str]:
    """The names, values and ids of a text: code spans, words with a digit, an underscore or a capital inside, and numbers."""
    text = re.sub(r"^\s*\d+[.)]\s", "", text, flags=re.MULTILINE)
    found = [span.strip() for span in _SPAN.findall(text)]
    return list(dict.fromkeys(found + re.findall(r"\b(?:\w*[a-z][A-Z]\w*|\w*_\w+|[A-Za-z-]*\d[\w.-]*\b)", _SPAN.sub(" ", text))))


def _stands(name: str, text: str) -> re.Match | None:
    return re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text)


def _puts_in(text: str, part: str) -> bool:
    """True when a new text holds a part. A heading counts as a line of its own, or in a sentence with its marks."""
    if not part.strip().startswith("#"):
        return _part_text(text, part) is not None
    # A block may show the heading with the mark of a list, a quote or a change in front of it.
    lines = [match[2] for line, _fenced in read_lines(text) if (match := HEADING.match(line.lstrip(" \t>+-")))]
    words, inside = words_of(part), re.findall(r"[^\s#][ \t]*#{1,6}\s+([^#\n]+)", text)
    return bool(words) and (words in [words_of(name) for name in (text, *lines)] or any(f"{words_of(name)} ".startswith(f"{words} ") for name in inside))


def _homes_of(spec: dict, path: str, reader: TaskAt, maker: TaskAt) -> list[TaskAt]:
    """The tasks of the session whose folder a path names. A short `Outputs/` path is one of its reader, and a folder without a number may be that of the maker."""
    folder, below, _name = _path(path).partition("Outputs/")
    marks = re.findall(r"(Sprint|Session)-0*(\d+)", folder)
    if not below or not folder:
        return [reader]
    if not marks:
        return [maker]
    tasks = [task for task, _new in all_tasks(spec)]
    return [task for task in tasks if all(dict(zip(("Sprint", "Session"), task.id.split("-S")[-1].split("-"), strict=False)).get(word) == number.zfill(2) for word, number in marks)]


def _names_place(spec: dict, text: str, path: str, reader: TaskAt, maker: TaskAt) -> bool:
    """True when an output of the task `maker` is the path that `reader` reads, or a folder above it. A sentence or a pattern may name the output."""
    names = [text]
    for word in re.split(r"[\s`'\"(),;]+", text):
        word = re.sub(r"^\*+(?=\w)", "", word)  # the start of a bold text
        folder = word.partition("*")[0].rpartition("/")[0]
        # A pattern such as `docs/*.md` stands for its folder when it fits the name of the file.
        if re.search(r"\w", folder) and (word.endswith("/") or "*" in word and fnmatch(_path(path).rpartition("/")[2], word.rpartition("/")[2])):
            names.append(f"{folder}/")
    names += [f"{text.strip()}/"] if re.fullmatch(r"\s*[\w./\\-]*\w\s*", text) else []
    if _path(text) in ("", "/", "."):
        return True
    if any(name.endswith("/") and not name.startswith("Outputs/") and _path(path).startswith(name) for name in map(_path, names)):
        return True
    return any(_speaks_of(name, path, home, maker) for home in _homes_of(spec, path, reader, maker) for name in names)


def _may_be_made(subject: Subject, task: TaskAt, number: int, path: str, part: str) -> bool:
    """False when no earlier task and no step before step `number` puts a part into a file. What the plan leaves open may put it there.

    A task of version 1, an output that is a folder, an output without a named part or change, and a change without its new text leave it open.
    """
    from scaffold_plan import path_kind

    for other, new in all_tasks(subject.spec):
        own = other == task
        if own and number == 1:
            return False
        if not new and any(_names_place(subject.spec, text, path, task, other) for text in (*texts_of(other.row, "outputs"), *(out["path"] for _at, out in _outputs(other)))):
            return True

        def is_late(step, own=own):
            return own and step.isdecimal() and int(step) >= number

        for _at, out in _outputs(other) if new else []:
            folder = path_kind(out["path"]) == "folder"
            if out.get("action") == "delete" or not (_names_place(subject.spec, out["path"], path, task, other) if folder else _speaks_of(path, out["path"], other, task)):
                continue
            parts, changes = rows_of(out, "holds"), [change for change in rows_of(other.row, "changes") if out["path"] in _homes(other, change)]
            if folder or not parts and not changes:
                return True
            for held in parts:
                origin = re.match(r"\s*step\s+(\d+)", text_of(held, "from"))
                if _puts_in(text_of(held, "name"), part) and not is_late(origin[1] if origin else ""):
                    return True
            for change in changes:
                texts = [change[key] for key in ("new", "after") if is_text(change.get(key))]
                vague = change.get("kind") == "design" or not texts and change.get("kind") != "remove"
                if (vague or any(_puts_in(text, part) for text in texts)) and not is_late(str(change.get("step"))):
                    return True
        if own:
            return False
    return False


def _read_size(subject: Subject) -> list[Hit]:
    from read_limits import estimate_tokens

    hits = []
    slot = "The name stands at line n outside the part, or the headings with their sizes."

    def whole(answer: str) -> list[str]:
        return [] if re.match(rf"\W*whole{REASON}", answer, re.IGNORECASE) else ["`reads[].part`, or `whole because ...`"]

    for task in new_tasks(subject.spec):
        model = text_of(task.row, "agent").lower() or None
        for n, at, step in steps_of(task):
            reads = rows_of(step, "reads")
            texts = {k: subject.text(read["path"]) for k, read in enumerate(reads) if is_text(read.get("path"))}
            parts = {k: _part_text(text, part_of(reads[k])) if part_of(reads[k]) else text for k, text in texts.items() if text is not None}
            checks = checks_of(task, step)
            used = [text_of(step, "text"), *_strings(rows_of(step, "runs")), *_strings(checks), *(command_of(task, check) for check in checks),
                    *_strings(_changes_of(task, n, step)),
                    *(text_of(held, "name") for _at, out in _outputs(task) for held in rows_of(out, "holds") if re.match(rf"\s*step\s+{n}\b", text_of(held, "from")))]
            for k, read in enumerate(reads):
                text, part = texts.get(k), parts.get(k)
                if read.get("use") or text is None:
                    continue
                evidence = {"file": read["path"], "n": str(n)}
                if part is None:
                    if not _may_be_made(subject, task, n, read["path"], read["part"]):
                        hits.append(hit_of(subject.spec, "read-size", f"{at}.reads[{k}]", {**evidence, slot: f"The part {read['part']} stands nowhere in the file: "
                                    f"{_heading_sizes(text, model)}."}, needs_reason))
                    continue
                if not part_of(read):
                    size = estimate_tokens(len(text.encode("utf-8")), model)
                    if size > WHOLE_READ_TOKENS:
                        hits.append(hit_of(subject.spec, "read-size", f"{at}.reads[{k}]", {**evidence, slot: f"The whole file has ~{size} tokens: "
                                    f"{_heading_sizes(text, model)}."}, whole))
                    continue
                outside = [f"{name} stands at line {text.count(chr(10), 0, found.start()) + 1} outside the part"
                           for name in dict.fromkeys(span.strip() for span in _SPAN.findall(used[0]))
                           if (found := _stands(name, text)) and not any(_stands(name, other) for other in parts.values() if other)]
                held = _names_in(part)
                nothing = held and not any(_stands(name, own) for name in held for own in (*used, text_of(read, "for")))
                if outside or nothing:
                    found = "; ".join(outside) or f"The step takes no name, value or id from {read['part']}, which holds {', '.join(held[:5])}"
                    hits.append(hit_of(subject.spec, "read-size", f"{at}.reads[{k}]", {**evidence, slot: f"{found}."}, needs_reason))
    return hits


def _shown_task(task: TaskAt) -> str:
    outputs = [f"{out['path']} with {', '.join(str(held.get('name')) for held in rows_of(out, 'holds')) or 'no named part'}" for _at, out in _outputs(task)]
    outputs = outputs or texts_of(task.row, "outputs")
    checks = [command_of(task, check) or text_of(check, "method") for _at, criterion in criteria_of(task) for check in rows_of(criterion, "checks")]
    return f"{task.id} writes {'; '.join(outputs) or 'nothing'}, and checks {'; '.join(checks) or 'nothing'}"


def _shown_step(n: int, step: dict) -> str:
    commands = [run["command"] for run in rows_of(step, "runs") if is_text(run.get("command"))]
    return f"step {n}: {text_of(step, 'text')}" + (f" It runs {'; '.join(commands)}" if commands else "")


def _short(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= 300 else f"{text[:300]} ..."


def _named_targets(subject: Subject, task: TaskAt, own_step: int, sentence: str) -> list[str]:
    """What the other tasks, steps, sections and web pages hold that a sentence names."""
    tasks = [other for other, _new in all_tasks(subject.spec)]
    session = [other for other in tasks if other.at.split(".")[:2] == task.at.split(".")[:2]]
    found = []
    full = r"(?<![\w-])(?:[A-Z][A-Z0-9-]*-)?S\d+-\d+-\d+(?![\w-])"
    for name in re.findall(full, sentence):
        other = next((other for other in tasks if name in (other.id, other.id.removeprefix(f"{subject.spec.get('abbrev')}-"))), None)
        if other != task:
            found.append(_shown_task(other) if other else f"{name}: the plan has no such task")
    for number in re.findall(r"\btasks?\s+(\d+)\b", sentence, re.IGNORECASE):
        other = next((other for other in session if str(other.row.get("number")) == str(int(number))), None)
        if other != task:
            found.append(_shown_task(other) if other else f"task {number}: the session has no such task")
    steps = {n: step for n, _at, step in steps_of(task)}
    for number in map(int, re.findall(r"\bsteps?\s+(\d+)\b", sentence, re.IGNORECASE)):
        if number != own_step:
            found.append(_shown_step(number, steps[number]) if number in steps else f"step {number}: the task has no such step")
    files = [read["path"] for step in steps.values() for read in rows_of(step, "reads") if is_text(read.get("path"))]
    cited = [(file, heading) for file, heading in re.findall(r"([\w./-]+\.\w+)?`?\s*`?(?<!#)#{1,6}\s+([^`\"#.;]+)", sentence)]
    cited += [("", heading) for heading in re.findall(r"\bsection\s+[\"`“]?((?:\d[\d.]*\d|\d)|[A-Z][\w ]*)", sentence)]
    cited += [(file, heading) for file, heading in re.findall(r"([\w./-]+\.\w+)?`?\s*§\s*([\w.]*\w)", sentence)]
    for file, heading in cited:
        places = [path for path in ([file] if file else files) if (text := subject.text(path)) and _section_like(text, heading)]
        found.append(f"{places[0]} ## {heading.strip()}: {_short(_section_like(subject.text(places[0]), heading))}" if places
                     else f"the section {heading.strip()}: it stands in no file that the step names")
    return found + [f"{page}: a page that no script reads" for page in _URL.findall(sentence)]


def _section_like(text: str, heading: str) -> str:
    """The text of the section with this heading, or with this number in front of its heading."""
    titles, words = titles_of(text), words_of(heading)
    title = next((title for title in titles if words_of(title) == words), None)
    title = title or next((title for title in titles if f"{words_of(title)} ".startswith(f"{words} ") or f"{words} ".startswith(f"{words_of(title)} ")), None)
    return section_of(text, title) if title else ""


def _members(spec: dict, task: TaskAt, holder: dict, sentence: str) -> list[str]:
    """The declared lists that a sentence with all, none or only speaks about."""
    if not MEMBER_WORDS.search(sentence):
        return []
    found = [f"items: {', '.join(texts_of(holder, 'items'))}"] if texts_of(holder, "items") else []
    for fact in _fact(spec, task, sentence):
        members = fact["value"] if isinstance(fact.get("value"), list) else [outcome.get("value") for outcome in rows_of(fact, "outcomes")]
        if members:
            found.append(f"{fact['id']}: {', '.join(map(str, members))}")
    return found


def _notices(spec: dict, task: TaskAt, sentence: str) -> list[str]:
    """The decisions beside a sentence that tells the user what will happen."""
    if not (re.search(r"\b(?:users?|you)\b", sentence, re.IGNORECASE) and re.search(r"\bwill\b", sentence, re.IGNORECASE)):
        return []
    decisions = [f"{item.get('id')}: {text_of(item, 'statement')}" for item in rows_of(spec, "items")
                 if item.get("kind") == "decision" and task.id in texts_of(item, "tasks")]
    return decisions or ["no decision of the plan names this task"]


def _true_of_target(subject: Subject) -> list[Hit]:
    spec, hits = subject.spec, []

    def add(about, sentences, targets):
        if targets:
            hits.append(hit_of(spec, "true-of-target", about, {"sentence": _quoted(sentences), "outputs, checks or members": _quoted(targets)}, needs_reason))

    sessions = {}
    for task in new_tasks(spec):
        sessions.setdefault(".".join(task.at.split(".")[:2]), []).append(task)
    for at, tasks in sessions.items():
        a, b = map(int, re.findall(r"\d+", at))
        objective = text_of(rows_of(rows_of(spec, "sprints")[a], "sessions")[b], "objective")
        steps = [f"{task.id} {_shown_step(n, step)}" for task in tasks for n, _at, step in steps_of(task)]
        add(f"{at}.objective", [objective], steps if ORDER_WORDS.search(objective) else [])
    for task in new_tasks(spec):
        title = text_of(task.row, "title")
        add(f"{task.at}.title", [title], [_shown_step(n, step) for n, _at, step in steps_of(task)] if ORDER_WORDS.search(title) else [])
        holders = {f"{at}.text": criterion for at, criterion in criteria_of(task)}
        for about, text, number in _statements(task):
            sentences, targets = [], []
            for sentence in _pieces(text)[0]:
                found = [*_named_targets(subject, task, number, sentence), *_members(spec, task, holders.get(about, {}), sentence), *_notices(spec, task, sentence)]
                if found:
                    sentences.append(sentence)
                    targets += found
            add(about, sentences, targets)
        for k, change in enumerate(rows_of(task.row, "changes")):
            told = [(sentence, found) for sentence in _pieces(text_of(change, "new"))[0] if (found := _notices(spec, task, sentence))]
            add(f"{task.at}.changes[{k}].new", [sentence for sentence, _found in told], [text for _sentence, found in told for text in found])
    return hits


# --- What a command or a file takes from others ---

def _unknown_command(subject: Subject) -> list[Hit]:
    hits = []

    @cache
    def known():
        return config_commands(subject.settings())

    for task in new_tasks(subject.spec):
        makers = [out["made_by"] for _at, out in _outputs(task) if is_text(out.get("made_by"))]
        effects = {str(effect.get("step")) for effect in rows_of(task.row, "effects")}
        hits += [hit_of(subject.spec, "unknown-command", command.about, {"command": f"`{command.flat}`"}) for command in commands_of(task)
                 if not command.steps & effects and is_unknown(subject, command, makers, known)]
    return hits


_PORT = re.compile(r"(?<![A-Za-z])port\W{1,3}(\d{2,5})\b|\blocalhost:(\d{2,5})\b", re.IGNORECASE)


def _ports(text: str) -> list[str]:
    return [f"port {first or second}" for first, second in _PORT.findall(text)]


def _series(name: str) -> set[str]:
    """The number series of a name: the name with its numbers left out, and the label in front of a title, as in `Check 12: rows`."""
    label = re.match(r"([A-Za-z]+[-_]?\d{2,})(?=[-_. ])|(\D{0,30}?\d+)(?=\s*[.:)]|\s+[-–—]|\s*$)", name)
    return {re.sub(r"\d+", "<n>", text) for text in (name, *([label[0]] if label else [])) if re.search(r"\d", text)}


def _neighbor(name: str, known: list[str]) -> str:
    """A name that exists and differs from this one in its number."""
    if name in known:
        return ""
    numbers = re.findall(r"\d+", name)
    return next((other for other in known if _series(name) & _series(other) and re.findall(r"\d+", other)[:1] != numbers[:1]
                 or re.sub(r"\d+", "<n>", other) == re.sub(r"\d+", "<n>", name) and re.search(r"\d", name)), "")


def _labels(text: str) -> list[str]:
    """The headings and the first cells of the table rows of a text."""
    return titles_of(text) + _first_cells(text)


def _shared_number(subject: Subject) -> list[Hit]:
    from scaffold_plan import path_kind

    hits = []
    for task in new_tasks(subject.spec):
        if any(take.get("kind") in ("number", "port") for take in rows_of(task.row, "takes")):
            continue
        found = []
        news = [(change, text_of(change, "new")) for change in rows_of(task.row, "changes")]
        opened = _ports(" ".join([*(text for _change, text in news), *(command.flat for command in commands_of(task))]))
        for _at, out in _outputs(task):
            path, siblings = out["path"], subject.names_in(Path(out["path"]).parent.as_posix())
            made = [path] if out.get("action") in ("create", "move") and path_kind(path) != "folder" else []
            found += [(Path(file).name, _neighbor(Path(file).name, siblings)) for file in (*made, *texts_of(out, "split"))]
            text = subject.text(path) or ""
            added = [text_of(held, "name").lstrip("# ") for held in rows_of(out, "holds") if held.get("kind") in ("item", "key") or text_of(held, "name").startswith("#")]
            added += [label for change, new in news if path in _homes(task, change) for label in _labels(new) if label not in _labels(text_of(change, "old"))]
            found += [(label, _neighbor(label, _labels(text))) for label in added]
            if opened:
                texts = [subject.text((Path(path).parent / name).as_posix()) or "" for name in siblings if path_kind(name) != "media"]
                known = [port for file in texts for port in _ports(file)]
                found += [(port, _neighbor(port, known)) for port in opened]
        series = [f"{name} beside {other}" for name, other in dict(pair for pair in found if pair[1]).items()]
        if series:
            hits.append(hit_of(subject.spec, "shared-number", f"{task.at}.takes", {"series": ", ".join(series)}, needs_reason))
    return hits


def _must_stay(subject: Subject) -> list[Hit]:
    hits = []
    for task in new_tasks(subject.spec):
        found = [sentence for _about, text, _n in _statements(task) for sentence in _pieces(text)[0] if STAY_WORDS.search(sentence)]
        if found and not task.row.get("untouched"):
            hits.append(hit_of(subject.spec, "must-stay", f"{task.at}.untouched", {"found": _quoted(found)}, needs_reason))
    return hits


def _uses(spec: dict, task: TaskAt) -> list[str]:
    """The typed texts that say what a task reads: its steps, criteria and claims, the evidence of its verdicts, the files that its
    changes keep something from or search, what it looks at before an effect, and the facts that it cites. A task of version 1
    counts with all of its texts.
    """
    keys = {"verdicts": ("evidence", "recompute"), "changes": ("keeps_from", "search"), "effects": ("before", "control")}
    texts = _strings([task.row.get(key) for key in ("steps", "criteria", "claims", "facts")])
    texts += _strings([row.get(name) for key, names in keys.items() for row in rows_of(task.row, key) for name in names])
    texts += _strings(_fact(spec, task, json.dumps(task.row, ensure_ascii=False)))
    return texts if "steps" in task.row or "criteria" in task.row else [json.dumps(task.row, ensure_ascii=False)]


def _a_reader(answer: str) -> list[str]:
    nobody = names_nobody(answer) or re.match(r"\W*(?:none|nobody|no one)\b", answer, re.IGNORECASE)
    return ["the person or the later plan that reads it, or no output"] if nobody else []


def _who_reads(subject: Subject) -> list[Hit]:
    spec, hits = subject.spec, []
    tasks = [task for task, _new in all_tasks(spec)]
    handed = [text for sprint in rows_of(spec, "sprints") for session in rows_of(sprint, "sessions") for gate in rows_of(session, "gates")
              for text in _strings([gate.get("hands")])]
    handed += [row["path"] for sprint in rows_of(spec, "sprints") for row in rows_of(sprint, "sources") if is_text(row.get("path"))]
    handed += [text for item in rows_of(spec, "items") if item.get("kind") == "deliverable" for text in (*_strings(item), text_of(item, "statement"))]
    for task in new_tasks(spec):
        for at, out in _outputs(task):
            path = out["path"]
            if "Outputs" not in _path(path).split("/") or out.get("action") == "delete":
                continue
            later = [(text, other) for other in tasks[tasks.index(task) + 1:] for text in _uses(spec, other)]
            if not any(_speaks_of(text, path, task, other) for text, other in (*later, *((text, None) for text in handed))):
                hits.append(hit_of(spec, "who-reads", at, {"output": path}, _a_reader))
    return hits


def _writes(task: TaskAt, path: str, owner: TaskAt) -> bool:
    paths = [out["path"] for _at, out in _outputs(task)] + texts_of(task.row, "outputs")
    return any(_speaks_of(own, path, owner, task) for own in paths)


def _who_updates(subject: Subject) -> list[Hit]:
    spec, hits = subject.spec, []
    tasks = [task for task, _new in all_tasks(spec)]
    for task in new_tasks(spec):
        later = tasks[tasks.index(task) + 1:]
        for at, out in _outputs(task):
            columns = [part for part in rows_of(out, "holds") if part.get("kind") == "status"
                       or part.get("kind") == "column" and STATE_WORDS.search(text_of(part, "name"))]
            readers = [n for n, other in enumerate(later) if any(_speaks_of(text, out["path"], task, other) for text in _uses(spec, other))]
            between = later[:readers[-1]] if readers else []
            if out.get("action") == "create" and columns and between and not any(_writes(other, out["path"], task) for other in between):
                hits.append(hit_of(spec, "who-updates", at, {"file": out["path"], "tasks": ", ".join(other.id for other in between)}, needs_reason))
    return hits


# --- The questions ---

def _ask(qid: str, condition: Callable[[Subject], list[Hit]], words: str, goes_to: str, owes: Subject, owes_not: Subject, who: str = "session author") -> Question:
    return Question(qid, "tasks", who, condition, words, goes_to, owes, owes_not, lacking)


def _criterion(text: str, **more) -> dict:
    return {"criteria": [{"id": "C1", "text": text, **more}]}


def _step(text: str = "Sort the rows.", **more) -> dict:
    return {"steps": [{"text": text, **more}]}


def _output(path: str, action: str = "create", **more) -> dict:
    return {"outputs": [{"path": path, "action": action, **more}]}


_GUIDE = {"docs/guide.md": "# Guide\n\n## Rows\n\nA row starts with `row_key`.\n\n## Totals\n\nThe sum stands in `row_total`.\n"}
_STATUS = _output("docs/invoices.md", holds=[{"kind": "column", "name": "Status", "from": "step 1"}])
_READS_STATUS = _step(reads=[{"path": "docs/invoices.md", "use": "search"}])

TASK_QUESTIONS: tuple[Question, ...] = (
    _ask(
        "full-list", _full_list,
        "Which members does this criterion speak of? Name them, or the file or command that gives the full list, or write "
        "`one thing because ...`.",
        "`criteria[].items` or `criteria[].items_from`",
        owes=sample(_criterion("Each handler has the new line.")),
        owes_not=sample(_criterion("Each handler has the new line.", items=["print", "sort"]))),
    _ask(
        "endings", _endings,
        "In which other ways can the steps end: nothing to do, already done, refuted, blocked or not applicable? Which outputs "
        "are then not written?",
        "`criteria[].outcomes`, and `outputs[].when` through the planner",
        owes=sample({**_criterion("The invoices are sorted."), **_step("Sort the invoices if they are open.")}),
        owes_not=sample({**_criterion("The invoices are sorted."), **_step("Sort the invoices.")})),
    _ask(
        "go-on-values", _go_on_values,
        "With which values of {part} does the task go on?",
        "`reads[].only_if`",
        owes=sample(_step(reads=[{"path": "docs/review.md"}]), files={"docs/review.md": "**Verdict:** accepted\n"}),
        owes_not=sample(_step(reads=[{"path": "docs/review.md", "only_if": ["accepted"]}]), files={"docs/review.md": "**Verdict:** accepted\n"})),
    _ask(
        "who-judges", _who_judges,
        "Which of these columns or results does the runner judge: {names}? Which sentence of a listed source settles each "
        "possible value?",
        "`task.verdicts`, and `task.answers` with the read per value",
        owes=sample(_criterion("The page is clear.", checks=[{"method": "Read the page"}])),
        owes_not=sample(_criterion("The page is clear.", checks=[{"command": "grep -c Rows docs/guide.md"}]))),
    _ask(
        "data-steps", _data_steps,
        "For this step, name the source of each value, the key that joins the sources and the tool. Which classes does the total "
        "sum, which does it leave out, and when does one thing count twice?",
        "`task.answers`, and for a total also `counted`",
        owes=sample(_output("docs/invoices.md", holds=[{"kind": "column", "name": "Total", "from": "step 1"}])),
        owes_not=sample(_output("docs/invoices.md", holds=[{"kind": "column", "name": "Customer", "from": "step 1"}]))),
    _ask(
        "left-open", _left_open,
        "With the listed files alone, what must a runner still decide, look up or word alone? Type it as a read, a fact or a "
        "step, or write `none`.",
        "`reads`, `facts` or `steps`, or `task.answers`",
        owes=sample(_step("Describe the rows.")),
        owes_not=sample(_step("Sort the rows.", runs=[{"command": "python tools/sort_rows.py"}]))),
    _ask(
        "untyped-statement", _untyped_statement,
        "This text names a file, says how something behaves or designs a function: {text}. Type it as a read, a claim or a "
        "change of the kind `design`, or say why it is none.",
        "`reads`, `claims` or `changes`, or `task.answers`",
        owes=sample(_step("Follow docs/guide.md.")),
        owes_not=sample(_step("Follow docs/guide.md.", reads=[{"path": "docs/guide.md"}]))),
    _ask(
        "read-size", _read_size,
        "Which headings of {file} does step {n} need? "
        "{The name stands at line n outside the part, or the headings with their sizes.}",
        "`reads[].part`, or `whole because ...` in `task.answers`",
        owes=sample(_step("Print `row_total` and `row_key`.", reads=[{"path": "docs/guide.md", "part": "## Rows"}]), files=_GUIDE),
        owes_not=sample(_step("Print `row_key`.", reads=[{"path": "docs/guide.md", "part": "## Rows"}]), files=_GUIDE)),
    _ask(
        "true-of-target", _true_of_target,
        "The text says: {sentence}. The target holds: {outputs, checks or members}. Is the sentence true for each of them?",
        "`task.answers` with a hash of the target",
        owes=sample(_output("docs/rows.md"), _step("Take the config that task 1 has checked.")),
        owes_not=sample(_output("docs/rows.md"), _step("Take the config."))),
    _ask(
        "unknown-command", _unknown_command,
        "What does this command write, start, change outside the repository or pay for? Type it as an output or an effect, or "
        "write `nothing`.",
        "`outputs[].made_by`, `effects`, or `task.answers`",
        owes=sample(_step(runs=[{"command": "python tools/report.py"}])),
        owes_not=sample(_step(runs=[{"command": "grep -c Rows docs/guide.md"}]))),
    _ask(
        "shared-number", _shared_number,
        "Can another task or session take the same number or name from {series}?",
        "`task.takes`",
        owes=sample(_output("docs/note-2.md"), files={"docs/note-1.md": "One.\n"}),
        owes_not=sample(_output("docs/rows.md"), files={"docs/note-1.md": "One.\n"})),
    _ask(
        "must-stay", _must_stay,
        "Which paths must stay as they are, and why?",
        "`task.untouched`",
        owes=sample(_criterion("The other pages are unchanged.")),
        owes_not=sample({**_criterion("The other pages are unchanged."), "untouched": [{"path": "docs/guide.md", "why": "It is frozen"}]})),
    _ask(
        "who-reads", _who_reads,
        "Who reads {output}? Name the person or the later plan, or remove the output.",
        "`task.answers`",
        owes=sample(_output("Outputs/rows.md")),
        owes_not=sample(_output("Outputs/rows.md"), _step(reads=[{"path": "Outputs/rows.md"}]))),
    _ask(
        "who-updates", _who_updates,
        "Which of these tasks changes a state that {file} records: {tasks}?",
        "`outputs[]` of that task, or `plan.answers`",
        owes=sample(_STATUS, _output("docs/letters.md"), _READS_STATUS),
        owes_not=sample(_STATUS, _READS_STATUS), who="planner"),
)
