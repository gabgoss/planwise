#!/usr/bin/env python3
"""Find who writes each text that a check searches, and compute the growth of each output: rules behind `derive` of `plan_fields.py`.

`DERIVE` of `plan_derive_rules.py` calls these rules in this order:

1. producers: `literal_from` of a check names who writes each searched text. The searched texts are the pattern of each search command and each
   `has` or `not` text of `expect`. The search asks a change or an output part of the task first, then a file of today, then an earlier task
   that writes the file, and for the output of a program its source, by `plan_program_texts.py`. A text without a producer is an error, and so
   is a typed place that does not hold the text. Each quoted text in `result` of a case with a new test needs a producer too.
   `_Places.given` builds the lines that a change or a part puts into a file, and `_holds` tests the pattern on them. The search and the test
   of a typed place ask the same functions. A present text of today counts only when the changes of the task leave it, by `_Places.behind`,
   and an absent text that a change of the task writes is an error, when the search alone gives the result and reads the whole file, by `_proof`.
   Of the `-e` patterns of one search for a present text, one is enough. An `old` that stands more than once in its file gives a note.
2. samples: `passes_on` is the line of today with `new` in place of `old`. A sample that does not hold the searched text is an error.
3. growth: `adds_bytes` becomes a number of bytes with its source in `size_from`, and a `cap` below the size after the task is an error.

A check that wants a text to be absent needs no producer when `fails_on` or `fails_with` shows the text.

What it cannot see: the pattern of a search behind `xargs` or `find -exec`, a pattern of `grep -v`, a pattern without a letter or a digit,
a text of an earlier task that a later one removes again, in which part of a split file a text without a heading arrives, and a definition or a
part that spells a text which must be absent.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import fnmatch
import os
import posixpath
import re
from collections import namedtuple

from plan_fields import _files, _growth, _plain, _sizes
from plan_program_texts import (
    HOLE,
    _anchored,
    _language,
    _printed,
    _says,
    _tool_fault,
    _tool_producer,
    sources,
)

# Programs whose output is text of their input.
PASS_ON = {"grep", "egrep", "fgrep", "zgrep", "rg", "awk", "gawk", "sed", "cat", "head", "tail", "sort", "uniq", "tr", "cut", "wc", "tee", "nl"}
# The words around a name where code defines it.
DEFINES = {"def", "class", "function", "func", "fn", "const", "let", "var", "async", "export", "default", "pub", "static", "public", "private"}
CLASSES = {"space": r"\s", "digit": "0-9", "alpha": "A-Za-z", "alnum": "A-Za-z0-9", "upper": "A-Z", "lower": "a-z", "blank": r" \t", "punct": r"!-/:-@\[-`{-~", "xdigit": "0-9A-Fa-f"}
# One searched text: what a message shows; the compiled pattern, or None when nobody can take it apart; its literal words, a tuple of pieces for
# each alternative; the files that the search reads, or None for the output of programs; those programs; and `present`, `absent` or `open`.
# `mates` is a number that the alternatives of one command share, or None: one of them is enough. `proof` is that of `_proof`.
Search = namedtuple("Search", "shown form pieces files tools wanted mates proof", defaults=(None, None))
# The options that leave each line of a file in the search, by the name of `SEARCHES`.
WHOLE_RE = {kind: re.compile(rf"-(?:[ceEFGPnhHowxilasbNSIqy{more}]|m[1-9]\d*|[ABCj]\d+)|--(?:colou?r(?:=.*)?|line-buffered|(?:no-)?heading|trim|stats)", re.DOTALL)
            for kind, more in (("grep", "rR"), ("rg", ".uL"))}


def _tasks_of(tasks):
    return [(where, up, up["task"]) for kind, where, up in tasks if kind == "task"]


# ---- the searched texts

def _patterns(words, kind):
    """(the patterns, the letters of the options, True when a file holds more patterns) of a search."""
    import scaffold_plan as sp
    letters, valued, others, plain = sp.SEARCHES[kind]
    given, operands, flags, rest = [], [], set(), iter(words)
    for word in rest:
        name, equals, value = word[2:].partition("=")
        if word == "--":
            operands += rest
        elif not re.match(r"-.", word):
            operands.append(word)
        elif word.startswith("--"):
            letter = valued.get(name) or plain.get(name)
            value = (value if equals else next(rest, "")) if name in valued or name in others else ""
            flags |= {letter} if letter else set()
            given += [value] if letter == "e" else []
        else:
            for k, letter in enumerate(word[1:], 2):
                flags.add(letter)
                if letter in letters:
                    value = word[k:] or next(rest, "")
                    given += [value] if letter == "e" else []
                    break
    return (given if {"e", "f"} & flags else operands[:1]), flags, "f" in flags


def _python_re(text, flags, kind):
    """A pattern of `grep` or `rg` as Python reads it."""
    if "F" in flags:
        return re.escape(text)
    rust = kind == "rg" or "P" in flags
    basic, out, k = not rust and "E" not in flags, [], 0
    while k < len(text):
        c, behind = text[k], text[k + 1:k + 2]
        # In a basic pattern `^` is an anchor only at such a start, and a sign of repetition stands for itself there or behind the anchor.
        start = basic and (not out or out[-1] in ("(", "|"))
        leading = start or (basic and out[-1] == "^")
        if c == "[" and (m := re.compile(r"\[(\^?)(\]?(?:\[:\w+:\]|[^\]])*)\]").match(text, k)):
            inner = m[2] if rust else m[2].replace("\\", "\\\\")
            inner = re.sub(r"\[:(\w+):\]", lambda name: CLASSES.get(name[1], ""), inner)
            out.append(f"[{m[1]}{inner}]")
            k = m.end()
            continue
        if c == "\\" and behind:
            out.append(behind if basic and behind in "(){}|+?" and not (leading and behind in "{+?") else r"\b" if behind in "<>" else c + behind)
            k += 2
            continue
        out.append("\\" + c if (basic and (c in "(){}|+?" or (c == "^" and not start))) or (c == "*" and (leading or not k)) else c)
        k += 1
    return "".join(out)


def _pieces(form):
    """The literal words of a Python pattern: for each alternative its pieces between the signs that stand for other text."""
    text = ""
    for m in re.finditer(r"\\[wWsSdDbB]|\\(.)|\[\^?\]?[^\]]*\]|(\|)|\{[\d,]*\}|([.*+?()^$])|([^\\])", form, re.DOTALL):
        text += m[1] or ("\1" if m[2] else m[4] or "\0")
    return tuple(found for part in text.split("\1") if (found := tuple(piece for piece in part.split("\0") if re.search(r"\w", piece))))


def _compiled(form, flags=()):
    try:
        return re.compile(form, re.IGNORECASE if "i" in flags else 0)
    except (re.error, OverflowError):
        return None


def _open_text(text):
    """A text holds a variable of the shell or a value that nobody knows yet."""
    return re.search(r"(?<!\\)\$(?:[A-Za-z_({]|\d)|(?<!\{)\{(?:fact|claim|census):", text) is not None


def _named_files(part, words, folder, up):
    """The keys of the files among the words of a command."""
    import scaffold_plan as sp
    folder = sp._in_folder(folder, part.folder)
    words = [*words, *(target for sign, target in part.redirects if sign.endswith("<"))]
    return [sp._file_key(sp._in_folder(folder, str(word)), up) for word in words if word]


def _source_of(parts, folder, up):
    """(the files, the programs) that supply what the last one of these commands of a pipe prints."""
    import scaffold_plan as sp
    files, tools = [], []
    for part in parts:
        words = sp._launched(list(part.bare))
        program = os.path.basename(words[0]).lower() if words else ""
        if program in sp._SEARCHES or words[:2] == ["git", "grep"]:
            names = sp._search_words(words[1 + (program == "git"):], "rg" if program == "rg" else "grep")[1]
        elif program in PASS_ON:
            names = [word for word in words[1:] if not word.startswith("-") and (program not in ("awk", "gawk", "sed", "tr") or sp._is_path_word(word))]
            names = names[1:] if program in ("awk", "gawk", "sed") and names and re.search(r"[{}\s;]|^s/|/[a-z]*$", names[0]) else names
            names = [name for name in names if not re.fullmatch(r"[\d,+-]+", name)]
        else:
            names = []
            if program and program not in ("cd", "pushd", "popd", "set", "export", "true", ":", "xargs"):
                tools.append(part)
        files += _named_files(part, names, folder, up)
    return files, tools


def _proof(part, parts, options, kind, expect):
    """How a search reads what it names when it alone gives the result, so that a line of a file decides it: `files` for the named files only, `folders`
    for all below a folder too, and `known` for the files there that git does not ignore. None: another command, a filter, an option or a redirect
    stands between the line and the result."""
    import scaffold_plan as sp
    others = [other for other in parts if other is not part]
    if part is not parts[-1] or part.nested or part.before in sp.PIPES or list(part.front) not in ([], ["!"]) or any(other.words[:1] not in (["cd"], ["pushd"]) for other in others):
        return None
    if kind == "git" or not all(WHOLE_RE[kind].fullmatch(option) for option in options):
        return None
    shows, counts = not sp._to_file(part) and "-q" not in options, "-c" in options
    if part.front:
        sure = "exit 0" in expect
    else:
        sure = "exit 1" in expect or (shows and (any(re.fullmatch(r"<?= 0", entry) for entry in expect) if counts else "empty" in expect))
    return None if not sure else "known" if kind == "rg" else "folders" if {"-r", "-R"} & set(options) else "files"


def _searches(check, up, folder):
    """Each text that a check searches, those of the command first and then those of `expect`."""
    import scaffold_plan as sp
    command, powershell = _plain(check["command"], up), sp._is_powershell(check, up["task"])
    parts, found = sp._scan(command, powershell).parts, []
    expect = [_plain(entry, up).strip() for entry in sp._spec_strings(check.get("expect"))]
    wanted = ("absent" if any(re.fullmatch(r"<?= 0|empty|exit 1", entry) for entry in expect) else "open" if any(entry.startswith("same as") for entry in expect) else "present")
    swapped = {"absent": "present", "present": "absent", "open": "open"}
    for k, part in enumerate(parts):
        words = sp._launched(list(part.bare))
        kind = "git" if words[:2] == ["git", "grep"] else "rg" if words[:1] == ["rg"] else "grep"
        if not words or not (kind == "git" or words[0] in sp._SEARCHES):
            continue
        rest = words[2 if kind == "git" else 1:]
        patterns, flags, more = _patterns(rest, kind)
        flags |= {"egrep": {"E"}, "fgrep": {"F"}}.get(words[0], set())
        if "v" in flags:
            continue
        options, names = sp._search_words(rest, kind)
        files, tools, proof = _named_files(part, names, folder, up), None, _proof(part, parts, options, kind, expect)
        if not files:
            front = [other for other in parts[:k] if (other.list, other.place) == (part.list, part.place)]
            files, tools = _source_of(front, folder, up) if front else (_named_files(part, ["."], folder, up), None)
        own = swapped[wanted] if ("L" in flags and kind != "rg") != (part.words[:1] == ["!"]) else wanted
        texts = [*patterns, *(["the patterns of a file"] if more else [])]
        for text in texts:
            form = _python_re(str(text), flags, kind)
            pieces = _pieces(form)
            if not pieces and not _open_text(text):
                continue  # such as `^## `, which any writer of the file can give
            form = rf"(?<!\w)(?:{form})(?!\w)" if "w" in flags else rf"^(?:{form})$" if "x" in flags else form
            opened = more or _open_text(str(text)) or getattr(text, "live", False)
            found.append(Search(str(text), None if opened else _compiled(form, flags), pieces, files, tools, own, k if len(texts) > 1 and own == "present" else None, proof))
    last = [part for part in parts if not part.nested and parts and (part.list, part.place) == (parts[-1].list, parts[-1].place)] or parts
    shown = parts[-1] if parts else None  # `cat` alone shows each line of its files
    whole = shown and shown.bare[:1] == ["cat"] and not any(word.startswith("-") for word in shown.bare[1:]) and not sp._to_file(shown) and _proof(shown, parts, (), "grep", ["exit 1"])
    for entry in expect:
        if form := re.fullmatch(r'(has|not) "(.+)"', entry, re.DOTALL):
            files, tools = _source_of(parts if any(p.after in ("&&", ";") or p.before in ("&&", ";") for p in last) else last, folder, up)
            found.append(Search(form[2], None if _open_text(form[2]) else re.compile(re.escape(form[2])), ((form[2],),), files, tools, "present" if form[1] == "has" else "absent", None, whole or None))
    return found


def _groups(searches):
    """The places of the searches, those of the alternatives of one command together."""
    found = {}
    for k, search in enumerate(searches):
        found.setdefault(("one", k) if search.mates is None else search.mates, []).append(k)
    return list(found.values())


# ---- the places that can hold a text

# What a change or a part puts into the files that a search reads. `entry` is its spelling in `literal_from`, `shown` its own text, and `lines`
# each whole line of the file that it makes. `name` is the text of a part, or of new code, whose line nobody knows yet: the file spells it with
# marks or words around it. `kind` is that of the part, or `code`. `words` are the texts of a verdict that stand in its place, `known` the words
# that may stand beside it, and `change` the change, or None for a part. `cells` holds the sign between two columns, the names of all columns
# of the output, and those between the same two headings of `holds`, for a column of a markdown table or of a sheet.
Place = namedtuple("Place", "entry shown lines name kind words known change cells")
RELOCATES = ("copy", "move", "split", "merge")
SIGNS = {".md": "|", ".markdown": "|", ".mdx": "|", ".csv": ",", ".tsv": "\t"}
DEFINED_RE = re.compile(rf"(?:(?:{'|'.join(sorted(DEFINES))})\s+)+[A-Za-z_$][\w.$]*(?:\(.*\))?")
NAMED_CODE_RE = re.compile(r"`?[A-Za-z_][\w.]*`?(?:\(.*\))?(?:\s*->\s*\S.*)?:?")


def _within(short, long):
    return re.search(rf"(?<!\w){re.escape(short)}(?!\w)", long) is not None


def _in_table(place, search, perhaps=False):
    """The header of a table with all its columns, or a row with a word of the verdict of this column, matches the pattern.

    A header that matches says something about this column when it does not match without it, or when it matches without the others. The
    headings of `holds` part two tables. `perhaps`: without a heading, a run of the columns can be a table of its own, when it leaves no column
    alone, because a table has two of them.
    """
    sign, names, own = place.cells

    def spelled(cells):
        marks = ("", "**", "`") if sign == "|" else ("", '"')
        for row in ([cell if cell in (HOLE, "\1") else f"{mark}{cell}{mark}" for cell in cells] for mark in marks):
            yield from (f"| {' | '.join(row)} |", f"|{'|'.join(row)}|") if sign == "|" else (sign.join(row),)

    def fits(row):
        def header(kept):
            return any(search.form.search(line) for line in spelled([name if kept(name) else "\1" for name in row]))
        if header(lambda name: True) and (header(lambda name: name == place.name) or not header(lambda name: name != place.name)):
            return True
        return any(_says(search, line, frozenset()) for word in place.words for line in spelled([word if name == place.name else HOLE for name in row]))

    if not perhaps:
        return any(map(fits, [names] if own == names else [names, own]))
    size = len(names) if sign == "|" and own == names else 0
    return any(fits(names[a:b]) for a in range(size) for b in range(a + 2, size + 1) if a != 1 and size - b != 1 and b - a < size and place.name in names[a:b])


def _holds(place, search):
    """One of the lines that a place puts into the file matches the pattern. Every test of a change or a part asks here.

    The line of a bare name is not known. Then each literal piece of the pattern stands in the name, or it holds the name with nothing but marks,
    words of a definition or `known` around it. A key and a symbol never fill a line alone, so an anchor beside them fails. New code with its
    first word, such as `def`, stands in front of its line, and the signs that open its body stand behind it.
    """
    if place.cells:
        return _in_table(place, search)
    if any(search.form.search(line) for line in place.lines):
        return True
    if place.change and place.change.get("new") and DEFINED_RE.fullmatch(place.shown.strip()):
        ends = ("", ":", " ->", " {", "{") if place.shown.strip().endswith(")") else (":", "(", " {", " = ", "=")
        return any(search.form.search(f"{space}{place.shown.strip()}{end}") for space in ("", "    ") for end in ends)
    small = search.form.flags & re.IGNORECASE

    def around(name, known, whole):
        bare = re.match(r"[A-Za-z_][\w.]*(?=\()", name)
        cores = [core.strip("`\"'") for core in ([name, bare[0]] if bare else [name])]  # the signature, and the name alone
        if not whole and any(search.form.search(core) and not search.form.search(f"| {core}") and not search.form.search(f"{core} |") for core in cores):
            return False
        text, cores = (name.lower(), [core.lower() for core in cores]) if small else (name, cores)

        def given(piece):
            # The sign of a list, a quote or a table stands in front of a text. The signs of a heading say more, so they must stand in the text.
            piece = re.sub(r"^[\s>|*+-]+|[\s|*]+$", "", piece.lower() if small else piece)
            if _within(piece, text):
                return True
            rests = [re.sub(rf"(?<!\w){re.escape(core)}(?!\w)", " ", piece, count=1) for core in cores]
            return any(rest != piece and set(re.findall(r"\w+", rest)) <= known for rest in rests)
        return any(all(map(given, pieces)) for pieces in search.pieces)

    known = DEFINES | place.known
    known = {word.lower() for word in known} if small else known
    return (place.name is not None and around(place.name, known, place.kind == "item")) or any(around(word, frozenset(), True) for word in place.words)


def _reached(key, files):
    """One of the files, folders or globs that a command names covers a file."""
    return any(name == "." or key == name or key.startswith(f"{name}/") or ("*" in name and fnmatch.fnmatch(key, name)) for name in files)


class _Places:
    """What the tasks up to one of them and the disk of today can give. `rows` holds each task of version 2 in its order."""

    def __init__(self, config, root, rows):
        self.config, self.root, self.rows, self.all, self.texts = config, root, rows, None, {}

    def until(self, task):
        """The tasks before a task."""
        return self.rows[:next(k for k, (_where, _up, row) in enumerate(self.rows) if row is task)]

    def given(self, up, task, files=None, front=False):
        """The `Place` of each change and each part of a task that writes into one of these files, or into any file. `front` puts the id of the
        task in front of the entry of a part."""
        import scaffold_plan as sp
        for change in sp._rows(task, "changes"):
            outs = sp._home_outputs(change, task, up)
            homes = [(sp._file_key(_plain(path, up), up), out) for out in outs for path in (out["path"], *sp._split_paths(out))]
            reached = [(key, out) for key, out in homes if files is None or _reached(key, files)]
            if files is not None and not reached:
                continue
            new, old = (_plain(change[key], up) if sp._is_text(change.get(key)) else "" for key in ("new", "old"))
            lines = [*new.splitlines(), *(line for key, out in reached for line in self.made(change, key, out, up, task))]
            if not lines:
                continue
            shown, code = new or old, change.get("kind") in ("add", "design", "rename", "change signature") and NAMED_CODE_RE.fullmatch(new.strip())
            entry = f"step {change['step']}" if sp.is_int(change.get("step")) else f"{outs[0]['path'] if outs else ''} {shown.strip().splitlines()[0]}".strip()
            yield Place(entry, shown, lines, new.strip() if code else None, "code", (), frozenset(), change, None)
        known = _status_words(task, up)
        for out in sp._rows(task, "outputs"):
            if sp._is_text(out.get("path")) and (files is None or any(_reached(sp._file_key(_plain(path, up), up), files) for path in (out["path"], *sp._split_paths(out)))):
                columns = [_plain(part["name"], up).strip("`*\"' ") for part in sp._rows(out, "holds") if part.get("kind") == "column" and sp._is_text(part.get("name"))]
                sign, tables = SIGNS.get(posixpath.splitext(out["path"])[1].lower()), [[]]
                for part in sp._rows(out, "holds"):
                    if str(part.get("name")).lstrip().startswith("#"):
                        tables.append([])
                    elif part.get("kind") == "column" and sp._is_text(part.get("name")):
                        tables[-1].append(part)
                for part in sp._rows(out, "holds"):
                    if sp._is_text(part.get("name")):
                        name = _plain(part["name"], up)
                        bare = "\n" not in name.strip() and re.match(r"[\w`\"'-]", name.strip()) and not name.strip().startswith("- ")
                        own = next((table for table in tables if any(one is part for one in table)), [])
                        cells = (sign, columns, [_plain(one["name"], up).strip("`*\"' ") for one in own]) if sign and own else None
                        lone = part.get("kind") in ("column", "key", "symbol", "status")
                        yield Place(f"{sp._numbered_id(up, task)} {out['path']} {part['name']}" if front else f"{out['path']} {part['name']}", name,
                                    [] if bare and lone else name.splitlines(), name.strip("`*\"' ") if cells else name.strip() if bare else None, part.get("kind") or "item",
                                    _verdict_texts(part, task, up), known, None, cells)

    def received(self, key, out, up, task, but=None):
        """The text of an output as a task receives it, from its old path for a moved file, behind each other change of the task than `but`."""
        import scaffold_plan as sp
        moved = out.get("action") == "move" and sp._is_text(out.get("moved_from"))
        source = sp._file_key(_plain(out["moved_from"], up), up) if moved else key
        text = self.today(source, up, task) if self.root else ""
        for other in sp._rows(task, "changes") if text and but is not None else ():
            if other is not but and other.get("kind") not in RELOCATES and any(one is out for one in sp._home_outputs(other, task, up)):
                text = _changed(text, other, up)
        return text

    def made(self, change, key, out, up, task):
        """The whole lines of a file that a change makes there: those behind `old` and `new`, and those that arrive from another file."""
        import scaffold_plan as sp
        if not self.root:
            return []
        if change.get("kind") in RELOCATES:
            return self.arriving(change, key, out, up, task)
        before = self.received(key, out, up, task, change)
        after = _changed(before, change, up).split("\n") if before else []
        held = set() if out.get("action") == "move" and sp._is_text(out.get("moved_from")) else set(before.split("\n"))
        return [line for line in after if line not in held]

    def arriving(self, change, key, out, up, task):
        """The lines that a copy, a move, a split or a merge brings into a file. A line that the plan sends to another file is none of them."""
        import scaffold_plan as sp
        from plan_derive_rules import _span
        old = _plain(str(change.get("old") or ""), up)
        named = [word.strip("`\"',;:") for word in old.split()]
        named = [word for word in named if sp._is_path_word(word) and not word.startswith("#")]
        words = [*named, *(word.strip("`\"',;:") for word in _plain(str(change.get("keeps_from") or ""), up).split()[:1])]
        homes = [path for one in sp._home_outputs(change, task, up) for path in (one["path"], one.get("moved_from")) if sp._is_text(path)]
        names = [next((home for home in homes if sp._same_file(word, _plain(home, up), up)), word) for word in words]
        names += [out["moved_from"]] if out.get("action") == "move" and sp._is_text(out.get("moved_from")) else []
        names += [] if names else [path for path in homes if path != out["path"]]
        rest = " ".join(word for word in old.split() if word.strip("`\"',;:") not in named) if named else old
        rest = re.sub(r"^(?:(?:and|the|of|in|from|to)\b\s*)+|(?:\s*\b(?:and|the|of|in|from|to))+$", "", rest.strip(" ,;&+`\"'"))
        found = []
        for source in dict.fromkeys(sp._file_key(_plain(name, up), up) for name in names):
            if source == key:
                continue  # what the file holds today is no line that arrives
            text = self.today(source, up, task)
            if not text:
                continue  # the lint names the missing source
            if out.get("action") == "move" and sp._is_text(out.get("moved_from")) and sp._file_key(_plain(out["moved_from"], up), up) == source:
                text = self.received(key, out, up, task, change)
            lines = text.split("\n")
            titles = _titles(lines)
            chosen = set(range(len(lines)))
            if rest:
                inside, below, _left = _span(lines, rest, "remove")
                inside |= {k for k, line in enumerate(lines) if rest in line}
                chosen = inside | below if inside or rest.startswith("#") else chosen
            here = _members_here(lines, titles, self.targets(change, key, titles, up))
            found += [line for k, line in enumerate(lines) if k in chosen and k in here]
        return found

    @staticmethod
    def targets(change, key, titles, up, stays=False):
        """For each member of `keeps` with a file behind its arrow: whether that file is this one. A dropped member arrives nowhere. `stays`: the
        file is the source of the change, so a member that stays is there."""
        import scaffold_plan as sp
        from plan_change_rules import _norm
        heads, sent = {title for _level, title in titles.values()}, {}
        for entry in sp._spec_strings(change.get("keeps")):
            form = re.fullmatch(r"(.*\S)\s*(?:->|\u2192)\s*(\S.*)", _plain(entry, up).strip(), re.DOTALL)
            if form and _norm(form[0]) not in heads:  # a heading can hold an arrow itself
                places = [place.strip("`\"") for place in re.split(r"\s*[,;]\s*|\s+and\s+", form[2].partition("#")[0].strip())]
                name = f"# {form[1].lstrip('# ')}"
                sent[_norm(name) if _norm(name) in heads else _norm(form[1])] = any(sp._same_file(place, key, up) or (stays and place.startswith("stays")) for place in places if place)
        reasons = change.get("because") if isinstance(change.get("because"), dict) else {}
        return {**sent, **{_norm(name[6:]): False for name in reasons if name.startswith("keeps ")}}

    def names(self, files):
        """Each file of today that a command reaches."""
        for name in files:
            if name.startswith("../") or "{" in name:
                continue
            if (self.root / name).is_file():
                yield name
            elif "*" in name or (self.root / name).is_dir():
                if self.all is None:
                    self.all = sorted(_files(self.config, self.root))
                yield from (path for path in self.all if _reached(path, [name]))

    def text(self, key):
        if key not in self.texts:
            data = (self.root / key).read_bytes() if (self.root / key).is_file() else b""
            self.texts[key] = "" if b"\0" in data[:4096] else data.decode("utf-8-sig", errors="replace").replace("\r\n", "\n")
        return self.texts[key]

    def today(self, key, up, task):
        """The text of a file as a task receives it, behind the typed cuts of the earlier tasks."""
        import scaffold_plan as sp
        text, before = self.text(key), [act for act in up["before"].acts if not act.done and sp._below(key, act.key) is not None]
        for _where, other_up, other in self.until(task) if text and before else ():
            own = sp._numbered_id(other_up, other)
            text = self.left(text, key, [act for act in before if act.task == own], other_up, other)
        return text

    def behind(self, key, up, task):
        """The text of a file as a task leaves it. The disk shows the work of a task that has started, so its text stays."""
        text = self.today(key, up, task)
        return self.left(text, key, up["site"].acts[len(up["before"].acts):], up, task) if text and up["pending"] else text

    def left(self, text, key, acts, up, task):
        """What the deletes, the moves and the changes of a task leave of a text. `acts` are the actions of this task."""
        import scaffold_plan as sp
        acts = [act for act in acts if sp._below(key, act.key) is not None]
        if any(act.kind == "remove" for act in acts):
            return ""
        for change in sp._rows(task, "changes") if acts else ():
            homes = [sp._file_key(_plain(out["path"], up), up) for out in sp._home_outputs(change, task, up)]
            if not sp._is_text(change.get("old")) or key not in homes:
                continue
            if change.get("kind") in ("move", "split") and len(homes) > 1:  # what goes to another file leaves this one
                first, _blank, rest = _plain(change["old"], up).strip().partition(" ")
                whole = sp._same_file(first.strip("`\"',;:"), key, up)
                lines = text.split("\n")
                here = _members_here(lines, _titles(lines), self.targets(change, key, _titles(lines), up, True))
                text = "\n".join(line for k, line in enumerate(lines) if k in here)
                change = {**change, "kind": "remove", "new": "", "old": rest.strip() if whole else change["old"]}
            text = text if _times(text, change, up) > 1 else _changed(text, change, up)
        return text

    def unclear(self, change, up, task):
        """[(an output, its text, how many times it holds `old`)] for a change of one place whose `old` stands at several ones."""
        import scaffold_plan as sp
        found = []
        for out in sp._home_outputs(change, task, up) if self.root and up["pending"] else ():
            text = self.received(sp._file_key(_plain(out["path"], up), up), out, up, task, change)
            if (count := _times(text, change, up)) > 1:
                found.append((out, text, count))
        return found


def _titles(lines):
    """{line: (level, the words)} of each heading."""
    from plan_change_rules import _headings, _norm
    from scaffold_plan import fenced_lines
    return {k: (level, _norm(f"# {title}")) for k, level, title in _headings(lines, fenced_lines(lines))}


def _members_here(lines, titles, sent):
    """The lines that belong to a file. `sent` says it for some members, and a line below a heading goes with it."""
    from plan_change_rules import _norm
    above, found = [], set()
    for k, line in enumerate(lines):
        if k in titles:
            above = [row for row in above if row[0] < titles[k][0]]
            above.append((titles[k][0], sent.get(titles[k][1], above[-1][1] if above else True)))
        here = above[-1][1] if above else True
        if here if k in titles else sent.get(_norm(line), here):
            found.add(k)
    return found


def _spots(text, old):
    """The place of each `old` in a text: where it stands as whole words, because `row` is no part of `rows`, or else each one."""
    words = (r"(?<!\w)" if re.match(r"\w", old) else "") + re.escape(old) + (r"(?!\w)" if re.search(r"\w\Z", old) else "")
    return [m.span() for m in re.finditer(words, text)] or [m.span() for m in re.finditer(re.escape(old), text)]


def _put(text, spots, new):
    """A text with `new` at these places."""
    ends = [0, *(end for _start, end in spots)]
    return "".join(text[a:start] + new for a, (start, _end) in zip(ends, spots, strict=False)) + text[ends[-1]:]


def _times(text, change, up):
    """How many places of a text a change can mean. A rename, a copy and the cut of a section mean all that they name, so they give 0."""
    old = _plain(change["old"], up) if isinstance(change.get("old"), str) else ""
    if not old.strip() or change.get("kind") in ("rename", *RELOCATES) or (change.get("kind") == "remove" and re.fullmatch(r"#{1,6}\s+[^\n]+", old.strip())):
        return 0
    return len(_spots(text, old))


def _changed(text, change, up):
    """A text behind a typed change that names its words, or that removes the section below a heading."""
    if not isinstance(change.get("old"), str):
        return text
    old, new = _plain(change["old"], up), _plain(str(change.get("new") or ""), up)
    if change.get("kind") == "remove" and re.fullmatch(r"#{1,6}\s+[^\n]+", old.strip()):
        from plan_derive_rules import _span
        lines = text.split("\n")
        inside, _below, _left = _span(lines, old.strip(), "remove")
        return "\n".join(line for k, line in enumerate(lines) if k not in inside)
    if not old.strip() or change.get("kind") == "copy":
        return text
    return _put(text, _spots(text, old), new)


def _outcomes(verdict, up):
    """The texts that a verdict can show."""
    import scaffold_plan as sp
    return [re.sub(r":\s*exit \d+\s*$", "", str(row.get("value"))).strip() for row in sp._rows(sp._word_list(verdict, up), "outcomes")]


def _status_words(task, up):
    """The words that the status parts of a task can show."""
    import scaffold_plan as sp
    return frozenset(word for verdict in sp._rows(task, "verdicts") for text in _outcomes(verdict, up) for word in re.findall(r"\w+", text))


def _verdict_texts(part, task, up):
    """The texts that stand in the column or the line of a part that shows a verdict. A verdict without a part of its name may stand in any of them."""
    import scaffold_plan as sp
    verdicts, name = sp._rows(task, "verdicts"), str(part.get("name")).strip()
    own = [verdict for verdict in verdicts if str(verdict.get("name")).strip() == name]
    if not own and sp._gives_verdict(part):
        names = {str(row.get("name")).strip() for out in sp._rows(task, "outputs") for row in sp._rows(out, "holds")}
        own = [verdict for verdict in verdicts if str(verdict.get("name")).strip() not in names]
    return tuple(text for verdict in own for text in _outcomes(verdict, up) if text)


# ---- the search for the writer

def _file_producer(search, places, up, task):
    """(the entry for `literal_from`, the change or None) of the first place that writes a text into a file which the search reads, or None."""
    own = next(((place.entry, place.change) for place in places.given(up, task, search.files) if _holds(place, search)), None)
    if own and search.wanted != "absent":
        return own
    held = places.behind if search.wanted == "present" else places.today
    for key in places.names(search.files) if places.root else ():
        if any(search.form.search(line) for line in places.text(key).split("\n")) and any(search.form.search(line) for line in held(key, up, task).split("\n")):
            return f"today: {key}", None
    for _where, other_up, other in reversed(places.until(task)):
        for place in places.given(other_up, other, search.files, True):
            if _holds(place, search):
                return _of_task(place.entry, other_up, other), None
    return own


def _written_absent(search, places, up, task):
    """The entry of the first change of the task that surely writes a line with a text which must be absent, or None."""
    import scaffold_plan as sp
    if search.wanted != "absent" or search.form is None or not search.files or not search.proof or not up["pending"]:
        return None
    keys = [sp._file_key(_plain(path, up), up) for out in sp._rows(task, "outputs") if sp._is_text(out.get("path")) for path in (out["path"], *sp._split_paths(out))]
    for place in places.given(up, task, [key for key in keys if _reads_whole(key, search, places)]):
        if not (change := place.change):
            continue
        new = _plain(change["new"], up).splitlines() if sp._is_text(change.get("new")) else []
        made, unclear, replaces = place.lines[len(new):], places.unclear(change, up, task), sp._has(change, "old")
        # `new` of a move names a file, and that of a setting or a design tells of a value. It counts for an `old` that the file holds, and a piece of
        # a line does not say how the line starts or ends.
        edged = _anchored(search.form) or re.search(r"\(\?<?[!=]|\\[bBAZ]", search.form.pattern)
        told = change.get("kind") in (*RELOCATES, "design", "change setting") or ((replaces or place.name is not None) and edged) or (replaces and not (made or unclear))
        made = [] if unclear else made
        if any(search.form.search(line) for line in [*([] if told else new), *made]):
            return place.entry
    return None


def _reads_whole(key, search, places):
    """A search with a `proof` surely reads this file. A star of the shell stays in its folder and passes a hidden name by."""
    for name in search.files:
        if key == name or ("*" in name and not re.search(r"[?\[{]", name) and re.fullmatch(
                "/".join(("(?!\\.)" if part.startswith("*") else "") + "[^/]*".join(map(re.escape, re.split(r"\*+", part))) for part in name.split("/")), key)):
            return True
        if search.proof != "files" and (name == "." or key.startswith(f"{name}/")):
            below = key if name == "." else key[len(name) + 1:]
            if search.proof == "folders" or (places.root and not re.search(r"(?:^|/)\.", below) and key in places.names([name])):
                return True
    return False


def _of_task(entry, up, task):
    from scaffold_plan import _numbered_id
    name = _numbered_id(up, task)
    return entry if entry.startswith(name) else f"{name} {entry}"


def _producer(search, places, up, task, check):
    if search.form is None:
        return None
    found = _file_producer(search, places, up, task) if search.files else None
    if not found and search.tools:
        found = _tool_producer(search, places, up, task, check)
    if not found and search.files and not search.tools:
        found = _log_producer(search, places, up, task)
    return found


def _log_producer(search, places, up, task):
    """The program whose output a command of the task writes into the file that the search reads."""
    import scaffold_plan as sp
    for run in (run for step in sp._rows(task, "steps") for run in sp._rows(step, "runs") if sp._is_text(run.get("command"))):
        folder = next((_plain(row["folder"], up) for row in (run, task) if sp._is_text(row.get("folder"))), "")
        parts = sp._scan(_plain(run["command"], up), sp._is_powershell(run, task)).parts
        for part in parts:
            targets = [target for sign, target in part.redirects if ">" in sign] + (list(part.bare[1:]) if part.bare[:1] == ["tee"] else [])
            if any(_reached(sp._file_key(sp._in_folder(folder, str(target)), up), search.files) for target in targets):
                front = [other for other in parts if (other.list, other.place) == (part.list, part.place)]
                if found := _tool_producer(search._replace(tools=_source_of(front, folder, up)[1]), places, up, task, run):
                    return found
    return None


def _own_files(search, places, up):
    """The files of a search in which a typed place must write, or None when something else than a change writes them, as a command does."""
    import scaffold_plan as sp
    files = search.files
    if not files:
        return None
    outs = [(sp._file_key(_plain(path, row_up), row_up), out) for _where, row_up, row in places.rows for out in sp._rows(row, "outputs")
            if sp._is_text(out.get("path")) for path in (out["path"], *sp._split_paths(out))]
    reached = [out for key, out in outs if _reached(key, files)]
    there = reached or not places.root or any(True for _key in places.names(files))
    return files if there and not any(sp._has(out, "made_by") or out["path"].endswith("/") for out in reached) else None


def _place_fault(entry, search, places, up, task, check, doubts):
    """Why a typed place does not write the text, or None. The disk says it only for a task that has not started, because it shows the work of the task.
    `doubts` gets a note on each program whose output nobody can follow, and on each table that nobody can tell from another one."""
    import scaffold_plan as sp
    text = _plain(entry, up).strip()
    kind, _colon, name = text.partition(":")
    name = name.strip()
    if kind == "today":
        if not places.root or not up["pending"]:
            return None
        key = sp._file_key(name, up)
        if not (places.root / key).is_file():
            return "which names no file of today"

        def shows(text):
            return any(search.form.search(line) for line in text.split("\n"))
        if search.form is None or shows((places.behind if search.wanted == "present" else places.today)(key, up, task)):
            return None
        return "which the task itself takes away" if shows(places.today(key, up, task)) else "which an earlier task takes away" if shows(places.text(key)) else "which does not hold it"
    if kind == "tool":
        if not places.root or not name or not up["pending"]:
            return None if name else "which names no program"
        return _tool_fault(name, search, places, up, task, check, doubts)
    form = re.fullmatch(r"(?:(\S+-S\d+-\d+-\d+)\s+)?(.*)", text, re.DOTALL)
    rows = [(None, up, task), *reversed(places.until(task))]
    rows = [row for row in rows if not form[1] or sp._numbered_id(row[1], row[2]) == form[1]]
    files = _own_files(search, places, up)

    def writes(place, own_up):
        """The place gives the text, or it is a change of a line that the disk shows in its new form only, or a column of what can be a table of its own."""
        if search.form is None or _holds(place, search) or (place.change is not None and sp._has(place.change, "old") and not (places.root and own_up["pending"])):
            return True
        if not place.cells or not _in_table(place, search, True):
            return False
        doubts.append(f"says that {text} writes {sp._quoted(search.shown)}, and `holds` does not say which columns stand in one table. Put the heading of each table in front of its columns")
        return True

    if step := re.fullmatch(r"step\s+(\d+)\b.*", form[2], re.DOTALL):
        _where, own_up, own = rows[0] if rows else (None, up, {})
        steps, n = sp._rows(own, "steps"), int(step[1])
        if not 1 <= n <= len(steps):
            return "which names no step"
        made = [part for out in sp._rows(own, "outputs") for part in sp._rows(out, "holds") if re.match(rf"\s*step {n}\b", str(part.get("from")))]
        given = list(places.given(own_up, own, files))
        given = [place for place in given if (place.change.get("step") == n if place.change else any(place.shown == _plain(str(part.get("name")), own_up) for part in made))]
        if search.form is None or any(writes(place, own_up) for place in given):
            return None
        if given or files is None:
            commands = [_plain(run["command"], own_up) for run in sp._rows(steps[n - 1], "runs") if sp._is_text(run.get("command"))]
            said = _plain(str(steps[n - 1].get("text")), own_up)
            if any(search.form.search(line) for command in commands for line in command.splitlines()) or any(all(piece.strip() in said for piece in pieces) for pieces in search.pieces):
                return None
        return "whose text, changes and parts do not hold it"
    named = [(len(place.shown), place, own_up) for _where, own_up, own in rows for place in places.given(own_up, own)
             if form[2].endswith(place.shown.strip()) or form[2].endswith(place.shown.strip().splitlines()[0])]
    if not named:
        return "which names no step, no part of an output, no `today: <path>` and no `tool: <program>`"
    longest = max(row[0] for row in named)
    here = [(place, own_up) for _where, own_up, own in rows for place in places.given(own_up, own, files)]
    return None if any(place.shown == other.shown and writes(place, own_up) for size, other, _up in named if size == longest for place, own_up in here) else "which does not hold it"


# ---- the rules

def _checks(where, up, task):
    """(where, check, the folder of its command) for each check with a command."""
    import scaffold_plan as sp
    for at, criterion in sp._located(task, "criteria", where):
        for spot, check in sp._located(criterion, "checks", at):
            if sp._is_text(check.get("command")):
                yield spot, check, next((_plain(row["folder"], up) for row in (check, task) if sp._is_text(row.get("folder"))), "")


def producers(_spec, config, root, tasks, _last, errors, notes):
    """`literal_from` of each check, and a producer for each quoted text in the result of a case."""
    from scaffold_plan import _has, _is_texts, _quoted
    rows = _tasks_of(tasks)
    places = _Places(config, root, rows)
    for where, up, task in rows:
        for at, check, folder in _checks(where, up, task):
            searches = _searches(check, up, folder)
            if not searches:
                continue
            if wrong := [(search, entry) for search in searches if (entry := _written_absent(search, places, up, task))]:
                errors.extend(f"{at}: the check searches {_quoted(search.shown)} and wants it absent, and {entry} writes it. Search the text that the task takes away, or expect the new one"
                              for search, entry in wrong)
                continue
            notes += [line for search in searches for line in _twice(search, places, where, up, task) if line not in notes]
            groups = _groups(searches)
            if _has(check, "literal_from"):
                typed = check["literal_from"]
                if not _is_texts(typed):
                    continue
                if len(typed) not in (1, len(searches)):
                    errors.append(f"{at}: 'literal_from' has {len(typed)} entries, and the check searches {len(searches)} texts: "
                                  f"{', '.join(_quoted(one.shown) for one in searches)}. Name one place for each, or one for all of them")
                    continue
                typed = typed * len(searches) if len(typed) == 1 else typed
                for group in groups:
                    doubts = []
                    faults = [_place_fault(typed[k], searches[k], places, up, task, check, doubts) for k in group]
                    if all(faults):
                        errors.extend(f"{at}: 'literal_from' says that {typed[k]} writes {_quoted(searches[k].shown)}, {fault}. The place must hold the text letter for letter"
                                      for k, fault in zip(group[:1], faults, strict=False))
                    notes.extend(f"{at}: 'literal_from' {doubt}" for doubt in dict.fromkeys(doubts))
                continue
            found = [_producer(search, places, up, task, check) for search in searches]
            for group in groups:
                hit = next((found[k] for k in group if found[k]), None)
                for k in group:
                    found[k] = found[k] or hit
            if all(found):
                entries = [entry for entry, _change in found]
                check["literal_from"] = entries[:1] if len(groups) == 1 and len(set(entries)) == 1 else entries
            for k, search in enumerate(searches):
                if not found[k] and k in [group[0] for group in groups] and _owes_producer(search, check, places, up):
                    errors.append(f"{at}: the check searches {_quoted(search.shown)}, and " + (
                        "the build cannot take this pattern apart" if search.form is None else "no change, part, file of today or program of the command writes this text")
                        + ". Search the text that the task writes, or name its writer in 'literal_from': `step <n>`, a named part of an output, `today: <path>` or `tool: <program>`")
        if up["pending"]:
            _case_texts(where, up, task, places, errors)


def _twice(search, places, where, up, task):
    """A note for each change whose `old` stands more than once in a file, when the search finds a line there that may be the changed one."""
    import scaffold_plan as sp
    for at, change in sp._located(task, "changes", where) if search.form and search.files and search.wanted == "present" else ():
        for out, text, count in places.unclear(change, up, task):
            if _reached(sp._file_key(_plain(out["path"], up), up), search.files):
                before, after = (any(search.form.search(line) for line in own.split("\n")) for own in (text, _changed(text, change, up)))
                if before and not after:
                    yield (f"{at}: 'old' is {sp._quoted(change['old'])}, which stands {count} times in {out['path']}, so the build takes each one as still there. "
                           "Add words around it until it stands there once")


def _owes_producer(search, check, places, up):
    """False when nobody can look the text up without the project, or when a sample shows a text that must be absent."""
    if search.form is None:
        return True
    if not places.root or search.wanted == "open" or not up["pending"]:
        return False
    samples = [_plain(str(check.get(key)), up) for key in ("fails_on", "fails_with")]
    loose = [pieces for pieces in search.pieces if any(all(piece.strip() in sample for piece in pieces) for sample in samples)]
    return not (search.wanted == "absent" and (loose or any(search.form.search(sample) for sample in samples)))


def _case_texts(where, up, task, places, errors):
    """Refuse a quoted text in `result` of a case with a new test that no place of the plan or of its files writes."""
    import scaffold_plan as sp
    from scaffold_plan import _quoted
    for at, change in sp._located(task, "changes", where) if places.root else ():
        homes = [sp._file_key(_plain(out["path"], up), up) for out in sp._home_outputs(change, task, up)]
        for spot, case in sp._located(change, "cases", at):
            test = re.fullmatch(r"(.+?)::(?:.*::)?([\w-]+)(?:\[.*\])?", _plain(str(case.get("test")), up).strip())
            if not test or not sp._is_text(case.get("result")):
                continue
            if any(_within(test[2], places.text(key)) for key in places.names([sp._file_key(test[1], up), f"*/{test[1]}"])):
                continue  # the test stands there today
            for text in re.findall(r'"([^"\n]*[^\W\d_][^"\n]*)"', _plain(case["result"], up)):
                search = Search(text, re.compile(re.escape(text)), ((text,),), homes, None, "present")
                said = [case.get("given")] + [change.get(key) for key in ("new", "defect", "design")]
                said += [step.get("text") for step in sp._rows(task, "steps")]
                if not (any(text in _plain(str(value), up) for value in said if value) or _file_producer(search, places, up, task)
                        or any(search.form.search(source) or _printed(search, source, _language(name, source)) for key in homes for name, source in sources(places, key, up, task))
                        or any(_printed(search, made, _language(homes[0], places.text(homes[0]) or made)) for made in ("\n".join(place.lines) for place in places.given(up, task, homes)))):
                    errors.append(f"{spot}: 'result' compares {_quoted(text)}, and no change, step, part or file of the code writes this text. Spell it as the code "
                                  "writes it, or state it in the text of the step")


def samples(_spec, config, root, tasks, _last, errors, _notes):
    """`passes_on` of each check whose text comes from a change of a line, and the test of a typed sample."""
    from scaffold_plan import _file_key, _home_outputs, _is_text, _quoted
    rows = _tasks_of(tasks)
    places = _Places(config, root, rows)
    for where, up, task in rows:
        for at, check, folder in _checks(where, up, task):
            searches = [search for search in _searches(check, up, folder) if search.form is not None and search.wanted == "present"]
            groups = _groups(searches)
            if _is_text(check.get("passes_on")):
                sample = _plain(check["passes_on"], up)
                errors.extend(f"{at}: 'passes_on' is {_quoted(check['passes_on'])}, which does not hold the searched text {_quoted(searches[group[0]].shown)}. Give a sample "
                              "that the check accepts" for group in groups if not any(searches[k].form.search(line) for k in group for line in sample.splitlines()))
                continue
            made = {}
            for k, search in enumerate(searches) if root and up["pending"] else ():
                hit = _file_producer(search, places, up, task) if search.files else None
                change = hit[1] if hit else None
                if not change or not _is_text(change.get("old")) or not _is_text(change.get("new")) or change.get("kind") in RELOCATES:
                    continue
                old, new = _plain(change["old"], up), _plain(change["new"], up)
                for out in _home_outputs(change, task, up):
                    text = places.received(_file_key(_plain(out["path"], up), up), out, up, task, change) if _reached(_file_key(_plain(out["path"], up), up), search.files) else ""
                    if spots := _spots(text, old):
                        lines, every = [], change.get("kind") == "rename"
                        for start, stop in spots:
                            first, end = text.rfind("\n", 0, start) + 1, text.find("\n", stop)
                            end = end if end >= 0 else len(text)
                            lines.append(_put(text[first:end], [(a - first, b - first) for a, b in spots if first <= a and b <= end and (every or a == start)], new))
                        line = next((line for line in lines if any(search.form.search(one) for one in line.splitlines())), None)
                        if line is not None:
                            made.setdefault(next(n for n, group in enumerate(groups) if k in group), line)
                        elif not any(search.form.search(one) for one in _changed(text, change, up).split("\n")):
                            errors.append(f"{at}: the check searches {_quoted(search.shown)}, and the change writes the line {_quoted(lines[0])}, which does not hold it. "
                                          "Search the line as the file will spell it")
                        break
            if made and len(made) == len(groups):
                check["passes_on"] = "\n".join(dict.fromkeys(made.values()))


def growth(_spec, config, root, tasks, _last, errors, _notes):
    """`adds_bytes` as a number of bytes with its source, and each `cap` beside the size after the task.

    A task at work wrote an unknown part of its growth, so a `cap` is tested only when no writer of the file up to its task is at work.
    """
    import scaffold_plan as sp
    started = {sp._numbered_id(up, task) for _where, up, task in _tasks_of(tasks) if not up["pending"]}
    for where, up, task in _tasks_of(tasks) if root else ():
        for at, out in sp._located(task, "outputs", where):
            if not sp._is_text(out.get("path")) or out.get("action") not in ("create", "edit", "move"):
                continue
            # A split or a merge keeps its share, because the lint wants the share there.
            shared = any(change.get("kind") in ("split", "merge") and any(one is out for one in sp._home_outputs(change, task, up)) for change in sp._rows(task, "changes"))
            if sp._is_text(out.get("adds_bytes")) and not shared:
                grown = _growth(out, up, task, tasks, root, config)
                if grown:
                    out["adds_bytes"] = round(grown[0])
                    if not sp._has(out, "size_from") and out["adds_bytes"]:
                        out["size_from"] = grown[2]
            cap = re.fullmatch(r"(\d+)\s+(bytes|lines)", _plain(str(out.get("cap")), up).strip())
            key = sp._file_key(_plain(out["path"], up), up)
            known = up["pending"] and not any(act.key == key and act.task in started and not act.done for act in up["site"].acts)
            size = _sizes(tasks, out["path"], task, root, config) if cap and known and not out["path"].endswith("/") else None
            if size:
                after = round(size[cap[2] == "lines"])
                if after > int(cap[1]):
                    errors.append(f"{at}: 'cap' is {out['cap']}, and the writers up to this task bring {out['path']} to {after} {cap[2]}. Raise the cap, or let the "
                                  "task write less")
