#!/usr/bin/env python3
"""Show which rows and files a command really hits, and refuse a count or a set that is not the one of the plan.

* `count_unit(check, *, spec, copies, config=None, notes=None)`: the findings of one typed check of a criterion with `items`, or over an output with `rows`. The
  id is `wrong-rows`. It asks the command three times, with the rows, without them and without the table, and so finds what the command counts.
* `match_set(command, *, copies, folder="", shell="bash", ask=None)`: the names that the globs, the name filters and the test selectors of a command hit, sorted,
  and an empty list when one of them hits nothing and no other hits a name. None: it has no selector, or nobody can list its names. `ask` runs a command.
* `_rows_of(run)`: the state `rows` of `check_runs.py`. `run` is the `_Session` of `run_jobs.py`. It keeps the names as `hits` in `evidence` of the run record.
  There it also keeps `foreign`, the files among them that stand outside the reads and the outputs of the task, when the criterion has no list, and `lines` and
  `matches` of a counting search in the shell, when the two differ. Neither refuses anything.

A count is refused when it takes in every row and other lines too, and `expect` reads `= n`, or `>= n` with an `n` that these other lines reach without a row.
It is also refused when it misses a row whose cell holds a pipe inside a code span. Where nobody has written the table, the rows are those of `stand_in`.
Where no table stands, the lines that hold an item are the rows.

A set is refused when a selector hits nothing, when `items` names files or tests and the set is another one, and when a glob goes into a folder whose `names_from`
lists other names. A heading or quoted words that `proves` names have to stand in one place of their file.

What nobody can see here: the names of `find`, of a loop and of a variable, and a test that the task has not written yet.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import os
import re
from pathlib import Path

from run_commands import _cited, _is_native, _number
from run_copies import CopyError
from run_programs import run_native, run_one
from run_proofs import _stand_text, _told, _typed, _Unmade
from run_records import _without_redirects, from_root, read_files
from run_variants import _ends, _go, _report, _tries, _try_alone

SILENT = {"rm", "rmdir", "mkdir", "cp", "mv", "ln", "touch", "chmod", "cd", "set", "export", ":", "true"}  # they print nothing, so no check judges what they hit
GLOB_RE = re.compile(r"[*?]|\[[^\]\s]+\]")
SELECTOR_RE = re.compile(r"(?<!\S)(?:-k|--deselect|-m)(?:[ =]|$)|\S+\.py::\S")
NAME_RE = re.compile(r"[^\s`\"']*(?:/[^\s`\"']*|\.\w{1,5}|::\w[^\s`\"']*)")
LISTERS = re.compile(r"\s*(?:!\s*)?(?:ls|Glob)\b")
MOST_SHOWN = 6


# ---- the rows

def _tables(lines):
    """[(the number of the header, the first row, the line behind the last row)] of each table outside a fence."""
    from markdown_parser import data_rows
    found, at = [], -1
    while rows := data_rows(lines, (at, len(lines))):
        found.append((rows[0] - 2, *rows))
        at = max(rows[1] - 1, at + 1)
    return [row for row in found if re.fullmatch(r"\|[\s|:-]*-[\s|:-]*", lines[row[1] - 1].strip())]


def _counted(one):
    """{path: its bytes} of the files whose rows a count can speak of: the outputs with `rows`, and for `items` each file that it reads."""
    from plan_moving_rules import Write, _touches
    from run_jobs import _looked
    from scaffold_plan import _file_key, _is_text, _rows, _spec_strings
    job, up, found = one.job, one.job.up, {}
    for out in _rows(up["task"], "outputs"):
        if not _is_text(out.get("path")) or not any(_spec_strings(out.get("rows"))) or not any(part.get("kind") == "column" for part in _rows(out, "holds")):
            continue
        key = _file_key(out["path"], up)
        if any(_touches(look, Write("", key, "new"), one.ground.copies.root) for look in _looked(job)):
            data = one.data(key)
            try:
                found[key] = data if data and _tables(_lines(data)) else _stand_text(out, up, one.ground.copies)[1]
            except CopyError:
                continue
    for key in one.files if _items(one) else ():
        found.setdefault(key, one.data(key))
    return {key: data for key, data in found.items() if data and b"\0" not in data}


def _lines(data):
    return data.decode("utf-8", errors="surrogateescape").replace("\r\n", "\n").split("\n")


def _items(one):
    """The items of the criterion of a check, as plain texts."""
    from plan_fields import _plain
    from scaffold_plan import _rows, _spec_strings
    job, run = one.job, one.ground.run
    if run:
        return [text.strip() for text in run._items(job) if text.strip()]
    criterion = next((row for row in _rows(job.up["task"], "criteria") if any(check is job.row for check in _rows(row, "checks"))), {})
    return [_plain(text, job.up).strip() for text in _spec_strings(criterion.get("items")) if text.strip()]


def _wanted(one):
    """[(the sign, the number)] of each entry of `expect` that asks for `= n` or `>= n`."""
    from plan_fields import _plain
    values = one.ground.run.judged_values(one.job) if one.ground.run else {}
    found = []
    for text in one.job.expect:
        if form := re.fullmatch(r"\s*(=|>=) (\S.*?)\s*", text):
            number = _number(_cited(form[2], values)) if form[2].startswith("{") and values else _number(_plain(form[2], one.job.up))
            found += [(form[1], number)] if number is not None else []
    return found


def _count(one):
    wanted = _wanted(one)
    files = _counted(one) if wanted else {}
    texts = {key: _lines(data) for key, data in files.items()}
    tables = {key: _tables(lines) for key, lines in texts.items()}
    sizes = [stop - first for rows in tables.values() for _head, first, stop in rows]
    items = [] if sizes else list(dict.fromkeys(_items(one)))

    def left(drops):
        return {key: _ends("\n".join(line for k, line in enumerate(lines) if not drops(key, k, line)).encode("utf-8", errors="surrogateescape"), b"\r\n" if b"\r\n" in files[key] else b"\n")
                for key, lines in texts.items()}

    def is_row(key, k, line):
        return any(first <= k < stop for _head, first, stop in tables[key]) or any(item in line for item in items)
    if not sizes:
        held = [line for lines in texts.values() for line in lines if any(item in line for item in items)]
        sizes = [len(items)] if len(items) > 1 and len(held) == len(items) else []
    if not sizes:
        return None
    numbers = []
    bare = left(lambda key, k, line: is_row(key, k, line) or any(head <= k < stop for head, _first, stop in tables[key]))
    for made in (left(lambda *_line: False), left(is_row), bare):
        row = yield one.with_files(made, "the rows of its table")
        number = None if row["refusal"] else _number(row["output"])
        if number is None:
            return None
        numbers.append(int(number))
    whole, others, outside = numbers
    counts = {size for size in (sum(sizes), *sizes) if size > 1}
    if whole - others in counts and others and any(sign == "=" or number <= others for sign, number in wanted):
        heads = [line.strip() for key, lines in texts.items() for head, first, _stop in tables[key] for line in lines[head:first]]
        beside = [line.strip() for key, lines in texts.items() for k, line in enumerate(lines) if line.strip() and not is_row(key, k, line)]
        named = heads if others - outside == len(heads) and heads else []
        named += (beside if not named else [line for line in beside if line not in named]) if outside or not named else []
        shown = ", ".join(f"`{line}`" for line in named[:MOST_SHOWN])
        return (f"it counts {whole}, and the {'table has' if heads else 'items are'} {whole - others} rows. {'It also counts' if outside == 0 or not heads else 'Among these lines are the others that it counts:'} "
                f"{shown}. Search for a sign that only the rows hold, or leave the header and the separator out")
    odd = [line.strip() for key, lines in texts.items() for k, line in enumerate(lines) if is_row(key, k, line) and re.search(r"`[^`|]*\|[^`]*`", line)] if _heads_of(tables) else []
    if odd and whole - others == sum(sizes) - len(odd):
        plain = {key: _ends("\n".join(re.sub(r"`[^`]*`", lambda span: span[0].replace("|", "-"), line) for line in lines).encode("utf-8", errors="surrogateescape"), b"\n") for key, lines in texts.items()}
        row = yield one.with_files(plain, "the rows without a pipe in a code span")
        if not row["refusal"] and _number(row["output"]) == whole + len(odd):
            return (f"it counts {whole}, and the table has {sum(sizes)} rows, because it takes a pipe inside a code span for the border of a cell: {', '.join(f'`{line}`' for line in odd[:MOST_SHOWN])}. "
                    "Count by the first cell")
    return None


def _heads_of(tables):
    return [head for rows in tables.values() for head, _first, _stop in rows]


def count_unit(check, *, spec, copies, config=None, notes=None):
    ground = _typed(check, spec, copies, config, notes)
    if ground is None:
        return []
    one = _try_alone(ground, held=False)
    return _told(ground, [("wrong-rows", told) for _one, told in _go([(one, _count(one))])[0] if told]) if one else []


def _other_unit(text):
    """(what a counting search in the shell prints: `lines` or `matches`, the command that prints the other one), or None."""
    bare = re.sub(r"'[^']*'|\"[^\"]*\"", lambda quoted: "x" * len(quoted[0]), text)
    form = re.fullmatch(r"\s*(?:e?grep|rg)(?=\s)([^|;&<>`$]*?)(\s*\|\s*wc\s+-l\s*)?", bare)
    options = [found for found in re.finditer(r"(?<!\S)-([A-Za-z]+)(?!\S)", bare[:form.end(1)])] if form else []
    letters = {letter: found for found in options for letter in found[1]}
    if not form or letters.keys() & set("vlLq") or re.search(r"(?<!\S)--(?:count|only|invert|files|quiet|silent)", bare) or not ("c" in letters or form[2]) or ("c" in letters and (form[2] or "o" in letters)):
        return None
    if "c" in letters or "o" in letters:
        found = letters.get("c") or letters["o"]
        kept = found[1].replace("c" if "c" in letters else "o", "")
        text = f"{text[:found.start()]}{f'-{kept}' if kept else ''}{text[found.end():]}"
        if "c" not in letters:
            return "matches", text
    return "lines", f"{text[:form.start(1)]} -o{text[form.start(1):].rstrip()}{' | wc -l' if 'c' in letters else ''}"


def _units(one):
    """Keep the lines and the matches of a counting search, when the two differ."""
    unit, other = _other_unit(one.job.text) or (None, None) if not _is_native(one.job.text) and one.job.shell == "bash" else (None, None)
    if unit is None or one.ground.may(other):
        return None
    numbers = []
    for text in (one.job.text, other):
        given = one.with_files({}, "the other unit")
        given.text = text
        row = yield given
        numbers.append(None if row["refusal"] else _number(row["output"]))
    if None not in numbers and numbers[0] != numbers[1]:
        lines, matches = map(int, numbers if unit == "lines" else reversed(numbers))
        one.job.evidence.update(lines=lines, matches=matches)
    return None


# ---- the names

def _words_with_globs(command):
    """The words of a shell command in which the shell puts names, or None when a word hides its value."""
    from lint_gate_notes import shell_stages
    stages, found = shell_stages(command), []
    if not stages:
        return None
    for stage in stages[0]:
        split = _without_redirects(stage)
        if split is None:
            return None
        typed = [*(split[0][1:] if split[0][:1] in (["!"], ["{"]) else split[0]), *split[1]]
        if typed[:1] and typed[0] in SILENT:
            continue
        bare = [word for word in typed if "'" not in word and '"' not in word and "\\" not in word]
        if typed[:1] and typed[0] in ("grep", "egrep", "fgrep", "rg"):
            plain = [word for word in typed[1:] if not word.startswith("-")]
            has_pattern = any(re.match(r"-\w*[ef]|--(?:regexp|file)\b", word) for word in typed)
            bare = [word for word in bare if word in (plain if has_pattern else plain[1:])]  # the first word is the pattern
        elif typed[:1] and typed[0] in ("sed", "awk", "find", "[", "test", "echo", "printf", "git", "tr"):
            continue
        for word in bare:
            if not word.startswith("-") and GLOB_RE.search(word):
                if "$" in word or "`" in word:
                    return None
                found.append(word)
    return found


def _selected(command, *, copies, folder="", shell="bash", ask=None):
    """{a selector: the names that it hits}, or None when nobody can list them."""
    from lint_gate_grep_tool import _shell_expand
    place = copies.place(Path(copies.root, folder or "."))
    if place is None or not place.is_dir():
        return None
    if _is_native(command):
        if not re.search(r"\bGlob\b|\sglob=", command):
            return {}
        if re.match(r"\s*Glob\b", command):
            done = run_native(command, folder=folder, copies=copies)
            if done["refusal"]:
                return None
            names = [from_root(Path(os.path.abspath(place / line.strip())), place) for line in done["output"].splitlines() if line.strip()]
        else:
            names = read_files(command, copies=copies, folder=folder, shell=shell)
            return None if names is None else {command: names}
        return {command: sorted(_named(name, folder, copies) for name in names)}
    if shell != "bash":
        return None
    if re.search(r"(?<![\w.-])pytest(?![\w-])", command) and SELECTOR_RE.search(command):
        if re.search(r"[|;&<>$`]", command):
            return None
        text = re.sub(r"(?<!\S)-(?:q+|v+|x|rf?E?)(?!\S)", "", command) + " --collect-only -q"
        done = ask(text) if ask else run_one(text, folder, shell, copies=copies)
        if done is None or done["refusal"] or done["exit"] not in (0, 5):
            return None
        names = [line.strip() for line in done["output"].splitlines() if re.match(r"\S+::\S", line)]
        return {command: sorted(names)} if names or done["exit"] == 5 else None
    words, found = _words_with_globs(command), {}
    if words is None:
        return None
    for word in words:
        names = _shell_expand(word, place)
        if names is None:
            return None
        found[word] = sorted(_named(name, folder, copies) for name in names if (place / name).exists())
    if re.search(r"\s--include[= ]", command):
        names = read_files(command, copies=copies, folder=folder, shell=shell)
        found.update({} if names is None else {re.search(r"--include[= ]\S+", command)[0]: names})
    return found


def _named(name, folder, copies):
    return from_root(Path(os.path.abspath(Path(copies.root, folder or ".", name))), copies.root)


def match_set(command, *, copies, folder="", shell="bash", ask=None):
    try:
        found = _selected(command, copies=copies, folder=folder, shell=shell, ask=ask)
    except (OSError, ValueError, CopyError):
        return None
    return sorted({name for names in found.values() for name in names}) if found else None


def _shown_names(names):
    return ", ".join(names[:MOST_SHOWN]) + (f" and {len(names) - MOST_SHOWN} others" if len(names) > MOST_SHOWN else "")


def _differs(what, lacks, more):
    parts = [f"{told} {_shown_names(names)}" for told, names in (("it lacks", lacks), ("it has too much:", more)) if names]
    return f"its selector hits another set than {what}: {' and '.join(parts)}" if parts else None


def _against_items(one, names):
    """Why the names differ from `items`, when these are names too."""
    from scaffold_plan import _rows
    items = list(dict.fromkeys(_items(one)))
    spelled = {item: [name for name in names if name == item.removeprefix("./") or name.endswith((f"/{item}", f"::{item}"))] for item in items}
    if not items or not any(spelled.values()) or not all(NAME_RE.fullmatch(item) or spelled[item] for item in items):
        return None
    taken = {name for found in spelled.values() for name in found}
    alone = len(_rows(one.job.criterion, "checks")) < 2  # another check of the criterion can look at the rest
    return _differs("`items`", [item for item, found in spelled.items() if not found] if alone else [], [name for name in names if name not in taken])


def _folders(one):
    """{the folder of an output: the names that its `names_from` lists, as paths from the project root}."""
    from plan_fields import _plain
    from scaffold_plan import _file_key, _is_text, _rows
    found, up, run = {}, one.job.up, one.ground.run
    for out in _rows(up["task"], "outputs"):
        if _is_text(out.get("names_from")) and _is_text(out.get("path")):
            name = re.sub(r"^\{fact:(.+)\}$", r"\1", out["names_from"].strip())
            listed = run.value(f"fact:{name}", one.job)
            folder = _file_key(_plain(out["path"], up), up).rstrip("/")
            if isinstance(listed, list) and listed and not re.search(r"[*?{]", folder):
                keys = [_file_key(str(name), up) for name in listed]
                found[folder] = sorted({key if key.startswith(f"{folder}/") else f"{folder}/{key}" for key in keys})
    return found


def _sets(one):
    """What the selectors of a check hit on its correct tree: `hits` of `evidence`, and a message when the set is wrong."""
    ground, job = one.ground, one.job
    folders = _folders(one)
    laid = one.with_files({key: b"" for keys in folders.values() for key in keys if one.data(key) is None}, "the files of `names_from`")

    def ask(text):
        return None if ground.may(text) else ground.result(text, laid)
    if not ground.lay(laid):
        return None
    found = _selected(job.text, copies=ground.copies, folder=job.folder, shell=job.shell, ask=ask)
    if not found:
        return None
    names = sorted({name for hits in found.values() for name in hits})
    if names:
        job.evidence["hits"] = names
    lost = [selector for selector, hits in found.items() if not hits]
    if lost and not (one.nothing and LISTERS.match(job.text)):
        return f"`{lost[0]}` hits nothing on the tree behind the work. Correct the pattern or its folder"
    for folder, listed in folders.items():
        hits = [name for name in names if name.startswith(f"{folder}/")]
        if (hits or any(f"{selector}".startswith(f"{folder}/") for selector in found)) and (told := _differs(f"the names that `names_from` lists for {folder}", sorted(set(listed) - set(hits)), sorted(set(hits) - set(listed)))):
            return told
    return None if folders else _against_items(one, names)


def _foreign(one):
    """Keep the files that a selector hits outside the reads and the outputs of the task, when the criterion has no list."""
    from plan_derive_rules import _glob_re
    from plan_fields import _plain
    from scaffold_plan import (
        _below,
        _file_key,
        _is_text,
        _rows,
        _spec_strings,
        _split_paths,
    )
    job, up = one.job, one.job.up
    if not job.evidence.get("hits") or any(_spec_strings(job.criterion.get("items"))):
        return
    outputs = _rows(up["task"], "outputs")
    typed = [path for out in outputs for path in (out.get("path"), out.get("moved_from"), *_split_paths(out))]
    typed += [read.get("path") for step in _rows(up["task"], "steps") for read in _rows(step, "reads")]
    typed += [text for text in _spec_strings(job.row.get("reads")) if text.strip() != "none"]
    keys = [_file_key(_plain(path, up), up) for path in typed if _is_text(path)]
    files = dict.fromkeys(name.split("::")[0] for name in job.evidence["hits"])
    if foreign := [name for name in files if not any(_below(name, key) is not None or (GLOB_RE.search(key) and _glob_re(key).fullmatch(name)) for key in keys)]:
        job.evidence["foreign"] = foreign


def _places(one):
    """A heading or quoted words that `proves` names stand in one place of the file."""
    from plan_fields import _plain
    from plan_part_rules import find_part
    from scaffold_plan import _file_key, _spec_strings, path_kind
    ground, up = one.ground, one.job.up
    for text in _spec_strings(one.job.row.get("proves")):
        path, _space, part = _plain(text, up).strip().partition(" ")
        part, key = part.strip(), _file_key(path, up)
        if not re.match(r"#{1,6}\s+\S|\".+\"$", part) or path_kind(key) in ("folder", "media") or one.data(key) is None:
            continue
        if not ground.lay(one.good):
            return None
        found = find_part(ground.copies.place(Path(ground.copies.root, key)), part)
        if len(found) != 1:
            lines = ", ".join(str(first) for first, _last in found[:MOST_SHOWN])
            return (f"`{part}` stands in {len(found)} places of {key} behind the work, in the lines {lines}. Name one of them with words that stand there once" if found
                    else f"`{part}` hits nothing in {key} behind the work. Name a heading or quoted words of the file")
    return None


# ---- the state `rows`

def _rows_of(run):
    from scaffold_plan import _rows
    if run.late:
        return

    def has_names(job):  # such a check waits for its files, and their names are known
        return any(out.get("names_from") for out in _rows(job.up["task"], "outputs"))
    done, late = [], []
    for tries in _tries(run, "rows", has_names):
        works = [(one, work(one)) for one in tries for work in (_count, _units)]
        for one in tries:
            try:
                if GLOB_RE.search(one.job.text) or SELECTOR_RE.search(one.job.text) or re.search(r"\bglob=|--include", one.job.text):
                    done.append((one, _sets(one)))
                    _foreign(one)
                if told := _places(one):
                    run.refuse(one.job, "wrong-rows", told, f"{one.job.at}.proves")
                    one.job.states["rows"] = f"failed: {told}"
                late += [one] if one.ground.is_over else []
            except (CopyError, _Unmade, OSError, ValueError) as exc:
                run.notes.append(f"{one.job.field}: nobody listed what its selectors hit: {exc}")
        tries[0].ground.clean()
        more = _go(works)
        done, late = [*done, *more[0]], [*late, *(one for one in more[1] if one not in late)]
    _report(run, "rows", "wrong-rows", done, late)
