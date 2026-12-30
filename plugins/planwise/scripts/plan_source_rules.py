#!/usr/bin/env python3
"""Compare the statements and the reads of a spec with the documents that they come from.

* `copied_statements`: the rule of `derive` that copies the paragraph, list item or table row around the quoted words of `source.part` into an
  item without a `statement`. In code it copies the comment or the line. A run of blanks and line ends becomes one blank.
* `quoted_statements`: the rule of `resolve` that compares a typed statement with its source, in which any blank or line end stands for
  another one. The statement of an item stands in the section that `source.part` names, and that of a claim of the kind `quote` stands in its file once.
* `split_documents`: the rule of `derive` that points a read at the right file of a split document. A line `**Split index:** <file> (<sections>); <file>`
  names the files. A file with such a line of its own is followed. A part that only the index holds stays there.

What it cannot see: a list entry that goes on behind an empty line.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import difflib
import posixpath
import re
from pathlib import Path

from plan_fields import CITATION_RE, _plain
from plan_part_rules import (
    PLUGIN,
    PLUGIN_PATH_RE,
    QUOTED_RE,
    PartFinder,
    _numbers,
    _shown,
    _Test,
    _words,
    find_part,
    text_lines,
)

# ---- the words of a source

QUOTE_MARK_RE = re.compile(r"\s*(?:>\s?)+")
COMMENT_RE = re.compile(r"\s*(?:#+!?|//+|/?\*+|--|;+)\s*")


def _bare(line):
    """A line without the mark of a quote in front of it."""
    return QUOTE_MARK_RE.sub("", line, count=1)


def _unit(path, lines, place):
    """The paragraph, list item, table row or comment around a place, or None for a heading."""
    from markdown_parser import fenced_lines
    from plan_change_rules import BULLET_RE, HEADING_FILES, _headings
    first, last = place[0] - 1, place[1] - 1
    if Path(path).suffix.lower() in HEADING_FILES:
        bare, fenced = [_bare(line) for line in lines], fenced_lines(lines)
        titles = {k for k, *_title in _headings(bare, fenced)}
        if first in titles:
            return None
        ends = {k for k, line in enumerate(bare) if not line.strip() or k in titles or re.match(r"\s*(?:\||```|~~~|\[![\w-]+\])", line)}
        if first in ends:
            return " ".join(" ".join(bare[first:last + 1]).split())
        bullets = {k: len(line) - len(line.lstrip()) for k, line in enumerate(bare) if BULLET_RE.match(line)}
        while first and first not in bullets and first - 1 not in ends:
            first -= 1
        # An entry keeps the deeper entries below it, and a paragraph ends in front of a list.
        while last + 1 < len(lines) and last + 1 not in ends and (last + 1 not in bullets or bullets[last + 1] > bullets.get(first, len(bare[last + 1]))):
            last += 1
        return " ".join(" ".join([BULLET_RE.sub("", bare[first]), *bare[first + 1:last + 1]]).split())
    if COMMENT_RE.match(lines[first]) and COMMENT_RE.match(lines[last]):
        while first and COMMENT_RE.match(lines[first - 1]):
            first -= 1
        while last + 1 < len(lines) and COMMENT_RE.match(lines[last + 1]):
            last += 1
        return " ".join(" ".join(COMMENT_RE.sub("", line, count=1) for line in lines[first:last + 1]).split())
    return " ".join(line.strip() for line in lines[first:last + 1]).strip()


def _as_typed(text):
    """A copied text whose braces `substitute` writes back as they stand in the source."""
    return re.sub(r"[{}]", lambda m: m[0] * 2, text) if CITATION_RE.search(text) or "{{" in text or "}}" in text else text


def _quote_of(source):
    """The words of `source.part`, or "" for a heading."""
    part = str(source.get("part") or "").strip()
    quoted = QUOTED_RE.fullmatch(part)
    return "" if part.startswith("#") else quoted[1].strip() if quoted else part


def copied_statements(spec, _config, root, tasks, last, errors, _notes):
    """The statement of each item that quotes its source and types none."""
    import scaffold_plan as sp
    start = tasks[0][2] if tasks else None
    for at, item in sp._located(spec, "items", "plan") if root and start else ():
        source = item["source"] if isinstance(item.get("source"), dict) else {}
        words = _plain(_quote_of(source), start)
        if sp._has(item, "statement") or not words or not sp._is_text(source.get("path")):
            continue
        path = _plain(source["path"], start)
        file = root / sp._file_key(path, start)
        lines = text_lines(file) if _Test.readable(path) and file.is_file() else None
        places = find_part(file, f'"{words}"') if lines else []
        if len(places) == 1:
            unit = _unit(path, lines, places[0])
            if unit:
                item["statement"] = _as_typed(unit)
            else:
                errors.append(f"{at}: 'statement' is missing, and the quoted words of 'part' stand in a heading of {path}. Type the statement, or quote words of the text below the heading")
            continue
        # The source can change when the work has started. The last copy then holds the words.
        kept = next((row for copy in last for row in sp._rows(copy.get("plan") if isinstance(copy.get("plan"), dict) else {}, "items")
                     if (row.get("id"), row.get("source")) == (item.get("id"), item.get("source")) and sp._is_text(row.get("statement"))), None)
        if kept:
            item["statement"] = kept["statement"]


def _first_difference(lines, statement):
    """The index of the first line that differs from a statement, or None when no line resembles it."""
    tokens = [(word, k) for k, line in enumerate(lines) for word in _bare(line).split()]
    wanted, best = statement.split(), (0, None)
    for step in (1, -1):  # the words that open the statement, and then those that end it
        source, words = tokens[::step], wanted[::step]
        for start, (word, _line) in enumerate(source):
            if word != words[0]:
                continue
            same = next((k for k, (one, other) in enumerate(zip(words, source[start:], strict=False)) if one != other[0]), min(len(words), len(source) - start))
            if same > best[0] and start + same < len(source):
                best = (same, source[start + same][1])
    if best[0] > min(1, len(wanted) // 3):
        return best[1]
    near = difflib.get_close_matches(statement, lines, 1, 0.6)
    return lines.index(near[0]) if near else None


def _differs(path, lines, statement, offset=0):
    """The words of an error for a statement that its source lacks."""
    k = _first_difference(lines, statement)
    return f"no line of it resembles {_shown(statement)}" if k is None else (
        f"the first line that differs is line {k + 1 + offset} of {path}: {_shown(lines[k])}. The statement reads: {_shown(statement)}")


def _undoubled(text, up):
    return _plain(text, up).replace("{{", "{").replace("}}", "}").strip()


def quoted_statements(spec, config, root, tasks, errors, _notes):
    """A typed statement stands in the section that its source names, and that of a quote claim stands in its file once."""
    import scaffold_plan as sp
    if not root or not tasks:
        return
    test, start = _Test(spec, config, root, tasks), tasks[0][2]
    for at, item in sp._located(spec, "items", "plan"):
        source = item["source"] if isinstance(item.get("source"), dict) else {}
        part = _plain(str(source.get("part") or ""), start).strip()
        if not sp._is_text(item.get("statement")) or not sp._is_text(source.get("path")) or not part.startswith("#") or _begun(source["path"], tasks):
            continue
        path = _plain(source["path"], start)
        look = test.finder.look(path, part, start) if test.readable(path) else None
        lines = text_lines(look.file) if look and look.file and len(look.places) == 1 else None
        if lines is None:
            continue  # `parts` reports a heading that stands nowhere or twice
        first, last = look.places[0]
        statement = _undoubled(item["statement"], start)
        if not _words(lines[first - 1:last], statement):
            errors.append(f"{at}: 'statement' does not stand in {path} {part}: {_differs(path, lines[first - 1:last], statement, first - 1)}. "
                          "Copy the words of the source, or put quoted words of it into 'part'")
    for kind, where, up in tasks:
        for at, claim in sp._located(up["task"], "claims", where) if kind == "task" and up["pending"] else ():
            source = claim["source"] if isinstance(claim.get("source"), dict) else {}
            if claim.get("kind") == "quote" and sp._is_text(claim.get("statement")) and sp._is_text(source.get("path")):
                _quote_claim(test, at, claim["statement"], _plain(source["path"], up), up, errors)


def _quote_claim(test, at, statement, path, up, errors):
    installed, words = PLUGIN_PATH_RE.fullmatch(path), _undoubled(statement, up)
    if not test.readable(installed[1] if installed else path):
        return
    if installed:
        file, writers = PLUGIN / installed[1].replace("\\", "/"), []
    else:
        look = test.finder.look(path, words, up, literal=True)
        file, writers = look.file, look.writers
        if look.state == "open":
            return
    lines = (text_lines(file) if file else None) or []
    if not lines and not writers:
        return  # the rule of the paths reports a file that nobody has
    given = QUOTED_RE.fullmatch(words)
    places = _words(lines, words) or (_words(lines, given[1]) if given else [])
    if len(places) == 1 or (not places and any(find_part(texts, words, literal=True) for _task, texts, _old in writers)):
        return
    if places:
        errors.append(f"{at}: 'statement' stands {len(places)} times in {path}, in {_numbers(places)}. Quote more words, so that they stand there once")
        return
    told = "".join(f" {task} writes the file and promises {', '.join(f'`{_shown(text)}`' for text in texts) or 'no part of it'}." for task, texts, _old in writers)
    errors.append(f"{at}: 'statement' does not stand in {path} letter for letter: {_differs(path, lines, words)}.{told} Copy the words of the source")


def _begun(path, tasks):
    """A task that has started writes the file, so the disk no longer shows what the planner read."""
    import scaffold_plan as sp
    start = tasks[0][2]
    key = sp._file_key(_plain(path, start), start)
    return any(sp._below(key, act.key) is not None for kind, _where, up in tasks if kind == "task" and not up["pending"]
               for act in up["site"].acts if act.task == sp._numbered_id(up, up["task"]))


# ---- the files of a split document

SPLIT_RE = re.compile(r"\s*\*\*Split index:\*\*\s*(\S.*)")


def _split_files(lines, key, root):
    """The paths that the split index of a file names, or None for a file without one."""
    from markdown_parser import fenced_lines
    fenced = fenced_lines(lines)
    form = next((form for k, line in enumerate(lines) if k not in fenced and (form := SPLIT_RE.match(_bare(line)))), None)
    if not form:
        return None
    text, before = re.sub(r"\[[^\]]*\]\(([^()]+)\)", r"\1", form[1]), None
    while text != before:
        text, before = re.sub(r"\([^()]*\)", "", text), text
    found, folder = [], posixpath.dirname(key)
    for name in (entry.strip().rstrip(".").strip("` ").replace("\\", "/") for entry in text.split(";")):
        beside = posixpath.normpath(posixpath.join(folder, name))
        if name:
            found.append(posixpath.normpath(name) if "/" in name and ((root / name).exists() or not (root / beside).exists()) and not name.startswith(".") else beside)
    return found


def split_documents(spec, _config, root, tasks, _last, errors, _notes):
    """The path of the file that holds the heading, in place of the index of a split document."""
    import scaffold_plan as sp
    from plan_change_rules import HEADING_FILES
    finder = PartFinder(spec, root, tasks) if root else None

    def split_of(path, up):
        key = finder.history(path, up)[0] if _Test.readable(path) and Path(path).suffix.lower() in HEADING_FILES else None
        return _split_files(text_lines(root / key) or [], key, root) if key and (root / key).is_file() else None

    for kind, where, up in tasks if root else ():
        for at, step in sp._located(up["task"], "steps", where) if kind == "task" else ():
            for spot, read in sp._located(step, "reads", at):
                path = _plain(read["path"], up) if sp._is_text(read.get("path")) else ""
                named = split_of(path, up) if path else None
                if named is None:
                    continue
                files, indexes, part = [], [sp._file_key(path, up)], _plain(str(read.get("part") or ""), up).strip()
                while named:
                    name = named.pop(0)
                    if name in (*files, *indexes):
                        continue
                    below = split_of(name, up)
                    (files if below is None else indexes).append(name)
                    named += below or []
                held = [name for name in files if part and finder.look(name, part, up).state in ("one", "several")]
                held = held or [name for name in reversed(indexes) if part and finder.look(name, part, up).state in ("one", "several")][:1]
                if len(held) == 1:
                    if held[0] != indexes[0]:
                        _repoint(up["task"], step, read, held[0])
                elif up["pending"]:
                    told = ", ".join(name if (root / name).is_file() or finder.look(name, "x", up).writers else f"{name}, which does not exist" for name in files)
                    why = f"{len(held)} files of it hold {_shown(part)}: {', '.join(held)}" if held else f"no file of it holds {_shown(part)}" if part else "the read names no 'part'"
                    errors.append(f"{spot}: {path} is the index of a split document, and {why}. Name in 'part' a heading that one file holds, or the file itself. The files of the split: {told}")


def _repoint(task, step, read, path):
    """Write the new path into a read, and into each `from` that names the old one as the source of a part."""
    import scaffold_plan as sp
    old, read["path"] = read["path"], path
    if any(other.get("path") == old for other in sp._rows(step, "reads")):
        return
    number = sp._place(step, sp._rows(task, "steps"))
    for out in sp._rows(task, "outputs"):
        for part in sp._rows(out, "holds"):
            if sp._is_text(part.get("from")) and re.match(rf"\s*step\s+{number}\s*:", part["from"]):
                part["from"] = re.sub(rf"(?<![\w./-]){re.escape(old)}(?![\w/-]|\.\w)", lambda _m: path, part["from"])
