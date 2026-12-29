#!/usr/bin/env python3
"""Find who writes each text that a check searches, and compute the growth of each output: rules behind `derive` of `plan_fields.py`.

`DERIVE` of `plan_derive_rules.py` calls these rules in this order:

1. producers: `literal_from` of a check names who writes each searched text. The searched texts are the pattern of each search command and each
   `has` or `not` text of `expect`. The search asks a change or an output part of the task first, then a file of today, then an earlier task
   that writes the file, and for the output of a program its source. A text without a producer is an error, and so is a typed place that does
   not hold the text. Each quoted text in `result` of a case with a new test needs a producer too.
   `_Places.given` builds the lines that a change or a part puts into a file, and `_holds` tests the pattern on them. For a program `_texts_of`
   builds the lines that its source can print, and `_printed` tests them. The search and the test of a typed place ask the same functions.
2. samples: `passes_on` is the line of today with `new` in place of `old`. A sample that does not hold the searched text is an error.
3. growth: `adds_bytes` becomes a number of bytes with its source in `size_from`, and a `cap` below the size after the task is an error.

A check that wants a text to be absent needs no producer when `fails_on` or `fails_with` shows the text.

What it cannot see: the pattern of a search behind `xargs` or `find -exec`, a pattern of `grep -v`, a pattern without a letter or a digit,
whether a program from outside the repository prints a text, a line that a program builds from texts of several statements, the value in a
printed line, a text of an earlier task that a later one removes again, and in which part of a split file a text without a heading arrives.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import ast
import fnmatch
import functools
import json
import os
import posixpath
import re
import textwrap
import warnings
from collections import namedtuple

from plan_fields import _files, _growth, _plain, _sizes

# Programs whose output is text of their input.
PASS_ON = {"grep", "egrep", "fgrep", "zgrep", "rg", "awk", "gawk", "sed", "cat", "head", "tail", "sort", "uniq", "tr", "cut", "wc", "tee", "nl"}
# The words around a name where code defines it.
DEFINES = {"def", "class", "function", "func", "fn", "const", "let", "var", "async", "export", "default", "pub", "static", "public", "private"}
CLASSES = {"space": r"\s", "digit": "0-9", "alpha": "A-Za-z", "alnum": "A-Za-z0-9", "upper": "A-Z", "lower": "a-z", "blank": r" \t", "punct": r"!-/:-@\[-`{-~", "xdigit": "0-9A-Fa-f"}
# One searched text: what a message shows; the compiled pattern, or None when nobody can take it apart; its literal words, a tuple of pieces for
# each alternative; the files that the search reads, or None for the output of programs; those programs; and `present`, `absent` or `open`.
Search = namedtuple("Search", "shown form pieces files tools wanted")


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
        files, tools = _named_files(part, sp._search_words(rest, kind)[1], folder, up), None
        if not files:
            front = [other for other in parts[:k] if (other.list, other.place) == (part.list, part.place)]
            files, tools = _source_of(front, folder, up) if front else (_named_files(part, ["."], folder, up), None)
        own = swapped[wanted] if ("L" in flags) != (part.words[:1] == ["!"]) else wanted
        for text in [*patterns, *(["the patterns of a file"] if more else [])]:
            form = _python_re(str(text), flags, kind)
            pieces = _pieces(form)
            if not pieces and not _open_text(text):
                continue  # such as `^## `, which any writer of the file can give
            form = rf"(?<!\w)(?:{form})(?!\w)" if "w" in flags else rf"^(?:{form})$" if "x" in flags else form
            opened = more or _open_text(str(text)) or getattr(text, "live", False)
            found.append(Search(str(text), None if opened else _compiled(form, flags), pieces, files, tools, own))
    last = [part for part in parts if not part.nested and parts and (part.list, part.place) == (parts[-1].list, parts[-1].place)] or parts
    for entry in expect:
        if form := re.fullmatch(r'(has|not) "(.+)"', entry, re.DOTALL):
            files, tools = _source_of(parts if any(p.after in ("&&", ";") or p.before in ("&&", ";") for p in last) else last, folder, up)
            found.append(Search(form[2], None if _open_text(form[2]) else re.compile(re.escape(form[2])), ((form[2],),), files, tools, "present" if form[1] == "has" else "absent"))
    return found


# ---- the places that can hold a text

# What a change or a part puts into the files that a search reads. `entry` is its spelling in `literal_from`, `shown` its own text, and `lines`
# each whole line of the file that it makes. `name` is the text of a part, or of new code, whose line nobody knows yet: the file spells it with
# marks or words around it. `kind` is that of the part, or `code`. `words` are the texts of a verdict that stand in its place, `known` the words
# that may stand beside it, and `change` the change, or None for a part. `table` says that a column stands between the bars of a markdown table.
Place = namedtuple("Place", "entry shown lines name kind words known change table")
RELOCATES = ("copy", "move", "split", "merge")
NAMED_CODE_RE = re.compile(r"`?[A-Za-z_][\w.]*`?(?:\(.*\))?(?:\s*->\s*\S.*)?:?")


def _within(short, long):
    return re.search(rf"(?<!\w){re.escape(short)}(?!\w)", long) is not None


def _holds(place, search):
    """One of the lines that a place puts into the file matches the pattern. Every test of a change or a part asks here.

    The line of a bare name is not known. Then each literal piece of the pattern stands in the name, or it holds the name with nothing but marks,
    words of a definition or `known` around it. A cell of a table, a key and a symbol never fill a line alone, so an anchor beside them fails.
    """
    if any(search.form.search(line) for line in place.lines):
        return True
    small = search.form.flags & re.IGNORECASE

    def around(name, known, whole):
        core = re.match(r"[A-Za-z_][\w.]*(?=\()", name)
        core = (core[0] if core else name).strip("`\"'")
        if search.form.search(core):
            starts, ends = not search.form.search(f"| {core}"), not search.form.search(f"{core} |")
            if (starts or ends) if place.table else (starts and ends and not whole):
                return False
        text, core = (name.lower(), core.lower()) if small else (name, core)

        def given(piece):
            # The sign of a list, a quote or a table stands in front of a text. The signs of a heading say more, so they must stand in the text.
            piece = re.sub(r"^[\s>|*+-]+|[\s|*]+$", "", piece.lower() if small else piece)
            if _within(piece, text):
                return True
            rest = re.sub(rf"(?<!\w){re.escape(core)}(?!\w)", " ", piece, count=1)
            return rest != piece and set(re.findall(r"\w+", rest)) <= known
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
            yield Place(entry, shown, lines, new.strip() if code else None, "code", (), frozenset(), change, False)
        known = _status_words(task, up)
        for out in sp._rows(task, "outputs"):
            if sp._is_text(out.get("path")) and (files is None or any(_reached(sp._file_key(_plain(path, up), up), files) for path in (out["path"], *sp._split_paths(out)))):
                for part in sp._rows(out, "holds"):
                    if sp._is_text(part.get("name")):
                        name = _plain(part["name"], up)
                        bare = "\n" not in name.strip() and re.match(r"[\w`\"'-]", name.strip()) and not name.strip().startswith("- ")
                        table = part.get("kind") == "column" and out["path"].lower().endswith((".md", ".markdown", ".mdx"))
                        lone = part.get("kind") in ("column", "key", "symbol", "status")
                        yield Place(f"{sp._numbered_id(up, task)} {out['path']} {part['name']}" if front else f"{out['path']} {part['name']}", name,
                                    [] if bare and lone else name.splitlines(), name.strip() if bare else None, part.get("kind") or "item",
                                    _verdict_texts(part, task, up), known, None, table)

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
        from plan_change_rules import _headings, _norm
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
            if out.get("action") == "move" and sp._is_text(out.get("moved_from")) and sp._file_key(_plain(out["moved_from"], up), up) == source:
                text = self.received(key, out, up, task, change)
            lines = text.split("\n") if text else []
            titles = {k: (level, _norm(f"# {title}")) for k, level, title in _headings(lines, sp.fenced_lines(lines))}
            chosen = set(range(len(lines)))
            if rest:
                inside, below, _left = _span(lines, rest, "remove")
                inside |= {k for k, line in enumerate(lines) if rest in line}
                chosen = inside | below if inside or rest.startswith("#") else chosen
            sent, above = self.targets(change, key, titles, up), []
            for k, line in enumerate(lines):
                if k in titles:
                    above = [row for row in above if row[0] < titles[k][0]]
                    above.append((titles[k][0], sent.get(titles[k][1], above[-1][1] if above else True)))
                here = above[-1][1] if above else True
                if k in chosen and (here if k in titles else sent.get(_norm(line), here)):
                    found.append(line)
        return found

    @staticmethod
    def targets(change, key, titles, up):
        """For each member of `keeps` with a file behind its arrow: whether that file is this one. A dropped member arrives nowhere."""
        import scaffold_plan as sp
        from plan_change_rules import _norm
        heads, sent = {title for _level, title in titles.values()}, {}
        for entry in sp._spec_strings(change.get("keeps")):
            form = re.fullmatch(r"(.*\S)\s*(?:->|\u2192)\s*(\S.*)", _plain(entry, up).strip(), re.DOTALL)
            if form and _norm(form[0]) not in heads:  # a heading can hold an arrow itself
                places = [place.strip("`\"") for place in re.split(r"\s*[,;]\s*|\s+and\s+", form[2].partition("#")[0].strip())]
                name = f"# {form[1].lstrip('# ')}"
                sent[_norm(name) if _norm(name) in heads else _norm(form[1])] = any(sp._same_file(place, key, up) for place in places if place)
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
            acts = [act for act in before if act.task == own]
            if any(act.kind == "remove" for act in acts):
                text = ""
            elif acts:
                for change in sp._rows(other, "changes"):
                    homes = [sp._file_key(_plain(out["path"], other_up), other_up) for out in sp._home_outputs(change, other, other_up)]
                    if sp._is_text(change.get("old")) and key in homes:
                        # A section that moves to another file leaves this one.
                        text = _changed(text, {**change, "kind": "remove", "new": ""} if change.get("kind") == "move" and len(homes) > 1 else change, other_up)
        return text

    def sources(self, key, up, task):
        """[(a path, its text)] of a program and of the modules of the repository that it imports."""
        seen, ahead = {}, [key]
        while ahead and len(seen) < 60:
            name = ahead.pop()
            if name in seen or not (self.root / name).is_file():
                continue
            seen[name] = self.today(name, up, task)
            for m in re.finditer(r"^\s*(?:from\s+([.\w]+)\s+import\s+([\w ,]+)|import\s+([\w., ]+))|(?:require\(|from\s+|import\s+)['\"](\.[^'\"]+)['\"]", seen[name], re.MULTILINE):
                folder = posixpath.dirname(name)
                bases = [m[1], *(f"{m[1]}.{one.strip()}" for one in m[2].split(","))] if m[1] else re.split(r"[\s,]+", m[3]) if m[3] else [m[4]]
                for base in bases:
                    path = base if m[4] else re.sub(r"^\.+", "", base).replace(".", "/")
                    ahead += [posixpath.normpath(posixpath.join(above, f"{path}{end}")) for above in dict.fromkeys((folder, posixpath.dirname(folder), "", "src"))
                              for end in ((".py", "/__init__.py") if not m[4] else ("", ".js", ".ts", ".mjs"))]
        return list(seen.items())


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
    return text.replace(old, new) if old.strip() and change.get("kind") != "copy" else text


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


# ---- what a program prints

HOLE = "\0"  # a value that the source formats, which can be any text
FORMATTED_RE = re.compile(r"%(?:\([^)]*\))?[-+ #0]*[\d*]*(?:\.[\d*]+)?[sdrifgxXeEc]|(?<!\{)\{[\w.\[\]]*(?:![rsa])?(?::[^{}]*)?\}(?!\})")
SHELL_VALUE_RE = re.compile(r"\$\{[^}]*\}|\$\([^)]*\)|\$\w+|`[^`]*`|#\{[^}]*\}")
STRING_RE = re.compile(r"\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`")
PRINTS_RE = re.compile(r"(?:\bconsole\.\w+|\b[Pp]rint\w*|\bputs|\becho|\bfmt\.\w+)\b\s*\(?(.*)")
KINDS = {"DIGIT": str.isdigit, "SPACE": str.isspace, "WORD": lambda c: c.isalnum() or c == "_"}


def _holed(text):
    """The text of a format with a hole for each value."""
    return FORMATTED_RE.sub(HOLE, text).replace("{{", "{").replace("}}", "}").replace("%%", "%")


def _python_texts(source):
    """Each text that Python code can print, with a hole for each value, or None for a source that is no Python."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(textwrap.dedent(source))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    given, used, texts = {}, set(), []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            fixed = node.value.value if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str) else None
            given[node.targets[0].id] = fixed if node.targets[0].id not in given else None

    def shape(node):
        """The text of an expression. It marks each part that it uses, because such a part is no text of its own."""
        used.add(id(node))
        if isinstance(node, ast.Constant):
            return str(node.value)
        if isinstance(node, ast.Name) and given.get(node.id) is not None:
            return given[node.id]
        if isinstance(node, ast.JoinedStr):
            return "".join(shape(value) for value in node.values)
        if isinstance(node, ast.FormattedValue) and isinstance(node.value, ast.Name) and node.format_spec is None:
            return shape(node.value)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return shape(node.left) + shape(node.right)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
            return _holed(shape(node.left))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format":
            return _holed(shape(node.func.value))
        used.discard(id(node))
        return HOLE

    for node in ast.walk(tree):
        if id(node) in used:
            continue
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
            more = {word.arg: shape(word.value) for word in node.keywords if word.arg in ("sep", "end")}
            texts.append(more.get("sep", " ").join(map(shape, node.args)) + ("" if "\n" in more.get("end", "\n") else HOLE))
        elif isinstance(node, ast.Dict):  # as JSON shows it
            for key, value in zip(node.keys, node.values, strict=True):
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    fixed = json.dumps(value.value) if isinstance(value, ast.Constant) and isinstance(value.value, (str, int, float, type(None))) else HOLE
                    texts.append(f"{HOLE}{json.dumps(key.value)}: {fixed}{HOLE}")
        elif isinstance(node, (ast.JoinedStr, ast.BinOp)) or (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format"):
            texts.append(shape(node))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            texts += [node.value, _holed(node.value)]
    return texts


def _other_texts(source):
    """Each text that code of another language can print: its strings, the words behind a command that prints, and the here-documents."""
    def plain(text):
        return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m[1], m[1]), text)

    texts = [m[2] for m in re.finditer(r"<<-?\s*['\"]?(\w+)['\"]?[^\n]*\n(.*?)\n\s*\1\b", source, re.DOTALL)]
    texts += [plain(m[0][1:-1]) for m in STRING_RE.finditer(source)]
    for m in PRINTS_RE.finditer(source):
        shell, line, at = m[0].startswith("echo"), "", 0
        words = re.sub(r"^(?:-\w+\s+)+", "", m[1]) if shell else m[1]
        for string in [*STRING_RE.finditer(words), None]:
            between = words[at:string.start() if string else len(words)]
            if shell:
                line += re.split(r"\s*(?:[;|&)]|\d?>)", between)[0]
            else:
                # Between two strings a comma prints a blank, a plus nothing, and each other word a value.
                between = re.sub(r"[^,+]*[\w$][^,+]*", HOLE, re.sub(r"[)\]};\s]+$", "", between) if string is None else between)
                line += re.sub(r"\s*\+\s*", "", re.sub(r"\s*,\s*", " ", between))
            line += plain(string[0][1:-1]) if string else ""
            at = string.end() if string else at
            if shell and re.search(r"[;|&)]|\d?>", between):
                break
        texts.append(line)
    return [form for text in texts for form in dict.fromkeys((text, SHELL_VALUE_RE.sub(HOLE, text), _holed(SHELL_VALUE_RE.sub(HOLE, text))))]


@functools.lru_cache(maxsize=512)
def _texts_of(source, python):
    """(each line that the code can print, the words of its fixed texts)."""
    texts = _python_texts(source) if python else None
    lines = dict.fromkeys(line for text in (_other_texts(source) if texts is None else texts) for line in text.splitlines())
    return list(lines), frozenset(word for line in lines for word in re.findall(r"\w+", line))


def _anchored(form):
    """The pattern names the start or the end of a line."""
    return re.search(r"[\^$]", re.sub(r"\\.|\[\^?\]?[^\]]*\]", "", form.pattern, flags=re.DOTALL)) is not None


def _printed(search, source, python):
    """Code can print a line that matches the pattern. No line of code starts or ends as the printed one, so an anchor is tested on the printed texts."""
    if not _anchored(search.form) and search.form.search(source):
        return True
    lines, words = _texts_of(source, python)
    return any(_says(search, line, words) for line in lines)


def _says(search, line, words):
    """One printed line matches the pattern. A line with a hole needs a word of the pattern in its fixed text, or else any text would do."""
    if HOLE not in line:
        return search.form.search(line) is not None
    small = search.form.flags & re.IGNORECASE
    fixed = re.findall(rf"{HOLE}?\w+{HOLE}?", line.lower() if small else line)

    def shown(word):
        return any(word in part.strip(HOLE) or (len(part.strip(HOLE)) > 2 and ((part.endswith(HOLE) and word.startswith(part.strip(HOLE)))
                   or (part.startswith(HOLE) and word.endswith(part.strip(HOLE))))) for part in fixed)

    def possible(pieces):
        wanted = re.findall(r"\w*[^\W\d_]\w*", (" ".join(pieces)).lower() if small else " ".join(pieces))
        if not wanted:
            return any(re.search(r"[^\W\d_]", part) for part in fixed)
        return any(map(shown, wanted)) or (line.strip(f"{HOLE} ") != "" and set(wanted) <= ({word.lower() for word in words} if small else words))
    return any(map(possible, search.pieces)) and _fits(search.form, line)


def _fits(form, line):
    """A pattern matches a line whose holes can each hold any text. It follows the parsed pattern with the set of the places that it can have reached."""
    try:
        from re import _parser as parser
    except ImportError:
        import sre_parse as parser
    size, small = len(line), form.flags & re.IGNORECASE

    def onward(places):
        """The places with those behind each hole, because a value can be empty or end here."""
        found = set(places)
        for k in sorted(places):
            while k < size and line[k] == HOLE:
                k += 1
                found.add(k)
        return found

    def one(op, value, c):
        """One sign of the pattern accepts a character."""
        if op == "ANY":
            return True
        if op in ("LITERAL", "NOT_LITERAL"):
            return (chr(value) == c or bool(small and chr(value).lower() == c.lower())) is (op == "LITERAL")
        hit, inverse = False, False
        for kind, item in value:
            name = str(kind)
            if name == "NEGATE":
                inverse = True
            elif name == "LITERAL":
                hit = hit or one(name, item, c)
            elif name == "RANGE":
                hit = hit or any(item[0] <= ord(sign) <= item[1] for sign in ((c.lower(), c.upper()) if small else (c,)) if len(sign) == 1)
            elif name == "CATEGORY":
                word = str(item).split("_")
                hit = hit or KINDS.get(word[-1], str.isspace)(c) is ("NOT" not in word)
        return hit is not inverse

    def near(k):
        return HOLE in line[max(k - 1, 0):k + 1]

    def word(k):
        return 0 <= k < size and KINDS["WORD"](line[k])

    def run(signs, places):
        for kind, value in signs:
            op, places = str(kind), onward(places)
            if op in ("LITERAL", "NOT_LITERAL", "ANY", "IN"):
                places = {k if line[k] == HOLE else k + 1 for k in places if k < size and (line[k] == HOLE or one(op, value, line[k]))}
            elif op == "AT":
                at = str(value)
                places = (places & onward({0}) if "BEGINNING" in at else {k for k in places if k == size} if "END" in at else
                          {k for k in places if near(k) or (word(k - 1) != word(k)) is ("NON" not in at)})
            elif op in ("SUBPATTERN", "ATOMIC_GROUP"):
                places = run(value[-1] if op == "SUBPATTERN" else value, places)
            elif op == "BRANCH":
                places = set().union(*(run(way, places) for way in value[1]))
            elif op in ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT"):
                least, most, inner = value
                for _k in range(min(least, size + 2)):
                    places = run(inner, places)
                fresh, count = places, least
                while fresh and count < most:
                    fresh, count = run(inner, fresh) - places, count + 1
                    places = places | fresh
            elif op in ("ASSERT", "ASSERT_NOT"):
                way, inner = value
                places = {k for k in places if near(k) or bool(k and run(inner, {k - 1}) if way < 0 else run(inner, {k})) is (op == "ASSERT")}
            else:
                places = set(range(size + 1))  # such as a reference to a group, which nobody can follow here
            if not places:
                break
        return places
    return bool(run(parser.parse(form.pattern, form.flags & ~re.UNICODE), set(range(size + 1))))


# ---- the search for the writer

def _file_producer(search, places, up, task):
    """(the entry for `literal_from`, the change or None) of the first place that writes a text into a file which the search reads, or None."""
    own = next(((place.entry, place.change) for place in places.given(up, task, search.files) if _holds(place, search)), None)
    if own and search.wanted != "absent":
        return own
    for key in places.names(search.files) if places.root else ():
        if any(search.form.search(line) for line in places.text(key).split("\n")) and any(search.form.search(line) for line in places.today(key, up, task).split("\n")):
            return f"today: {key}", None
    for _where, other_up, other in reversed(places.until(task)):
        for place in places.given(other_up, other, search.files, True):
            if _holds(place, search):
                return _of_task(place.entry, other_up, other), None
    return own


def _of_task(entry, up, task):
    from scaffold_plan import _numbered_id
    name = _numbered_id(up, task)
    return entry if entry.startswith(name) else f"{name} {entry}"


def _outside(word, up):
    """A path names a program that no repository of the plan holds, so nobody can read it."""
    import scaffold_plan as sp
    text = sp._in_folder("", word).replace("\\", "/")
    return re.match(r"\{plugin_root\}/|(?:\S*/)?node_modules/\.bin/", text) is not None or re.match(r"~|/|[A-Za-z]:/", sp._file_key(text, up)) is not None


def _programs(command, check, up, places):
    """The path of each program of the repository that a command starts."""
    import scaffold_plan as sp
    from plan_derive_rules import _starts
    if not places.root:
        return []
    folder = next((_plain(row["folder"], up) for row in (check, up["task"]) if sp._is_text(row.get("folder"))), "")
    keys = dict.fromkeys(key for key, _start in _starts("", command, sp._is_powershell(check, up["task"]), folder, places.root, up))
    return [key for key in keys if not _outside(key, up)]


def _prints(key, search, places, up, task):
    """The source of a program, or what a task up to this one puts into it, prints the searched text."""
    import scaffold_plan as sp
    if any(_printed(search, text, name.endswith(".py")) for name, text in places.sources(key, up, task)):
        return True
    for _where, other_up, other in [*places.until(task), (None, up, task)]:
        for place in places.given(other_up, other, [key]):
            if _printed(search, "\n".join(place.lines), key.endswith(".py")) if place.change else _holds(place, search):
                return True
        for change in sp._rows(other, "changes"):  # a case says what the new code prints
            if any(sp._file_key(_plain(out["path"], other_up), other_up) == key for out in sp._home_outputs(change, other, other_up)) and any(
                    _printed(search, _plain(str(case.get("result")), other_up), False) for case in sp._rows(change, "cases")):
                return True
    return False


def _tool_producer(search, places, up, task, check):
    """`tool: <program>` when a program of the command prints the text, or None."""
    import scaffold_plan as sp
    command = _plain(check["command"], up)
    own = _programs(command, check, up, places)
    if hit := next((key for key in own if _prints(key, search, places, up, task)), None):
        return f"tool: {hit}", None
    names = []
    for part in search.tools or []:
        words = sp._launched(list(part.bare))
        program = os.path.basename(words[0])
        python = re.fullmatch(r"py(?:thon)?[\d.]*(?:\.exe)?", program) is not None
        typed = next((str(word) for word in part.words if os.path.basename(word) == words[0] and "/" in word), str(words[0]))
        if words[0] in ("echo", "printf") or (python and "-c" in words[:-1]):
            text = " ".join(map(str, words[1:]))
            if _printed(search, str(words[words.index("-c") + 1]) if python else f"echo {text}", python) or (not python and _printed(search, f'"{text}"', False)):
                return f"tool: {program}", None
        elif python and "-m" in words[:-1]:
            names.append(words[words.index("-m") + 1])
        elif python or words[0] in sp.SYNTAX_ONLY:
            script = next((str(word) for word in words[1:] if not word.startswith("-")), "")
            if script and _outside(script, up):
                names.append(posixpath.basename(script.replace("\\", "/")))
            elif not python and not sp._is_path_word(script):
                names.append(words[0])
        elif _outside(typed, up) or "/" not in typed:
            names.append(posixpath.basename(typed))  # a relative path is a program of the repository, and nobody can read a missing one
    names = [name for name in names if not any(name.replace(".", "/") in key or key.endswith(posixpath.normpath(name)) for key in own) and not re.search(r"[/\\]", name)]
    return (f"tool: {names[-1]}", None) if names and not own else None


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


def _place_fault(entry, search, places, up, task):
    """Why a typed place does not write the text, or None. The disk says it only for a task that has not started, because it shows the work of the task."""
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
        lines = places.today(key, up, task).split("\n")
        return None if search.form is None or any(search.form.search(line) for line in lines) else (
            "which an earlier task takes away" if any(search.form.search(line) for line in places.text(key).split("\n")) else "which does not hold it")
    if kind == "tool":
        if not places.root or not name or not up["pending"]:
            return None if name else "which names no program"
        key = sp._file_key(name, up)
        if _outside(name, up):
            return None
        if (places.root / key).is_file() or any(act.key == key and act.kind != "remove" for act in up["site"].acts):
            return None if search.form is None or _prints(key, search, places, up, task) else "whose source does not hold it"
        return "which names no program of today and no output of the plan" if "/" in name else None
    form = re.fullmatch(r"(?:(\S+-S\d+-\d+-\d+)\s+)?(.*)", text, re.DOTALL)
    rows = [(None, up, task), *reversed(places.until(task))]
    rows = [row for row in rows if not form[1] or sp._numbered_id(row[1], row[2]) == form[1]]
    files = _own_files(search, places, up)

    def writes(place, own_up):
        """The place gives the text, or it is a change of a line that the disk shows in its new form only."""
        return search.form is None or _holds(place, search) or (
            place.change is not None and sp._has(place.change, "old") and not (places.root and own_up["pending"]))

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
    return None if any(writes(place, own_up) and place.shown == other.shown for size, other, _up in named if size == longest for place, own_up in here) else "which does not hold it"


# ---- the rules

def _checks(where, up, task):
    """(where, check, the folder of its command) for each check with a command."""
    import scaffold_plan as sp
    for at, criterion in sp._located(task, "criteria", where):
        for spot, check in sp._located(criterion, "checks", at):
            if sp._is_text(check.get("command")):
                yield spot, check, next((_plain(row["folder"], up) for row in (check, task) if sp._is_text(row.get("folder"))), "")


def producers(_spec, config, root, tasks, _last, errors, _notes):
    """`literal_from` of each check, and a producer for each quoted text in the result of a case."""
    from scaffold_plan import _has, _is_texts, _quoted
    rows = _tasks_of(tasks)
    places = _Places(config, root, rows)
    for where, up, task in rows:
        for at, check, folder in _checks(where, up, task):
            searches = _searches(check, up, folder)
            if not searches:
                continue
            if _has(check, "literal_from"):
                typed = check["literal_from"]
                if not _is_texts(typed):
                    continue
                if len(typed) not in (1, len(searches)):
                    errors.append(f"{at}: 'literal_from' has {len(typed)} entries, and the check searches {len(searches)} texts: "
                                  f"{', '.join(_quoted(one.shown) for one in searches)}. Name one place for each, or one for all of them")
                    continue
                for entry, search in zip(typed * len(searches) if len(typed) == 1 else typed, searches, strict=False):
                    if fault := _place_fault(entry, search, places, up, task):
                        errors.append(f"{at}: 'literal_from' says that {entry} writes {_quoted(search.shown)}, {fault}. The place must hold the text letter for letter")
                continue
            found = [_producer(search, places, up, task, check) for search in searches]
            if all(found):
                check["literal_from"] = [entry for entry, _change in found]
            for hit, search in zip(found, searches, strict=True):
                if not hit and _owes_producer(search, check, places, up):
                    errors.append(f"{at}: the check searches {_quoted(search.shown)}, and " + (
                        "the build cannot take this pattern apart" if search.form is None else "no change, part, file of today or program of the command writes this text")
                        + ". Search the text that the task writes, or name its writer in 'literal_from': `step <n>`, a named part of an output, `today: <path>` or `tool: <program>`")
        if up["pending"]:
            _case_texts(where, up, task, places, errors)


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
                        or any(_printed(search, source, name.endswith(".py")) for key in homes for name, source in places.sources(key, up, task))
                        or any(_printed(search, "\n".join(place.lines), homes[0].endswith(".py")) for place in places.given(up, task, homes))):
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
            if _is_text(check.get("passes_on")):
                sample = _plain(check["passes_on"], up)
                errors.extend(f"{at}: 'passes_on' is {_quoted(check['passes_on'])}, which does not hold the searched text {_quoted(search.shown)}. Give a sample "
                              "that the check accepts" for search in searches if not any(search.form.search(line) for line in sample.splitlines()))
                continue
            made = []
            for search in searches if root and up["pending"] else ():
                hit = _file_producer(search, places, up, task) if search.files else None
                change = hit[1] if hit else None
                if not change or not _is_text(change.get("old")) or not _is_text(change.get("new")) or change.get("kind") in RELOCATES:
                    continue
                old, new = _plain(change["old"], up), _plain(change["new"], up)
                for out in _home_outputs(change, task, up):
                    text = places.received(_file_key(_plain(out["path"], up), up), out, up, task, change) if _reached(_file_key(_plain(out["path"], up), up), search.files) else ""
                    if old in text:
                        start = text.index(old)
                        first, end = text.rfind("\n", 0, start) + 1, text.find("\n", start + len(old))
                        line = text[first:start] + new + text[start + len(old):end if end >= 0 else len(text)]
                        if any(search.form.search(one) for one in line.splitlines()):
                            made.append(line)
                        elif not any(search.form.search(one) for one in _changed(text, change, up).split("\n")):
                            errors.append(f"{at}: the check searches {_quoted(search.shown)}, and the change writes the line {_quoted(line)}, which does not hold it. "
                                          "Search the line as the file will spell it")
                        break
            if made and len(made) == len(searches):
                check["passes_on"] = "\n".join(dict.fromkeys(made))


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
