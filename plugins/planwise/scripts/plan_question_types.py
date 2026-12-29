"""The shared part of the questions to the author of a plan.

It holds the classes of the registry, the readers of a design file and of a spec, and the helpers
that the question files share. `plan_questions.py` asks about a design, `plan_questions_spec.py`
about the spec, and `plan_questions_tasks.py` about its tasks. `plan_question_commands.py` reads a
typed command. This module imports none of them.

A condition reads version 2 only: the plan and its items when the plan has this version, and the
tasks of each session that has it. It returns its hits through `hit_of`, which finds the answer in
`plan.answers` or `task.answers` and stores what that answer lacks.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

sys.dont_write_bytecode = True

from markdown_parser import split_row_cells

# The closed list of kinds, each with the name and the text of an example part.
KIND_EXAMPLES = {
    "code": ("totals per customer", "It reads `data/invoices.csv` and writes one total per customer to `out/totals.csv`."),
    "format": ("row of the totals file", "One row holds a customer, a total and a currency."),
    "check": ("each invoice has a customer", "It reports each row whose customer is empty."),
    "rule": ("amounts in cents", "An amount is a whole number of cents."),
    "order": ("life of an invoice", "An invoice is open, then paid, then closed."),
    "automatic action": ("nightly export", "It starts the export at midnight and writes the result to `out/export.log`."),
    "experiment": ("speed of the export", "It measures the time of one export with an index and without one."),
    "removal": ("monthly sheet", "The sheet `data/monthly.csv` goes."),
}
KINDS = tuple(KIND_EXAMPLES)
MOMENTS = ("design", "spec", "tasks")

# How a reason follows a word of an answer, as in `none because ...`.
REASON = r",?\s+because\W+\w"

# Where a word starts and ends in a text or in a name. A digit or a small letter behind it goes on with the word. An
# underscore ends it, and so does the capital of the next word, as in `deleteMany`. Both stand in a pattern without case.
WORD_STARTS = r"(?:(?<![A-Za-z0-9])|(?-i:(?<=[A-Za-z0-9])(?=[A-Z][a-z])))"
WORD_ENDS = r"(?:(?![A-Za-z0-9])|(?-i:(?<=[a-z])(?=[A-Z])))"

# The name of a file in a sentence: one with a folder, whose last part is no number, or one with a known ending.
FILE_ENDINGS = "md|txt|rst|py|js|mjs|ts|tsx|jsx|sh|ps1|rb|go|rs|java|c|h|cpp|cs|php|sql|toml|ya?ml|jsonl?|csv|tsv|ini|cfg|html|css|xml|log"
FILE_NAME = re.compile(r"(?<![\w./\\@-])(?:(?:[\w.-]+/)+(?=[\w.-]*[A-Za-z])(?!\d+(?:\.\d+)+[A-Za-z]{0,3}(?![\w.-]))[\w.-]*\w\.\w+"
                       rf"|[\w-][\w.-]*\.(?:{FILE_ENDINGS}))(?![\w/-]|\.\w)")
# Products whose names look like files.
PRODUCT_NAME = re.compile(r"(?:node|next|nuxt|nest|vue|react|angular|ember|backbone|express|three|d3|p5|chart|moment|alpine|require|discord)\.js", re.IGNORECASE)


class DesignError(ValueError):
    """A design file whose form is wrong. `errors` holds one sentence per fault."""

    def __init__(self, errors):
        self.errors = tuple(errors)
        super().__init__("\n".join(self.errors))


@dataclass(frozen=True)
class Part:
    """One design part. `text` holds what stands above its answers."""

    name: str
    kinds: tuple[str, ...]
    text: str
    answers: dict[str, str]


@dataclass(frozen=True)
class Design:
    """One design file. `answers` holds those that concern the whole design."""

    path: str
    parts: tuple[Part, ...]
    answers: dict[str, str]
    has_parts: bool
    answers_for: str | None

    def stands_for(self, path: str) -> bool:
        """True when a path names this file, or the design to which this file holds the answers."""
        about = (self.answers_for, os.path.join(os.path.dirname(self.path), self.answers_for)) if self.answers_for else ()
        return full_path(path) in map(full_path, (self.path, *about))

    def ends_in(self, path: str) -> bool:
        """True when a path is the end of the one of this file, or of the design to which it holds the answers."""
        end = os.sep + os.path.normcase(os.path.normpath(path))
        return any(full_path(own).endswith(end) for own in (self.path, self.answers_for) if own)


@dataclass(frozen=True)
class Subject:
    """All that a condition can read. A condition looks at the project through the methods only, and each of them adds what it
    looked at to `looked`. So `owed` knows which questions rest on the files of a project.
    """

    spec: dict = field(default_factory=dict)
    designs: tuple[Design, ...] = ()
    runs: list | None = None
    config: dict | None = None
    rules: tuple[str, ...] = ()
    files: dict[str, str] = field(default_factory=dict)
    looked: list[str] = field(default_factory=list, compare=False)

    def text(self, path: str) -> str | None:
        """The text of a file, or None when there is none. A sample holds its invented files in `files`."""
        self.looked.append(path)
        if path in self.files:
            return self.files[path]
        return Path(path).read_text(encoding="utf-8-sig", errors="replace") if os.path.isfile(path) else None

    def files_below(self, folder: str) -> list[str]:
        """The path of each file in a folder and in the folders below it."""
        self.looked.append(folder)
        return sorted(file.as_posix() for file in Path(folder).rglob("*") if file.is_file())

    def names_in(self, folder: str) -> list[str]:
        """The names that stand in a folder, with those of the invented files."""
        self.looked.append(folder)
        listed = os.listdir(folder) if os.path.isdir(folder) else []
        return sorted({*listed, *(Path(file).name for file in self.files if Path(file).parent == Path(folder))})

    def is_folder(self, path: str) -> bool:
        self.looked.append(path)
        return os.path.isdir(path)

    def settings(self) -> dict:
        """The given config, or that of the project. Raises OSError on a config that cannot be read."""
        if self.config is None:
            self.looked.append("the config")
        return project_config(self.config)

    def commands_in(self, folder: str) -> list[dict]:
        """The commands that lint or test the code of a folder, as `detect_verify_commands` finds them."""
        from detect_verify_commands import detect

        self.looked.append(folder)
        return detect(Path(os.path.expanduser(folder)))


@dataclass(frozen=True)
class Hit:
    """One thing that owes a question, with the evidence for the braces in the words.

    A condition that needs the plan to judge the answer puts what the answer lacks into `lacking`.
    `who` names the one who answers, when that is not the one that the question names. `designs` holds
    the designs that were read together with the one that owes the question.
    """

    about: str
    evidence: dict[str, str] = field(default_factory=dict)
    answer: str = ""
    kinds: tuple[str, ...] = ()
    lacking: tuple[str, ...] = ()
    who: str = ""
    designs: tuple[Design, ...] = field(default=(), repr=False)


def _typed(hit: Hit) -> list[str]:
    return ["the answer"] if blank(hit.answer) else []


@dataclass(frozen=True)
class Question:
    """One question. `check` returns what an answer still lacks.

    The condition of a question about a design is built from `kinds`, so `--form` and the
    condition read one list. `when` says in words what else must hold. With `any_kind` it
    is the other way round: a part of another kind owes the question too when it holds.
    """

    id: str
    moment: str
    who: str
    condition: Callable[[Subject], list[Hit]]
    words: str
    goes_to: str
    owes: Subject | None
    owes_not: Subject | None
    check: Callable[[Hit], list[str]] = _typed
    kinds: tuple[str, ...] = ()
    when: str = ""
    any_kind: bool = False
    per_design: bool = False
    example: str = ""


@dataclass(frozen=True)
class Ask:
    """One owed question. `missing` is empty when an answer settles it."""

    id: str
    who: str
    about: str
    seen: str
    words: str
    goes_to: str
    missing: tuple[str, ...]

    def line(self) -> str:
        return (f"ASK: {self.id} | {self.about} ({self.seen}) | {self.words} | missing: {'; '.join(self.missing)}"
                f" | answer: {self.goes_to}")


# --- Reading markdown ---

FENCE = re.compile(r"\s{0,3}(`{3,}|~{3,})(.*)$")
HEADING = re.compile(r"(#{1,6})\s+(.+?)\s*#*$")
_KIND = re.compile(r"\s*(?:[-*+]\s+)?(?:\*\*)?Kind(?:\*\*)?\s*:(?:\*\*)?(.*)$", re.IGNORECASE)
# A slot of a template. The citation of a fact or a claim is none, unless its id is a slot.
_SLOT = re.compile(r"\{(?!(?:fact|claim):[^{}<>\s]+\})[^{}]*\}|<[^<>]*>")
_ANSWERS_FOR = re.compile(r"(?:\*\*)?Design(?:\*\*)?:(?:\*\*)?\s*(\S.*)$")


def read_lines(text: str, left_open: list[str] | None = None):
    """Yield (line, fenced) without comments. A comment starts a line or ends one.

    `left_open` takes the line that opens a fence or a comment without an end.
    """
    fence = None
    hidden = False
    opened = ""
    for line in text.splitlines():
        if fence:
            mark = FENCE.match(line)
            if mark and mark[1].startswith(fence) and not mark[2].strip():
                fence = None
            yield line, True
            continue
        if hidden or line.lstrip().startswith("<!--"):
            opened = opened if hidden else line
            _, closed, line = line.partition("-->")
            hidden = not closed
            if hidden or not line.strip():
                continue
        line = re.sub(r"\s*<!--((?!-->).)*-->\s*$", "", line)
        mark = FENCE.match(line)
        if mark and not (mark[1][0] == "`" and "`" in mark[2]):
            fence, opened = mark[1], line
            yield line, True
            continue
        yield line, False
    if (fence or hidden) and left_open is not None:
        left_open.append(opened.strip())


def plain(text: str) -> str:
    return text.strip().strip("`*").strip()


def blank(text: str) -> bool:
    """True for a text that says nothing: no word, a slot of a template, or a promise."""
    said = " ".join(line for line, _ in read_lines(text)).strip()
    return not re.search(r"\w", _SLOT.sub("", said)) or plain(said).lower() in ("tbd", "todo")


def one_word(text: str) -> str:
    return plain(text.strip().rstrip(".")).lower()


def names_nobody(text: str) -> bool:
    return blank(text) or one_word(text) in ("none", "nobody", "nothing", "unknown", "no one")


def read_table(answer: str, columns: tuple[str, ...]) -> tuple[list[dict[str, str]], list[str]]:
    """The rows of each table with these columns, and what the tables lack."""
    rows, problems = [], []
    header, body, found = None, False, False
    for line, fenced in read_lines(answer):
        if fenced or "|" not in line:
            header, body = None, False
            continue
        cells = split_row_cells(line)
        if header is None:
            header = [plain(cell).lower() for cell in cells]
            known = all(column.lower() in header for column in columns)
            found = found or known
        elif not body:
            body = True
            if not all(re.fullmatch(r":?-+:?", cell) for cell in cells):
                header, body = None, False
        elif not known:
            continue
        elif len(cells) != len(header):
            problems.append(f"the row `{cells[0]}` has {len(cells)} cells and its table has {len(header)} columns")
        else:
            row = dict(zip(header, cells, strict=True))
            rows.append({column: row[column.lower()] for column in columns})
    if not found:
        problems.append(f"a table with the columns {', '.join(columns)}")
    elif not rows and not problems:
        problems.append(f"a row in the table with the columns {', '.join(columns)}")
    return rows, problems


def empty_cells(rows: list[dict[str, str]]) -> list[str]:
    return [f"the cell {column} of the row `{next(iter(row.values()))}`"
            for row in rows for column, cell in row.items() if blank(cell)]


def labelled(answer: str, labels: tuple[str, ...]) -> dict[str, str]:
    """The text behind each `<label>:`. It ends at the next label, a table or an empty line."""
    names = "|".join(re.escape(label) for label in sorted(labels, key=len, reverse=True))
    start = re.compile(rf"\s*(?:[-*+]\s+)?(?:\*\*)?({names})(?:\*\*)?\s*:(?:\*\*)?\s*(.*)$", re.IGNORECASE)
    fields: dict[str, str] = {}
    current = None
    for line, fenced in read_lines(answer):
        match = None if fenced else start.match(line)
        if match:
            current = match[1].lower()
            fields[current] = match[2].strip()
        elif current and fenced:
            if not FENCE.match(line):
                fields[current] = f"{fields[current]} {line.strip()}".strip()
        elif not line.strip():
            current = current if current and not fields[current] else None
        elif line.lstrip().startswith("|"):
            current = None
        elif current:
            fields[current] = f"{fields[current]} {line.strip()}".strip()
    return fields


def lacking_lines(fields: dict[str, str], labels: tuple[str, ...]) -> list[str]:
    return [f"line `{label}:`" for label in labels if blank(fields.get(label, ""))]


# --- Reading the project and its designs ---

def project_config(config: dict | None) -> dict:
    """The given config, or that of the project in the working folder. Raises OSError on a config that cannot be read."""
    if config is not None:
        return config
    import config_loader

    path = config_loader.find_config_upward(Path.cwd())
    try:
        return config_loader.load_config(config_path=path) if path else {}
    except Exception as error:
        raise OSError(f"the config {path}: {error}") from error


def design_files(spec: dict) -> list[str]:
    """The design files that a spec names. The lint of the spec reports a value of another type."""
    files = spec.get("design")
    if is_text(files):
        return [] if files.lower().startswith("none because") else [files]
    return texts_of(spec, "design")


def parse_design(text: str, path: str) -> tuple[Design, list[str]]:
    """Read a design and return it with the faults of its form."""
    errors: list[str] = []
    parts: list[dict] = []
    whole: dict[str, list[str]] = {}
    left_open: list[str] = []
    section, sink, has_parts = None, None, False
    for line, fenced in read_lines(text, left_open):
        heading = None if fenced else HEADING.match(line)
        level = len(heading[1]) if heading else 0
        title = plain(heading[2]) if heading else ""
        if level == 2:
            section, sink = title.lower(), None
            has_parts = has_parts or section == "design parts"
        elif section == "design parts" and level == 3:
            sink = []
            parts.append({"name": title, "text": sink, "answers": {}})
        elif section == "design parts" and level == 4 and parts:
            sink = parts[-1]["answers"].setdefault(title, [])
        elif section == "design questions" and level == 3:
            sink = whole.setdefault(title, [])
        elif sink is not None:
            sink.append(line)

    errors += [f"{path}: a fence or a comment never closes and hides all lines behind it: `{line.strip('`')}`" for line in left_open]
    made: list[Part] = []
    for part in parts:
        name = part["name"]
        where = f"{path}: the part `{name}`"
        if name in [other.name for other in made]:
            errors.append(f"{path}: two parts have the name `{name}`")
        body = "\n".join(part["text"])
        kind = next((match[1] for line, fenced in read_lines(body) if not fenced and (match := _KIND.match(line))), "")
        kinds = tuple(dict.fromkeys(plain(word).lower() for word in kind.split(",") if plain(word)))
        if not kinds:
            errors.append(f"{where} has no kind. Add a line `**Kind:** <kind>` with one of: {', '.join(KINDS)}")
        errors += [f"{where} has the kind `{word}`. The kinds are: {', '.join(KINDS)}" for word in kinds if word not in KINDS]
        made.append(Part(name, kinds, body, {key: "\n".join(value) for key, value in part["answers"].items()}))
    if has_parts and not made:
        errors.append(f"{path}: `## Design Parts` holds no part. Add a `### <name>` heading for each one")

    first = next((line for line, _ in read_lines(text) if line.strip()), "")
    names = _ANSWERS_FOR.match(first.strip())
    answers = {key: "\n".join(value) for key, value in whole.items()}
    return Design(path, tuple(made), answers, has_parts, plain(names[1]) if names else None), errors


def without_answers(text: str) -> str:
    """The text of a design without its form: the line that names another design, the kinds and the answers.

    A file without `## Design Parts` keeps its whole text.
    """
    kept, section, in_part, answer, kind, begun, has_parts = [], "", False, False, False, False, False
    for line, fenced in read_lines(text):
        heading = None if fenced else HEADING.match(line)
        level = len(heading[1]) if heading else 0
        if level == 2:
            section = plain(heading[2]).lower()
            in_part, answer, has_parts = False, section == "design questions", has_parts or section == "design parts"
        elif level == 3 and section == "design parts":
            in_part, answer, kind = True, False, True
        elif level == 4 and in_part:
            answer = True
        names_design = not begun and bool(_ANSWERS_FOR.match(line.strip()))
        begun = begun or bool(line.strip())
        if answer or names_design:
            continue
        if in_part and kind and not fenced and _KIND.match(line):
            kind = False
            continue
        kept.append(line)
    return "\n".join(kept) if has_parts else text


# --- Reading the spec ---

@dataclass(frozen=True)
class TaskAt:
    """One task of version 2, with the path of its fields and its id."""

    at: str
    id: str
    row: dict


def is_text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def rows_of(holder: dict, key: str) -> list[dict]:
    """The objects of a list. The lint of the spec reports a value of another type."""
    value = holder.get(key)
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def texts_of(holder: dict, key: str) -> list[str]:
    value = holder.get(key)
    return [text for text in value if is_text(text)] if isinstance(value, list) else []


def text_of(holder: dict, key: str) -> str:
    return holder[key] if is_text(holder.get(key)) else ""


def part_of(read: dict) -> str:
    """The part of a file that a read or a source names, or an empty text for the whole file."""
    part = text_of(read, "part")
    return "" if one_word(part) == "whole file" else part


def is_new(spec: dict) -> bool:
    return spec.get("spec_version") == 2


def all_tasks(spec: dict) -> list[tuple[TaskAt, bool]]:
    """Each task of the plan, and whether its session has version 2."""
    found = []
    for a, sprint in enumerate(rows_of(spec, "sprints")):
        for b, session in enumerate(rows_of(sprint, "sessions")):
            for c, task in enumerate(rows_of(session, "tasks")):
                numbers = [str(row.get("number")).zfill(2) for row in (sprint, session, task)]
                found.append((TaskAt(f"sprint[{a}].session[{b}].task[{c}]", f"{spec.get('abbrev')}-S{'-'.join(numbers)}", task),
                              session.get("spec_version", spec.get("spec_version")) == 2))
    return found


def new_tasks(spec: dict) -> list[TaskAt]:
    return [task for task, new in all_tasks(spec) if new]


def steps_of(task: TaskAt) -> list[tuple[int, str, dict]]:
    """(number, path, step) of each step."""
    return [(n, f"{task.at}.steps[{n - 1}]", step) for n, step in enumerate(rows_of(task.row, "steps"), 1)]


def criteria_of(task: TaskAt) -> list[tuple[str, dict]]:
    return [(f"{task.at}.criteria[{n}]", criterion) for n, criterion in enumerate(rows_of(task.row, "criteria"))]


def checks_of(task: TaskAt, step: dict) -> list[dict]:
    """The checks that a step runs. The id of a criterion stands for all of its checks."""
    named = texts_of(step, "checks")
    return [check for _at, criterion in criteria_of(task) for check in rows_of(criterion, "checks")
            if check.get("id") in named or criterion.get("id") in named]


def place_of(about: str, at: str = "") -> str:
    """One spelling for the path of a field. A path starts at the object that holds the answer, `at`, or at the plan."""
    text = re.sub(r"\b(sprint|session|task)s\[", r"\1[", about.strip().removeprefix("plan."))
    if not at or text.startswith("sprint[") or not re.match(r"\w+(?:[.\[]|$)", text):
        return text
    word, _, rest = text.partition(".")
    size = {"sprint": 1, "session": 2, "task": 3}.get(word)
    return ".".join([*at.split(".")[:size], *([rest] if rest else [])] if size else [at, text])


def answers_to(spec: dict, qid: str) -> list[tuple[str, str, str]]:
    """(about, the place of that, answer) for each answer to one question."""
    holders = [("", spec)] if is_new(spec) else []
    holders += [(task.at, task.row) for task in new_tasks(spec)]
    return [(row["about"], place_of(row["about"], at), row["answer"]) for at, holder in holders for row in rows_of(holder, "answers")
            if row.get("ask") == qid and is_text(row.get("about")) and is_text(row.get("answer"))]


def hit_of(spec: dict, qid: str, about: str, evidence: dict[str, str], lacks: Callable[[str], list[str]] | None = None, typed: str = "",
           who: str = "") -> Hit:
    """The hit of one thing. `typed` is the field that answers the question too, and `lacks` says what an answer still lacks."""
    given = [text for named, place, text in answers_to(spec, qid) if about in (named, place) and not blank(text)]
    answer = typed or (given[0] if given else "")
    lacking = ["the answer"] if blank(answer) else lacks(answer) if lacks else []
    return Hit(about, evidence, answer, lacking=tuple(lacking), who=who)


def needs_reason(answer: str) -> list[str]:
    return ["the reason, because the answer names nothing"] if names_nobody(answer) else []


def known_task(spec: dict, text: str) -> bool:
    """True when a text names a task of the plan, by its full id or by its numbers, such as `S01-02-03`."""
    named = set(re.findall(r"(?<![\w-])(?:[A-Z][A-Z0-9-]*-)?S\d+-\d+-\d+(?![\w-])", text))
    return any(name in (task.id, task.id.removeprefix(f"{spec.get('abbrev')}-")) for name in named for task, _ in all_tasks(spec))


# --- Comparing texts ---

def words_of(text: str) -> str:
    """The words of a text in one form, so that marks, line breaks and table bars do not count."""
    return " ".join(re.findall(r"\w+", text.lower().replace("_", " ")))


def within(words: str, text: str) -> bool:
    return bool(words) and f" {words} " in f" {text} "


def files_in(text: str, subject: Subject) -> list[str]:
    """The files that a text names. The name of a product such as Node.js counts only where such a file stands."""
    return [name for name in FILE_NAME.findall(text) if not PRODUCT_NAME.fullmatch(name) or subject.text(name) is not None]


def full_path(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def titles_of(text: str) -> list[str]:
    """The headings of a text without their marks."""
    return [match[2] for line, fenced in read_lines(text) if not fenced and (match := HEADING.match(line))]


def section_of(text: str, heading: str) -> str:
    """The text below a heading, up to the next one of its level."""
    level, found = 0, []
    for line, fenced in read_lines(text):
        title = None if fenced else HEADING.match(line)
        if title and level and len(title[1]) <= level:
            break
        if title and not level and words_of(title[2]) == words_of(heading):
            level = len(title[1])
        elif level:
            found.append(line)
    return "\n".join(found)


def exact_text(change: dict) -> bool:
    """True for a change whose texts leave nothing to write.

    A single name says nothing about the code behind it, except where the change only takes a name or a place away.
    """
    kind = text_of(change, "kind")
    texts = [change.get(key) for key in ({"add": ("new",), "remove": ("old",)}.get(kind, ("old", "new")))]
    if kind == "design" or not all(is_text(text) for text in texts):
        return False
    return kind in ("rename", "move", "remove") or len(texts[-1].split()) > 1


# --- The entries of the registry ---

def lacking(hit: Hit) -> list[str]:
    return list(hit.lacking)


def sample(*tasks: dict, config: dict | None = None, files: dict[str, str] | None = None, runs: list | None = None, **more) -> Subject:
    """An invented plan of version 2 with these tasks in one session, in a project with these files."""
    numbered = [{"number": n, **task} for n, task in enumerate(tasks, 1)]
    spec = {"spec_version": 2, "abbrev": "SHOP", "sprints": [{"number": 1, "sessions": [{"number": 1, "tasks": numbered}]}], **more}
    return Subject(spec=spec, config=config or {}, files=files or {}, runs=runs)
