#!/usr/bin/env python3
"""Recognize the lines that pin a file by a line number, a size or a hash: the code behind `ledgers` and `ledger-pin` of `impact_search.py`.

A pin holds the name of the file and the value on one line, or in one entry of a line that holds several. A value belongs to the file name in front of
it, or to the first name behind it when no name stands in front. These values count:

* a line number: behind a colon or `#L`, behind the word `line`, or `L12`.
* a size: a plain number directly beside the name, in a cell of its own, with a unit such as `bytes`, or behind a label such as `size` or `max_bytes`.
* a hash: 7 to 64 hexadecimal signs with at least one digit and one letter.

A date, a version, an estimate such as `~510`, a rounded number such as `25K` and a number that counts something else are no pin.

Functions:

* `values(line, path, *, holder="", names=(), root=None)`: [(the old value, the text around it)] for one line of the file `holder`. `path` starts at
  `root`, and `names` holds the paths of all files. They tell two files with one name apart.
* `pins(index, paths, spec)`: the return of `ledgers`. `index` is an `_Index` of `impact_search.py`. It reads each file once for all paths.
* `edited_files(index, own)`: the files on the disk that the tasks edit. `own` holds the rows of `_Tasks.ups` of one session.
* `warnings_of(found, index, own, changes, session)`: the findings `ledger-pin`, without each file that is an output of the task or that a `dismiss`
  entry of one of its changes names, and without each pin that a check of the task can prove wrong. Such a check runs the file or gives it to a program as
  data, or its search can hit the line. A command that prints, counts or hashes the file or checks its form settles nothing. `git status`, `git diff` and a search for another text settle nothing, and neither does a check over the whole
  project, because it names no file. The pins in records, which are the files below the plans folder and the backlog folder, form one finding for
  each edited file. Each other file gets a finding of its own.

What nobody can see here: a value on another line than the name, a name that a program builds, and a pin that an earlier task writes. A name without
its folder can mean another file with the same name, and only a file beside the holder settles that.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import json
import os
import posixpath
import re
from pathlib import Path

from lint_verification_gates import SEVERITY_WARNING
from plan_checks import finding, short
from plan_code_paths import _covers

NEAR = 200  # the signs on each side of a name that count as beside it
SHOWN = 160
# Commands that cannot fail on a stale value in a file: they tell whether it exists or has changed, they print or measure it, or they only copy it.
IDLE = {"test", "[", "[[", "echo", "printf", "cd", "pushd", "popd", "diff", "cmp", "cp", "mv", "rm", "touch", "mkdir", "stat", "du", "file", "less", "more", "chmod", "true", "false", ":", "exit",
        "set", "export", "get-content", "gc", "get-item", "gi", "test-path", "measure-object", "cksum", "md5", "shasum", "openssl"}
# A plain number. The signs around it rule out a part of a date, of a version, of a time, of an id and of a rounded or an estimated number.
NUMBER = r"(?<![\w/§#$~≈+.-])(?<!\d[,:])(?P<value>\d{1,3}(?:,\d{3})+|\d{1,3}(?:_\d{3})+|\d+)(?![\w%]|[./_:-]\d)"
LINES = r"(?P<value>\d+(?:[-–]\d+)?)(?!\w|[./–-]\d)"
UNIT = r"(?:[ -]?(?:LF|CRLF|raw|measured|total))?[ -]?(?:bytes?|B|lines?|LOC|loc|tokens?|tok|chars?|characters?)(?!\w)"
LINE_WORD = r"(?<![A-Za-z])(?:[Ll]ines?|LINES?)(?:_?no|_?number)?[\"'`]*\s*[:=|]?\s*#?"
# A small word can follow a size. Behind another word the number counts something else, as in `3 tests`.
OTHER_THING = rf"(?!{UNIT})(?!\s+(?!(?:and|or|if|else|for|before|after|in|at|on|to|from|when|now|today|is|was)\b)[a-z]{{2,}})"
LABEL = r"(?i:bytes?|sizes?|lines?|tokens?|length|loc|chars|cap|floor|pin|budget)(?:_\w+)?[\"'`()\[\]]*\s*(?:[:=<>|]+)\s*[\"'`]?"
HASH = r"(?<![\w.-])(?P<value>(?=[0-9a-fA-F]*\d)(?=\d*[a-fA-F])[0-9a-fA-F]{7,64})(?![\w-]|\.\w)"
# Each form with the fewest digits that count.
BEHIND = [(re.compile(form), least) for form, least in (
    (rf"^[\"'`]?(?::|#L){LINES}", 1),
    (rf"(?<![\w:.]):{LINES}", 1),
    (rf"{LINE_WORD}{LINES}", 1),
    (r"(?<![\w#-])L(?P<value>\d+(?:-L?\d+)?)(?!\w|\.\d)", 1),
    (rf"^[\"'`*)\]\s]*(?:->|[:=<>]+|[,(→])[\"'`*\s\[({{]*{NUMBER}{OTHER_THING}", 1),
    (rf"^[\"'`*)\]\s]+{NUMBER}{OTHER_THING}", 3),
    (rf"^[\"'`*)\]\s]*\|[\"'`*\s]*{NUMBER}{OTHER_THING}", 2),
    (rf"[|,\t][ \"'`*]*{NUMBER}(?=[ \"'`*]*(?:[|,)\]}};\t]|$))", 3),
    (rf"(?<!first )(?<!last )(?<!next )(?<!top ){NUMBER}(?={UNIT})", 1),
    (rf"{LABEL}{NUMBER}", 1),
    (rf"[=<>!]=\s*{NUMBER}", 3),
    (HASH, 7))]
TAIL = r"[\"'`*\])]*(?:\s|[|,:;=#*(]|//|-->|->|→)*(?:(?:of|in|from|for|at)\s+)?(?:the\s+(?:file\s+)?)?[\"'`*\[(]*$"
FRONT = [(re.compile(form), least) for form, least in (
    (rf"{LINE_WORD}{LINES}(?={TAIL})", 1),
    (rf"{NUMBER}(?={UNIT}{TAIL})", 1),
    (rf"(?:^[\s>*+-]*(?:\d+\s+)*|[,(\[{{=:>\"']\s*){NUMBER}(?=(?!\s*[)|]){TAIL})", 2),
    (rf"\|\s*{NUMBER}(?={TAIL})", 3),
    (rf"{LABEL}{NUMBER}", 1),
    (HASH, 7))]
DAY_RE = re.compile(r"(?:19|20)\d\d(?:0[1-9]|1[0-2])(?:[0-2]\d|3[01])")
YEAR_RE = re.compile(r"(?:19|20)\d\d")
ENTRY_RE = re.compile(r"(?<=[)\]}])\s*,\s*(?=[({\[])")  # between two entries of one line
ENDED_RE = re.compile(r"\\[nr](?![\w]*[/\\])")  # the end of a line inside a text of code or JSON
SLASH_RE = re.compile(r"(?:[\"']\s*/\s*[rfbu]?[\"']|[/\\]+)$")  # between two folders of a path in a text or in code


def name_form(path):
    """The pattern of the name of a file, which no longer name holds."""
    return rf"(?:(?<![\w.-])|(?<=\\[nrt])){re.escape(posixpath.basename(path))}(?![\w-]|\.\w)"


def _begin(line, at, path, holder, names, root):
    """The place where the typed path of a file begins, or None when the folders in front of its name lead to another file."""
    front = line[max(0, at - 600):at]
    cut = at - len(front)
    folders, typed, is_plain = list(Path(os.path.normpath(root / path)).parent.parts), [], True
    while slash := SLASH_RE.search(front):
        front = front[:slash.start()]
        folder = folders.pop().rstrip("/\\") if folders else ""
        rest = front[:len(front) - len(folder)]
        if folder and front.lower().endswith(folder.lower()) and not re.search(r"[\w.-]$", rest):
            front = rest
            typed.insert(0, folder)
            continue
        word = re.search(r"[^\s\"'`|(\[,;=]*$", front)[0]
        last = re.split(r"[/\\]", word)[-1]
        if last not in ("", ".", "..") and not re.search(r"[{}$<>%*]", last) and "://" not in word:
            return None
        front, is_plain = front[:len(front) - len(word)], last in (".", "..")
        typed = [*re.split(r"[/\\]+", word), *typed]
        break
    if is_plain:  # a path that leads to another file from the holder or from the root, and not to this one, means that file
        base, beside = "/".join([*typed, posixpath.basename(path)]), posixpath.dirname(holder)
        spots = {posixpath.normpath(posixpath.join(beside, base)), *([posixpath.normpath(base)] if typed and typed[0] not in (".", "..") else [])}
        if path not in spots and any(spot in names for spot in spots):
            return None
    return cut + len(front)


def _found(forms, text):
    """{the place of a value in a text: the value}."""
    found = {}
    for form, least in forms:
        for hit in form.finditer(text):
            value, at = hit["value"], hit.start("value")
            digits = len(re.sub(r"\D", "", value)) if least < 7 else least
            has_unit = re.match(UNIT, text[hit.end("value"):])
            is_date = not has_unit and (DAY_RE.fullmatch(value) or (YEAR_RE.fullmatch(value) and re.search(r"\(\s*$", text[:at]) and text[hit.end("value"):hit.end("value") + 1] == ")"))
            if digits >= least and not is_date and len(value) > len(found.get(at, "")):
                found[at] = value
    return found


def values(line, path, *, holder="", names=(), root=None):
    """[(the old value, the text around it)] of the pins of a file in one line."""
    from impact_search import FILE_RE
    found, root = {}, Path(os.path.abspath(root or Path.cwd()))
    for hit in re.finditer(name_form(path), line):
        begin = _begin(line, hit.start(), path, holder, names, root)
        if begin is None:
            continue
        behind = line[hit.end():hit.end() + NEAR]
        if hit.end() + NEAR < len(line):  # the last word can go on behind the cut
            behind = re.sub(r"[\w.,:-]+$", "", behind)
        behind = ENTRY_RE.split(ENDED_RE.split(behind, maxsplit=1)[0], maxsplit=1)[0]
        ends = [other.start() for form in (FILE_RE, re.compile(name_form(path))) if (other := form.search(behind))]
        found.update((hit.end() + at, value) for at, value in _found(BEHIND, behind[:min(ends, default=NEAR)]).items())
        front = line[max(0, begin - NEAR):begin]
        if begin > NEAR:
            front = re.sub(r"^[\w.,:-]+", lambda word: " " * len(word[0]), front)
        front = ENTRY_RE.split(ENDED_RE.split(front)[-1])[-1]
        if not FILE_RE.search(front) and not re.search(name_form(path), front):
            found.update((begin - len(front) + at, value) for at, value in _found(FRONT, front).items())
    return [(value, _around(line, at)) for at, value in sorted(found.items())]


def _around(line, at):
    """The line, or the part of a long line around a place."""
    if len(line.strip()) <= SHOWN:
        return line.strip()
    begin = max(0, at - SHOWN // 2)
    return f"{'... ' if begin else ''}{line[begin:begin + SHOWN].strip()}{' ...' if begin + SHOWN < len(line) else ''}"


def pins(index, paths, spec):
    """[{"path", "file", "line", "value", "text"}] for each pin of these files, sorted by file and line."""
    homes, places = {}, {}
    for path in dict.fromkeys(paths):
        homes[path] = {index.repository(""), index.repository(path)}
        for folder in homes[path] if homes[path] == {None} else homes[path] - {None}:
            is_listed = folder and index.files(folder) is not None
            for name in index.searched([folder], spec) if is_listed else index.walked(folder or index.root):
                places.setdefault(name, set()).add(folder)
    wanted, found = [(path, posixpath.basename(path)) for path in homes], []
    for name, text in index.texts_of(list(places)) if wanted else ():
        held = [(path, base) for path, base in wanted if base in text and name != path and not homes[path].isdisjoint(places[name])]
        for number, line in enumerate(text.split("\n"), 1) if held else ():
            for path, base in held:
                if base in line:
                    found += [{"path": path, "file": name, "line": number, "value": value, "text": shown}
                              for value, shown in values(line, path, holder=name, names=places, root=index.root)]
    return sorted(found, key=lambda row: (row["file"], row["line"], row["path"]))


# ---- the findings of a session

def edited_files(index, own):
    """The paths of the files that the tasks of a session edit."""
    return list(dict.fromkeys(key for _where, _up, _id, outputs in own for key, out in outputs if out.get("action") == "edit" and (index.root / key).is_file()))


def _proofs_of(up):
    """(what the programs of the checks of a task read, each `Search` of these checks)."""
    from plan_conflict_rules import _test_paths
    from plan_fields import _objects, _plain, _spread
    from plan_lint_rules import HASHES_RE, _executed, _is_lister, _search_of
    from plan_moving_rules import Look
    from plan_output_rules import _folder, _name_of, _parts, _words_of
    from plan_search_words import PASS_ON, _searches
    from plan_take_rules import _program_words, _whole_tree, only_lints
    from scaffold_plan import (
        _file_key,
        _in_folder,
        _is_text,
        _is_texts,
        _listed,
        _members,
    )
    task, looks, searches, root = up["task"], [], [], up["site"].root

    def look(path, around):
        looks.append(Look(_file_key(path, around), False, True, False))

    def is_idle(part):
        words = list(map(str, _listed(_words_of(part))))
        program = _name_of(words)
        return not words or program in IDLE or program == "git" or HASHES_RE.fullmatch(program) is not None or _is_lister(part) or only_lints(words)

    for _at, kind, check, around in _objects(task, "task", "", up):
        if kind != "check":
            continue
        around = {**around, "task": task}
        runs = not _is_text(check.get("command"))
        if not runs:
            check = {**check, "command": _spread(check["command"], around)}
            folder = _folder(check, around)
            searches += _searches(check, around, folder)
            parts = _parts(check["command"], around, check)
            for k, part in enumerate(parts):
                words = _listed(_words_of(part))
                if not words or is_idle(part) or _search_of(part):  # a search decides by its own hits
                    continue
                behind = [other for other in parts[k + 1:] if (other.list, other.place) == (part.list, part.place) and not other.nested]
                if _name_of(words) in PASS_ON and (any(map(_search_of, behind)) or (_name_of(words) not in ("awk", "gawk") and all(is_idle(other) or _name_of(_words_of(other)) in PASS_ON for other in behind))):
                    continue  # it prints the text, for a search or for nobody
                runs, base = True, _in_folder(folder, part.folder)
                looks.extend(Look(key, False, True, False) for key in _executed(part, check, around))
                started = _program_words(list(map(str, words)))
                if started[:1] == ["unittest"]:
                    words = [_test_paths(str(word), base, root) for word in words]
                named = ["."] if _whole_tree(list(map(str, words)), []) else [word.partition("=")[2] if word.startswith("-") else word for word in words]
                named = [name for word in named if word for name in _members(word)] + [target for sign, target in part.redirects if sign == "<"]
                for name in named:
                    text = str(name).split("::")[0]
                    if text and not re.search(r"[\s'\"]", text):
                        look(_in_folder(base, text), around)
        for path in check["reads"] if runs and _is_texts(check.get("reads")) else ():
            if path.strip() not in ("", "none"):
                look(_plain(path, around).strip(), around)
    return [one for one in looks if one.key != "."], searches


def _unproven(name, lines, proofs, index):
    """The pins of a file that no check of the task can prove wrong, as {(line, text): the old values}."""
    from plan_moving_rules import Write, _touches
    from plan_producer_rules import _reached
    looks, searches = proofs
    if any(_touches(one, Write("", name, "edit"), index.root) for one in looks):
        return {}
    near = [search for search in searches if search.files and _reached(name, search.files)]
    if not near:
        return lines
    whole = (index.read(name) or "").split("\n")

    def is_hit(number):
        return any(search.form is None or search.form.search(whole[number - 1]) for search in near) if number <= len(whole) else False
    return {key: old for key, old in lines.items() if not is_hit(key[0])}


def _records_of(index, spec):
    """The plans folder and the backlog folder, whose files tell of the past. Without a config it is each folder that holds a folder of this plan."""
    folders = [index.key(str(index.config[key])) for key in ("_plans_dir", "_backlog_dir") if index.config.get(key)]
    if not folders and spec.get("plan_name"):
        name = re.compile(rf"(.+?)(?:/Plan-Build)?/{re.escape(str(spec['plan_name']))}/")
        folders = [form[1] for names in index.listed.values() for path in names or () if (form := name.match(path))]
    return [folder for folder in dict.fromkeys(folders) if folder != "."]


def _told(number, text, old):
    """One pin for a message. The old value stands in front, because a message cuts a long line."""
    return number, f"old value {', '.join(f'`{value}`' for value in dict.fromkeys(old))} in {text}"


def _on_records(path, held, folders):
    """(the first file, its first line, the message) about the pins of an edited file in records."""
    from impact_search import _shown
    spots = [(name, *_told(number, text, old)) for name, lines in held for (number, text), old in lines.items()]
    first = "; ".join(f"{name}:{_shown([(number, told)])}" for name, number, told in spots[:3])
    hit = [folder for folder in folders if any(_covers([folder], name) for name, _lines in held)]
    entries = " and ".join(f"`{json.dumps({'path': folder, 'why': '<why these records stay as they are>'}, ensure_ascii=False)}`" for folder in hit)
    many = [f"{count} {word}{'' if count == 1 else 's'}" for count, word in ((len(spots), "line"), (len(held), "file"))]
    return spots[0][0], spots[0][1], (
        f"{many[0]} in {many[1]} of plans or backlog items pin {path}, which the task edits, by a line number, a size or a hash. The first ones: {first}. "
        f"Add {entries} to `dismiss` of the change when these files only tell of the past. Add a file that somebody still reads to `outputs`, and change it in this task")


def warnings_of(found, index, own, changes, session):
    """The findings `ledger-pin` of a session: one for each edited file and each file that pins it, and one for all records that pin it."""
    from impact_search import _entries, _shown
    from scaffold_plan import _located
    held, rows = {}, []
    for pin in found:
        held.setdefault((pin["path"], pin["file"]), {}).setdefault((pin["line"], pin["text"]), []).append(pin["value"])
    folders = _records_of(index, own[0][1]["plan"]) if held else []
    for where, up, _id, outputs in own if held else ():
        task = up["task"]
        mine, edited = changes[id(task)], edited_files(index, [(where, up, _id, outputs)])
        settled = [*(key for key, _out in outputs), *(key for change in mine for key in change.dismissed)]
        fields = {id(out): at for at, out in _located(task, "outputs", short(where))}
        proofs, records = _proofs_of(up) if edited else None, {}

        def add(path, name, line, message, at=where, out_rows=outputs, mine=mine, fields=fields):
            field = next((change.at for change in mine if path in change.homes), None) or next(fields.get(id(out), short(at)) for key, out in out_rows if key == path)
            rows.append(finding(check="ledger-pin", severity=SEVERITY_WARNING, file=name, line=line, command=name_form(path), field=field, session=session, message=message))

        for (path, name), pinned in held.items():
            if path not in edited or _covers(settled, name) or not (lines := _unproven(name, pinned, proofs, index)):
                continue
            if _covers(folders, name):
                records.setdefault(path, []).append((name, lines))
                continue
            told = _shown([_told(number, text, old) for (number, text), old in lines.items()])
            add(path, name, min(number for number, _text in lines), f"{name} pins {path}, which the task edits, by a line number, a size or a hash: {told}. "
                f"The old value can be wrong behind the task. {_entries(name)}")
        for path, pinned in records.items():
            add(path, *_on_records(path, pinned, folders))
    return rows
