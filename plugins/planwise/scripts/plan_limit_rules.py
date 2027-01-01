#!/usr/bin/env python3
"""Refuse a task or a file that is too large for the one who runs the task or reads the file.

* turns, a rule of `resolve`: a dispatch of a delegated task takes at most 80 percent of the turn limit of its runner. `turn_estimate.py`
  counts the calls from the fields of the task and from the commands that the build adds, and reads the limit from the agent file. `stops` divides the calls among several dispatches.
  A task with `runs_in` runs in the main session, which has no such limit, and a task that has started keeps its size.
* limits, a rule of `resolve`: a file and a task over their limit have an entry in `over_limit` that settles it. `excesses` finds the faults, and the
  check `growth-cap` of `plan_checks.py` calls it on a built plan.
  * A file that the task writes, or takes whole as text, crosses its limit above 95 percent of `READ_TOKEN_WARN`. A `cap` replaces the limits of the
    plugin. The size is the one of today with the growth of each writer up to the task. A crossing by growth needs the choice `split` or the id of an
    open backlog item. For a file over the limit before the task `paged read` stays, and when the task edits the file, `why` names the item that
    will split it, or says why none is needed. `1M` settles no file.
  * A task crosses the target of the config when its estimate and the overhead of a runner are above it, as `scan_plan` of `token_saver_scan.py`
    counts. It owes an entry for `task`.
  * No entry settles a task whose estimate and start cost pass 95 percent of the window of its model.
  * An entry for a file or a task under its limit is refused. A file at 95 percent today keeps its entry, because the lint asks for it.
* `oversized(text)`: `(level, message)` for the text of a plan file, or None. The level is `warn` above 95 percent of the first limit and `hard` above
  the page of one read, and the message names the largest section. The check gives `warn` the severity of a warning, and `hard` that of an error.

The lint of `scaffold_plan.py` reports a missing entry for the size of today, and `limits` adds no second error there.

What it cannot see: the size of a folder, of a picture and of a file of the installed plugin; a file that a task of version 1 or a task at work writes; whether
the reason in `why` is a good one; and a dispatch that takes more than its share, because the count of the task is divided by the number of its dispatches.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import re
from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace

from plan_fields import _plain
from plan_sizes import _sizes

PLUGIN = Path(__file__).resolve().parent.parent
MARGIN = 95  # percent of a limit above which a size counts as a crossing
# The backlog item that will split a file, or the words of a reason why none is needed.
ITEM_ID_RE = re.compile(r"(?<![\w-])[A-Za-z]+-\d+(?![\w-])")
NO_ITEM_RE = re.compile(r"\b(?:no|not|none|never|nobody|nothing|without|cannot)\b|n't\b", re.IGNORECASE)
# `level` is warn or hard for a file under the limits of the plugin and else empty, `path` the file or "" for a task, and `owed` says that the entry is missing.
Excess = namedtuple("Excess", "place up message level path owed")
# The size of a file of a task before and behind it, in `unit`, and the limit. `edited` says that the task writes it, and
# `owes` is False for a file of which the task takes only a part, and which it searches, runs or copies.
Load = namedtuple("Load", "path owes edited before after most unit")


def _written_out(value, up):
    """A value of the spec with the text of each fact in place of its citation, so two spellings of one path count once."""
    if isinstance(value, dict):
        return {key: _written_out(row, up) for key, row in value.items()}
    return [_written_out(row, up) for row in value] if isinstance(value, list) else _plain(value, up) if isinstance(value, str) else value


def turn_count(up, lines):
    """(the turn estimate of a typed task, its counted terms as text). `lines` hold the commands that the build adds, as `command_lines` of `render_tables.py` gives them."""
    from turn_estimate import derived_terms, estimate
    # The count reads each path with its values, as the script does that counts from the fields copy.
    task = _written_out(up["task"], up)
    terms = zip(derived_terms(lines, task), ("reads", "edits", "runs", "checks"), strict=True)
    return estimate(lines, task), " + ".join(f"{number} {name}" for number, name in terms)


def _task_env(env, up):
    """The environment of one task from that of `session_env`, which holds the whole plan."""
    from render_rows import _numbered
    sprint = _numbered(env.spec["sprints"], up["sprint"]["number"])
    session = _numbered(sprint["sessions"], up["session"]["number"])
    return SimpleNamespace(**{**vars(env), "tmpl": "task", "sprint": sprint, "session": session, "task": _numbered(session["tasks"], up["task"]["number"]),
                              "typed_sprint": up["sprint"], "typed_session": up["session"], "typed_task": up["task"]})


def _added_lines(delegated, config, root, notes):
    """The lines with the commands that the build adds, for each of these tasks. A task whose fields cannot give them yet has none, and a note says so."""
    import scaffold_plan as sp
    from plan_fields import lacks_fields
    from render_readers import session_env
    from render_tables import command_lines
    env = None
    for _where, up in delegated:
        lines = []
        if root and not lacks_fields(up):
            try:
                env = env or session_env(up["plan"], up["sprint"], up["session"], root, config=config)
                lines = command_lines(_task_env(env, up))
            except sp.SPEC_VALUE_ERRORS as exc:  # another rule or the render names the wrong field
                notes.append(f"the count of the turns of {sp._numbered_id(up, up['task'])} leaves out the commands that the build adds, because its fields do not give them yet: "
                             f"{type(exc).__name__}: {exc}")
        yield lines


def turns(_spec, config, root, tasks, errors, notes):
    """No dispatch of a delegated task needs more than 80 percent of the turns of its runner."""
    import scaffold_plan as sp
    from turn_estimate import _limit_text, over_limit, turn_limit
    delegated = [(where, up) for kind, where, up in tasks if kind == "task" and up["pending"] and up["session"].get("mode") == "DELEGATED" and not sp._has(up["task"], "runs_in")]
    limit = turn_limit(PLUGIN) if delegated else None
    if delegated and limit is None:
        notes.append("nobody compared the turns of the tasks with a limit, because the agent file of the runner names none")
        return
    for (where, up), lines in zip(delegated, _added_lines(delegated, config, root, notes), strict=True):
        result, count = turn_count(up, lines)
        if over_limit(result, limit):
            errors.append(f"{where}: the task needs about {result.total} tool calls ({count}) in {result.dispatches} dispatch{'es' if result.dispatches > 1 else ''}, which is "
                          f"{result.per_dispatch} for each one, and that is too many: {_limit_text(limit)}. Split the task, or name in `stops` each step after which a dispatch ends")


# ---- the size of a file, of a task and of a window

def _over(size, most):
    return size * 100 > most * MARGIN


def _tokens(size, file):
    """The tokens of a file at another size, by the ratio that the text of today has."""
    from read_limits import (
        bytes_per_token,
        content_class_for_path,
        estimate_file_tokens,
    )
    today = file.stat().st_size if file.is_file() else 0
    return size * estimate_file_tokens(str(file))[0] / today if today else size / bytes_per_token(content=content_class_for_path(str(file)))


def _is_whole(read):
    from scaffold_plan import _has
    return not _has(read, "part") and not _has(read, "use")


def _loads(up, tasks, config, root):
    """A `Load` for each file that a task writes or reads."""
    import scaffold_plan as sp
    from plan_price_rules import _finder, _given_reads, task_reads, words_of
    from read_limits import READ_TOKEN_WARN
    task, started = up["task"], {sp._numbered_id(other, other["task"]) for kind, _where, other in tasks if kind == "task" and not other["pending"]}
    outputs = [out for out in sp._rows(task, "outputs") if sp._is_text(out.get("path")) and out.get("action") in ("create", "edit", "move")]
    given = [(out["path"], out) for out in outputs] + [
        (read["path"], None) for read in sorted(_given_reads(task), key=lambda read: not _is_whole(read))]
    whole = {sp._file_key(_plain(read["path"], up), up) for read in _given_reads(task) if _is_whole(read)}
    named = [reading for reading in task_reads(up, _finder(up["plan"], root, tasks)) if not words_of(reading)]  # a source names a file too
    given += [(reading.key, None) for reading in sorted(named, key=lambda reading: bool(reading.part))]
    whole |= {reading.key for reading in named if not reading.part}
    seen = set()
    for typed, out in given:
        path = _plain(typed, up).strip()
        key = sp._file_key(path, up)
        # Nobody knows what a task of version 1 and a task at work add to a file.
        hidden = any(sp._below(key, act.key) is not None and (act.kind == "name" or (act.task in started and not act.done)) for act in up["site"].acts)
        if key in seen or key.startswith("{") or hidden or sp.path_kind(path) in ("folder", "media") or (root / key).is_dir():
            continue
        seen.add(key)
        moved = out and out.get("action") == "move" and sp._is_text(out.get("moved_from"))
        before = _sizes(tasks, out["moved_from"] if moved else path, task, root, config, before=True)
        after = _sizes(tasks, path, task, root, config) if out else before
        if not before[0] and not after[0]:
            continue  # no field says how large the file becomes
        cap = _plain(str(out["cap"]), up).strip() if out and sp._has(out, "cap") else ""
        form = re.fullmatch(r"(\d+)\s+(bytes|lines)", cap)
        if cap and not form:
            continue  # the lint tests the form
        if form:
            yield Load(typed, True, True, *(size[form[2] == "lines"] for size in (before, after)), int(form[1]), form[2])
        else:
            source = root / (sp._file_key(_plain(out["moved_from"], up), up) if moved else key)
            yield Load(typed, out is not None or key in whole, out is not None, *(_tokens(size[0], source) for size in (before, after)), READ_TOKEN_WARN, "tokens")


def _of_files(where, up, tasks, config, root, entries, look):
    import scaffold_plan as sp
    from read_limits import READ_PAGE_CAP_TOKENS
    for load in _loads(up, tasks, config, root):
        most, before, after = load.most, load.before, load.after
        own = [(at, row) for at, row in entries if sp._same_file(row["what"], load.path, up)]
        grows = _over(after, most) and not _over(before, most)
        first = before if load.unit == "tokens" else after  # a cap holds for the file as the task leaves it
        size = max(before, after) if load.edited else before
        told = f"{load.path} holds about {round(before):,} {load.unit} before this task" + (f" and about {round(after):,} behind it" if load.edited else "")
        limit = f"above {MARGIN} percent of {'the limit' if load.unit == 'tokens' else 'its cap'} of {most:,}"
        level = ("hard" if size > READ_PAGE_CAP_TOKENS else "warn") if load.unit == "tokens" else ""

        def fault(place, message, owed=False, level=level, path=load.path):
            return Excess(place, up, message, level, path, owed)

        if not _over(first, most) and not grows:
            # The lint asks for an entry from exactly 95 percent on: of the size before the work, and of the size behind it under a cap.
            if first * 100 < most * MARGIN:
                for at, _row in own:
                    yield fault(at, f"nothing needs this entry, because {told}, and that is not {limit}. Remove it", level="")
            continue
        if not own and load.owes:
            yield fault(f"{where}.over_limit", f"{told}, and that is {limit}. Add an entry with `what`, `choice` and `why`. " + (
                "For a file that grows over its limit choose `split`, or the id of the backlog item that will split it" if grows else
                "Choose `paged read`, `split` or a backlog id" + ("" if load.edited else ", or give each read of it a `part` or a `use`")), owed=True)
        for at, row in own:
            choice, why = str(row.get("choice")).strip(), str(row.get("why"))
            if choice == "1M":
                yield fault(at, f"'choice' is 1M, and {load.path} crosses only a limit of the Read tool, which a larger window does not move: {told}. Choose "
                                f"{'`split` or a backlog id' if grows else '`paged read`, `split` or a backlog id'}")
            elif choice == "paged read" and grows:
                yield fault(at, f"'choice' is paged read, and this task brings the file over its limit: {told}. Choose `split`, or the id of the backlog item that will split it")
            elif choice == "paged read" and load.edited:
                items = ITEM_ID_RE.findall(why)
                if not items and not NO_ITEM_RE.search(why):
                    yield fault(at, f"'why' must name the backlog item that will split {load.path}, or say why none is needed, such as `none, because the page is an archive`")
                for name in items:
                    if reason := look(name):
                        yield fault(at, f"'why' names {name}, and {reason}. Name an open backlog item that will split {load.path}, or say why none is needed")


def _of_task(spec, where, up, tasks, config, root, entries):
    """The estimate of a task beside the target of the config and the window of its model."""
    from config_loader import get_token_saver_config, get_window_overhead
    from dispatch_model_override import WINDOW_K
    from plan_price_rules import estimate
    total, saver, agent = estimate(spec, tasks, up["task"], root, config)["total"], get_token_saver_config(config or {}), up["task"].get("agent")
    target, runner, start = saver["token_saver_session_target"], saver["token_saver_runner_overhead"], get_window_overhead(config or {})[0]
    window = WINDOW_K.get(str(agent).lower(), 0) * 1000
    if window and _over(total + start, window):
        yield Excess(where, up, f"the task needs about {total:,} tokens, and with {start:,} for the start of a session that is above {MARGIN} percent of the {window:,.0f} of the window "
                                f"of {agent}. Split the task, or give it another model. No entry in `over_limit` settles this", "", "", False)
    if total + runner > target and not entries:
        yield Excess(f"{where}.over_limit", up, f"the task needs about {total:,} tokens, and with {runner:,} for its runner that is above the target of {target:,}. Split the task, or add an "
                                                "entry with `task` in `what`, a `choice` and the reason in `why`", "", "", True)
    for at, row in entries:
        if total + runner < target:
            yield Excess(at, up, f"nothing needs this entry, because the task is under its target: it needs about {total:,} tokens, and with {runner:,} for its runner that is not above "
                                 f"{target:,}. Remove it", "", "", False)
        elif str(row.get("choice")).strip() == "1M" and 0 < window < 1_000_000:
            yield Excess(at, up, f"'choice' is 1M, and {agent} has no window of 1M. Give the task another model, or split it", "", "", False)


def excesses(spec, config, root, tasks, notes=None):
    """An `Excess` for each file and task over its limit that no entry settles, and for each entry that nothing needs. A task that has started is not measured."""
    import scaffold_plan as sp
    from plan_resolve_rules import _Receivers
    if not root or not tasks:
        return
    receivers = _Receivers(spec, config, tasks[0][2]["site"].folder, [] if notes is None else notes)

    def look(name):
        fault = receivers.item(name)[1]
        return fault.reason if fault else None

    for where, up in ((where, up) for kind, where, up in tasks if kind == "task" and up["pending"]):
        entries = [(at, row) for at, row in sp._located(up["task"], "over_limit", where) if sp._is_text(row.get("what"))]
        whole = [row for row in entries if row[1]["what"].strip() == "task"]
        yield from _of_files(where, up, tasks, config, root, [row for row in entries if row not in whole], look)
        yield from _of_task(spec, where, up, tasks, config, root, whole)
        for at, row in entries:
            choice = str(row.get("choice")).strip()
            if ITEM_ID_RE.fullmatch(choice) and (reason := look(choice)):
                yield Excess(at, up, f"'choice' names {choice}, and {reason}. Name an open backlog item, or make another choice", "", row["what"] if row not in whole else "", False)


def limits(spec, config, root, tasks, errors, notes):
    """Each file and task over its limit has a decision that settles it, and no entry stands without need."""
    import scaffold_plan as sp
    from plan_output_rules import _refused
    known = {}
    for row in excesses(spec, config, root, tasks, notes):
        if row.owed and row.path:
            place = row.place
            if place not in known:
                known[place] = _refused(sp._lint_limits, place.removesuffix(".over_limit"), row.up)
            if any(error.startswith(f"{place}: {row.path} holds") for error in known[place]):
                continue
        errors.append(f"{row.place}: {row.message}")


# ---- the text of a plan file

def _text_tokens(text):
    from read_limits import estimate_tokens, numeric_table_bytes
    data = text.encode("utf-8")
    table = numeric_table_bytes(data)
    return estimate_tokens(len(data) - table) + estimate_tokens(table, None, "table-md")


def oversized(text):
    """(`warn` or `hard`, the message) for the text of a plan file over a limit of one read, or None."""
    from markdown_parser import fenced_lines
    from plan_change_rules import _headings
    from read_limits import READ_PAGE_CAP_TOKENS, READ_TOKEN_WARN
    tokens = _text_tokens(text)
    if not _over(tokens, READ_TOKEN_WARN):
        return None
    lines = text.split("\n")
    titles = [title for title in _headings(lines, fenced_lines(lines)) if title[1] <= 2]
    sections = [(_text_tokens("\n".join(lines[title[0]:end])), title) for title, end in zip(titles, [*(row[0] for row in titles[1:]), len(lines)], strict=False)]
    size, title = max(sections, key=lambda row: row[0], default=(0, None))
    largest = f" Its largest section is `{'#' * title[1]} {title[2]}` with about {size:,}." if title else ""
    hard = tokens > READ_PAGE_CAP_TOKENS
    limit = f"one read returns only {READ_PAGE_CAP_TOKENS:,}" if hard else f"that is above {MARGIN} percent of the limit of {READ_TOKEN_WARN:,}"
    return "hard" if hard else "warn", f"the file has about {tokens:,} tokens, and {limit}.{largest} Shorten or split it"
