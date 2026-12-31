#!/usr/bin/env python3
"""Measure the files of a plan: the size on the disk, what each task adds to it, and the size behind the work of a task.

A size is a pair of bytes and lines. `size_after` and `ceiling` of `plan_fields.py` give their numbers from here, and the rules call these functions:

* `keep_sizes(tasks)`: from this call on, `_sizes` computes each size of a walk once.
* `_sizes(tasks, path, task, root, config, before=False)`: the size of a file behind the work of a task, or `before` it.
* `_growth(out, up, task, tasks, root, config, size=None)`: what a task adds to an output, with the words for where the number comes from.
* `_read_size(read, up, task, tasks, root, config)`: the size of what a step reads, which is a part or a whole file. For a list fact,
  call it once for each path of `paths_of` of `plan_edges.py`.
* `_all_files(up, root, config)`: the names of all files of the project, read once for each walk.

What it cannot see: the bytes that a task adds when its author typed none that this module can read. Such a task adds nothing.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import os
import re
from bisect import bisect_left, bisect_right
from collections import namedtuple

from plan_fields import _files, _plain

ASSUMED_LINE = 60  # the bytes of a line when no file of the same kind stands on the disk
LINES_RE = re.compile(r"(-?\d{1,9}) lines?(?: like (\S.*))?")
NOTED_RE = re.compile(r"(-?\d+) lines x (\d+(?:\.\d+)?) bytes")

# The sizes of one walk: its tasks, the place of each one by its object and by its id, the places of the tasks that write a file, and
# [the size on the disk, the size behind the first writer, ...] of each file.
Sizes = namedtuple("Sizes", "rows places names writers found")


def keep_sizes(tasks):
    """Let `_sizes` compute each size of a walk once. Call it when no rule changes the size of an output any more."""
    import scaffold_plan as sp
    rows = [(up, up["task"]) for kind, _at, up in tasks if kind == "task"]
    names, writers = {}, {}
    for k, (up, task) in enumerate(rows):
        name = sp._numbered_id(up, task)
        names.setdefault(name, k)
        if any(act.done for act in up["site"].acts if act.task == name):
            continue
        paths = [path for out in sp._rows(task, "outputs") if sp._is_text(out.get("path"))
                 for path in (out["path"], out.get("moved_from") if out.get("action") == "move" else None) if sp._is_text(path)]
        for key in dict.fromkeys(sp._file_key(_plain(path, up), up) for path in paths):
            writers.setdefault(key, []).append(k)
    if rows:
        rows[0][0]["measured"]["sizes"] = Sizes(rows, {id(task): k for k, (_up, task) in enumerate(rows)}, names, writers, {})


def _kept_size(kept, path, task, tasks, root, config, before):
    """What `_sizes` gives, from the kept sizes. A size behind a writer hangs only on sizes in front of it, so the list grows in order."""
    import scaffold_plan as sp
    place = kept.names.get(task) if isinstance(task, str) else kept.places.get(id(task))
    if place is None:
        return None
    key = sp._file_key(_plain(path, kept.rows[place][0]), kept.rows[place][0])
    writers = kept.writers.get(key, ())
    if key not in kept.found:
        kept.found[key] = [_disk_size(root / key)]
    found = kept.found[key]
    for k in writers[len(found) - 1:(bisect_left if before else bisect_right)(writers, place)]:
        found.append(_behind(found[-1], key, *kept.rows[k], tasks, root, config))
    return found[(bisect_left if before else bisect_right)(writers, place)]


def _sizes(tasks, path, task, root, config, before=False):
    """(bytes, lines) of a file behind the work of a task, or `before` it. None: the walk holds no such task. `task` is the object or the id."""
    import scaffold_plan as sp
    kept = tasks[-1][2]["measured"].get("sizes") if tasks else None
    if kept:
        return _kept_size(kept, path, task, tasks, root, config, before)
    rows = [(up, up["task"]) for kind, _at, up in tasks if kind == "task"]
    own = next((up for up, row in rows if row is task or (isinstance(task, str) and sp._numbered_id(up, row) == task)), None)
    if own is None:
        return None
    key = sp._file_key(_plain(path, own), own)
    size = _disk_size(root / key)
    for up, row in rows:
        if before and row is own["task"]:
            break
        name = sp._numbered_id(up, row)
        if not any(act.done for act in up["site"].acts if act.task == name):
            size = _behind(size, key, up, row, tasks, root, config)
        if row is own["task"]:
            break
    return size


def _disk_size(path):
    data = path.read_bytes() if path.is_file() else b""
    return len(data), len(data.splitlines())


def _behind(size, key, up, task, tasks, root, config):
    """The size of a file behind one task."""
    import scaffold_plan as sp
    outputs = [out for out in sp._rows(task, "outputs") if sp._is_text(out.get("path"))]
    if any(out.get("action") == "move" and sp._is_text(out.get("moved_from")) and sp._file_key(_plain(out["moved_from"], up), up) == key for out in outputs):
        size = (0, 0)
    for out in outputs:
        if sp._file_key(_plain(out["path"], up), up) != key:
            continue
        if out.get("action") == "delete":
            size = (0, 0)
            continue
        size = _size_before(out, up, task, tasks, root, config, size)
        grown = _growth(out, up, task, tasks, root, config, size)
        size = tuple(max(one + more, 0) for one, more in zip(size, grown[:2], strict=True)) if grown else size
        size = size if size[0] >= 1 else (0, 0)  # a file without bytes has no lines
    return size


def _size_before(out, up, task, tasks, root, config, size=None):
    """(bytes, lines) from which an output grows: nothing for a new file, and the size of the old path for a moved one."""
    from scaffold_plan import _is_text
    if out.get("action") == "create":
        return 0, 0
    if out.get("action") == "move" and _is_text(out.get("moved_from")):
        return _sizes(tasks, out["moved_from"], task, root, config, before=True)
    return _sizes(tasks, out["path"], task, root, config, before=True) if size is None else size


def _growth(out, up, task, tasks, root, config, size=None):
    """(bytes, lines, where the number comes from) that a task adds to an output, or None when nobody can measure it."""
    import scaffold_plan as sp
    adds, size = out.get("adds_bytes"), _size_before(out, up, task, tasks, root, config, size)
    lines, (factor, source) = LINES_RE.fullmatch(adds.strip()) if sp._is_text(adds) else None, sp._share_of(out)
    if sp.is_int(adds):
        noted = NOTED_RE.search(str(out.get("size_from")))
        return adds, int(noted[1]) if noted else adds / _mean_line(out, None, up, task, tasks, root, config, size)[0], out.get("size_from")
    if lines:
        mean, told = _mean_line(out, lines[2], up, task, tasks, root, config, size)
        return int(lines[1]) * mean, int(lines[1]), f"{lines[1]} lines x {round(mean, 1):g} bytes, {told}"
    if factor is None:
        return None
    key = sp._file_key(_plain(out["path"], up), up)
    if source == "reads":
        from plan_edges import paths_of
        found = [_read_size({**read, "path": path}, up, task, tasks, root, config) for step in sp._rows(task, "steps") for read in sp._rows(step, "reads")
                 if sp._is_text(read.get("path")) and read.get("use") in (None, "copy") for path in paths_of(read["path"], up)]
        names = ", ".join(dict.fromkeys(_told(row[2], up, root, config) for row in found))
        whole = tuple(sum(row[k] for row in dict.fromkeys(found)) for k in (0, 1))
        told = f"{factor:g} x {round(whole[0])} bytes, the size of {names}"
    elif sp._file_key(_plain(source, up), up) == key and out.get("action") != "create":
        whole, factor = size, factor - 1 if factor >= 0 else factor
        told = f"{factor:g} x {round(size[0])} bytes, the size of {_told(source, up, root, config)}"
    else:
        whole = _sizes(tasks, _plain(source, up), task, root, config, before=True)
        told = f"{factor:g} x {round(whole[0])} bytes, the size of {_told(source, up, root, config)}"
    return (factor * whole[0], factor * whole[1], told) if whole[0] else None


def _read_size(read, up, task, tasks, root, config):
    """(bytes, lines, path, part) of what a step reads: the lines of a part in the file of today, or else the whole file."""
    import scaffold_plan as sp
    from plan_part_rules import part_span
    path, part = _plain(read["path"], up), _plain(str(read.get("part") or ""), up)
    full, size = root / sp._file_key(path, up), _sizes(tasks, path, task, root, config, before=True)
    if part.strip() and full.is_file() and (span := part_span(full, part)):
        rows = full.read_bytes().splitlines(keepends=True)[span[0] - 1:span[1]]
        return sum(map(len, rows)), len(rows), path, part
    return *size, path, "" if size[0] else part


# A path that the lint of `size_from` cannot read as one word, and one that it takes for a file.
UNREAD_RE = re.compile(r"[\s\"'`;|&<>(),={}*?]|[:.]$")
FILE_WORD_RE = re.compile(r"\w/|/\w|\.[A-Za-z]\w*$")


def _all_files(up, root, config):
    """The names of all files of the project, read once for each walk."""
    if "" not in up["measured"]:
        up["measured"][""] = sorted(_files(config, root))
    return up["measured"][""]


def _example(names, up):
    """The first file whose name the lint reads and that no earlier task removes, or None."""
    from scaffold_plan import _lost
    return next((name for name in names if not UNREAD_RE.search(name) and FILE_WORD_RE.search(name) and not _lost(name, up["before"], up)), None)


def _told(path, up, root, config):
    """A path in words from which the lint of `size_from` reads a place: `./` in front of a plain name, and the folder behind a name with a blank."""
    text = path.replace("\\", "/")
    if not UNREAD_RE.search(text):
        return path if FILE_WORD_RE.search(text) else f"./{text}"
    folder = text.rpartition("/")[0]
    while UNREAD_RE.search(folder):
        folder = folder.rpartition("/")[0]
    if folder:
        return f"{path} below {folder}/"
    other = _example(_all_files(up, root, config), up)
    return f"{path} in the project of {other if FILE_WORD_RE.search(other) else f'./{other}'}" if other else path


def _mean_line(out, like, up, task, tasks, root, config, size):
    """(the mean bytes of a line, the words for its source): of a named file, of the file itself, or of the files with the same ending."""
    import scaffold_plan as sp
    path, source = _plain(out["path"], up), _plain(str(out.get("size_from") or ""), up)
    noted = NOTED_RE.search(source)
    if noted:
        return float(noted[2]), source.partition(", ")[2]
    if not like and size[1]:
        return size[0] / size[1], f"the mean line of {_told(out['moved_from'] if out.get('action') == 'move' else path, up, root, config)}"
    for name in [_plain(like, up)] if like else [word.rstrip(".:") for word in sp._words_of(source) if sp._is_path_word(word)]:
        measured = _sizes(tasks, name, task, root, config, before=True)
        if measured[1]:
            return measured[0] / measured[1], f"the mean line of {_told(name, up, root, config)}"
    ending, kept = os.path.splitext(path)[1], up["measured"]
    if ending and ending not in kept:
        plan = f"{up['plan'].get('abbrev')}-"  # the files of the plan itself, which the build writes, would move the mean with each build
        kept[ending] = [(name, found) for name in _all_files(up, root, config)
                        if name.endswith(ending) and not os.path.basename(name).startswith(plan) and (found := _disk_size(root / name))[1]]
    sizes = [row for row in kept[ending] if row[0] != sp._file_key(path, up)] if ending else []
    if sizes:
        example = _example([name for name, _found in sizes], up)
        return sum(found[0] for _name, found in sizes) / sum(found[1] for _name, found in sizes), (
            f"the mean line of the {len(sizes)} files with the ending {ending}, {f'such as {example}' if example else f'for {_told(path, up, root, config)}'}")
    return ASSUMED_LINE, f"an assumed line, because no file like {_told(path, up, root, config)} stands on the disk"
