"""Test the write targets of one version 2 task: paths, sizes, parts and the files that stay untouched. `scaffold_plan.py` offers these functions again.

* `_lint_outputs`: each path of `outputs`, `untouched`, `takes` and `over_limit`.
* `_lint_sizes`, `_lint_limits`, `_size_after`: the forms of a size, and the entry that a large file owes.
* `_lint_parts`: the source of each part of an output and the count of its rows.
* `_lint_untouched`: a path that the task promises to leave alone and then writes.

The docstring of `plan_schema_2.py` states each rule under "Write targets", "Sizes" and "Parts".
"""

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import json
import re
from pathlib import Path

from plan_names import _spec_strings
from plan_spec_base import (
    WORD_BREAK_RE,
    _below,
    _citations,
    _criterion_id,
    _fact_ids,
    _file_key,
    _has,
    _home_outputs,
    _is_text,
    _is_texts,
    _located,
    _lost,
    _path_fault,
    _quoted,
    _replaced,
    _rows,
    _same_file,
    _split_paths,
    _step_of,
    path_kind,
)
from read_limits import READ_TOKEN_WARN, estimate_file_tokens
from scaffold_render import is_int


def _lint_outputs(task, where, errors, up):
    """Each write target of one version 2 task, its size and its parts, and `untouched`, `takes` and `over_limit`."""
    root = up["site"].root or Path.cwd()

    def one_path(row, key, at):
        for value in row[key] if isinstance(row.get(key), list) else [row.get(key)]:
            fault = _path_fault(value, root) if _is_text(value) else None
            if fault:
                errors.append(f"{at}: '{key}' must be one path, and {fault}: {json.dumps(value, ensure_ascii=False)}")

    for at, out in _located(task, "outputs", where):
        for key in ("path", "moved_from", "split"):
            one_path(out, key, at)
        if _has(out, "endings") and _is_text(out.get("path")):
            if path_kind(out["path"]) != "folder":
                errors.append(f"{at}: 'endings' belongs to a folder, and {out['path']} does not end in /")
            elif _is_texts(out["endings"]) and not all(e == "none" or re.fullmatch(r"\.[^/\\\s*?]+", e) for e in out["endings"]):
                errors.append(f"{at}: 'endings' must hold endings such as .md, or none, got {json.dumps(out['endings'])}")
        if _has(out, "line_ends") and out.get("action") not in ("edit", "move"):
            errors.append(f"{at}: 'line_ends' belongs to the action edit or move, got {json.dumps(out.get('action'))}")
    for at, row in _located(task, "untouched", where):
        one_path(row, "path", at)
    steps = len(task["steps"]) if isinstance(task.get("steps"), list) else 0
    for at, row in _located(task, "takes", where):
        if row.get("kind") == "scratch":
            one_path(row, "name", at)
        if _has(row, "freed_in"):
            named = re.match(r"\s*(?:step\s+)?(\d+)\b(?!\.)", str(row["freed_in"]))
            if not named or not 1 <= int(named[1]) <= steps:
                errors.append(f"{at}: 'freed_in' must name a step of the task, 1 to {steps}, got "
                              f"{json.dumps(row['freed_in'], ensure_ascii=False)}")
    files = [r.get("path") for r in _rows(task, "outputs") + [r for s in _rows(task, "steps") for r in _rows(s, "reads")]]
    checks = [check for c in _rows(task, "criteria") for check in _rows(c, "checks")]
    files += [r for check in checks for r in _spec_strings(check.get("reads"))]
    files += [claim["source"].get("path") for claim in _rows(task, "claims") if isinstance(claim.get("source"), dict)]
    sources = [*checks, *(r for s in _rows(task, "steps") for r in _rows(s, "runs")), *(r for name in ("criteria", "verdicts", "changes") for r in _rows(task, name))]
    sources = [row[key].replace("\\", "/") for row in sources for key in ("expect_from", "items_from", "keeps_from", "recompute") if _is_text(row.get(key))]
    for at, row in _located(task, "over_limit", where):
        what, choice = row.get("what"), row.get("choice")
        if _is_text(what) and what != "task" and not any(_same_file(f, what, up) for f in files if _is_text(f)) \
                and not any(what.replace("\\", "/").strip() in text for text in sources):
            errors.append(f"{at}: 'what' must be `task` or a file that the task writes or reads, got "
                          f"{json.dumps(what, ensure_ascii=False)}")
        if _is_text(choice) and not re.fullmatch(r"1M|paged read|split|[A-Za-z]+-\d+", choice):
            errors.append(f"{at}: 'choice' must be 1M, paged read, split or a backlog id, got "
                          f"{json.dumps(choice, ensure_ascii=False)}")
    _lint_sizes(task, where, errors, up)
    _lint_limits(task, where, errors, up)
    _lint_parts(task, where, errors, up)


def _lint_sizes(task, where, errors, up):
    """The forms of `adds_bytes`, `cap` and `size_from`. `_keys` tested when each one is owed."""
    site, known = up["site"], _citations(up["plan"], task)

    def unmeasured(path):
        """Why nobody can measure a named file, or None."""
        fault = _path_fault(path, site.root or Path.cwd())
        reason = _lost(path, up["before"], up) if not fault and up["pending"] else None
        own = site.acts[len(up["before"].acts):] if reason else ()
        if any(act.kind != "remove" and (_below(key, act.key), _below(act.key, key)) != (None, None)
               for key in [_file_key(path, up)] for act in own):
            return None  # the task itself may write the file
        return f"{reason} it" if reason else fault

    for at, out in _located(task, "outputs", where):
        adds, cap, source = out.get("adds_bytes"), out.get("cap"), out.get("size_from")
        share = re.fullmatch(r"-?\d+(?:\.\d+)? x (\S.*)", adds) if _is_text(adds) else None
        lines = re.fullmatch(r"-?\d+ lines?(?: like (\S.*))?", adds) if _is_text(adds) else None
        if _has(out, "adds_bytes"):
            named = share[1] if share and share[1] != "reads" else lines[1] if lines else None
            fault = unmeasured(named) if named else None
            if fault or not (share or lines or is_int(adds)):
                errors.append(f"{at}: 'adds_bytes' must be `<n> lines`, `<factor> x <path>`, `<factor> x reads` or a whole "
                              f"number of bytes{f', and of {named} {fault}' if fault else ''}, got {_quoted(adds)}")
            elif not share:
                for kind in ("split", "merge"):
                    if any(c.get("kind") == kind and any(o is out for o in _home_outputs(c, task, up)) for c in _rows(task, "changes")):
                        errors.append(f"{at}: 'adds_bytes' must be a share, such as 0.5 x <path>, because a change of the kind "
                                      f"{kind} follows the size of its input, got {_quoted(adds)}")
        if _is_text(cap):
            form = re.fullmatch(r"(?:\d+|\{[^{}]+\})(?:\s+(\S.*))?", cap.strip())
            if not form:
                errors.append(f"{at}: 'cap' must be a number with its unit, such as 40000 bytes, got {_quoted(cap)}")
            elif not form[1]:
                errors.append(f"{at}: 'cap' has no unit; type bytes or lines behind the number, got {_quoted(cap)}")
            elif form[1] not in ("bytes", "lines"):
                errors.append(f"{at}: the unit of 'cap' must be bytes or lines, got {_quoted(cap)}")
        if _is_text(source):
            cited = re.findall(r"\{([^{}]+)\}", source)
            words = [w.rstrip(":.") for w in WORD_BREAK_RE.split(re.sub(r"\{[^{}]+\}", "{}", source))]
            files = [w for w in words if re.search(r"\w/|/\w|\.[A-Za-z]\w*$", w) and "{" not in w]
            unknown = next((c for c in cited if c not in known), None)
            faults = [] if cited else [(file, unmeasured(file)) for file in files]
            if unknown:
                errors.append(f"{at}: 'size_from' names {{{unknown}}}, which no fact or claim holds")
            elif faults and all(fault for _file, fault in faults):
                # A word such as bytes/row looks like a path too, so a name with an ending goes first.
                file, fault = next((row for row in faults if Path(row[0]).suffix), faults[0])
                errors.append(f"{at}: 'size_from' names {file}, which nobody can measure ({fault})")
            elif not cited and not files:
                errors.append(f"{at}: 'size_from' must name a measured file, a fact or a claim, got {_quoted(source)}")


def _share_of(out):
    """(factor, path) of an `adds_bytes` such as `0.5 x docs/a.md`, else (None, None)."""
    form = re.fullmatch(r"(-?\d{1,9}(?:\.\d+)?) x (\S.*)", out["adds_bytes"].strip()) if _is_text(out.get("adds_bytes")) else None
    return (float(form[1]), form[2]) if form else (None, None)


def _size_on_disk(path, unit):
    data = path.read_bytes()
    return len(data.splitlines()) if unit == "lines" else len(data)


def _size_after(size, unit, out, key, up):
    """The size of a file behind the typed change of an output, or None when the units do not fit. A share of the file
    itself is what stays of it, or with a minus what goes; any other share comes on top."""
    adds = out.get("adds_bytes")
    lines = re.fullmatch(r"(-?\d{1,15}) lines?(?: like \S.*)?", adds.strip()) if _is_text(adds) else None
    if is_int(adds) or lines:
        number = int(lines[1]) if lines else max(min(adds, 10**15), -10**15)
        return max(size + number, 0) if number == 0 or (unit == "lines") == bool(lines) else None
    factor, source = _share_of(out)
    if factor is None:
        return size
    if source != "reads" and _file_key(source, up) == key:
        return max(size * (factor if factor >= 0 else 1 + factor), 0)
    other = up["site"].root / _file_key(source, up)
    return max(size + factor * _size_on_disk(other, unit), 0) if source != "reads" and other.is_file() else None


def _shortens(out, key, up):
    adds, (factor, source) = out.get("adds_bytes"), _share_of(out)
    if factor is not None:
        return factor < 0 or (factor < 1 and source != "reads" and _file_key(source, up) == key)
    return adds < 0 if is_int(adds) else _is_text(adds) and adds.strip().startswith("-")


def _lint_limits(task, where, errors, up):
    """The `over_limit` entry that a large file owes by its size today. A `cap` replaces the limit of its file, and
    a cap that cites its number gives none that the lint can compare.

    The disk shows the size before the work only while the task is pending and no earlier task replaced the file. After
    an earlier task that shortens it, only the size behind the typed changes counts. A cap holds for the file as the
    task leaves it, so there the change of the task itself counts too.
    """
    site = up["site"]
    if not site.root or not up["pending"]:
        return
    written = [out for out in _rows(task, "outputs") if _is_text(out.get("path"))]
    reads = [read for step in _rows(task, "steps") for read in _rows(step, "reads") if _is_text(read.get("path"))]
    whole = [read["path"] for read in reads if not _has(read, "part") and not _has(read, "use")
             and not any(_same_file(read["path"], out["path"], up) for out in written)]
    entries = [row["what"] for row in _rows(task, "over_limit") if _is_text(row.get("what"))]
    caps = {_file_key(o["path"], up): o["cap"].strip() for o in written if _is_text(o.get("cap"))}
    seen = set()

    def after(size, outs):
        for out in outs:
            size = None if size is None else _size_after(size, unit, out, key, up)
        return size

    for path, edited in [(o["path"], True) for o in written if o.get("action") == "edit"] + [(p, False) for p in whole]:
        key = _file_key(path, up)
        if key in seen or path_kind(path) == "media" or _replaced(up["before"], key) or not (site.root / key).is_file():
            continue
        seen.add(key)
        limit = re.fullmatch(r"(\d{1,15})\s+(bytes|lines)", caps.get(key, ""))
        if key in caps and not limit:
            continue
        most, unit = (int(limit[1]), limit[2]) if limit else (READ_TOKEN_WARN, "tokens")
        today = size = _size_on_disk(site.root / key, unit)
        earlier = [act.out for act in up["before"].acts if act.key == key and act.kind == "write" and act.out and not act.done]
        if any(_shortens(out, key, up) for out in earlier):
            size = after(size, earlier)
            if size is None:
                continue
        if limit:
            left = after(size, [out for out in written if out.get("action") == "edit" and _file_key(out["path"], up) == key])
            size = size if left is None else left
        if unit == "tokens":  # a change is typed in bytes, and the ratio of the file prices it
            tokens = estimate_file_tokens(str(site.root / key))[0]
            today, size = tokens, tokens * size / today if today and size != today else tokens
        if size * 100 >= most * 95 and not any(_same_file(path, what, up) for what in entries if what != "task"):
            way = "" if edited else ", or give each read of it a `part` or a `use`"
            then = "" if size == today else f" and about {round(size):,} after the typed changes"
            errors.append(f"{where}.over_limit: {path} holds {today:,} {unit} today{then}, which is 95 percent of its limit of {most:,} "
                          f"or more. Add an entry with `what`, `choice` and `why`{way}")


def _lint_parts(task, where, errors, up):
    """The source of each part in `holds`, and the count of each entry of `rows`."""
    steps, criteria = _rows(task, "steps"), {_criterion_id(c, task): c for c in _rows(task, "criteria")}
    measured = _fact_ids(up["plan"], task, "measured", "handoff")
    for at, out in _located(task, "outputs", where):
        for spot, part in _located(out, "holds", at):
            if not _is_text(part.get("from")):
                continue
            source = _step_of(part)
            if not source or not 1 <= source[0] <= len(steps):
                errors.append(f"{spot}: 'from' must be `step <n>` or `step <n>: <read or command>`, with a step from 1 to "
                              f"{len(steps)}, got {_quoted(part['from'])}")
                continue
            number, named = source
            step = steps[number - 1]
            sources = [r[key] for rows, key in (("reads", "path"), ("runs", "command")) for r in _rows(step, rows) if _is_text(r.get(key))]
            checks = list(_spec_strings(step.get("checks")))
            if not sources and not checks:
                errors.append(f"{spot}: 'from' names step {number}, which reads and runs nothing that supplies the part")
            elif (not named and len(sources) > 1) or (named and not any(s in named or named in s for s in sources + checks)):
                errors.append(f"{spot}: 'from' must name the read or the command of step {number} that supplies the part, such as "
                              f"`step {number}: {(sources + checks)[0]}`, got {_quoted(part['from'])}")
        columns = {str(part.get("name")).strip() for part in _rows(out, "holds") if part.get("kind") == "column"}
        for row in out["rows"] if _is_texts(out.get("rows")) else []:
            form = re.fullmatch(r"(\S.*?):\s*(?:= \{fact:([^{}]+)\}|items of (\S+)|>= 1)", row.strip())
            if not form:
                errors.append(f"{at}: 'rows' must read `<column>: <count>`, with the count `= {{fact:<id>}}`, `items of <criterion>` "
                              f"or `>= 1`, got {_quoted(row)}")
            elif form[1] not in columns:
                errors.append(f"{at}: 'rows' names the column {form[1]}, which `holds` does not have")
            elif form[2] and form[2] not in measured:
                errors.append(f"{at}: 'rows' must cite a measured fact, which has a `command`, got {_quoted(row)}")
            elif form[3] and not any(_has(criteria.get(form[3], {}), key) for key in ("items", "items_from")):
                errors.append(f"{at}: 'rows' must cite a criterion with `items` or `items_from`, got {_quoted(row)}")


def _lint_untouched(rows, targets, moves, errors, up):
    """Refuse a path of `untouched` that an output of the same task writes or takes away, itself or with its folder."""
    gone = {at: moves[at][0] if at in moves else key for at, out, key in targets if at in moves or out.get("action") == "delete"}
    for at, row in rows:
        own = _file_key(row["path"], up)
        for spot, out, key in targets:
            named = [key, *([gone[spot]] if spot in gone else []), *(_file_key(p, up) for p in _split_paths(out))]
            if any(_below(k, own) is not None for k in named) or (spot in gone and _below(own, gone[spot]) is not None):
                does = "splits" if out.get("split") else {"create": "creates", "edit": "edits", "delete": "deletes", "move": "moves"}.get(out.get("action"), "names")
                errors.append(f"{at}: 'path' is {row['path']}, which {spot.rsplit('.', 1)[-1]} {does}. Drop one of the two entries, because an "
                              "untouched file stays as it is")
                break
