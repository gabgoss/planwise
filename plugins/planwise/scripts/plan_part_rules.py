#!/usr/bin/env python3
"""Find the place of a named part in a file, and refuse a part that its file lacks or holds more than once.

* `find_part(source, part, literal=False)`: the places of a part as a list of `(first line, last line)`, counted from 1. `source` is the
  path of a file, or a list of the texts that an earlier task promises, and then the numbers count these texts. No hit gives an empty list.
* `part_span(path, part)`: the lines that a reader of a part takes in as `(first line, last line)`, or None. A heading has its section, a symbol the block that
  it defines, and other words the paragraph around them, or the lines up to the bracket that closes the one that they open.
* `PartFinder(spec, root, tasks).look(path, part, up)`: a `Look` at the file that a task finds: the file of today, read at its old path when
  an earlier task moves it, and the parts that the task and the earlier ones promise in `holds`, `new` and `keeps`.
* `lost_parts(spec, config, root, tasks)`: `(place in the spec, message)` for each part at fault. `tasks` is the walk of `plan_fields.py`.
* `unpromised(spec, tasks)`: the same pairs for what a task reads from an earlier one. A read of a file that an earlier task creates owes `part`,
  unless its `use` says that the runner does not take the text in. It owes `if_absent` when the file may not exist: its output has `when` or `split`, a gate
  skips its task, or an outcome that says `blocked`, `skipped` or `not written` sends the work on. An output that another task reads names a part of itself, in
  `holds` or in a change.
* `parts` and `promises`: the rules of `resolve` that give these messages. The check `lost-part` of `plan_checks.py` calls both functions.

How a part is read:

1. `## Rows` is a heading outside a fence, with this level and these words. Its place runs to the next heading of the same or a higher level.
2. `"The rows"` are quoted words. They can run over a line break, and they never stand inside a longer word.
3. `load_rows`, `load_rows(path)` or `Table.load` is a symbol. A definition wins over a use, and an outer one over a nested one.
   `Table.load` is the `load` inside of `Table`, or in Go and Rust the method for `Table` that stands outside of it. In a file with headings a heading or a column with these words wins.
4. Other words are searched as they stand. With `literal`, quotes belong to the text.

What the rule tests: `part` of a read, a source and an item, `old` of a change, `section` of an edit, and the symbol in `wired_at`, in a
`convention` and in `cases[].test`. A part below `{plugin_root}` stands in the installed plugin, and also in the copy that the task edits.

What it cannot see: an outcome that skips a file in other words; a test in a file that its own task or a later one writes, because the case itself says that this test is new; a file that
a task of version 1 writes; a method that a class inherits; the rest of a block behind a text whose lines start further left; and a list entry that goes on behind an empty line.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import json
import os
import posixpath
import re
from bisect import bisect_right
from collections import namedtuple
from pathlib import Path

from plan_fields import _files, _plain, caller_of, is_caller_path

PLUGIN = Path(__file__).resolve().parent.parent
PLUGIN_PATH_RE = re.compile(r"\{plugin_root\}[/\\]+(.+)")
LONGEST_LINE = 2000  # a longer line is generated text, in which nobody defines a name
LARGEST_FILE = 512 * 1024  # the bytes of a file that the search for another holder reads
MODIFIERS = (r"(?:(?:export|default|async|public|private|protected|internal|static|abstract|override|virtual|final|sealed|partial|unsafe|readonly|declare|local|"
             r"pub(?:\s*\([^()]*\))?|extern(?:\s+\"[^\"]*\")?|const(?=\s(?:[\w\s]|\"[^\"]*\")*?\b(?:fn|enum)\s))\s+)")
DEFINES = r"(?:def|class|function\*?|func|fn|interface|type|struct|enum|trait|record|module|namespace|TABLE|VIEW)"
SYMBOL_RE = re.compile(rf"{MODIFIERS}*(?:(?:{DEFINES}|const|let|var)\s+)?([\w$@.:-]*[\w$])(?:\([^()]*\))?:?")
KIND_WORDS = r"(?:heading|section|part|symbol|function|method|class|table|column|row|key|field|line|list|item|paragraph)"
# The word that says what a part is stands behind its name, or in front of it.
SAID_RES = (re.compile(rf"(?:the\s+)?(\S.*?)\s+{KIND_WORDS}", re.IGNORECASE), re.compile(rf"(?:the\s+)?{KIND_WORDS}\s+(\S.*)", re.IGNORECASE))
QUOTED_RE = re.compile(r"[\"'\u201c](.*\S.*)[\"'\u201d]", re.DOTALL)
# The kinds of a change whose `old` can stand in many places, because the change treats each of them.
EACH_PLACE = ("rename", "change signature")

# `state` is one, none, several, or open when nobody can tell. `file` is the path on the disk, `writers` holds (task, texts).
Look = namedtuple("Look", "state places file writers")


# ---- the places of a part in a text

def text_lines(path):
    """The lines of a file, whatever its line ends and its encoding, or None when nobody can read it."""
    try:
        data = Path(path).read_bytes()
    except (OSError, ValueError):
        return None
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = data.decode("utf-16", errors="replace")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")
    return _lines(text)


def _lines(text):
    lines = re.split(r"\r\n|\r|\n", text)
    return lines[:-1] if lines[-1] == "" else lines


def find_part(source, part, literal=False):
    """The (first line, last line) of each place of a part."""
    from plan_change_rules import HEADING_FILES
    if isinstance(source, (str, os.PathLike)):
        path = Path(source)
        lines, ending = text_lines(path), path.suffix.lower()
        if lines and ending in (".csv", ".tsv") and part.strip().strip("`\"") in [cell.strip().strip('"') for cell in re.split(r"[,;\t]", lines[0])]:
            return [(1, 1)]
        return _places(lines or [], part, ending in HEADING_FILES, path.stem, literal)
    return [(k, k) for k, text in enumerate(source, 1) if _promises(text, part, literal)]


def part_span(path, part):
    """(first line, last line) of what a reader of a part takes in, for the first place of the part. None: nobody finds it, or it is the column of a sheet."""
    from markdown_parser import fenced_lines
    from plan_change_rules import HEADING_FILES, _headings
    path = Path(path)
    lines, marked = text_lines(path) or [], path.suffix.lower() in HEADING_FILES
    words, quoted, hits = _found(lines, part, marked, path.stem)
    if not hits or path.suffix.lower() in (".csv", ".tsv"):
        return None
    first, last = hits[0]
    titles = _headings(lines, fenced_lines(lines)) if marked else []
    if title := next((title for title in titles if title[0] + 1 == first), None):
        return _section(title, titles, lines)
    form = SYMBOL_RE.fullmatch(words) if not quoted else None
    if form and _defined_at(lines[first - 1:first], re.split(r"::|\.", form[1])[-1]):
        last = max(_block(lines, first - 1), first - 1 + (_closed_at(lines[first - 1:], lines[first - 1].strip()) or 0))
        if path.suffix.lower() in (".yml", ".yaml") and not lines[first - 1].lstrip().startswith("- "):  # the entries of a list can stand as deep as its key
            depth = _depth(lines[first - 1])
            last = next((k for k in range(first, len(lines)) if lines[k].strip() and _depth(lines[k]) <= depth
                         and not (_depth(lines[k]) == depth and lines[k].lstrip().startswith("- "))), len(lines))
        while not lines[last - 1].strip():
            last -= 1
        return first, last
    if end := _closed_at(lines[first - 1:], words):
        return first, first - 1 + end
    while first > 1 and lines[first - 2].strip():
        first -= 1
    while last < len(lines) and lines[last].strip():
        last += 1
    return first, last


def _closed_at(lines, words):
    """The number of the line with the bracket that closes the first one which these words leave open, or None. A bracket in a quoted text does not count."""
    def brackets(text):
        return [m for m in re.finditer(r"\"(?:\\.|[^\"\\\n])*\"|(?<!\w)'(?:\\.|[^'\\\n])*'|[\[\](){}]", text) if len(m[0]) == 1]

    waiting = []
    for m in brackets(words):
        if m[0] in "[({":
            waiting.append(m[0])
        elif waiting:
            waiting.pop()
    text = "\n".join(lines)
    start = re.search(words_form(words), text) if waiting else None
    if not start:
        return None
    opens, depth = waiting[0], waiting.count(waiting[0])
    closes = {"[": "]", "(": ")", "{": "}"}[opens]
    for m in brackets(text[start.end():]):
        depth += (m[0] == opens) - (m[0] == closes)
        if not depth:
            return text.count("\n", 0, start.end() + m.start()) + 1
    return None


def _promises(text, part, literal):
    """A promised text holds the part, or a part in free words, such as `the Owner column`, names the promised one."""
    from plan_change_rules import _headings
    from scaffold_plan import _names_part
    name = text.strip().strip("`")
    return bool(_places(_lines(text), part, True, "", literal)) or bool(
        name and "\n" not in name and not QUOTED_RE.fullmatch(part.strip()) and not _headings([part.strip()], ()) and _names_part(part, name))


def _spellings(part, literal):
    """(words, whether quotes stood around them) for each way to read a part, the most exact one first."""
    text = part.strip()
    quoted = QUOTED_RE.fullmatch(text)
    if literal or not quoted:
        yield text, literal and not SYMBOL_RE.fullmatch(text) and not text.startswith("#")
    if quoted:
        yield quoted[1].strip(), True
        return
    said = [form[1] for form in (pattern.fullmatch(text) for pattern in SAID_RES) if form] if not text.startswith("#") else []
    for words in (text, *said):
        bare = words.strip().strip("`")
        if bare and bare != text:
            yield (QUOTED_RE.fullmatch(bare) or [None, bare])[1], bool(QUOTED_RE.fullmatch(bare))


def _found(lines, part, marked, stem, literal=False):
    """(the words, whether quotes stood around them, their places) for the first way to read a part that has a hit."""
    return next(((words, quoted, hits) for words, quoted in _spellings(part, literal) if (hits := _search(lines, words, quoted, marked, stem))), ("", False, []))


def _places(lines, part, marked, stem, literal=False):
    return _found(lines, part, marked, stem, literal)[2]


def _search(lines, words, quoted, marked, stem):
    from markdown_parser import fenced_lines
    from plan_change_rules import _headings
    from scaffold_plan import _flat, _heading_words
    if marked and "\n" not in words:
        titles, wanted = _headings(lines, fenced_lines(lines)), _headings([words], ())
        if wanted:
            hits = [title for title in titles if (title[1], _flat(title[2])) == (wanted[0][1], _flat(wanted[0][2]))]
            if hits or not quoted:
                return [_section(title, titles, lines) for title in hits]
        elif not quoted:
            name = _flat(_heading_words(words))
            hits = [title for title in titles if _flat(title[2]) == name]
            if not hits and (columns := _columns(lines, name)):
                return columns
            if not hits and re.search(r"\s|\d", name):  # `Step 4` for `### Step 4: Commit`
                hits = [title for title in titles if re.match(rf"{re.escape(name)}(?![\w.]*\w)", _flat(title[2]), re.IGNORECASE)]
            if hits:
                return [_section(title, titles, lines) for title in hits]
    form = SYMBOL_RE.fullmatch(words) if not quoted else None
    if form and re.search(r"\s", words[:form.start(1)]) and len(typed := _words(lines, words)) == 1:
        return typed  # a whole line of code, such as `def load(path):`
    hits = [(k + 1, k + 1) for k in _symbol(lines, form[1], stem)] if form else []
    return hits or _words(lines, words)


def _section(title, titles, lines):
    """The lines of a heading and of all that stands below it."""
    return title[0] + 1, next((k for k, level, _words in titles if k > title[0] and level <= title[1]), len(lines))


def _columns(lines, name):
    from markdown_parser import split_row_cells
    return [(k + 1, k + 1) for k, line in enumerate(lines[:-1]) if line.lstrip().startswith("|") and re.fullmatch(r"\s*\|[\s|:-]*-[\s|:-]*", lines[k + 1])
            and name in [cell.strip().strip("`*").strip() for cell in split_row_cells(line)]]


def words_form(words):
    """The pattern of these words. A run of blanks stands for any other one, and for the mark of a quote at the start of a line."""
    front, back = (r"(?<!\w)" if re.match(r"\w", words.strip()) else ""), (r"(?!\w)" if re.search(r"\w$", words.strip()) else "")
    return front + r"\s+(?:>\s+)*".join(map(re.escape, words.split())) + back


def _words(lines, words):
    """Each place of these words."""
    if not words.strip():
        return []
    text, starts = "\n".join(lines), [0]
    for line in lines[:-1]:
        starts.append(starts[-1] + len(line) + 1)
    return [(bisect_right(starts, m.start()), bisect_right(starts, m.end() - 1))
            for m in re.finditer(words_form(words), text)]


def _tiers(name):
    """The forms of a definition, in groups: a word such as `def` or a function with a body, an assignment, and a key. Of two hits with one
    indent the earlier group wins."""
    n = re.escape(name)
    front = rf"\s*(?:-\s+)?{MODIFIERS}*(?:(?:const|let|var)\s+)?[\"'`$\[]*{n}[\"'`\]]*\s*(?::[^=:]+)?"
    return ([rf"\s*{MODIFIERS}*(?:CREATE\s+)?{DEFINES}\s+(?:\([^()]*\)\s*)?[`\"\[]?{n}(?!\w)",
             rf"\s*{MODIFIERS}*(?:[\w<>\[\],.?*&]+\s+)?{n}\s*\([^;]*\)[^;(){{}}]*\{{\s*$",
             rf"\s*{MODIFIERS}+(?:[\w<>\[\],.?*&]+\s+)?{n}\s*\("], [rf"{front}(?::=|=)(?![=:>~])(?!.*,\s*$)"], [rf"{front}(?::=|:|=)(?![=:>~])"])


def _depth(line):
    return len(line) - len(line.lstrip())


def _defined_at(lines, name):
    """The lines that define a name, and of nested definitions only the outer ones. A function of Go stands in front of a method."""
    near = [k for k, line in enumerate(lines) if name in line and len(line) <= LONGEST_LINE]
    tiers, ranks = _tiers(name) if near else (), {}
    for k in near:
        tier = next((n for n, forms in enumerate(tiers) if any(re.match(form, lines[k]) for form in forms)), None)
        if tier is not None:
            ranks[k] = (_depth(lines[k]), GO_METHOD_RE.match(lines[k]) is not None, tier)
    if any(rank[2] == 0 for rank in ranks.values()):  # `load: it reads` in a comment looks like a key
        ranks = {k: rank for k, rank in ranks.items() if rank[2] < 2}
    return [k for k in ranks if ranks[k] == min(ranks.values())]


# The start of a method of Go up to its receiver, and the head of a block of Rust up to its type.
GO_METHOD_RE = re.compile(r"\s*func\s+\(")
RUST_HEAD = r"\s*(?:unsafe\s+)?impl\b(?:\s*<.*?>)?\s+"


def _outside(lines, kind, name):
    """The lines of a method that stands outside of its type: a `func` of Go with this receiver, or a member of an `impl` of Rust for this type."""
    kind = re.escape(kind)
    receiver = re.compile(rf"{GO_METHOD_RE.pattern}\s*(?:\w+\s+)?\*?\s*{kind}\s*(?:\[[^\]]*\])?\s*\)\s*{re.escape(name)}(?!\w)")
    if hits := [k for k, line in enumerate(lines) if len(line) <= LONGEST_LINE and receiver.match(line)]:
        return hits
    path = rf"(?:\w+::)*{kind}(?![\w:])"
    # The own block of a type wins over the block of a trait, as in Rust.
    for head in (rf"{RUST_HEAD}{path}(?!\s*(?:<.*>)?\s+for\s+[\w&(\[])", rf"{RUST_HEAD}\S.*\sfor\s+(?:&\s*(?:'\w+\s+)?(?:mut\s+)?)?{path}"):
        found = []
        for k in (k for k, line in enumerate(lines) if len(line) <= LONGEST_LINE and re.match(head, line)):
            opens = next((n for n in range(k, len(lines)) if "{" in lines[n]), k)  # `where` can stand between the head and the bracket
            found += [opens + n for n in _defined_at(lines[opens:_block(lines, opens)], name)]
        if found:
            return sorted(set(found))
    return []


def _symbol(lines, name, stem):
    """The lines that define a symbol, or else those that hold it as a word of its own."""
    if hits := _defined_at(lines, name):
        return hits
    *scopes, last = [piece for piece in re.split(r"::|\.", name) if piece]
    inside = around = [(0, len(lines))]
    for scope in scopes if all(re.fullmatch(r"[\w$-]+", piece) for piece in (*scopes, last)) else ():
        found = [(start + k, start + _block(lines[start:end], k)) for start, end in inside for k in _defined_at(lines[start:end], scope)]
        around = inside
        if not found and scope != stem:
            # A type of another file can have its methods here.
            inside, around = [], around if scope is scopes[-1] else []
            break
        inside = found or inside
    if scopes and (hits := sorted({start + k for start, end in inside for k in _defined_at(lines[start:end], last)})):
        return hits
    if scopes and (hits := sorted({start + k for start, end in around for k in _outside(lines[start:end], scopes[-1], last)})):
        return hits
    whole = re.compile(rf"(?<!\w)(?<!\w-){re.escape(name)}(?!\w)(?!-\w)")
    return [k for k, line in enumerate(lines) if name in line and whole.search(line)]


def _block(lines, start):
    """The end of a definition: the next line that is indented no deeper and closes no bracket."""
    return next((k for k in range(start + 1, len(lines)) if lines[k].strip() and _depth(lines[k]) <= _depth(lines[start]) and lines[k].lstrip()[0] not in ")]}{"), len(lines))


# ---- the file that a task finds

class PartFinder:
    """What stands in a file when a task starts, by the disk of today and by the fields of the tasks before it."""

    def __init__(self, spec, root, tasks):
        import scaffold_plan as sp
        self.root = root
        self.tasks = {sp._numbered_id(up, up["task"]): up for kind, _where, up in tasks if kind == "task"}
        self.acts = tasks[-1][2]["site"].acts if tasks else []

    def promised(self, act):
        """(the texts that a task promises for an output, the texts that it takes away)."""
        import scaffold_plan as sp
        up, out = self.tasks[act.task], act.out
        changes = [change for change in sp._rows(up["task"], "changes") if any(own is out for own in sp._home_outputs(change, up["task"], up))]
        texts = [part.get("name") for part in sp._rows(out, "holds")] + [change.get("new") for change in changes]
        texts += [re.split(r"\s*(?:->|\u2192)\s*", entry)[0] for change in changes for entry in sp._spec_strings(change.get("keeps"))]
        return [_plain(text, up) for text in texts if sp._is_text(text)], [_plain(change["old"], up) for change in changes if sp._is_text(change.get("old"))]

    def history(self, path, up, every=False):
        """(the path on the disk of today or None, [(task, its texts, what it takes away)], whether nobody can tell). `every` counts each task of the plan."""
        import scaffold_plan as sp
        own = sp._numbered_id(up, up["task"]) if up.get("task") else None
        acts, key = self.acts if every else up["site"].acts, sp._file_key(path, up)
        k, writers, seen = len(acts), [], set()
        while k:
            k -= 1
            act, rest = acts[k], sp._below(key, acts[k].key)
            if rest is None or act.done or (act.task == own and act.kind == "remove"):
                continue
            if act.kind == "name" or (act.out is not None and act.task not in self.tasks):
                return key, writers, True
            if act.kind == "remove":
                return None, writers, False
            if act.out is not None and id(act.out) not in seen:
                seen.add(id(act.out))
                writers.append((act.task, *self.promised(act)))
            if act.kind == "create" and not rest:
                return None, writers, False
            if act.source:
                key, k = act.source[0] + rest, act.source[1]
            elif act.kind == "bring":  # a part of a split comes from the file that is split
                key = sp._file_key(_plain(act.out["path"], self.tasks[act.task]), self.tasks[act.task])
        return key, writers, False

    def look(self, path, part, up, literal=False, every=False):
        """A `Look` at one part of a file."""
        key, writers, unknown = self.history(path, up, every)
        file = self.root / key if key and self.root else None
        file = file if file and file.is_file() else None
        places = find_part(file, part, literal) if file else []
        promises = any(find_part(texts, part, literal) for _task, texts, _old in writers)
        if len(places) > 1:  # an earlier task can take one of the places away
            taken = any(find_part(old, part, literal) for task, _texts, old in writers if up.get("task") is not self.tasks[task]["task"])
            return Look("open" if taken else "several", places, file, writers)
        state = "one" if places or promises else "open" if unknown or not (file or writers) else "none"
        return Look(state, places, file, writers)


# ---- the rule

def _shown(text):
    text = " ".join(str(text).split())
    return text if len(text) <= 100 else f"{text[:97]}..."


def _numbers(places):
    lines = sorted({first for first, _last in places})
    return f"line {lines[0]}" if len(lines) == 1 else f"lines {', '.join(map(str, lines[:-1]))} and {lines[-1]}"


class _Test:
    """Look each named part up, and collect the faults."""

    def __init__(self, spec, config, root, tasks):
        self.finder, self.config, self.root, self.names, self.found = PartFinder(spec, root, tasks), config, root, None, []

    def one(self, at, key, path, part, up, literal=False, every=False):
        """Test one part of one file."""
        import scaffold_plan as sp
        if not (sp._is_text(path) and sp._is_text(part)):
            return
        path, part = _plain(path.strip(), up), _plain(part, up).strip()
        if installed := PLUGIN_PATH_RE.fullmatch(path):
            self.installed(at, key, installed[1].replace("\\", "/"), part, up)
        elif self.readable(path):
            self.tell(at, key, path, part, self.finder.look(path, part, up, literal, every))

    @staticmethod
    def readable(path):
        from scaffold_plan import path_kind
        return not re.search(r"[*?{]", path) and path_kind(path) not in ("folder", "media")

    def tell(self, at, key, path, part, look, where=""):
        if look.state not in ("none", "several"):
            return
        name = f"{path}{where}"
        if look.file and self.root and look.file.is_relative_to(self.root) and look.writers and not look.file.as_posix().endswith(path.replace("\\", "/")):
            name += f" (today {look.file.relative_to(self.root).as_posix()})"
        self.found.append((at, f"'{key}' names {_shown(part)}, which " + (
            f"stands {len(look.places)} times in {name}, in {_numbers(look.places)}. Name one place, by its full heading or by quoted words that stand there once"
            if look.state == "several" else f"{name} does not hold.{self.hints(path, part, look)} Name a heading, a symbol or quoted words that stand in the file once")))

    def hints(self, path, part, look):
        """What the file holds in its place, what its writers promise, and which other files hold the name."""
        from markdown_parser import fenced_lines
        from plan_change_rules import _headings, _norm, _within
        lines, wanted, told = text_lines(look.file) or [] if look.file else [], _norm(part), ""
        fenced = fenced_lines(lines) if _headings([part], ()) else set()
        inside = [k for k in sorted(fenced) if _norm(lines[k]) == wanted]
        near = [k for k, line in enumerate(lines) if k not in fenced and _within(wanted, _norm(line))]
        if inside or near:
            told += f" It stands in a fenced block, in {_numbers([(k + 1, k + 1) for k in inside])}." if inside else (
                f" The words stand with other marks or letters in {_numbers([(k + 1, k + 1) for k in near])}.")
        for task, texts, _old in look.writers:
            told += f" {task} writes the file and promises {', '.join(f'`{_shown(text)}`' for text in texts) or 'no part of it'}."
        others = self.holders(part, look.file)
        if others:
            told += f" These files hold it: {', '.join(others[:3])}{f' and {len(others) - 3} more' if len(others) > 3 else ''}."
        return told

    def project_files(self):
        """The text files of the project. Those of planwise hold the plan, so each of its names stands there."""
        home = (self.config or {}).get("_planwise_root")
        home = Path(os.path.abspath(home)) if home else None
        return sorted(name for name in _files(self.config, self.root) if self.readable(name) and (
            home in (None, self.root) or not (self.root / name).is_relative_to(home)))

    def holders(self, part, but):
        """The other files of the project that hold a symbol or a heading."""
        from plan_change_rules import _headings
        words = next(iter(_spellings(part, False)))[0]
        form, title = SYMBOL_RE.fullmatch(words.strip("`")), _headings([words], ())
        if not self.root or not (form or title):
            return []
        if self.names is None:
            self.names = self.project_files()
        core, found = (title[0][2] if title else re.split(r"::|\.", form[1])[-1]).encode("utf-8"), []
        for name in self.names:
            path = self.root / name
            try:
                held = path != but and path.stat().st_size <= LARGEST_FILE and core in path.read_bytes()
            except OSError:
                continue
            if held and find_part(path, part):
                found.append(name)
        return found

    def installed(self, at, key, rest, part, up):
        """A part below `{plugin_root}` stands in the installed plugin, and also in each copy of this plugin that the task edits."""
        import scaffold_plan as sp
        path, file = f"{{plugin_root}}/{rest}", PLUGIN / rest
        if not self.readable(rest) or file.is_dir():
            return
        if not file.is_file():
            self.found.append((at, f"'{key}' names {_shown(part)} of {path}, and the installed plugin has no such file"))
            return
        places = find_part(file, part)
        self.tell(at, key, path, part, Look("one" if len(places) == 1 else "several" if places else "none", places, file, []), " of the installed plugin")
        copies = {copy for out in sp._rows(up.get("task") or {}, "outputs") if self.root and sp._is_text(out.get("path"))
                  if (copy := _plugin_above(self.root / sp._file_key(_plain(out["path"], up), up)))}
        for copy in sorted(copies):
            own = Path(os.path.relpath(copy / rest, self.root)).as_posix()
            look = self.finder.look(own, part, up)
            if look.state == "open" and not look.file:
                self.found.append((at, f"'{key}' names {_shown(part)} of {path}, and the copy of the plugin that the task edits has no file {own}"))
            else:
                self.tell(at, key, own, part, look)


def _plugin_above(path):
    """The folder at or above a path that holds the manifest of this plugin, or None."""
    def name(folder):
        try:
            data = json.loads((folder / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data.get("name") if isinstance(data, dict) else None

    own = name(PLUGIN)
    return next((folder for folder in path.parents if own and name(folder) == own), None)


def _old(test, at, change, up):
    """`old` stands once in one of the files in which the change is made. A path of an output or `the whole file` is no text of it."""
    import scaffold_plan as sp
    from plan_change_rules import CUTS, WHOLE_RE
    task, old, kind = up["task"], change.get("old"), str(change.get("kind"))
    if kind in ("add", "design") or not sp._is_text(old):
        return
    text = _plain(old, up).strip()
    if kind == "copy":  # the lint asks for a path and a name that stand there
        caller = caller_of(text)
        if caller and caller.path and caller.symbol and test.readable(caller.path) and (look := test.finder.look(caller.path, caller.symbol, up)).state == "several":
            test.tell(at, "old", caller.path, caller.symbol, look)
        return
    bare = re.sub(r"^the\s+(?:whole\s+)?file\s+", "", text).strip("`\"")
    if WHOLE_RE.fullmatch(text) or any(sp._same_file(bare, path, up) for path, _new in sp._own_files(task)) or any(
            sp._is_text(out.get("moved_from")) and sp._same_file(bare, out["moved_from"], up) for out in sp._rows(task, "outputs")):
        return
    looks = []
    for out in sp._home_outputs(change, task, up):
        path = _plain(str(out.get("moved_from") if out.get("action") == "move" else out["path"]), up)
        if out.get("action") != "create" and test.readable(path):
            looks.append((path, test.finder.look(path, text, up, literal=True)))
            if looks[-1][1].state == "none" and kind in CUTS:
                pieces = [piece for piece in re.split(r"\n+|\s*[,;]\s+(?:and\s+)?|\s+and\s+", text) if piece.strip()]
                if len(pieces) > 1 and all(test.finder.look(path, piece, up, literal=True).state == "one" for piece in pieces):
                    return
    if kind in EACH_PLACE and any(look.state == "several" for _path, look in looks):
        return
    several = next((row for row in looks if row[1].state == "several"), None)
    if several or (looks and all(look.state == "none" for _path, look in looks)):
        path, look = several or looks[0]
        test.tell(at, "old", path, text, look)


def _wired(test, at, change, up):
    """The symbol of each caller in `wired_at` stands in its file, or in what the task that wires it promises."""
    import scaffold_plan as sp
    for entry in change["wired_at"] if sp._is_texts(change.get("wired_at")) else []:
        caller = caller_of(_plain(entry, up), lambda path: sp._state(up["site"], sp._file_key(path, up), True)[0] in ("there", "open"))
        wirer = test.finder.tasks.get(caller.task) if caller and caller.task else up
        if caller and caller.symbol and wirer and is_caller_path(caller.path):
            test.one(at, "wired_at", caller.path, caller.symbol, wirer)


def _tested(test, at, change, up):
    """The test of each case stands in its file. Nobody looks into a file that this task or a later one writes."""
    import scaffold_plan as sp
    from plan_case_rules import _test_files
    for spot, case in sp._located(change, "cases", at):
        if not sp._is_text(case.get("test")):
            continue
        text = _plain(case["test"], up).strip()
        first = caller_of(text)
        files, symbol = _test_files(text, up), re.sub(r"\[.*\]$", "", text.partition("::")[2] or (first.symbol if first else ""), flags=re.DOTALL).strip()
        if not files or not symbol or not (SYMBOL_RE.fullmatch(symbol) or QUOTED_RE.fullmatch(symbol)):
            continue
        name = files[0]
        late = [path for own, other in test.finder.tasks.items() for path, _new in sp._own_files(other["task"])
                if other["task"] is up["task"] or not any(act.task == own for act in up["before"].acts)]
        if not test.readable(name) or any(sp._same_file(name, _plain(path, up), up) or sp._below(sp._file_key(name, up), sp._file_key(_plain(path, up), up)) for path in late):
            continue
        if sp._state(up["before"], sp._file_key(name, up), True)[0] != "there":  # a name alone, such as `test_rows.py`
            if test.names is None:
                test.names = test.project_files()
            known = [*test.names, *(_plain(path, up) for act in up["before"].acts if act.out for path in [act.key])]
            same = [path for path in dict.fromkeys(known) if f"/{path}".endswith(f"/{posixpath.normpath(name)}")]
            looks = [(path, test.finder.look(path, symbol, up)) for path in same]
            if looks and all(look.state == "none" for _path, look in looks):
                test.tell(spot, "test", *looks[0][:1], symbol, looks[0][1])
            elif len(looks) == 1:
                test.tell(spot, "test", looks[0][0], symbol, looks[0][1])
            continue
        test.one(spot, "test", name, symbol, up)


def _of_task(test, where, up):
    import scaffold_plan as sp
    task = up["task"]
    for at, step in sp._located(task, "steps", where):
        for spot, read in sp._located(step, "reads", at):
            test.one(spot, "part", read.get("path"), read.get("part"), up)
    for at, claim in sp._located(task, "claims", where):
        if isinstance(claim.get("source"), dict):
            test.one(f"{at}.source", "part", claim["source"].get("path"), claim["source"].get("part"), up)
    for at, out in sp._located(task, "outputs", where):
        if out.get("action") in ("edit", "move"):
            test.one(at, "section", out.get("path"), out.get("section"), up)
    for at, change in sp._located(task, "changes", where):
        _old(test, at, change, up)
        _wired(test, at, change, up)
        if change.get("kind") != "design":
            _tested(test, at, change, up)


def lost_parts(spec, config, root, tasks):
    """(place, message) for each named part that its file lacks, or holds more than once. A task that has started is not tested."""
    import scaffold_plan as sp
    if not root or not any(kind == "task" and up["pending"] for kind, _where, up in tasks):
        return []
    test, start = _Test(spec, config, root, tasks), tasks[0][2]
    begun = [act.key for kind, _where, up in tasks if kind == "task" and not up["pending"] for act in up["site"].acts if act.task == sp._numbered_id(up, up["task"])]

    def changed(path):
        """A task that has started writes the file, so the disk no longer shows what the planner read."""
        return any(sp._below(sp._file_key(_plain(path, start), start), key) is not None for key in begun)

    for number, (kind, where, up) in enumerate(tasks):
        if kind == "task" and up["pending"]:
            _of_task(test, where, up)
        elif kind == "sprint":
            behind = [other["pending"] for word, _where, other in tasks[number + 1:] if word == "task" and other["sprint"] is up["sprint"]]
            for at, row in sp._located(up["sprint"], "sources", where) if any(behind) or not behind else ():
                if sp._is_text(row.get("path")) and not changed(row["path"]):
                    test.one(at, "part", row["path"], row.get("part"), up)
    for at, item in sp._located(spec, "items", "plan"):
        source = item["source"] if isinstance(item.get("source"), dict) else {}
        if sp._is_text(source.get("path")) and not changed(source["path"]):
            test.one(f"{at}.source", "part", source["path"], source.get("part"), start)
    for at, fact in sp._located(spec, "facts", "plan"):
        form = re.fullmatch(r"\s*convention:\s*(\S+)\s+(\S.*)", str(fact.get("from")), re.DOTALL)
        if form and not changed(form[1]):
            path = _plain(form[1], start)
            if test.readable(path) and test.finder.history(path, start, every=True) == (sp._file_key(path, start), [], False) and not (root / sp._file_key(path, start)).exists():
                test.found.append((at, f"'from' names {_shown(form[2])} of {path}, and neither the disk nor an output of the plan holds this file"))
            test.one(at, "from", path, form[2], start, every=True)
    return test.found


def parts(spec, config, root, tasks, errors, _notes):
    """Each named heading, quote and symbol stands in its file exactly once."""
    errors.extend(f"{at}: {told}" for at, told in lost_parts(spec, config, root, tasks))


# ---- what an earlier task promises

SKIPS_RE = re.compile(r"\b(?:blocked|skip(?:s|ped)?|n/a|not (?:applicable|done|run|started|written|created|needed))\b", re.IGNORECASE)


def _makers(key, up, finder):
    """(the acts of version 2 that write a file before a task, the act that brings it or None), the last act first."""
    import scaffold_plan as sp
    found = []
    for act in reversed(up["before"].acts):
        rest = sp._below(key, act.key)
        if rest is None or act.kind == "name" or (act.kind != "remove" and act.task not in finder.tasks):
            continue
        if act.kind == "remove":
            break
        found.append(act)
        if act.kind in ("create", "bring") and not (rest and finder.root and (finder.root / key).exists()):
            return found, act
    return found, None


def _skips(maker, up, finder):
    """Why the file of a task may not exist when another one starts, by an outcome that sends the work past it, or None."""
    import scaffold_plan as sp
    from plan_cover_rules import _number
    from plan_resolve_rules import WHO_ACTS_RE
    made, reader, other = _number(maker), _number(sp._numbered_id(up, up["task"])), finder.tasks[maker]
    if made is None or reader is None:
        return None  # the lint asks for the number that is missing

    def passes(row):
        opens = WHO_ACTS_RE.match(str(row.get("then")).strip())
        to = _number(opens[0]) if opens else None
        return bool(to and made < to <= reader)

    for up_of_gate in {id(row["session"]): row for row in finder.tasks.values()}.values():
        for gate in sp._rows(up_of_gate["session"], "gates"):
            before = _number(str(gate.get("before")).strip())
            for row in sp._rows(gate, "outcomes") if before and before <= made else ():
                if row.get("allows") == "no" and passes(row):
                    return f"the answer {row.get('value')} of the gate {gate.get('id')} skips {maker}"
    lists = [*sp._rows(other["task"], "criteria"), *(sp._word_list(verdict, other) for verdict in sp._rows(other["task"], "verdicts"))]
    for row in (row for held in lists for row in sp._rows(held or {}, "outcomes")):
        if SKIPS_RE.search(str(row.get("value"))) and passes(row):
            return f"{maker} may end with {row['value']}, and the work goes on"
    return None


def unpromised(spec, tasks, root=None):
    """(place, message) for each read that expects more of an earlier task than its fields promise."""
    import scaffold_plan as sp
    finder, readers, found = PartFinder(spec, root, tasks), {}, []
    for where, up in ((where, up) for kind, where, up in tasks if kind == "task" and up["pending"]):
        for at, step in sp._located(up["task"], "steps", where):
            for spot, read in sp._located(step, "reads", at):
                path = _plain(read["path"], up).strip() if sp._is_text(read.get("path")) else ""
                if not path or sp.path_kind(path) == "media":
                    continue
                makers, made = _makers(sp._file_key(path, up), up, finder)
                for act in makers:
                    readers.setdefault(id(act.out), (act, path, sp._numbered_id(up, up["task"])))
                if made and made.kind == "create" and _Test.readable(path) and not sp._has(read, "part") and not sp._has(read, "use"):
                    texts = finder.promised(made)[0]
                    told = f" It promises {', '.join(f'`{_shown(text)}`' for text in texts)}." if texts else ""
                    found.append((spot, f"missing 'part', because {made.task} creates {path}.{told} Name the heading, the column, the key or the symbol that the step needs"))
                split = next((act for act in makers if sp._has(act.out, "split")), None)
                why = f"{split.task} writes {split.out['path']} with `split`, so other files may stand in its place" if split else (
                    f"{made.task} writes it {_plain(str(made.out['when']), up)}" if made and sp._has(made.out, "when") else _skips(made.task, up, finder) if made else None)
                if why and not sp._has(read, "if_absent"):
                    found.append((spot, f"missing 'if_absent', because {path} may not exist: {why}. Say what the step then does, or how the task ends"))
    for where, up in ((where, up) for kind, where, up in tasks if kind == "task" and up["pending"]):
        for at, out in sp._located(up["task"], "outputs", where):
            act, path, reader = readers.get(id(out), (None, "", ""))
            if act and out.get("action") in ("create", "edit") and not any(finder.promised(act)):
                found.append((at, f"{reader} reads {path}, and this task names no part of it. Name each part that the other task needs in `holds`, or in a change with this file in `home`"))
    return found


def promises(spec, _config, root, tasks, errors, _notes):
    """Each read of the work of an earlier task expects only what the fields of that task promise."""
    errors.extend(f"{at}: {told}" for at, told in unpromised(spec, tasks, root))
