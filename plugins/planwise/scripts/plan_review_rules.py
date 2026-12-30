#!/usr/bin/env python3
"""Refuse a paid or destructive step before its code review. `RULES` of `plan_resolve_rules.py` lists the rules:

* `reviews`: the step or the task behind `review:` in `before` of a paid, live or run-once effect comes after the last change of the code that the run
  starts, and before the step of the run, which changes none of this code itself. Its reads name each file of this code, or a folder above it. `none, <reason>` passes.
* `destructive_order`: a `yes` to the question `destructive` puts five places in a row: the task with the branch, the review, the fix, the second review,
  and each task with a step that has an effect of the kind paid, live, run once or delete and starts the code of the branch. Both reviews read this code. A `no` for a task with
  an effect of the kind delete is refused.

The code of a run is what `reachable` of `plan_reach.py` finds for its command, and each code file that a task of the plan writes and the command names. An empty
file and a file outside the project that no task writes do not count. For a delete effect each run of the step counts, and for the others the one run.

A verdict that rests on the reads or the order of a task waits while a session that can give them has no fields yet.

What they cannot see: what a file imports that no task has written yet; and which part of a file the branch is.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import os
import re
from itertools import pairwise

from plan_edges import Use, _shares, _whole, _written, paths_of
from plan_fields import _from_root, _plain, _spread, lacks_fields
from plan_moving_rules import _looks
from plan_order_rules import Order, _rows_of, _waits

COSTS = ("paid", "live", "run once")
NAMED_RE = re.compile(r"\s*review:\s*(?:step\s+(\d+)|([A-Z][A-Z0-9]*(?:-META)?-S\d+-\d+-\d+))(?![\w-])")
ID_RE = re.compile(r"(?<![\w-])(?:[A-Z][A-Z0-9-]*-)?S\d+-\d+-\d+(?![\w-])")


class _Code:
    """The code that a command starts, and the tasks that write it."""

    def __init__(self, rows, root):
        from plan_reach import Reach
        self.root, self.reach, self.held = root, Reach(root) if root else None, {}
        self.outs, self.writers = _written([(name, up) for name, _where, up in rows])

    def _is_written(self, key):
        return any(_shares(Use(_whole(key), key), out, self.root) for held in self.writers.values() for out in held)

    def behind(self, row, up):
        """The code files behind one run, from the project root."""
        import scaffold_plan as sp
        from plan_output_rules import _folder, _parts
        command = row.get("command")
        if not sp._is_text(command):
            return []
        command, folder, powershell = _spread(command, up), _folder(row, up), sp._is_powershell(row, up["task"])
        key = (command, folder, powershell, sp._file_key("Outputs/", up))  # each session has a folder `Outputs/` of its own
        if key not in self.held:
            found = {}
            for name in self.reach.all(command, folder, powershell) if self.reach else ():
                path = _from_root(name, self.root) if os.path.isabs(name) else name
                if sp.path_kind(path) == "code" and (self._is_written(path) or not (os.path.isabs(path) or path.startswith("../"))) and self.reach.text(name).strip():
                    found[path] = None
            named = [look.key for look in _looks(command, row, up)]
            for part in _parts(command, up, row):
                words = list(map(str, part.bare))
                named += [sp._file_key(sp._in_folder(sp._in_folder(folder, part.folder), word.replace(".", "/") + ".py"), up) for before, word in pairwise(words) if before == "-m"]
            found.update((path, None) for path in named if os.path.splitext(path)[1].lower() in sp.EXECUTED and self._is_written(path))
            self.held[key] = list(found)
        return self.held[key]

    def changed(self, name, files):
        """The files that a task writes."""
        return [path for path in files if any(_shares(Use(_whole(path), path), out, self.root) for out in self.writers.get(name, ()))]

    def steps(self, name, up, files):
        """{the number of a step: the files that it changes}."""
        import scaffold_plan as sp
        from plan_output_rules import _written_by
        found = {}
        for out in sp._rows(up["task"], "outputs"):
            held = [own for own in self.outs[name] if sp._is_text(out.get("path")) and own.write.key == sp._file_key(_plain(out["path"], up), up)]
            hit = [path for path in files if any(_shares(Use(_whole(path), path), own, self.root) for own in held)]
            for _part, numbers in _written_by(out, up["task"], up) if hit else ():
                for number in numbers:
                    found.setdefault(number, []).extend(path for path in hit if path not in found.get(number, ()))
        return found


def _unread(files, steps, up):
    """The files that no read of these steps names, itself or by a folder above it. A step that only runs a file does not review it."""
    import scaffold_plan as sp
    keys = {sp._file_key(path, up) for step in steps for read in sp._rows(step, "reads") if sp._is_text(read.get("path")) and read.get("use") != "run"
            for path in paths_of(read["path"], up)}
    return [path for path in files if not any(key == "." or sp._below(path, key) is not None for key in keys)]


def _listed(names):
    return ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")


def _runs_of(effect, up):
    """The runs that have an effect: each one of a step that deletes, and the one run of the other kinds."""
    import scaffold_plan as sp
    steps, step = sp._rows(up["task"], "steps"), effect.get("step")
    runs = sp._rows(steps[step - 1], "runs") if sp.is_int(step) and 1 <= step <= len(steps) else []
    return runs if effect.get("kind") == "delete" else runs[:1]


def reviews(spec, config, root, tasks, errors, _notes):
    """The review of each paid, live or run-once step has seen the code that this step starts."""
    import scaffold_plan as sp
    rows = _rows_of(tasks)
    order, code = Order(spec, tasks, root, config), None
    for name, where, up in rows:
        for at, effect in sp._located(up["task"], "effects", where) if up["pending"] else ():
            named = next((form for entry in sp._spec_strings(effect.get("before")) if (form := NAMED_RE.match(entry))), None)
            if effect.get("kind") not in COSTS or not named or not sp.is_int(effect.get("step")):
                continue  # the lint asks for the entry and the step, and `none` has its reason
            code = code or _Code(rows, root)
            files = list(dict.fromkeys(path for run in _runs_of(effect, up) for path in code.behind(run, up)))
            _review(f"{at}: 'before'", name, up, effect["step"], named, files, order, code, rows, spec, errors)


def _review(place, name, up, start, named, files, order, code, rows, spec, errors):
    """Compare one review with the changes of the code and with the run in the step `start`."""
    import scaffold_plan as sp
    from plan_resolve_rules import _place
    own, by = code.steps(name, up, files) if files else {}, named[2]
    if by and by not in order.ups and not _place(by, spec, up["site"].folder):
        errors.append(f"{place} names {by} as the code review, and the plan has no such task")
        return
    told = by or f"step {named[1]}"
    if not by and int(named[1]) >= start:
        errors.append(f"{place} names {told} as the code review, and the review must come before step {start}, which starts the code. Name an earlier step")
        return
    if by and not order.ended(by, name) and not _waits(rows, by, name):
        errors.append(f"{place} names {by} as the code review, and nothing lets {by} end before {name} starts step {start}. Let 'depends_on' of {name} name it")
    for step, paths in sorted(own.items()):
        if step == start:
            errors.append(f"{place} names {told} as the code review, and step {step} of {name} changes {_listed(paths)} and starts it too, so no review has seen this change. "
                          "Give the change a step of its own in front of the review")
        elif step < start and (by or step >= int(named[1])):
            errors.append(f"{place} names {told} as the code review, and step {step} of {name} changes {_listed(paths)} at or after this review and before step {start} runs it. "
                          "Put the review behind the last change")
    for other in code.writers:
        paths = code.changed(other, files) if other != name else []
        if not paths or (other != by and (order.ended(other, by or name) or _waits(rows, other, by or name))) or order.after(other, name) or _waits(rows, name, other):
            continue
        if other == by:
            errors.append(f"{place} names {by} as the code review, and this task changes {_listed(paths)} itself. Let a task review the code that changes none of it")
        else:
            errors.append(f"{place} names {told} as the code review, and nothing lets {other}, which changes {_listed(paths)}, end before this review. "
                          "Put the review behind the last change")
    steps = sp._rows(order.ups[by]["task"], "steps") if by in order.ups else sp._rows(up["task"], "steps")[int(named[1]) - 1:int(named[1])] if not by else None
    lost = _unread(files, steps, order.ups[by] if by else up) if steps else []  # a review task without steps has no fields yet
    if lost:
        errors.append(f"{place} names {told} as the code review, and it does not read {_listed(lost)}, which step {start} runs. Add each file to 'reads' of the review")


def _branches(spec, rows):
    """(place, the task, the answer) for each answer to the question whether a task deletes or overwrites data."""
    import scaffold_plan as sp
    from plan_question_types import place_of
    for holder_at, holder in [("plan", spec), *((where, up["task"]) for _name, where, up in rows)]:
        for at, row in sp._located(holder, "answers", holder_at):
            if row.get("ask") != "destructive" or not sp._is_text(row.get("about")) or not sp._is_text(row.get("answer")):
                continue
            about = place_of(row["about"], "" if holder is spec else holder_at)
            name = next((name for name, where, _up in rows if name == about or f"{about}.".startswith(f"{where}.")), None)
            if name:
                yield at, name, row["answer"]


def destructive_order(spec, config, root, tasks, errors, _notes):
    """The code of a branch that deletes has two reviews and a fix behind it before anything starts it."""
    import scaffold_plan as sp
    from impact_search import is_test
    rows = _rows_of(tasks)
    order, code = Order(spec, tasks, root, config), None
    for at, branch, answer in _branches(spec, rows):
        up = order.ups[branch]
        if re.match(r"\W*no\b", answer, re.IGNORECASE):
            if up["pending"] and any(effect.get("kind") == "delete" for effect in sp._rows(up["task"], "effects")):
                errors.append(f"{at}: 'answer' is `no` for {branch}, and this task has an effect of the kind delete. Write `yes: <branch>; review: <task>; fix: <task>; second review: <task>`")
            continue
        if not re.match(r"\W*yes\s*:", answer, re.IGNORECASE):
            continue
        fields = {label.strip().lower(): ID_RE.search(text) for label, _colon, text in (part.partition(":") for part in answer.split(";")[1:])}
        front, places = branch.partition("-S")[0], {"task with the branch": branch}
        for label in ("review", "fix", "second review"):
            form = fields.get(label)
            found = form and next((name for name in (form[0], f"{front}-{form[0]}") if name in order.ups), None)
            if found:
                places[label] = found  # the question asks for a missing one
        for (label, early), (wanted, late) in pairwise(places.items()):
            if order.ups[late]["pending"] and (early == late or not (order.ended(early, late) or _waits(rows, early, late))):
                errors.append(f"{at}: the {wanted} {late} must come after the {label} {early}, and nothing lets {early} end before {late} starts. Let 'depends_on' of {late} name it")
        code = code or _Code(rows, root)
        written = [sp._file_key(_plain(out["path"], up), up) for out in sp._rows(up["task"], "outputs")
                   if sp._is_text(out.get("path")) and out.get("action") != "delete" and "code" in sp.file_kinds(out)]
        written = [path for path in written if not is_test(path)] or written
        for label in ("review", "second review"):
            other = order.ups.get(places.get(label))
            lost = _unread(written, sp._rows(other["task"], "steps"), other) if other and other["pending"] and not lacks_fields(other) else []
            if lost:
                errors.append(f"{at}: the {label} {places[label]} does not read {_listed(lost)}, which holds the code of {branch}. Add each file to 'reads' of the review")
        second = places.get("second review")
        for name, where, other in rows if second else ():
            for spot, effect in sp._located(other["task"], "effects", where) if other["pending"] else ():
                if effect.get("kind") not in (*COSTS, "delete"):
                    continue
                files = [path for run in _runs_of(effect, other) for path in code.behind(run, other)]
                started = [path for path in dict.fromkeys(files) if any(sp._below(path, own) is not None for own in written)]
                if started and (name == second or not (order.ended(second, name) or _waits(rows, second, name))):
                    errors.append(f"{spot}: step {effect['step']} of {name} has an effect of the kind {effect['kind']} and starts {_listed(started)}, and the answer to `destructive` names "
                                  f"{second} as the second review of this code. Put {name} behind {second}")
