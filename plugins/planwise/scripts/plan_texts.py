#!/usr/bin/env python3
"""What a person wrote in a built plan, sentence by sentence, and small helpers for the checks that read it.

The scripts of the checks import from here, and this module imports none of them. Inside a check, take the shared results of the run:

* `plan.texts`: the records of `authored_texts(tree, copies)`. `plan.texts_with_code`: the same with the lines of callouts and fences, less the marks of a fence.
* `plan.disk.folder`: the plan as a folder, for a function that reads only a disk. `plan.disk.shown(path)` gives the path for a finding.

Functions:

* `authored_texts(tree, copies, code=False)`: a list of `Text`, from the free text of the fields copies (`FIELDS`) and from the plan files of version 2.
  `tree` is the `Tree` and `copies` the sessions of a `Plan`. A text that several copies hold counts once, in the first one. In a plan file a line of a
  `from` pair, of the template, of a comment, of a callout, of a fence and above the first `## ` is no text. The text below a step comes from the bodies
  file and is read. A line that fills a place of the template gives the filled places only. A Recovery file, a Signoff and `Outputs/` are not read.
* `texts_of(name, text, session="", doc="", code=False)`: the same records for a file that is no plan file, such as a design file.
* `told(plan, record, message)`: the finding of the running check about a `Text`.
* `sentences(text)`: [(offset, sentence)]. `folded(text)`: a line break inside a sentence reads as one blank.
* `unmarked(text)`: the text with each code span blanked out by a sign that is no word. `unquoted(text)` blanks the quotes too. Each place stays.
* `words(*phrases)`: a pattern for whole words in any case. A word beside a hyphen is another word.
* `code_of(lines)`: the indexes of the lines of each closed fence, with backticks or tildes. `kinds_of(lines)`: `text`, `callout` or `code` for each line.
* `fences(lines)`: ([(index, index of the outer fence)] for each fence inside another one, the indexes of the lines of each closed fence).
* `sample(*tasks, docs=None, **plan)`: a sample plan with one session. `docs` maps a file name in the session folder to its text.
* `Disk(tree, root)`: `folder` writes a tree in memory once, below a config that names the project root. `close()` removes it, and `run_checks` calls it.

A `Text` has these keys:

* `file`, `line`, `session`: as in a finding. `session` is empty for a text of the whole plan or a sprint.
* `field`: `task[0].steps[1].text`, `session.objective`, `items[D1].statement`, `S01.purpose`, or the doc id and the heading: `S01-01-01 Notes for Agent`
* `text`: the sentence, the table row or the filled place. `whole`: the paragraph or the field around it
* `kind`: `steps.text` and so on for a field. For a file it is `line`, `item`, `row`, `heading`, `fill`, `name` (a place filled inside a code span), `callout` or `code`
* `row`, `task`: the object of the fields around the text, and the task that it belongs to. For the text below a step `row` is the step. Each can be None

An entry of a check script, which `plan_checks.py` adds to its list from the tuple `CHECKS` of the script:

    def _todo(plan):
        for record in plan.texts:
            if TODO.search(unquoted(record.text)):
                yield told(plan, record, "the sentence holds TODO. Write what is to do")

    CHECKS = ({"id": "todo", "versions": (2,), "moments": TEXT_MOMENTS, "severity": SEVERITY_WARNING, "run": _todo,
               "bad": sample({"steps": [{"text": "TODO: write the rows."}]}), "good": sample({"steps": [{"text": "Write the rows."}]})},)

What it cannot see: who wrote a line that equals a line of the template, a value that the build put into a place of the template, a fence that never
closes, and a sentence that ends without a full stop inside a paragraph.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import functools
import json
import os
import posixpath
import re
import tempfile
from collections import namedtuple
from pathlib import Path, PurePosixPath

Text = namedtuple("Text", "file line session field text kind whole row task")

TEXT_MOMENTS = ("lint", "build", "review")
# The free text of a fields copy: the list or the object around a key, and the key. Each other key holds an id, a path, a command or a literal.
FIELDS = frozenset({
    "plan.ordering", "answers.answer", "answers.reason", "dependencies.needs", "items.statement", "items.reason", "items.default", "items.answer", "items.owed_when",
    "outcomes.then", "sprint.purpose", "session.objective", "session.mode_reason", "gates.hands", "tasks.title", "tasks.agent_reason", "depends_on.why",
    "untouched.why", "dismiss.why", "outputs.when", "steps.text", "steps.if_fails", "reads.for", "reads.if_absent", "criteria.text", "criteria.static_because",
    "checks.method", "checks.exempt", "claims.statement", "claims.unverified", "claims.counted", "facts.counted", "changes.defect", "cases.given", "cases.result",
    "effects.undo", "verdicts.recompute", "over_limit.why", "stops.leaves", "omit_sections.reason"})
SAMPLE_FOLDER = "/".join(f"{word}-{1:02d}-One" for word in ("Sprint", "Session"))
BLANK = "\N{MIDDLE DOT}"

FENCE_RE = re.compile(r"[ \t]*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)?(`{3,}|~{3,})([^\r\n]*)")
QUOTE_RE = re.compile(r" {0,3}> ?")

_ITEM_RE = re.compile(r"[ \t]*(?:[-*+]|\d{1,9}[.)])[ \t]+(?:\[[ xX]\][ \t]+)?")
_HEADING_RE = re.compile(r"#{1,6}[ \t]")
_RULE_RE = re.compile(r"[-*_ ]{3,}")
_SEPARATOR_RE = re.compile(r"\|[\s:|-]+")
_QUOTE_MARK_RE = re.compile(r"^(?:[ \t]*>[ \t]?)+")
_END_RE = re.compile(r"[.!?][)\]\"'*_\u201d\u2019]*(?=\s)")
_ABBREVIATION_RE = re.compile(r"(?:^|[\s(])(?:e\.g|i\.e|vs|cf|approx)\.\Z")
_NUMBER_SIGN_RE = re.compile(r"(?:^|\s)(?:No|Nos)\.\Z")
_QUOTED_RE = re.compile("\"[^\"]*\"|\u201c[^\u201d]*\u201d|\u2018[^\u2019]*\u2019|(?<!\\w)'[^']+'(?!\\w)")
# Lines that the build writes from its own figures, outside a pair.
_COMPUTED_RE = re.compile(r"\*\*(?:Measured|Total Sessions|Prerequisite For|Estimated Tokens|Context subtotal):\*\*|Span resolved |recomputed: ")
_TASK_NUMBER_RE = re.compile(r"-S\d+-\d+-(\d+)-")


# ---- small helpers

def folded(text):
    return re.sub(r"\s*\n\s*", " ", text).strip()


def unmarked(text):
    from render_blocks import CODE_RE
    return CODE_RE.sub(lambda span: BLANK * len(span[0]), text)


def unquoted(text):
    return _QUOTED_RE.sub(lambda span: BLANK * len(span[0]), unmarked(text))


def words(*phrases):
    spelled = "|".join(r"\s+".join(map(re.escape, phrase.split())) for phrase in sorted(phrases, key=len, reverse=True))
    return re.compile(rf"(?<![\w-])(?:{spelled})(?![\w-])", re.IGNORECASE)


def sentences(text):
    """Each sentence of a paragraph with its offset. A full stop inside a code span, a number or an abbreviation ends none."""
    masked, found, start = unmarked(text), [], 0
    for end in _END_RE.finditer(masked):
        behind = masked[end.end():].lstrip()
        first = behind.lstrip("\"'([*_\u201c\u2018")[:1]
        front = masked[:end.start() + 1]
        if not (first.isupper() or first.isdigit() or first in (BLANK, "{")) or _ABBREVIATION_RE.search(front) or (first.isdigit() and _NUMBER_SIGN_RE.search(front)):
            continue
        found.append((start, text[start:end.end()]))
        start = len(text) - len(behind)
    if text[start:].strip():
        found.append((start, text[start:].rstrip()))
    return found


def told(plan, record, message, **more):
    return plan.finding(message, **{"command": record.text, "file": record.file, "line": record.line, "field": record.field, "session": record.session, **more})


def sample(*tasks, docs=None, **plan):
    data = {"plan": {"spec_version": 2, "plan_name": "One", "abbrev": "ABC", "facts": [], "items": [], **plan}, "sprint": {"number": 1, "name": "One"}, "session": {
        "number": 1, "name": "One", "mode": "DELEGATED", "tasks": [{"number": n, "name": "One", "outputs": [], **task} for n, task in enumerate(tasks, 1)]}}
    return {"tree": {f"{SAMPLE_FOLDER}/ABC-S01-01-Fields.json": json.dumps(data, indent=1), **{f"{SAMPLE_FOLDER}/{name}": text for name, text in (docs or {}).items()}}}


# ---- the fields copies

def _strings(text, data):
    """(path, value, line) for each text value of a JSON text, whatever its line breaks are. Its strings stand in the order of the parsed data."""
    at, line = 0, 1

    def seek(value):
        nonlocal at, line
        forms = {json.dumps(value, ensure_ascii=False)} if value.isascii() else {json.dumps(value, ensure_ascii=False), json.dumps(value)}
        places = [(place, len(form)) for form in forms if (place := text.find(form, at)) >= 0]
        if places:
            place, size = min(places)
            line += text.count("\n", at, place)
            at = place + size  # a JSON string holds no line break
        return line

    def walk(value, path):
        if isinstance(value, dict):
            for key, below in value.items():
                seek(key)
                yield from walk(below, (*path, key))
        elif isinstance(value, list):
            for k, below in enumerate(value):
                yield from walk(below, (*path, k))
        elif isinstance(value, str):
            yield path, value, seek(value)

    yield from walk(data, ())


def _spot(path, part):
    """(the path of a field for a finding, the name of the row in every copy)."""
    spelled = ""
    for k, step in enumerate(path):
        if isinstance(step, int):
            name = part.get(path[0])[step].get("id") if k == 1 and isinstance(part, dict) else None
            spelled += f"[{name if isinstance(name, str) else step}]"
        else:
            spelled += ("." if spelled else "") + ("task" if step == "tasks" else step)
    return spelled


def _typed(tree, copies, code):
    from plan_fields import SESSION_PREFIX_RE
    known = set()
    for own in copies:
        fresh = set()
        for path, value, line in _strings(tree.text(own.copy), own.whole):
            if path[0] not in ("plan", "sprint", "session") or not isinstance(path[-1], str) or not value.strip():
                continue
            around = next((step for step in reversed(path[:-1]) if isinstance(step, str)), "")
            kind = f"{around}.{path[-1]}"
            if kind not in FIELDS:
                continue
            part, row = own.whole[path[0]], own.whole
            for step in path[:-1]:
                row = row[step]
            task, session = None, own.id
            if path[0] == "session":
                field = _spot(path[1:], None) if path[1] == "tasks" else f"session.{_spot(path[1:], None)}"
                task = part["tasks"][path[2]] if path[1] == "tasks" else None
            else:
                field = _spot(path[1:], part) if len(path) > 2 else f"plan.{path[1]}"
                if path[0] == "sprint":
                    field = f"{own.id.split('-')[0]}.{_spot(path[1:], part)}"
                name = str(row.get("id")) if isinstance(row, dict) else ""
                session = prefix[1] if (prefix := SESSION_PREFIX_RE.match(name)) else ""
                # A row without an id has no name that two copies share, so its text says which one it is.
                mark = (path[0], field) if len(path) == 2 or name != "None" else (path[0], kind, value)
                if path[0] == "sprint":
                    mark = (own.id.split("-")[0], *mark)
                if mark in known:
                    continue
                fresh.add(mark)
            for found, _number, text, whole in _pieces(_rows_of(value), code):
                yield Text(tree.shown(own.copy), line, session, field, text, found if found in ("callout", "code") else kind, whole, row, task)
        known |= fresh


# ---- the lines of a file

def _bare(line, most=None):
    """(the line without its quote marks, their number)."""
    count = 0
    while (most is None or count < most) and (mark := QUOTE_RE.match(line)):
        line, count = line[mark.end():], count + 1
    return line, count


def fences(lines):
    nested, inside, _signs = _fence_spans(lines)
    return nested, inside


def _fence_spans(lines):
    """The two results of `fences`, and the indexes of the lines of each closed fence with tildes."""
    nested, inside, tildes, open_ = [], set(), set(), []  # (sign, length, index, quote marks)
    for k, line in enumerate(lines):
        if open_:
            rest, marks = _bare(line, open_[0][3])
            if marks < open_[0][3]:
                open_ = []  # the end of a quote ends its fence
        if not open_:
            rest, marks = _bare(line)
        found = FENCE_RE.fullmatch(rest)
        if not found or (found[1][0] == "`" and "`" in found[2]):
            continue
        sign, length, info = found[1][0], len(found[1]), found[2].strip()
        if not open_:
            open_ = [(sign, length, k, marks)]
        elif sign != open_[-1][0] or length < open_[-1][1]:
            continue
        elif info:
            nested.append((k, open_[-1][2]))
            open_.append((sign, length, k, marks))
        else:
            first = open_.pop()
            if not open_:
                inside.update(range(first[2], k + 1))
                if first[0] == "~":
                    tildes.update(range(first[2], k + 1))
    return nested, inside, tildes


def code_of(lines):
    """The indexes of the lines of each closed fence, with backticks or with tildes. The marks inside a fence with tildes open nothing."""
    from render_rows import code_lines
    _nested, inside, tildes = _fence_spans(lines)
    return code_lines(["" if k in tildes else line for k, line in enumerate(lines)] if tildes else lines) | inside


def kinds_of(lines):
    """What each line of a file is: `text`, `callout` or `code`."""
    from render_blocks import _kinds
    code, tildes = code_of(lines), _fence_spans(lines)[2]
    # The renderer knows no tildes, and takes the marks inside such a fence for an open fence.
    return ["code" if k in code or kind == "code" else "callout" if kind == "quote" else "text" for k, kind in enumerate(_kinds(["" if k in tildes else line for k, line in enumerate(lines)]))]


def _uncommented(lines, kinds):
    """The lines without their comments, also those over several lines. A comment inside a code span or a fence is text."""
    found, inside = [], False
    for line, kind in zip(lines, kinds, strict=True):
        if kind == "code":
            found.append(line)
            continue
        kept, masked, at = "", unmarked(line), 0
        while at < len(line):
            stop = masked.find("-->" if inside else "<!--", at)
            if not inside:
                kept += line[at:] if stop < 0 else line[at:stop]
            if stop < 0:
                break
            at, inside = stop + (3 if inside else 4), not inside
        found.append(kept.rstrip())
    return found


def _rows_of(text):
    """[(line number, `text`, `callout` or `code`, the line without its comments, the line as it is)]."""
    lines = text.replace("\r\n", "\n").split("\n")
    kinds = kinds_of(lines)
    return [(k, kind, plain, line) for k, (kind, plain, line) in enumerate(zip(kinds, _uncommented(lines, kinds), lines, strict=True), 1)]


def _pieces(rows, code):
    """(kind, line number, sentence, paragraph) of a run of rows. The kind is `line`, `item`, `row`, `heading`, `callout` or `code`."""
    block, kind, start = [], "line", 0

    def ended():
        if block:
            text = "\n".join(block)
            for at, sentence in sentences(text):
                yield kind, start + text.count("\n", 0, at), folded(sentence), folded(text)
            block.clear()

    for number, held, line, _raw in rows:
        bare = line.strip()
        if held != "text":
            yield from ended()
            inner = _QUOTE_MARK_RE.sub("", line).strip() if held == "callout" else line.rstrip()
            if code and inner and not inner.lstrip().startswith(("```", "~~~")):
                yield held, number, inner, inner
            continue
        if not bare or _RULE_RE.fullmatch(bare):
            yield from ended()
        elif bare.startswith("|"):
            yield from ended()
            if not _SEPARATOR_RE.fullmatch(bare):
                yield "row", number, bare, bare
        elif _HEADING_RE.match(line):
            yield from ended()
            yield "heading", number, bare.lstrip("#").strip(), bare.lstrip("#").strip()
        else:
            mark = _ITEM_RE.match(line)
            if mark:
                yield from ended()
            if not block:
                kind, start = "item" if mark else "line", number
            if rest := line[mark.end():] if mark else bare:
                block.append(rest)
    yield from ended()


# ---- the template of a plan file

def _normal(line):
    return " ".join(line.split())


@functools.cache
def _template(kind):
    """(the lines that a template holds, [(the text in front of the first place, a pattern, the names of its places)])."""
    from scaffold_plan import (
        DEFAULT_TEMPLATES,
        HEADING_TEMPLATE_FILES,
        brace_spans,
        extract_body,
    )
    whole, places = set(), []
    for name in (kind, "scaffolding-master") if kind == "master" else (kind,):
        lines = [_normal(row[2]) for row in _rows_of(extract_body(Path(DEFAULT_TEMPLATES) / HEADING_TEMPLATE_FILES[name]))]
        whole.update(lines)
        for k, line in enumerate(lines):
            for below in lines[k + 1:k + 6]:  # the name of a place can go on in the next lines
                if line.count("{") <= line.count("}"):
                    break
                line = f"{line} {below}"
            spans, pattern, at = brace_spans(line), "", 0
            for start, end, _inner in spans:
                pattern, at = pattern + re.escape(line[at:start]) + "(.+?)", end
            fixed = "".join(line[end:start] for end, start in zip((0, *(span[1] for span in spans)), (*(span[0] for span in spans), len(line)), strict=True))
            if spans and re.search(r"[A-Za-z]{2}", fixed):
                places.append((line[:spans[0][0]], re.compile(pattern + re.escape(line[at:])), [line[start:end].strip("{}") for start, end, _inner in spans]))
    return whole, places


def _filled(line, kind):
    """None for a line that the template does not hold, else [(`fill` or `name`, the text)] of its filled places."""
    from render_rows import in_code
    whole, places = _template(kind)
    line = _normal(line)
    if line in whole:
        return []
    for front, pattern, names in places:
        if line.startswith(front) and (found := pattern.fullmatch(line)):
            code = in_code(line)
            return [("name" if code(found.start(k)) else "fill", found[k]) for k, name in enumerate(names, 1)
                    if found[k].strip("{}") not in (name, *re.split(r"\s*\|\s*", name)) and re.search(r"[^\W\d_]", found[k])]
    return None


# ---- the plan files

def _doc_texts(rows, code, doc, kind=None):
    """(field, kind, line number, text, paragraph) for the lines of a file. `kind` is that of its template."""
    from render_blocks import block_name
    from render_rows import PAIR_RE
    raw = [row[3].rstrip() for row in rows]
    heading, run, k, open_top = "", [], 0, kind is not None

    def field():
        return " ".join(filter(None, (doc, heading)))

    def flushed():
        for found, number, text, whole in _pieces(run, code):
            yield field(), found, number, text, whole
        run.clear()

    while k < len(rows):
        number, held, line, _raw = rows[k]
        if kind and held == "text" and PAIR_RE.fullmatch(raw[k].strip()):
            yield from flushed()
            close = raw[k].strip().replace("<!-- from:", "<!-- /from:")
            # A pair that nobody closes hides the rest of its section, because nobody knows where the generated lines end.
            k = next((j + 1 for j in range(k + 1, len(rows)) if raw[j].strip() == close), None) or next(
                (j for j in range(k + 1, len(rows)) if rows[j][1] == "text" and raw[j].startswith("## ")), len(rows))
            continue
        k += 1
        if held == "text" and _HEADING_RE.match(line):
            yield from flushed()
            heading, open_top = block_name(line), open_top and not line.startswith("## ")
        if open_top:
            continue
        filled = (_filled(line, kind) if line.strip() else None) if kind else None
        if filled is None and not (kind and _COMPUTED_RE.match(line)):
            run.append(rows[k - 1])
            continue
        yield from flushed()
        for found, text in (filled or ()) if held == "text" else ():
            for _at, sentence in sentences(text):
                yield field(), found, number, sentence, text
    yield from flushed()


def _step_texts(rows, text, task, code):
    """(the step, line number, sentence, paragraph) for the text below each step, which the bodies file gave."""
    from scaffold_plan import _is_text
    from typed_gates import _STEP_RE, _authored
    steps = task.get("steps") if isinstance(task.get("steps"), list) else []
    run, step, own = [], None, set()

    def flushed():
        for kind, number, sentence, whole in _pieces(run, code):
            if sentence not in own:
                yield step, kind, number, sentence, whole
        run.clear()

    for (number, held, line, raw), kept in zip(rows, _authored(text)[1].split("\n"), strict=True):
        if _STEP_RE.match(kept):
            yield from flushed()
            at = int(kept.split(".")[0]) - 1
            step = steps[at] if 0 <= at < len(steps) and isinstance(steps[at], dict) else None
            own = {folded(part) for _at, part in sentences(folded(step["text"]))} if step and _is_text(step.get("text")) else set()
        else:
            run.append((number, held if kept else "text", line if kept else "", raw))
    yield from flushed()


def _filed(tree, copies, code):
    """The records of the plan files of version 2. In a plan of version 1 only its new sessions have some."""
    from plan_build import doc_id
    from plan_fields import version_of
    from scaffold_plan import _rows, file_kind
    folders = {own.folder: own for own in copies}
    sprints = {posixpath.dirname(folder) for folder in folders} if copies and version_of(copies[0].whole["plan"]) == 2 else set()
    for name in tree.names:
        kind, folder = file_kind(name), posixpath.dirname(name)
        own = folders.get(folder)
        if not (own and kind in ("task", "orchestration")) and not (sprints and (kind, folder) == ("master", "")) and not (kind == "sprint" and folder in sprints):
            continue
        # A file of a Meta plan has the doc id that it had before the build renamed it.
        text, doc, session = tree.text(name), doc_id(posixpath.basename(name).replace("-META-", "-", 1)) or "", own.id if own else ""
        number = _TASK_NUMBER_RE.search(posixpath.basename(name)) if kind == "task" else None
        task = next((row for row in _rows(own.data, "tasks") if row.get("number") == int(number[1])), None) if number else None
        rows, shown = _rows_of(text), tree.shown(name)
        waits = {k for k, line in enumerate(text.split("\n"), 1) if "<!-- FILL: " in line}  # such a line still waits for its body
        for field, found, line, sentence, whole in _doc_texts(rows, code, doc, kind):
            if line not in waits:
                yield Text(shown, line, session, field, sentence, found, whole, None, task)
        if task:
            for step, found, line, sentence, whole in _step_texts(rows, text, task, code):
                yield Text(shown, line, session, f"{doc} Execution Steps", sentence, found, whole, step, task)


def authored_texts(tree, copies, *, code=False):
    return [*_typed(tree, copies, code), *_filed(tree, copies, code)]


def texts_of(name, text, *, session="", doc="", code=False):
    rows = _rows_of(text)
    if rows and rows[0][3].rstrip() == "---" and (end := next((k for k, row in enumerate(rows[1:], 1) if row[3].rstrip() == "---"), None)):
        rows = rows[end + 1:]  # the front matter holds keys
    return [Text(name, line, session, field, sentence, found, whole, None, None) for field, found, line, sentence, whole in _doc_texts(rows, code, doc)]


# ---- a tree on the disk

class Disk:
    """The plan as a folder. A plan that is a folder already stays where it is."""

    def __init__(self, tree, root):
        self.tree, self.root, self._held, self._folder = tree, root, None, tree.folder

    @property
    def folder(self):
        if self._folder is None:
            self._held = tempfile.TemporaryDirectory(prefix="planwise-plan-", ignore_cleanup_errors=True)
            above = Path(self._held.name).resolve() / "planwise"
            folder = above / "Plans" / "Plan"
            folder.mkdir(parents=True)
            # The linters find the project root through this file. Without the block `project` they take the folder above it.
            _write(above / "config.yaml", f"project:\n  name: \"Plan\"\nproject_root: {json.dumps(Path(self.root).as_posix(), ensure_ascii=False)}\n")
            for name in self.tree.names:
                path = PurePosixPath(name)
                if not path.is_absolute() and ".." not in path.parts and ":" not in name:  # a name that leads out of the plan is no plan file
                    _write(folder / name, self.tree.text(name))
            self._folder = folder
        return self._folder

    def name(self, path):
        """The name of a file in the tree for its path on the disk, which may be relative to the plan folder. A path elsewhere gives None."""
        full = Path(os.path.abspath(self.folder / path))
        for spelled in (full, full.resolve()):
            if spelled.is_relative_to(self.folder):
                return spelled.relative_to(self.folder).as_posix()
        return None

    def shown(self, path):
        """The path for a finding. A path outside the plan stays as it is."""
        name = self.name(path)
        return str(path) if name is None else self.tree.shown(name)

    def close(self):
        if self._held:
            self._held.cleanup()
            self._held = self._folder = None


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
