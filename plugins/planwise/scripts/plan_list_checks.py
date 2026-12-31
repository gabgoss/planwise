#!/usr/bin/env python3
"""The checks of `plan_checks.py` on files outside the plan that a change makes stale. Both warn.

* member-list: a file with a list of the members of a `change member list` that lacks the new member, or still holds a removed one. It holds three or
  more of the members, and most of its entries are members. A list that names only some of them on purpose is a hit too: dismiss it. A list
  stands in a sentence, in code, in the first cells of a table, or in lines that begin with a member. It reports also the old number beside the name
  of the set, such as `eight gates`. The name comes from a list fact, from the name in front of the list in `old`, or from `keeps_from`.
* unlisted-generator: a file that says in its first ten lines that a program made it, or that nobody may edit it, and that names a file which a task
  writes or a folder above it, when no output holds it.

An output of the same task, a `dismiss` entry of the change with the file or a folder above it, and for a generated file any output or a `generated`
entry of the config settle a hit. When another task writes the file with the same list, the hit stays until one of the two tasks comes first and both
cite one list fact, and the message names what is missing.

`_Index` of `impact_search.py` lists the tracked and the new files once for both checks, and `git grep` searches them. The repositories
are that of the project and those of the outputs. When git does not answer, or nobody can read a file, both checks are incomplete.

What it cannot see: a file that git ignores, a file of the plans folder, a record such as `.jsonl` or `.csv`, a file above 1 MB, a change log or release notes, a
text with the bare name `history` or `news` or in a folder of that name, a file in an archive folder, a list whose members stand in
running text or more than six lines apart, a member that another word names, a member without a letter or a digit, and a generated file that names
its source in another way than by a path.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import json
import posixpath
import re
import subprocess
from collections import namedtuple
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from lint_verification_gates import SEVERITY_WARNING
from plan_texts import sample

HEAD_LINES = 10
ENDINGS = (".jsonl", ".log", ".csv", ".tsv", ".ipynb", ".svg", ".lock", ".min.js", ".min.css", ".map")  # records and data, in which nobody keeps a list by hand
LONGEST_LINE = 2000
LARGEST = 1_000_000  # bytes. A larger file is data
NEAR = 800  # signs for each member, between the first and the last one
FAR = 6  # the most lines between two members that begin a line
MADE = re.compile(r"@generated\b|\b(?:auto(?:matically)?[- ]?)generated\b|\bgenerated (?:automatically |file )?(?:by|from|with|using|out of)\b|\bdo not (?:hand[- ]?)?(?:edit|modify|change)\b", re.IGNORECASE)
MADE_GREP = r"[Gg]enerated|GENERATED|([Dd]o|DO) ([Nn]ot|NOT) ([Hh]and|[Ee]dit|EDIT|[Mm]odify|MODIFY|[Cc]hange|CHANGE)"
MARK = re.compile(MADE_GREP)
NOT_MADE = re.compile(r"\b(?:not|never|isn't|nor) (?:\w+ )?$", re.IGNORECASE)
TEXT_ENDINGS = ("", ".md", ".markdown", ".mdx", ".rst", ".txt", ".adoc", ".org")
LOG_ENDINGS = (*TEXT_ENDINGS, ".html", ".json", ".yml", ".yaml", ".toml", ".xml")
ARCHIVED = re.compile(r"(?:^|/)archives?/", re.IGNORECASE)
LOG_FILE = re.compile(r"(?:^|/)(?:change-?logs?|release[-_]?notes?)(?![a-z])", re.IGNORECASE)
PAST_TEXT = re.compile(r"(?:^|/)(?:history|news)(?:[-_.]?\d[^/]*)?(?:/|\.[a-z]+$|$)", re.IGNORECASE)
NUMBER_WORDS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve")
SIGNS = "\"'`*_()[]{}<>"
# One list change. `gone` and `added` hold the members that leave and come, and `names` the plurals of the set.
Change = namedtuple("Change", "at row up session members gone added names homes dismissed")
Listed = namedtuple("Listed", "line last members")


# ---- the changes of the plan

def _key(plan, path, up):
    from plan_fields import _plain
    from scaffold_plan import _file_key
    return _file_key(_plain(path.strip().strip("`"), up).strip(), up)


def _outputs(plan):
    """[(the path of the field, the objects around the task, the output, its path from the root)] of each task of version 2."""
    from plan_checks import short
    from scaffold_plan import _is_text, _located
    return plan._once("outputs by path", lambda: [(at, up, out, _key(plan, out["path"], up)) for where, up, task in plan.tasks for at, out in _located(task, "outputs", short(where)) if _is_text(out.get("path"))])


def _member(text):
    """The name that opens an entry of a list, or None for a text that is no name."""
    text = text.strip()
    span = re.match(r"[*_\"']*`([^`]+)`", text)
    name = span[1] if span else re.split(r":\s|\s[-\u2013\u2014=]\s|\s->\s|\s\(", text)[0]
    name = name.strip(SIGNS + " .,;:")
    return name if re.search(r"\w", name) and len(name) > 1 and len(name.split()) < 5 else None


def _named_in(text):
    """The members that a list in the text of a change holds: those in quotes or code marks, else the entries of the list."""
    from plan_change_rules import _statements
    quoted = re.findall(r"`([^`\n]+)`|\"([^\"\n]+)\"|'([^'\n]+)'", text)
    if len(quoted) > 0 and not re.fullmatch(r"\s*`[^`]*`\s*", text):
        return [name for hit in quoted if (name := _member("".join(hit)))]
    body = re.sub(r"^[^\n\[({=:]*[=:]\s*(?=\S)", "", text.strip().strip("`"), count=1)
    return [name for one in _statements(body, True) if (name := _member(one))]


def _set_names(plan, change, members, up):
    """The last words of the names that the set has, as plurals in small letters."""
    from plan_value_checks import _members, _parts
    from scaffold_plan import _is_text, _rows
    names = [str(fact.get("id")) for fact in _rows(plan.spec, "facts") if len(set(_members(fact) or ()) & set(members)) * 2 > len(members)]
    for key in ("old", "new"):
        names += re.findall(r"([A-Za-z_]\w*)\s*(?::[^=\n]+)?[=:]\s*(?:\w+\()?[\[({]", change[key]) if _is_text(change.get(key)) else []
    if _is_text(change.get("keeps_from")):
        part = change["keeps_from"].split(" at ")[0].strip().strip("`")
        names.append(re.split(r"[\s#]+", part)[-1] if re.search(r"[\s#]", part) else "")
    lasts = {parts[-1] for name in names if (parts := [one for one in _parts(name) if one.isalpha()]) and len(parts[-1]) > 2}
    return {f"{last[:-1]}ies" if last.endswith("y") and last[-2:-1] not in "aeiou" else f"{last}es" if last.endswith(("s", "x", "ch", "sh")) else f"{last}s" for last in lasts}


def _changes(plan):
    from plan_checks import short
    from plan_fields import _plain
    from scaffold_plan import _home_outputs, _is_text, _located
    found = []
    for where, up, task in plan.tasks:
        for at, row in _located(task, "changes", short(where)):
            keeps = row.get("keeps") if row.get("kind") == "change member list" and isinstance(row.get("keeps"), list) else ()
            members = list(dict.fromkeys(name for one in keeps if _is_text(one) if (name := _member(_plain(one, up)))))
            if len(members) < 3:
                continue
            old, new = ([name for name in _named_in(_plain(row[key], up))] if _is_text(row.get(key)) else [] for key in ("old", "new"))
            homes = [_key(plan, out["path"], up) for out in _home_outputs(row, task, up)]
            found.append(Change(at, row, up, plan.session_of(up), members, [name for name in dict.fromkeys(old) if name not in new and name not in members],
                                [name for name in dict.fromkeys(new) if name not in old and name not in members], _set_names(plan, row, members, up), homes, _dismissed(plan, row, up)))
    return found


def _dismissed(plan, change, up):
    from scaffold_plan import _is_text, _rows
    return [_key(plan, one["path"], up) for one in _rows(change, "dismiss") if _is_text(one.get("path"))]


# ---- the search

def _is_past(name):
    """Whether a file tells what was, so that its old lists are right."""
    ending = posixpath.splitext(name)[1].lower()
    ending = "" if ending[1:].isdigit() else ending  # a version, as in `release-notes/1.0`
    return bool(ARCHIVED.search(name) or (ending in LOG_ENDINGS and LOG_FILE.search(name)) or (ending in TEXT_ENDINGS and PAST_TEXT.search(name)))


def _counted(change):
    """[(a number as a text, whether it is a word)] of the members before the change, when their number moves."""
    size = len(change.members) + len(change.gone)
    if len(change.gone) == len(change.added) or not change.names:
        return []
    return [str(size), *NUMBER_WORDS[size:size + 1]]


def _count_pattern(change):
    return re.compile(rf"(?<![\w.,-])(?:{'|'.join(_counted(change))}) (?:(?!(?:and|or|of|in|the|more)\b)[a-z-]+ )?(?:{'|'.join(sorted(change.names))})(?![\w-])", re.IGNORECASE) if _counted(change) else None


def _both_cases(word):
    return f"[{word[0].upper()}{word[0].lower()}]{re.escape(word[1:])}" if word[0].isalpha() else re.escape(word)


def _found(plan):
    """({a file: [(line number, the number or the mark that git printed)]}, [for each change the files that can hold its list], the index), or None.
    The running check is incomplete when git did not answer or a file could not be read."""
    held = plan._once("lists and generated files", lambda: _search(plan))
    if held is None:
        plan.incomplete("git cannot list or search the files of the project")
        return None
    if held[3]:
        plan.incomplete(f"nobody can read {', '.join(held[3])}")
    return held[:3]


def _texts(plan, index, names):
    """`texts_of` of the index. A file that stands there and that nobody can read leaves the running check incomplete."""
    seen = set()
    for name, text in index.texts_of(names):
        seen.add(name)
        yield name, text
    if shut := _shut(plan, names, seen):
        plan.incomplete(f"nobody can read {', '.join(shut)}")


def _shut(plan, names, seen):
    """The files that nobody can open. A file that is gone, a folder and a binary file are none."""
    found = []
    for name in names:
        if name not in seen:
            try:
                (plan.root / name).read_bytes()
            except (FileNotFoundError, NotADirectoryError):
                continue
            except OSError:
                if not (plan.root / name).is_dir():
                    found.append(name)
    return found


def _groups(members):
    """The members in groups, so that a list which leaves out no more than it may has a member of each group."""
    ordered, size = sorted(members, key=lambda name: (-len(name), name)), len(members) - NEEDED + 1
    return [ordered[k::len(members) // size] for k in range(len(members) // size)]


def _search(plan):
    from impact_search import _Index
    index, changes = _Index(plan.root, plan.config), plan._once("list changes", lambda: _changes(plan))
    folders = list(dict.fromkeys(filter(None, (index.repository(name) for name in ("", *dict.fromkeys(posixpath.dirname(key) for _at, _up, _out, key in _outputs(plan)))))))
    left_out = [Path(folder).resolve() for folder in ((plan.config or {}).get("_plans_dir"), plan.tree.folder, plan.bodies_dir) if folder]
    numbers = [f"{_both_cases(number)} ([a-z-]+ )?{_both_cases(name)}" for change in changes for number in _counted(change) for name in sorted(change.names)]
    jobs = [(folder, None, ["-n", "-o", "-e", f"({'|'.join((*numbers, MADE_GREP))})"]) for folder in folders]
    jobs += [(folder, k, ["-l", "--all-match", *(word for group in _groups(change.members) for word in ("-e", f"({'|'.join(map(re.escape, group))})"))]) for folder in folders for k, change in enumerate(changes)]
    found, holds, shut = {}, [[] for _change in changes], []
    with ThreadPoolExecutor(8) as pool:  # each call reads the whole repository, so they run side by side
        listed, tracked = [pool.submit(index.files, folder) for folder in folders], [pool.submit(_git, folder, "ls-files", "-z") for folder in folders]
        printed = [pool.submit(_grepped, folder, words, left_out, shut) for folder, _k, words in jobs]
        if not folders or any(one.result() is None for one in (*listed, *tracked, *printed)):
            return None
    for (folder, k, _words), text in zip(jobs, printed, strict=True):
        if k is not None:
            holds[k] += [name for one in text.result().split("\0") if one and not _is_past(name := index.key(str(folder / one)))]
            continue
        for line in text.result().split("\n"):
            name, _nul, rest = line.partition("\0")
            number, _nul, said = rest.partition("\0")
            if number.isdigit() and not _is_past(name := index.key(str(folder / name))):
                found.setdefault(name, []).append((int(number), said.rstrip("\r")))
    # `git grep` reads the tracked files only, because its own walk for new files takes as long as the search.
    new = [name for folder, names, known in zip(folders, listed, tracked, strict=True) for name in _new_files(index, folder, names.result(), known.result())]
    skipped = [index.key(str(folder)) for folder in left_out]
    marks = re.compile(rf"(?<!\w)(?:{'|'.join((*numbers, MADE_GREP))})(?!\w)")
    new, seen = [name for name in new if not _is_past(name) and not name.endswith(ENDINGS) and not _covered(skipped, name) and _is_page(plan.root / name)], set()
    for name, text in index.texts_of(new):
        seen.add(name)
        if rows := [(text.count("\n", 0, hit.start()) + 1, hit[0]) for hit in marks.finditer(text)]:
            found[name] = rows
        for held in holds:
            held.append(name)
    return found, holds, index, [*dict.fromkeys((*shut, *_shut(plan, new, seen)))]


def _new_files(index, folder, names, tracked):
    """The files of a list of `_Index.files` that git does not track yet."""
    above = Path(folder).relative_to(index.root).as_posix() if Path(folder).is_relative_to(index.root) else None
    known = tracked.split("\0")
    known = {index.key(str(folder / name)) for name in known if name} if above is None else set(known) if above == "." else {f"{above}/{name}" for name in known}
    return [name for name in names if name not in known]


def _git(folder, *words, shut=None):
    """What git prints, or None when it fails. `shut` receives a line for each file that git could not read, which leaves its exit code as it is."""
    from check_identifier_leaks import git_env
    try:
        done = subprocess.run(["git", "-C", str(folder), *words], capture_output=True, env={**git_env(), "LANGUAGE": "en"}, check=False)
    except OSError:
        return None
    if shut is not None:
        shut += [line.removeprefix("error: ") for line in done.stderr.decode("utf-8", errors="replace").splitlines() if line.startswith("error: ")]
    return done.stdout.decode("utf-8", errors="replace") if done.returncode in (0, 1) else None


def _grepped(folder, words, left_out, shut):
    """What `git grep` prints for the tracked files of a repository, or None when it fails."""
    inside = [one.relative_to(folder).as_posix() for one in left_out if one != folder and one.is_relative_to(folder)]
    return _git(folder, "grep", "-I", "-z", "-w", "-E", "--no-color", "--full-name", *words, "--", ".", *(f":(exclude)*{ending}" for ending in ENDINGS), *(f":(exclude,literal){name}" for name in inside), shut=shut)


def _is_page(path):
    try:
        return path.stat().st_size < LARGEST
    except PermissionError:
        return True  # its reader says that nobody can open it
    except OSError:
        return False


def _covered(paths, name):
    """A file, or a folder above it, stands among the paths."""
    return any(path == "." or name == path or name.startswith(f"{path}/") for path in paths)


# ---- member-list

NEEDED = 3  # so many members make a list a copy of the whole one


def _lists(text, members):
    """Each list of a text that copies the members, as `Listed`."""
    names = "|".join(map(re.escape, sorted(members, key=len, reverse=True)))
    word = re.compile(rf"(?<![\w./-])(?:{names})(?![\w/-]|\.\w)")
    found, run, end, others = [], [], None, 0

    def close():
        nonlocal others
        if len({name for _line, name in run}) >= max(NEEDED, 2 * others):
            found.append(Listed(run[0][0], run[-1][0], {name for _line, name in run}))
        run.clear()
        others = 0

    line, at = 1, 0
    for hit in word.finditer(text):
        line, at = line + text.count("\n", at, hit.start()), hit.start()
        between = None if end is None else _joined(text[end:hit.start()])
        if between is None:
            close()
        others += between or 0
        run.append((line, hit[0]))
        end = hit.end()
    close()
    lead = re.compile(rf"\s*(?:(?:[-*+>|]|\d+[.)]|#{{1,6}}|//|<\w+>)\s*)*[`\"'*(\[]*(?P<name>{names})(?![\w./-])(?P<behind>.?.?)")
    for number, row in enumerate(text.split("\n"), 1):
        hit = lead.match(row)
        marked = hit and (re.match(r"\s*(?:[-*+>|#]|\d+[.)]|//|<)", row) or re.match(r"[`\"'*)\]]*\s*(?:[:,;=|({]|$)", row[hit.end("name"):]))
        if marked:
            if run and number - run[-1][0] > FAR:
                close()
            run.append((number, hit["name"]))
    close()
    return found


def _joined(gap):
    """The number of other entries, 0 or 1, between two members of one list, or None when no list joins them."""
    if len(gap) > 60 or gap.count("\n") > 1 or re.search(r"[.!?]\s", gap):
        return None
    pieces = [piece.strip(SIGNS + " \t\n#-") for piece in re.split(r"[,;|/&+\n]|\b(?:and|or)\b", gap)]
    others = [piece for piece in pieces if piece]
    return len(others) if (len(pieces) > 1 or not others) and len(others) < 2 and all(len(piece.split()) < 3 for piece in others) else None


def _near_each_other(text, members):
    """Whether enough members for a list stand close together. This walk is much faster than the pattern of a list."""
    needed, places = NEEDED, []
    for name in members:
        at = text.find(name)
        while at >= 0:
            places.append((at, name))
            at = text.find(name, at + 1)
    if len(places) < needed:
        return False
    places.sort()
    last = {}
    for at, name in places:
        last[name] = at
        if len(last) >= needed and at - sorted(last.values())[-needed] < NEAR * needed:
            return True
    return False


def _stale_list(change, text, lines):
    """(the line, what is wrong) of the first list of a file that is not the list of tomorrow, or None."""
    for listed in _lists(text, change.members):
        near = "\n".join(lines[max(listed.line - 2, 0):listed.last + 3])
        absent = [name for name in change.added if not re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", near)]
        left = [name for name in change.gone if re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", near)]
        if absent or left or not (change.added or change.gone):
            told = [f"it lacks {', '.join(absent)}"] if absent else []
            told += [f"it still holds {', '.join(left)}"] if left else []
            return listed.line, f"lists {len(listed.members)} members of this list" + (f", and {' and '.join(told)}" if told else "")
    return None


def _stale_number(change, lines):
    pattern = _count_pattern(change)
    for number, line in enumerate(lines, 1) if pattern else ():
        if hit := pattern.search(line):
            return number, f"says '{hit[0]}', and the list has {len(change.members) + len(change.added)} members after the change"
    return None


def _cited(plan, up, members):
    """The ids of the list facts with these members that a task cites."""
    from plan_fields import CITATION_RE
    from plan_value_checks import _members
    from scaffold_plan import _rows, _spec_strings
    lists = {str(fact.get("id")) for fact in _rows(plan.spec, "facts") if len(set(_members(fact) or ()) & set(members)) > 2}
    return {name for text in _spec_strings(up["task"], skip=None) for kind, name in CITATION_RE.findall(text) if kind == "fact" and name.strip() in lists}


def _ordered(plan, first, second):
    """One of two tasks comes behind the other one, by a typed entry or by what the tasks share."""
    from plan_edges import causes_of, producers_of
    from scaffold_plan import _is_text, _rows

    def made():
        found = {name: {row["task"] for row in rows} for name, rows in producers_of(causes_of(plan.spec, plan.walk, plan.root, plan.config, imports=False)).items()}
        for _where, up, task in plan.tasks:
            typed = {row["task"].strip() for row in _rows(task, "depends_on") if _is_text(row.get("task"))}
            own = plan.task_id(up)
            # An entry can name a session or a sprint, which stands for each of its tasks.
            found.setdefault(own, set()).update(plan.task_id(other) for _spot, other, _task in plan.tasks for name in typed
                                                if plan.task_id(other) != own and (plan.task_id(other) == name or plan.task_id(other).startswith(f"{name}-")))
        return found
    before = plan._once("order of the tasks", made)

    def reaches(start, goal):
        seen, open_ids = set(), [start]
        while open_ids:
            name = open_ids.pop()
            if name == goal:
                return True
            if name not in seen:
                seen.add(name)
                open_ids += before.get(name, ())
        return False
    return reaches(first, second) or reaches(second, first)


def _shared(plan, change, other):
    """What two tasks that write files with one list still lack."""
    own, name = plan.task_id(change.up), plan.task_id(other)
    lacks = []
    if not _ordered(plan, own, name):
        entry = json.dumps({"task": own, "why": "It changes the list first"})
        lacks.append(f"the two tasks have no order: add {entry} to `depends_on` of {name}")
    if not _cited(plan, change.up, change.members) & _cited(plan, other, change.members):
        lacks.append("the two tasks do not read the list from one fact: type the new list as a fact, and cite it as {fact:<id>} in both tasks")
    return f"{name} writes it, and {'; '.join(lacks)}" if lacks else None


def _member_list(plan):
    changes = plan._once("list changes", lambda: _changes(plan))
    if not changes or not (held := _found(plan)):
        return
    found, holds, index = held
    writers = _outputs(plan)
    for change, listing in zip(changes, holds, strict=True):
        own = [key for _at, up, _out, key in writers if up["task"] is change.up["task"]]
        counted = _count_pattern(change)
        numbered = {name for name, rows in found.items() if counted and any(counted.search(text) for _number, text in rows)}
        names = [name for name in dict.fromkeys((*listing, *numbered)) if not _covered([*own, *change.homes, *change.dismissed], name) and _is_page(plan.root / name)]
        for name, text in _texts(plan, index, names):
            if name not in numbered and not _near_each_other(text, change.members):
                continue
            lines = [line if len(line) < LONGEST_LINE else "" for line in text.split("\n")]  # a longer line is data
            hit = _stale_list(change, "\n".join(lines), lines) or (name in numbered and _stale_number(change, lines))
            if not hit:
                continue
            other = next((up for _at, up, _out, key in writers if up["task"] is not change.up["task"] and _covered([key], name)), None)
            remedy = _shared(plan, change, other) if other else (
                f"no output names it. Add `{json.dumps({'path': name, 'action': 'edit'}, ensure_ascii=False)}` to `outputs` and change the list in this task, or add "
                f"`{json.dumps({'path': name, 'why': '<why it stays as it is>'}, ensure_ascii=False)}` to `dismiss` of the change")
            if remedy:
                yield plan.finding(f"{plan.task_id(change.up)}: {name} {hit[1]}, and {remedy}", command=lines[hit[0] - 1].strip(), file=name, line=hit[0], field=change.at, session=change.session)


# ---- unlisted-generator

def _source_pattern(key, index):
    """The pattern of a text that names a file or a folder above it."""
    folder = index.repository(posixpath.dirname(key))
    above = Path(folder).relative_to(index.root).as_posix() if folder and Path(folder) != index.root and Path(folder).is_relative_to(index.root) else ""
    inside = key[len(above) + 1:] if above and key.startswith(f"{above}/") else key
    forms, parts = [index.form(key)], inside.split("/")[:-1]
    for size in range(1, len(parts) + 1):
        path = re.escape("/".join(parts[:size]))
        # One word is a folder only with its slash or in code marks.
        forms.append(rf"(?<![\w./-])(?:\./)?{path}/(?:\*[\w.*/]*)?(?![\w.-])" + (rf"|`{path}`" if size == 1 else rf"|(?<![\w./-]){path}(?![\w/.-]|\.\w)"))
    return re.compile("|".join(forms))


def _unlisted_generator(plan):
    from scaffold_plan import _is_text, _located, _rows
    writers = _outputs(plan)
    if not writers or not (held := _found(plan)):
        return
    found, _holds, index = held
    listed = [index.key(str(Path(repo.get("path") or ".") / path)) for repo in _rows(plan.config or {}, "repos") for entry in _rows(repo, "generated") for path in entry.get("writes") or () if _is_text(path)]
    settled = [*(key for _at, _up, _out, key in writers), *listed]
    settled += [key for where, up, task in plan.tasks for _spot, change in _located(task, "changes", where) for key in _dismissed(plan, change, up)]
    names = [name for name, rows in found.items() if any(number <= HEAD_LINES and MARK.fullmatch(text) for number, text in rows) and not _covered(settled, name)]
    patterns = []
    for name, text in _texts(plan, index, names):
        head = text.split("\n")[:HEAD_LINES]
        said = next((k for k, line in enumerate(head) if (hit := MADE.search(line)) and not NOT_MADE.search(line[:hit.start()])), None)
        if said is None:
            continue
        patterns = patterns or [(at, up, key, _source_pattern(key, index)) for at, up, _out, key in writers]
        around = "\n".join(head[max(said - 1, 0):said + 4]).replace("\\", "/")
        at, up, key, _pattern = next((row for row in patterns if row[3].search(around)), (None, None, "", None))
        if up:
            entry = json.dumps({"path": name, "action": "edit", "made_by": "<the command that writes it>"}, ensure_ascii=False)
            yield plan.finding(f"{plan.task_id(up)}: {name} says that a program makes it, and it names {key} or its folder, which this task writes. No output holds the generated file. Add `{entry}` to "
                               "`outputs`, or name the file in `dismiss` of a change", command=head[said].strip(), file=name, line=said + 1, field=at, session=plan.session_of(up))


# ---- the list

_GATES = ["lint", "types", "unit", "docs"]
_CHANGE = {"kind": "change member list", "old": "GATES = (\"lint\", \"types\", \"unit\", \"docs\")", "new": "GATES = (\"lint\", \"types\", \"unit\", \"docs\", \"links\")", "keeps": _GATES,
           "keeps_from": "tools/gates.py GATES"}
_TASK = {"outputs": [{"path": "tools/gates.py", "action": "edit"}], "changes": [_CHANGE]}


def _shop(page, *tasks):
    return {**sample(*(tasks or (_TASK,))), "repository": {"tools/gates.py": f"{_CHANGE['old']}\n", "docs/build.md": page}}


CHECKS = tuple({"id": name, "versions": (2,), "moments": ("lint", "build"), "severity": SEVERITY_WARNING, "run": run, "bad": bad, "good": good} for name, run, bad, good in (
    ("member-list", _member_list, _shop("The gates are `lint`, `types`, `unit` and `docs`.\n"), _shop("The gates are `lint`, `types`, `unit`, `docs` and `links`.\n")),
    ("unlisted-generator", _unlisted_generator, _shop("Generated from tools/gates.py. Do not edit.\n"), _shop("Read tools/gates.py for the gates.\n")),
))
