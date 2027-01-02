#!/usr/bin/env python3
"""The states `today`, `flags` and `writes` of a session, and what each kind of command has to print on the tree of today.

* `_today(run)`: each command on the tree of today. It gives `cannot-run`, `wrong-today`, `wrong-output`, `cut-list` and `not-finished`.
* `_flags(run)`: `wrong-flag`, a script call that the script would refuse, also for a command that does not run.
* `_writes_of(run)`: `undeclared-write`, a file that a command wrote and that neither `outputs`, `takes` nor an effect names.
* `_searches_of(run, where, up)` and `_patterns_of(run)`: for the state `proof`, `bad-input` for a `search` that misses its own `old` and for a pattern of a fact
  that misses `matches` or hits `matches_not`.

`run` is the `_Session` of `run_jobs.py`. The docstring of `check_runs.py` says what each state means.
What nobody can see here: a typed value of a wrong command.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import math
import os
import posixpath
import re
import shlex
from pathlib import Path

from run_commands import (
    _differs,
    _effect_of,
    _number,
    _shown,
    judge,
    may_run,
    owes_minutes,
    syntax_only,
)
from run_copies import _put, restore_copies
from run_flags import arguments
from run_jobs import (
    ABSENT,
    NOT_PROVEN,
    _earlier_writer,
    _id_of,
    _is_scratch,
    _is_work,
    _looked,
    _maker,
    _step_of_file,
    drift_of,
)
from run_programs import CUT, OVER, SHORTEST, CallOver, run_native
from run_records import from_root

SEARCHED_NAME_RE = re.compile(r"(?:\S.*:\d+|\d+ \S.*)")


# ---- the state `today`

def _today(run):
    facts = [job for job in run.jobs if job.kind == "fact"]
    while facts:  # a fact can cite another one
        ready = [job for job in facts if run.prepare(job) or job.text is not None] or facts[:1]
        for job in ready:
            _one(run, job)
        facts = [job for job in facts if not any(job is one for one in ready)]
    chains, gaps = {}, set()  # {a task: the runs of its steps so far}, and the tasks with a run that proved nothing
    for job in run.jobs:
        if job.kind == "fact":
            continue
        run.prepare(job)
        if job.kind == "run":
            job.chain = chains.get(job.task, ())
        _one(run, job, after_gap=job.task in gaps)
        if job.kind == "run":
            if job.record and not job.record.get("refusal") and not job.reason:
                chains[job.task] = (*job.chain, job)
            else:
                gaps.add(job.task)
    _contradicted(run)
    if run.late:
        run.not_finished(run.late, f"{len(run.late)} of {len(run.jobs)} commands ran")


def _one(run, job, after_gap=False):
    """Run one job when it may run, and judge it."""
    if job.text is None:
        run.leave(job, f"waits for {job.waits}" if job.waits else job.reason or "its text is unknown")
        if job.waits:
            job.states["today"] = job.reason
        return
    row = {**job.row, "folder": job.folder or ".", "shell": job.shell}
    task = job.up["task"] or None
    if told := may_run(job.text, task, copies=run.copies, config=run.config, row=row, step=job.step):
        run.leave(job, told)
        _form(run, job, row, task)
        return
    if job.kind == "fact" and job.row.get("kind") == "handoff" and (maker := _maker(run, job, "")):
        _wait(run, job, maker)
        return
    if job.kind == "check":
        if other := _earlier_writer(run, job):
            _wait(run, job, other)
            return
        if maker := _step_of_file(run, job):
            if maker.record is None or maker.reason or maker.record.get("refusal"):
                if any(maker is late for late in run.late):
                    run.late.append(job)
                else:
                    job.states["today"] = NOT_PROVEN
                    run.leave(job, f"{NOT_PROVEN}: it needs step {maker.step}, which did not run")
                return
            job.chain = (*maker.chain, maker)
    if not run.execute(job):
        return
    refusal = str(job.record.get("refusal") or "")
    if refusal:
        _refused(run, job, refusal, after_gap)
        return
    if job.record.get("cut") and job.record.get("states", {}).get("today"):
        _again(run, job, job.record["states"]["today"])
        return
    JUDGES[job.kind](run, job)
    job.states.setdefault("today", "passed")


def _again(run, job, told):
    """The verdict of the run record, for an output that is cut there."""
    job.states["today"] = told
    if told.startswith("failed: "):
        run.refuse(job, "wrong-today", told.partition(": ")[2])


def _wait(run, job, task):
    job.waits, job.states["today"] = task, f"waits for {task}"
    run.leave(job, job.states["today"])


def _form(run, job, row, task):
    """The faults of a command that does not run."""
    for fault in syntax_only(job.text, copies=run.copies, folder=job.folder, shell=job.shell):
        if not (fault.startswith("no program") and _maker(run, job, fault)):
            run.refuse(job, "cannot-run", f"it cannot run: {fault}")
    if job.kind in ("run", "check") and (why := owes_minutes(job.text, task, copies=run.copies, row=row, step=job.step)):
        run.refuse(job, "cannot-run", f"it does not run here and owes `minutes`, because {why}", f"{job.at}.minutes")


def _refused(run, job, refusal, after_gap):
    """Judge a run that proves nothing. For a `work` check over the files of its own task this is the failure before the work."""
    if refusal.startswith(CUT):
        run.fail(job, "cut-list", refusal)
        return
    if refusal.startswith(OVER):
        job.states["today"] = f"over {math.floor(job.record['seconds'])} s"
        run.refuse(job, "cannot-run", f"{refusal}. Type `minutes`, or run it with `--long`")
        return
    maker = _maker(run, job, refusal) if refusal.startswith((*ABSENT, "wrong usage")) else None
    scratch = _is_scratch(job, refusal)
    if scratch or (maker == job.task and maker is not None):
        if _is_work(job) and not scratch:
            job.states["today"] = "passed"
            return
        job.states["today"] = NOT_PROVEN
        run.leave(job, f"{NOT_PROVEN}: {refusal}")
        return
    if maker:
        _wait(run, job, maker)
        return
    if job.kind == "run" and after_gap and refusal.startswith(ABSENT):
        job.states["today"] = NOT_PROVEN
        run.leave(job, f"{NOT_PROVEN}: {refusal}, and a command in front of it did not run")
        return
    run.fail(job, "cannot-run", f"it cannot run: {refusal}")


# ---- what each kind has to print

def _output(job):
    return str(job.record.get("output") or "").replace("\r\n", "\n")


def _unmet(run, job, base=None):
    """The conditions of `expect` that the output does not meet. `base` is the output of the base, or this one on the tree of today."""
    from plan_fields import _plain
    values = {"base": _output(job) if base is None else base, **run.judged_values(job)}
    expect = [_plain(text, job.up) if re.match(r"\s*(?:has|not) ", text) else text for text in job.expect]
    done = job.record
    if "items" in values and any(text.strip() == "same as items" for text in expect):
        done = {**done, "output": _as_items(run, job, values["items"])}
    return judge(expect, done, values=values)


def _as_items(run, job, items):
    """The output with each path in the spelling of the items. The Grep and the Glob tool print full paths."""
    def key(text):
        return os.path.normcase(posixpath.normpath(text.strip().replace("\\", "/")))
    known, lines = {key(item): item for item in items if item.strip()}, []
    for line in _output(job).split("\n"):
        text, ways = line.strip(), []
        if text and text not in items:
            full = Path(os.path.abspath(Path(run.root, job.folder or ".", text)))
            ways = [text, full.as_posix(), from_root(full, run.root), from_root(full, run.root / (job.folder or "."))]
        lines.append(next((known[key(way)] for way in ways if key(way) in known), from_root(text, run.root) if os.path.isabs(text) else line))
    return "\n".join(lines)


def _wants_number(job):
    return any(re.match(r"\s*(?:=|>=|<=) ", text) for text in job.expect)


def _check(run, job):
    unmet = _unmet(run, job)
    if unmet and _wants_number(job) and _output(job).strip() and _number(_output(job)) is None:
        run.fail(job, "wrong-output", unmet[0])
    elif _is_work(job):
        if not unmet:
            run.fail(job, "wrong-today", f"it meets its `expect` already, before the work, and printed {_shown(_output(job))}. A check with `fails_on: today` has to fail on the tree of today")
    elif unmet and not job.up.get("pending", True) and job.task not in run.done:
        job.states["today"] = NOT_PROVEN
        run.leave(job, f"{NOT_PROVEN}: its task has begun and is not complete")
    elif unmet and not _may_stay(run, job) and not job.up.get("pending", True):
        run.fail(job, "wrong-today", f"it fails, although its task is finished: {unmet[0]}")
    elif unmet and not _may_stay(run, job):
        run.fail(job, "wrong-today", f"it fails before the work, although it is an invariant: {unmet[0]}. Name the claim with the old findings in `exempt`, or let an earlier task repair them")


def _may_stay(run, job):
    """The claim behind `exempt` holds each finding that the check prints."""
    from scaffold_plan import _is_text
    exempt = job.row.get("exempt")
    if not _is_text(exempt):
        return False
    cited = re.fullmatch(r"\s*\{?(?:claim:)?([\w.-]+)\}?\s*", exempt)
    value = run.value(f"claim:{cited[1]}", job) if cited else None
    if value is None:
        run.notes.append(f"{job.field}: nobody compared what it prints with `exempt`, because {exempt.strip()} gives no list")
        return True
    printed, allowed = _number(_output(job)), _number(value)
    if printed is not None and allowed is not None:
        return printed <= allowed
    known = {line.strip() for line in (map(str, value) if isinstance(value, list) else str(value).splitlines())}
    return all(line.strip() in known for line in _output(job).split("\n") if line.strip())


def _value(run, job):
    """A claim or a fact: it has to print something, and a typed value has to match."""
    typed, output = job.row.get("value"), _output(job)
    if told := judge([], job.record, must_print=not (job.kind == "claim" and job.row.get("kind") == "absence")):
        run.fail(job, "wrong-output", told[0])
        return
    number = _leading(typed)
    if run.at != "lint" and (word := drift_of(job)):
        _moved(run, job, word, _number(output) != number if number is not None else _differs("value", output, typed) is not None)
        return
    if number is not None:
        printed = _number(output)
        if printed is None and output.strip():
            run.fail(job, "wrong-output", f"its `value` is {_shown(typed)}, which needs exactly one number, and it printed {_shown(output)}")
        elif printed != number:
            run.fail(job, "wrong-today", f"its `value` is {_shown(typed)}, and it printed {_shown(output)}")
    elif typed not in (None, "", []):
        if told := _differs("value", output, typed):
            run.fail(job, "wrong-today", told)
    elif job.kind == "fact" and SEARCHED_NAME_RE.fullmatch(output.strip()):
        run.fail(job, "wrong-output", f"a number fact needs exactly one number, and it printed {_shown(output)}")
    else:
        job.row["value"] = _printed(job)
    run._give(f"{job.kind}:{job.name}", job.row, job.up["task"] or None)


def _printed(job):
    """The value that a claim or a fact takes from its output: a number, a list of lines or a text."""
    output = _output(job)
    printed, lines = _number(output), [line.strip() for line in output.split("\n") if line.strip()]
    return lines if job.kind == "fact" and len(lines) > 1 else output.strip() if printed is None else int(printed) if printed == int(printed) else float(printed)


def _moved(run, job, word, moved):
    """What a value of the plan does at the start or at the dispatch, when the run gives another one or the same one."""
    typed = job.row.get("value")
    moved = moved and typed not in (None, "", [])
    if moved and word == "halt":
        run.fail(job, "wrong-today", f"its value moved: the plan holds {_shown(typed)}, and it printed {_shown(_output(job))}. `on_drift` is `halt`, so the task does not go on")
        return
    if moved or run.at == "start":
        run.tell(job, _printed(job))
    run._give(f"{job.kind}:{job.name}", {"value": _printed(job)}, job.up["task"] or None)


def _leading(value):
    """The number of a typed value such as 14, `14` or `14 files`."""
    found = re.fullmatch(r"([+-]?\d+(?:\.\d+)?)(?:\s+[A-Za-z]\w*)?", value.strip()) if isinstance(value, str) else None
    return _number(found[1]) if found else _number(value) if type(value) in (int, float) else None


def _dependency(run, job):
    unmet = _unmet(run, job)
    name = " ".join(str(job.row[key]) for key in ("plan", "artifact") if job.row.get(key))
    run.notes.append(f"{job.field}: the dependency {name} prints {_shown(_output(job))}, which {'does not meet' if unmet else 'meets'} its `expect`")


def _gate(run, job):
    job.expect = job.expect or ["exit 0"]
    if unmet := _unmet(run, job):
        job.states["today"] = f"failed: {unmet[0]}"
        run.notes.append(f"{job.field}: this gate does not pass before the work: {unmet[0]}")


def _run_of_step(run, job):
    if unmet := _unmet(run, job):  # the work in front of the step is not done, so this is no fault of the plan
        job.states["today"] = f"failed: {unmet[0]}"


def _repair(run, job):
    code = job.record.get("exit")
    if not job.up.get("pending", True):
        if code and job.task in run.done:
            run.fail(job, "wrong-today", f"the test of the repair fails, although its task is finished: {_shown(job.record.get('errors') or _output(job))}")
    elif code == 0:
        run.fail(job, "wrong-today", "the test of the repair passes before the repair, so it does not show the defect")
    elif code != 1:
        run.fail(job, "cannot-run", f"the test of the repair proves nothing, because it ended with exit {code}: {_shown(job.record.get('errors') or _output(job))}")


JUDGES = {"check": _check, "claim": _value, "fact": _value, "dependency": _dependency, "gate": _gate, "run": _run_of_step, "repair": _repair}


def _contradicted(run):
    """A part of `only_if` that a file on the disk contradicts already, when no earlier task writes this file."""
    from plan_checks import short
    from plan_moving_rules import Look, _touches
    from scaffold_plan import _file_key, _is_text, _located, _plain_text, _spec_strings
    for where, up in run.tasks:
        for step_at, step in _located(up["task"], "steps", short(where)) if up.get("pending", True) else ():
            for spot, read in _located(step, "reads", step_at):
                values = [_plain_text(text, up).strip() for text in _spec_strings(read.get("only_if"))]
                if not values or not _is_text(read.get("path")) or not _is_text(read.get("part")):
                    continue
                key = _file_key(_plain_text(read["path"], up), up)
                here = run.order[_id_of(up)]
                if any(run.order.get(write.task, here + 1) <= here and _touches(Look(key, False, True, False), write, run.root) for write in run.writes):
                    continue
                held = _part_of(run.root / key, _plain_text(read["part"], up).strip().strip("`"))
                if held and not any(re.search(rf"(?<!\w){re.escape(value)}(?!\w)", held) for value in values):
                    run.refuse(None, "wrong-today", f"{key} holds none of the values {', '.join(values)} in {read['part']} today, so the task would halt: {_shown(held)}", f"{spot}.only_if", "")


def _part_of(path, part):
    """The text of a part: the section of a heading, or the lines that hold the words. None when nobody finds it."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    if heading := re.match(r"(#+)\s", part):
        at = next((k for k, line in enumerate(lines) if line.strip() == part), None)
        if at is None:
            return None
        end = next((k for k in range(at + 1, len(lines)) if re.match(rf"#{{1,{len(heading[1])}}}\s", lines[k])), len(lines))
        return "\n".join(lines[at + 1:end]).strip()
    return "\n".join(line.strip() for line in lines if part.strip("\"'") in line) or None


# ---- the patterns of changes and of facts

def _grep(pattern, key, copies):
    return run_native(f"Grep pattern={shlex.quote(pattern)} path={shlex.quote(key)} output_mode='content'", folder="", copies=copies)


def _searches_of(run, where, up):
    """The `search` of a change has to hit its own `old` in the file of today."""
    from plan_checks import short
    from plan_fields import _plain
    from run_trees import _form_of
    from scaffold_plan import _file_key, _home_outputs, _is_text, _located
    _clean(run)
    for at, change in _located(up["task"], "changes", short(where)):
        if not _is_text(change.get("search")) or not _is_text(change.get("old")):
            continue
        old, pattern = _plain(change["old"], up).strip(), _plain(change["search"], up)
        for key in [_file_key(_plain(out["path"], up), up) for out in _home_outputs(change, up["task"], up) if _is_text(out.get("path"))]:
            place = run.copies.place(Path(run.root, key))
            try:
                text = place.read_bytes().decode("utf-8", errors="replace").replace("\r\n", "\n") if place and place.is_file() else ""
            except OSError:
                continue
            spelled = next((one for one in (old, old.strip("`")) if one.split() and _form_of(one).search(text)), None)
            if spelled is None:
                continue
            done = _grep(pattern, key, run.copies)
            if done["exit"] is None:  # the lint names a pattern that the tool does not read
                run.notes.append(f"{at}.search: nobody ran the pattern: {done['refusal']}")
                break
            hits = [line.strip() for line in done["output"].split("\n") if line.strip()]
            held = [line.strip() for found in _form_of(spelled).finditer(text) for line in text[text.rfind("\n", 0, found.start()) + 1:(text + "\n").find("\n", found.end())].split("\n") if line.strip()]
            if not any(line in hit for hit in hits for line in held):
                run.refuse(None, "bad-input", f"the search `{pattern}` does not find its own `old` {_shown(old)} in {key} today. Correct the pattern", f"{at}.search", pattern)
                break


def _patterns_of(run):
    """The pattern of a fact hits `matches` and misses `matches_not`. The Grep tool reads it on a file with this one line."""
    from plan_fields import _plain
    from scaffold_plan import _is_text, _rows
    facts = [row for row in _rows(run.spec, "facts") if row.get("kind") == "pattern" and _is_text(row.get("value"))]
    if not facts or not run.copies:
        return
    _clean(run)
    key = from_root(next((repo for repo in run.copies if run.root.is_relative_to(repo)), next(iter(run.copies))) / "plan-sample.txt", run.root)
    for fact in facts:
        pattern = _plain(fact["value"], run.up)
        for name, wanted in (("matches", True), ("matches_not", False)):
            if not _is_text(fact.get(name)):
                continue
            _put(run.copies, {key: (_plain(fact[name], run.up) + "\n").encode("utf-8", errors="surrogateescape")}, f"facts[{fact.get('id')}].{name}")
            run.laid = (None,)
            done = _grep(pattern, key, run.copies)
            if done["exit"] is None:
                run.notes.append(f"facts[{fact.get('id')}].value: nobody ran the pattern: {done['refusal']}")
                break
            if bool(done["output"].strip()) != wanted:
                run.refuse(None, "bad-input", f"the pattern `{pattern}` {'misses' if wanted else 'hits'} its `{name}` {_shown(fact[name])}", f"facts[{fact.get('id')}].{name}", pattern)


def _clean(run):
    if run.laid:
        restore_copies(run.copies)
        run.laid = ()


# ---- the state `flags`

def _flags(run):
    asked, left = [], []

    def allow():
        """Whether a script may start for its help text: no step with this command has an effect, and the time of this call covers it."""
        if effect := _effect_of(job.text, job.up["task"], job.step, job.row):
            return f"step {effect.get('step')} has an effect"
        asked.append(run.left() >= SHORTEST)
        return asked[-1]
    for job in run.jobs:
        if job.text is None:
            continue
        made, notes = _made_scripts(run, job), []
        key = (job.text, job.folder, job.shell, run.state_of(job))
        if not made and key in run.flagged:
            job.states["flags"] = "passed"
            continue
        try:
            faults = arguments(job.text, copies=run.copies, folder=job.folder, shell=job.shell, config=run.config, made={path: text for path, text in made.items() if not (run.root / path).is_file()}, notes=notes, allow=allow)
        except CallOver:
            faults, asked[:] = [], [False]
        later = " ".join(text for path, text in made.items() if (run.root / path).is_file())
        faults = [text for text in faults if not ((found := re.search(r"it knows no `([^`]+)`", text)) and re.search(rf"(?<![\w-]){re.escape(found[1])}(?![\w-])", later))]
        run.notes += [note for note in notes if note not in run.notes]
        job.states["flags"] = f"failed: {faults[0]}" if faults else "not compared" if notes else "passed"
        if faults:  # one fault, one finding
            run.findings[:] = [row for row in run.findings if not (row["field"] == job.field and "it cannot run: wrong usage" in row["message"])]
        for text in faults:
            run.refuse(job, "wrong-flag", text)
        if False in asked:
            left.append(job)
            job.states["flags"] = "not finished"
        asked.clear()
    if not run.late:  # the state `today` said it already
        run.not_finished(left, f"the script asked for the help text of {len(left)} commands")


def _made_scripts(run, job):
    """{path: the text of `new`} for each script of the command that this task or an earlier one writes."""
    from plan_moving_rules import Write, _touches
    from scaffold_plan import _file_key, _home_outputs, _is_text, _rows
    found, here, looks = {}, run.order.get(job.task, len(run.order)), None
    for up in run.around:
        if run.order.get(_id_of(up), here + 1) > here:
            continue
        for change in _rows(up["task"], "changes"):
            for out in _home_outputs(change, up["task"], up) if _is_text(change.get("new")) else ():
                key = _file_key(out["path"], up)
                if posixpath.splitext(key)[1] in ("", ".md"):
                    continue
                looks = _looked(job) if looks is None else looks
                if any(_touches(look, Write("", key, "edit"), run.root) for look in looks):
                    found[key] = f"{found.get(key, '')}\n{change['new']}".strip()
    return found


# ---- the state `writes`

def _writes_of(run):
    from plan_derive_rules import _glob_re
    from plan_output_rules import _covering, _is_covered
    from scaffold_plan import _rows, _spec_strings
    seen = set()
    for job in run.jobs:
        paths = (job.record or {}).get("writes") or []
        if not paths:
            continue
        keys = _covering(job.up["task"], job.up) if job.up["task"] else set()
        globs = [_glob_re(text) for row in _rows(job.row["repo"], "generated") for text in _spec_strings(row.get("writes"))] if job.kind == "gate" else []
        foreign = [path for path in paths if not _is_covered(path, keys, job.up) and not any(glob.fullmatch(path) for glob in globs)]
        job.states["writes"] = f"failed: it writes {', '.join(foreign)}" if foreign else "passed"
        if foreign and (job.task, job.text, *foreign) not in seen:
            seen.add((job.task, job.text, *foreign))
            shown = ", ".join(foreign[:10]) + (f" and {len(foreign) - 10} more" if len(foreign) > 10 else "")
            run.refuse(job, "undeclared-write", f"it writes {shown}, and neither `outputs` nor `takes` names it. Declare it, or send the output elsewhere")
