#!/usr/bin/env python3
"""Run each check on an input on which it must fail, and refuse one that passes there too or that read nothing.

* `prove(check, *, spec, copies, config=None, notes=None)`: the findings of one typed check, and an empty list when it fails on its bad input and holds on the
  good one. `check` needs `command`, `expect` and `fails_on` only. The ids are `bad-input` and `read-nothing`. `restore_copies` brings the copies back.
* `stand_in(output, *, spec, copies, config=None, numbers=NUMBERS)`: write a small file for an output that nobody has written, and return its path in the copy.
  It holds each name of `holds` and each line of `passes_on`. A path that leads out of the copies or through a link is a `CopyError`, and nothing is written.
* `_proof(run)`: the state `proof` of `check_runs.py`. `run` is the `_Session` of `run_jobs.py`.

The bad input of `fails_on`:

| Form | The input |
|---|---|
| `today` | the tree as it is |
| a command | what it leaves in the copy |
| ``a copy without `X` ``, ``a copy with `X` ``, ``a copy with `X` in place of `Y` `` | the files that the check reads, changed like that. `X` can be a path |
| `an empty file` | the first file that the check reads, without a text |
| any other text | a sample: in place of the first file that the check reads, then behind its text, then in place of each file |

One input on which the check fails with the words of `fails_with` is enough.

The state also refuses a `search` that misses its own `old`, a pattern of a fact that misses `matches` or hits `matches_not`, an `undo` that does not bring its file
back, a `recompute` that gives a wrong word for a control, and a `passes_on` that the program does not print. What nobody can run there gives a line in `notes`.

What nobody can see here: a file that a program reads and that neither its text nor `reads` names, and a copy that `fails_on` describes in other words.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import copy
import hashlib
import json
import os
import re
import shlex
from pathlib import Path
from types import SimpleNamespace

from run_commands import _is_native, _number, _shown, judge, may_run
from run_copies import CopyError, _free, _put, restore_copies
from run_jobs import NOT_PROVEN, OF_THE_TREE, _is_work, _Job, _lists_of, _looked
from run_programs import MISSING, OVER, CallOver, run_one
from run_records import _is_ignored, read_files, real_texts
from run_today import _clean, _may_stay, _patterns_of, _searches_of, _unmet

NUMBERS = (7, 12, 404, 1280)  # one to four digits, and a pattern for a code meets one of them
WORDS = ("alpha", "beta", "gamma", "delta")
NUMBER_COLUMN_RE = re.compile(r"(?<![a-z])(?:count|number|no|lines?|rows?|size|total|sum|bytes|hits|files|tokens?|minutes|seconds|cost|amount|n)(?![a-z])|^#$", re.IGNORECASE)
NOTHING_RE = re.compile(r"empty|(?:=|<=) 0+|exit 1")
MAKERS = {"rm", "mv", "cp", "sed", "touch", "mkdir", "printf", "echo", "truncate", "python", "python3", "git", "perl"}
LAUNCHERS = {"python", "python3", "py", "node", "bash", "sh", "ruby", "perl", "pwsh"}
NAMED = r"(?:(?:the|a|an)\s+)?(?:(?:file|line|row|heading|section|part|text|words?)\s+)?`([^`]+)`"
COPY_RE = re.compile(rf"(?:a|an|the)\s+(?:changed\s+)?copy(?:\s+of\s+\S+)?\s+(with|without)\s+{NAMED}(?:\s+(?:in place of|instead of)\s+{NAMED})?\s*\.?", re.IGNORECASE)
MOST_INPUTS = 50  # a sample goes into each file of a list that is not longer


# ---- the file in place of an output

def stand_in(output, *, spec, copies, config=None, numbers=NUMBERS):
    up = next((up for _where, up in _tasks(spec, config or {}, copies) if any(row is output for row in up["task"].get("outputs") or ())), None) or _no_task(spec, config or {}, copies)
    key, data = _stand_text(output, up, copies, numbers)
    return _put(copies, {key: data}, "outputs[].path")[0]


def _tasks(spec, config, copies):
    from plan_fields import _walk
    return [(where, up) for kind, where, up in _walk(spec, config, copies.root) if kind == "task"]


def _no_task(spec, config, copies):
    from scaffold_plan import Site
    return {"config": config, "plan": spec, "sprint": {}, "session": {}, "folder": None, "measured": {}, "site": Site(copies.root, None, []), "task": {}}


def _stand_text(output, up, copies, numbers=NUMBERS):
    """(the path from the project root, the bytes of the file)."""
    from plan_fields import _plain
    from plan_moving_rules import Write, _looks, _touches
    from scaffold_plan import _file_key, _is_text, _rows
    path = _plain(str(output.get("path") or ""), up)
    key = _file_key(path, up)
    if not path.strip() or re.search(r"[{}*?<>|\0\r\n]", key):
        raise CopyError(f"outputs[].path: {path!r} names no single file, so nothing is written there")
    if path.replace("\\", "/").endswith("/"):
        key = f"{key}/stand-in.md"
    parts = [(str(part.get("kind") or ""), _plain(part["name"], up).strip()) for part in _rows(output, "holds") if _is_text(part.get("name"))]
    samples = []
    for check in (check for criterion in _rows(up["task"], "criteria") for check in _rows(criterion, "checks")):
        if _is_text(check.get("passes_on")) and _is_text(check.get("command")) and any(
                look.search and _touches(look, Write("", key, "new"), copies.root) for look in _looks(check["command"], check, up)):
            samples += _plain(check["passes_on"], up).split("\n")
    columns = [name for kind, name in parts if kind == "column"]
    table = []
    if columns:
        rows = [[str(numbers[k % len(numbers)]) if NUMBER_COLUMN_RE.search(name) and numbers else word for name in columns] for k, word in enumerate(WORDS)]
        table = ["", *(f"| {' | '.join(cells)} |" for cells in (columns, ["---"] * len(columns), *rows)), *(line for line in samples if line.strip().startswith("|")), ""]
    lines = []
    for kind, name in parts:
        if kind == "column":
            lines += table
            table = []
        else:
            lines += ["", name, ""] if name.startswith("#") else [f"{name}: {WORDS[0]}"] if kind == "key" else [name]
    lines += [line for line in samples if line.strip() and line not in lines]
    return key, ("\n".join(lines).strip("\n") + "\n").encode("utf-8", errors="surrogateescape")


# ---- one input, and the runs on it

class _Input:
    """A state of the copies: `files` are written, then `command` runs."""

    def __init__(self, files=None, command=None, told="the tree as it is"):
        self.files, self.command, self.told = dict(files or {}), command, told

    def digest(self):
        return json.dumps([sorted((key, data if data is None else hashlib.sha256(data).hexdigest()) for key, data in self.files.items()), self.command])


class _Ground:
    """The runs of one check: its text, its task and the copies. With `run`, a `_Session`, each run is kept in the run record and taken from there."""

    def __init__(self, job, copies, *, spec, config, notes, run=None):
        self.job, self.copies, self.spec, self.config, self.notes, self.run = job, copies, spec, config, notes, run
        self.up, self.row_of, self.is_over, self.state = job.up, {}, False, None

    def may(self, text, row=None):
        row = {**(self.job.row if row is None else row), "folder": self.job.folder or ".", "shell": self.job.shell}
        return may_run(text, self.up["task"] or None, copies=self.copies, config=self.config, row=row)

    def result(self, text, given, *, pipefail=False, own=True, reader=False):
        """The result of a command on an input, with the real paths in its texts. None: the time of this call is over."""
        job, run = self.job, self.run
        state = given.digest()
        base = "" if run is None else run.state_of(job) if own and not given.command else run.laid_state(job.chain)
        laid = hashlib.sha256(json.dumps([base, "proof", state, pipefail]).encode("utf-8", errors="replace")).hexdigest()
        key = (text, job.folder, job.shell, laid)
        held = self.row_of.get(key) or (run.old.get(key) if run else None)
        if not held or (held["refusal"] and not held["refusal"].startswith(OF_THE_TREE)) or str(held["refusal"]).startswith(OVER):
            chain = job.chain if self.state != state else ()
            try:
                if run and (self.is_over or not run.covered(job, chain)):
                    raise CallOver
                if self.state != state and not (self.lay(given) and (run is None or run.covered(job))):
                    raise CallOver
                done = run_one(text, job.folder, job.shell, copies=self.copies, minutes=job.row.get("minutes"), long=bool(run and run.long), pipefail=pipefail)
            except CallOver:
                self.is_over, self.state = True, None
                return None
            self.state = state if reader or _is_native(text) else None  # any other program can change what it meets
            held = {**done, **{name: real_texts(done[name], self.copies) for name in ("output", "errors", "refusal") if done[name]},
                    "command": text, "folder": job.folder, "shell": job.shell, "tree": laid, "moved": False}
            self.row_of[key] = held
            if run:
                run.old[key] = held
        if run and not any(held is one for one in job.planned):
            job.planned.append(held)
        return held

    def lay(self, given):
        """Bring the copies into the state of an input. Returns False when the time of this call is over."""
        run, maker = self.run, SimpleNamespace(text=given.command, folder=self.job.folder, shell=self.job.shell, row={})
        if run and self.job.chain and not run.covered(self.job, self.job.chain):
            self.is_over = True
            return False
        restore_copies(self.copies)
        self.state = None
        if self.run:
            self.run.laid = (None,)  # the next state starts with the copies as they were made
        try:
            for one in self.job.chain:
                run_one(one.text, one.folder, one.shell, copies=self.copies, minutes=one.row.get("minutes"), long=bool(run and run.long))
            _put(self.copies, given.files, self.job.field)
            if given.command and run and run.left() < run.took(maker):
                raise CallOver
            done = run_one(given.command, self.job.folder, self.job.shell, copies=self.copies) if given.command else None
        except CallOver:
            self.is_over = True
            return False
        if done and (done["refusal"] or done["exit"]):
            raise _Unmade(f"`{given.command}` does not make the input: {real_texts(done['refusal'] or done['errors'] or '', self.copies).strip() or 'exit ' + str(done['exit'])}")
        return True

    def bytes(self, key):
        """The bytes of a file as the copies were made, or None."""
        place = self.copies.place(Path(self.copies.root, key))
        try:
            return place.read_bytes() if place and place.is_file() else None
        except OSError:
            return None

    def clean(self):
        """The copies as they were made, for the questions about their files."""
        restore_copies(self.copies)
        self.state = None
        if self.run:
            self.run.laid = ()

    def unmet(self, row, base=None):
        if self.run is None:
            from plan_fields import _plain
            from scaffold_plan import _rows
            values = {**{f"fact:{fact.get('id')}": fact.get("value") for fact in _rows(self.spec, "facts")}, **({} if base is None else {"base": base})}
            return judge([_plain(text, self.up) for text in self.job.expect], row, values=values)
        shadow = copy.copy(self.job)
        shadow.record = row
        unmet = _unmet(self.run, shadow, base)
        return [] if unmet and self.job.row.get("exempt") and _may_stay(self.run, shadow) else unmet


class _Unmade(Exception):
    """Nobody can make the bad input. The text says why."""


# ---- the bad input

def _wants_nothing(expect):
    return any(NOTHING_RE.fullmatch(text.strip()) for text in expect)


def _targets(ground, stands):
    """The files into which a sample goes: those that the check reads, and never the script that it starts."""
    from plan_fields import _plain
    from scaffold_plan import _file_key, _spec_strings
    job, copies = ground.job, ground.copies
    names = read_files(job.text, copies=copies, folder=job.folder, shell=job.shell)
    keys = [] if names is None else [name for name in names if ground.bytes(name) is not None or name in stands]
    if names is None or not keys:
        typed = [_file_key(_plain(text, ground.up).split(" ")[0], ground.up) for key in ("reads", "proves") for text in _spec_strings(job.row.get(key)) if text.strip() != "none"]
        keys = [*(key for key in typed if re.search(r"[/.]", key)), *(look.key for look in _looked(job))]
    started = set()
    for words in map(str.split, re.split(r"[|;&\n]+", job.text)):
        if words and os.path.basename(words[0]) in LAUNCHERS:
            started |= {os.path.normpath(word.strip("'\"")).replace("\\", "/") for word in words[1:2]}
    found = []
    for key in dict.fromkeys(keys):
        place = copies.place(Path(copies.root, key)) if not re.search(r"[*?\0]", key) else None
        if place is None or key in started or any(key.endswith(f"/{name}") for name in started):
            continue
        if place.is_dir():
            below = sorted(Path(above, name).relative_to(place).as_posix() for above, folders, files in os.walk(place) if ".git" not in Path(above).parts for name in files)
            found += [name if key in ("", ".") else f"{key}/{name}" for name in below if not name.startswith(".git")]
        elif place.is_file() or key in stands or job.chain:
            found.append(key)
    lists = _lists_of(job)  # a sample there would be a new pattern and no fault
    return sorted(dict.fromkeys(found), key=lambda key: key in lists)


def _inputs(ground, stands):
    """Each `_Input` that the text of `fails_on` can mean. `stands` are the files in place of the outputs that nobody has written."""
    from plan_fields import _plain
    from plan_resolve_rules import _is_command
    text = _plain(str(ground.job.row.get("fails_on") or ""), ground.up).strip("\n")
    bare = text.strip()
    if bare == "today":
        return [_Input(stands)]
    ticked = re.fullmatch(r"`([^`]+)`", bare)
    command = ticked[1].strip() if ticked else bare
    if "\n" not in command and _is_command(command, ground.up) and (ticked or command.split()[0] in MAKERS):
        if told := ground.may(command):
            raise _Unmade(f"`{command}` makes the input and does not run here: {told}")
        return [_Input(stands, command, f"what `{command}` leaves")]
    targets = _targets(ground, stands)

    def now(key):
        return (stands.get(key) if key in stands else ground.bytes(key)) or b""

    def changed(rows, told):
        return _Input({**stands, **rows}, None, told)
    if re.match(r"(?:a|an|the)\s+(?:changed\s+)?copy\b", bare, re.IGNORECASE):
        form = COPY_RE.fullmatch(bare)
        if not form:
            raise _Unmade("nobody can make this copy. Type a sample text, a command, or one of the forms a copy without `X`, a copy with `X` and a copy with `X` in place of `Y`")
        part, old = form[2], form[3]
        if form[1].lower() == "without" and old is None:
            from scaffold_plan import _file_key
            key = _file_key(part, ground.up)
            if key in targets:
                return [changed({key: None}, f"a copy without {key}")]
            rows = {key: b"".join(line for line in now(key).splitlines(keepends=True) if part.encode() not in line) for key in targets if part.encode() in now(key)}
        elif old is not None and form[1].lower() == "with":
            rows = {key: now(key).replace(old.encode(), part.encode()) for key in targets if old.encode() in now(key)}
        else:
            rows = {key: _behind(now(key), part) for key in targets[:1]}
        if not rows:
            raise _Unmade(f"no file that it reads holds `{old or part}`" if targets else "nobody can see which file it reads. Name it in `reads`")
        return [changed(rows, f"{bare}, made in {', '.join(rows)}")]
    if not targets and not re.fullmatch(r"[\w./-]+[./][\w.-]+", bare):
        raise _Unmade("nobody can see which file it reads. Name it in `reads`")
    if re.fullmatch(r"(?:a|an)\s+empty\s+\w+", bare, re.IGNORECASE):
        return [changed({targets[0]: b""}, f"{targets[0]} without a text")]
    found, sample = [], text.encode("utf-8", errors="surrogateescape")
    if re.fullmatch(r"[\w./-]+[./][\w.-]+", bare) and not bare.startswith(("/", ".git")) and ".." not in bare.split("/"):
        found.append(changed({bare: b"x\n"}, f"a new file {bare}"))  # the check can search for a name
    if targets:
        first = targets[0]
        ending = b"\r\n" if b"\r\n" in now(first) else b"\n"
        found += [changed({first: sample.replace(b"\n", ending) + ending}, f"{first} with the sample as its text"),
                  changed({first: _behind(now(first), text)}, f"{first} with the sample at its end")]
        if 1 < len(targets) <= MOST_INPUTS:
            lists = _lists_of(ground.job)
            found.append(changed(dict.fromkeys([key for key in targets if key not in lists], sample + b"\n"), "each file that it reads, with the sample as its text"))
    return found


def _behind(data, text):
    ending = b"\r\n" if b"\r\n" in data else b"\n"
    data += ending if data and not data.endswith(b"\n") else b""
    return data + text.encode("utf-8", errors="surrogateescape").replace(b"\n", ending) + ending


def _says(wanted, row):
    """A run printed what `fails_with` says."""
    text, output = " ".join(str(wanted).split()), " ".join(f"{row['output']} {row['errors']}".split())
    if re.search(r"exit code other than 0", text, re.IGNORECASE):
        return row["exit"] not in (0, None)
    if re.fullmatch(r"exit \d+|(?:=|>=|<=) \d+(?:\.\d+)?|empty|(?:has|not) \".+\"", text):
        return not judge([text], row)
    if re.fullmatch(r"(?:nothing|no output)\.?", text, re.IGNORECASE):
        return not output
    parts = [part for part in re.findall(r"`([^`]+)`", text)] or [text.strip("\"'`")]
    if all(" ".join(part.split()) in output for part in parts):
        return True
    return _number(parts[0]) is not None and _number(parts[0]) == _number(row["output"])


# ---- the proof of one check

def prove(check, *, spec, copies, config=None, notes=None):
    ground = _typed(check, spec, copies, config, notes)
    return _told(ground, _prove(ground, good=True)) if ground else []


def _typed(check, spec, copies, config, notes):
    """The `_Ground` of a typed check outside a session, or None with a note when it does not run."""
    from plan_fields import _plain, substitute
    from run_commands import _place_of
    config, notes = config or {}, [] if notes is None else notes
    up = next((up for _where, up in _tasks(spec, config, copies) if any(row is check for criterion in up["task"].get("criteria") or () for row in criterion.get("checks") or ())),
              None) or _no_task(spec, config, copies)
    job = _Job("check", "command", check, up, check.get("command"), expect=check.get("expect"))
    folder, job.shell = _place_of(up["task"], check)
    job.folder = _plain(folder, up)
    job.text, errors = substitute(str(check.get("command") or ""), spec, up["task"] or None, command=True, root=copies.root)
    if errors or not job.text:
        notes.append(f"nobody proved {_shown(check.get('command') or '')}: {errors[0] if errors else 'it has no command'}")
        return None
    ground = _Ground(job, copies, spec=spec, config=config, notes=notes)
    if told := ground.may(job.text):
        notes.append(f"NOT RUN {job.text} ({told})")
        return None
    return ground


def _told(ground, rows):
    from plan_checks import SEVERITY_ERROR, finding
    return [finding(check=name, severity=SEVERITY_ERROR, message=message, command=ground.job.text, field="command", session="") for name, message in rows]


def _prove(ground, good):
    """[(the id of the finding, its message)], one at most. With `good` the unchanged copy is judged here too."""
    job = ground.job
    ground.clean()
    stands, bare = _stands(ground)
    names = read_files(job.text, copies=ground.copies, folder=job.folder, shell=job.shell)
    nothing = _wants_nothing(job.expect)
    if nothing and names is not None and (told := _read_nothing(ground, names)):
        return [("read-nothing", told)]
    if (not _is_work(job) or good) and (told := _good_side(ground, stands, bare, good, names)):
        return [("bad-input", told)]
    if ground.is_over or (_is_work(job) and not good):
        return []
    if str(job.row.get("fails_on")).strip() == "today" and not ground.up.get("pending", True):
        return []  # its bad side was the tree before the work, and nobody has that tree any more
    try:
        ground.clean()
        inputs = _inputs(ground, stands)
        return _bad_side(ground, inputs, needs_hit=nothing and names is None, reader=names is not None)
    except (_Unmade, CopyError) as exc:
        job.states["proof"] = "not proven"
        ground.notes.append(f"{job.field}: nobody saw this check fail. `fails_on` is {_shown(job.row.get('fails_on') or '')}, and {exc}")
        return []


def _stands(ground):
    """({path: bytes} in place of each output of the task that the check reads and that is absent, the same without numbers)."""
    from plan_moving_rules import Write, _touches
    from scaffold_plan import _is_text, _rows
    found, bare, looks = {}, {}, _looked(ground.job)
    for out in _rows(ground.up["task"], "outputs"):
        if not _is_text(out.get("path")) or out.get("action") == "delete":
            continue
        try:
            key, data = _stand_text(out, ground.up, ground.copies)
            if any(_touches(look, Write("", key, "new"), ground.copies.root) for look in looks) and not _free(ground.copies, key, ground.job.field).exists():
                found[key], bare[key] = data, _stand_text(out, ground.up, ground.copies, ())[1]
        except CopyError as exc:
            ground.notes.append(f"{ground.job.field}: {exc}")
    return found, bare


def _good_side(ground, stands, bare, good, names):
    """Why the check fails on a correct input, or None."""
    job, reader = ground.job, names is not None
    if stands:  # only an ordinary number of a table proves a fault there, because nobody has written the rest
        if not _wants_nothing(job.expect) or stands == bare:
            return None
        row = ground.result(job.text, _Input(stands), reader=reader)
        if row is None or row["refusal"] or not ground.unmet(row):
            return None
        plain = ground.result(job.text, _Input(bare), reader=reader)
        if plain is None or plain["refusal"] or ground.unmet(plain):
            return None
        return (f"it finds an ordinary number of a correct output: {_shown(row['output'])}, in a small table in place of "
                f"{', '.join(stands)}. Search for the words around the code too")
    if not good:
        return None
    given = _Input()
    if _is_work(job):
        given = _planned_input(ground)
        if given is None:
            return None
    row = ground.result(job.text, given, reader=reader)
    if row["refusal"]:
        return f"it cannot run on the good input: {row['refusal']}"
    unmet = ground.unmet(row, row["output"])
    return f"it fails on {'the planned tree' if _is_work(job) else 'the unchanged tree'}: {unmet[0]}" if unmet else None


def _planned_input(ground):
    """The planned tree of the task of a `work` check as an `_Input`, or None."""
    from run_trees import _Tree
    found = next(((where, up) for where, up in _tasks(ground.spec, ground.config, ground.copies) if up["task"] is ground.up["task"]), None)
    if found is None:
        return None
    try:
        return _Input(_Tree(*found, ground.copies, ground.notes).changes())
    except CopyError as exc:
        ground.notes.append(f"{ground.job.field}: {exc}")
        return None


def _bad_side(ground, inputs, needs_hit, reader):
    """[(the id, the message)] when no input makes the check fail as the plan says."""
    job, wanted, seen, broken, other, blank = ground.job, ground.job.row.get("fails_with"), None, None, None, None
    good = ground.result(job.text, _Input(), reader=reader) if any("same as base" in text for text in job.expect) else None
    base = good["output"] if good else None
    for given in inputs:
        row = ground.result(job.text, given, reader=reader)
        if row is None:
            return []
        if row["refusal"] and not (row["refusal"].startswith(MISSING) and None in given.files.values()):
            broken = row["refusal"]
            continue
        if not row["refusal"] and not ground.unmet(row, base):
            seen = (given, row)
            continue
        if needs_hit and not _printed_hit(job.expect, row):
            blank = (given, row)
        elif isinstance(wanted, str) and wanted.strip() and not _says(wanted, row):
            other = other or (given, row)
        else:
            return []
    if other:
        return [("bad-input", (f"on its bad input, {other[0].told}, it fails and prints {_shown(other[1]['output'].strip() or other[1]['errors'])}, and not {_shown(wanted)}. "
                              "Type in `fails_with` what it prints there, or correct the command"))]
    if blank:
        return [("read-nothing", (f"nobody can list the files that it reads, and on its bad input, {blank[0].told}, it prints no hit: {_shown(blank[1]['output'] or blank[1]['errors'])}. "
                                 "So its empty result proves nothing. Give in `fails_on` a text that it finds"))]
    if seen is None:
        job.states["proof"] = "not proven"
        ground.notes.append(f"{job.field}: nobody saw this check fail, because it does not end its work on the bad input: {broken}")
        return []
    given, row = seen
    if job.shell == "bash" and _has_pipe(job.text):
        strict = ground.result(job.text, given, pipefail=True)
        if strict is None:
            return []
        if not strict["refusal"] and ground.unmet(strict, base):
            return [("bad-input", (f"the pipe hides the exit code: on its bad input, {given.told}, it meets its `expect`, and with `set -o pipefail` it ends with exit {strict['exit']}. "
                                  "Put `set -o pipefail;` in front, or write to a file in place of the pipe"))]
    return [("bad-input", (f"it also passes on its own bad input {_shown(job.row.get('fails_on') or '')}, tried as {'; '.join(one.told for one in inputs)}: it printed {_shown(row['output'])}. "
                          "Correct the pattern, or give in `fails_on` an input with a real fault"))]


def _printed_hit(expect, row):
    if row["refusal"]:
        return False
    return row["exit"] == 0 if any(text.strip() == "exit 1" for text in expect) else bool(row["output"].strip())


def _has_pipe(text):
    from lint_gate_notes import shell_stages
    stages = shell_stages(text)
    return bool(stages) and len(stages[0]) > 1 and "|" in re.sub(r"'[^']*'|\"(?:\\.|[^\"\\])*\"|\|\|", "", text)


def _read_nothing(ground, names):
    """Why an empty result says nothing about the files, or None."""
    from plan_moving_rules import Write, _touches
    from scaffold_plan import _file_key, _rows, _spec_strings
    copies, job, run = ground.copies, ground.job, ground.run
    here = run.order.get(job.task, len(run.order)) if run else 0
    later = [write.key for write in run.writes if run.order.get(write.task, here + 1) <= here] if run else []
    later += [_file_key(out["path"], ground.up) for out in _rows(ground.up["task"], "outputs") if isinstance(out.get("path"), str)]
    made = {_file_key(str(one.command).rpartition(">")[2].strip(), ground.up) for one in job.chain}
    looks = _looked(job)
    told, later = [], [key for key in dict.fromkeys(later) if ground.bytes(key) is None and any(_touches(look, Write("", key, "new"), copies.root) for look in looks)]
    if later and any(re.search(r"[*?{}]", key) or not re.search(r"\.\w+$", key) for key in later):
        return None  # nobody knows the names of the files that the plan writes there
    if later:  # the plan writes these files, so they are no wrong path
        _put(copies, dict.fromkeys(later, b""), job.field)
        names = read_files(job.text, copies=copies, folder=job.folder, shell=job.shell)
        names = [name for name in names or () if name not in later] if names and set(names) - set(later) else names or []
        ground.clean()
        if names and set(names) <= set(later):
            return None
    for name in names:
        place = copies.place(Path(copies.root, name))
        if place is None:
            told.append(f"{name} lies in no repository of this session")
        elif re.search(r"[*?]", name) and place.parent.is_dir() and re.match(r"\s*ls\b", job.text):
            continue  # it asks for such a file, and there is none
        elif not place.exists() and name not in made and not job.chain:
            told.append(f"{name} is ignored by git" if _is_ignored(name, copies) else f"{name} does not exist")
    shown = ", ".join(names[:10]) + (f" and {len(names) - 10} others" if len(names) > 10 else "")
    if not names:
        return "it expects nothing, and it reads no file, so its empty result proves nothing. The list of its files is empty. Correct the path or the name filter"
    if told:
        return f"it expects nothing, and {'; '.join(told[:3])}, so its empty result proves nothing. It reads: {shown}. Correct the path"

    def repo_of(name):
        full = Path(os.path.abspath(Path(copies.root, name)))
        return max((repo for repo in copies if full.is_relative_to(repo)), key=lambda repo: len(repo.parts), default=None)
    typed = [text.strip().split(" ")[0] for key in ("proves", "reads") for text in _spec_strings(job.row.get(key))]
    declared = {repo_of(_file_key(text, ground.up)) for text in typed if re.search(r"/|\.\w+$", text)}
    if declared and not declared & {repo_of(name) for name in names}:
        return f"it expects nothing, and it reads another repository than the one that `proves` or `reads` names. It reads: {shown}. Correct the folder"
    return None


# ---- the state `proof`

def _proof(run):
    if run.late:
        return
    left = []
    checks = [job for job in run.jobs if job.kind == "check" and job.text is not None and job.record and not job.waits]
    for job in checks:
        if any(row["field"] == job.field for row in run.findings):
            continue
        refusal = str(job.record.get("refusal") or "")
        if refusal and job.states.get("today") not in ("passed", NOT_PROVEN):
            continue
        ground = _Ground(job, run.copies, spec=run.spec, config=run.config, notes=run.notes, run=run)
        try:
            found = _prove(ground, good=False) or _sample_of_program(ground)
            if not found:
                _alternatives(ground)
        except (CopyError, _Unmade) as exc:
            run.notes.append(f"{job.field}: nobody proved this check: {exc}")
            job.states["proof"] = "not proven"
            continue
        for name, message in found:
            run.refuse(job, name, message)
            job.states["proof"] = f"failed: {message}"
        if ground.is_over:
            left.append(job)
            job.states["proof"] = "not finished"
        job.states.setdefault("proof", "passed")
    for where, up in run.tasks:
        _searches_of(run, where, up)
        left += _effects_of(run, where, up)
        left += _verdicts_of(run, where, up)
    _patterns_of(run)
    run.not_finished(left, f"{len(left)} commands ran on their bad input")


# ---- the alternatives of a pattern

def _searched(job):
    """[(the program, a pattern that it searches, the letters of its options)] of a command."""
    import scaffold_plan as sp
    from plan_output_rules import _parts
    from plan_search_words import _patterns as patterns_of
    if _is_native(job.text):
        words = [word for word in shlex.split(job.text) if word.startswith("pattern=")]
        rows = [("Grep", words[0].partition("=")[2], set())] if words and job.text.lstrip().startswith("Grep") else []
    else:
        rows = []
        for part in _parts(job.text, job.up, {"folder": job.folder, "shell": job.shell}):
            bare = [str(word) for word in sp._launched(list(part.bare))]
            if bare[:1] in (["grep"], ["egrep"], ["rg"]):
                given, flags, _more = patterns_of(sp._launched(list(part.bare))[1:], "rg" if bare[0] == "rg" else "grep")
                rows += [(bare[0], str(text), {str(flag) for flag in flags}) for text in given]
    return rows


def _alternatives(ground):
    """A note for each alternative of a searched pattern that hits neither the bad input nor a sample nor a file of today."""
    import scaffold_plan as sp
    from plan_fields import _plain
    job = ground.job
    for program, pattern, flags in _searched(job):
        pieces = _split_pattern(pattern, program != "grep" or bool(flags & {"E", "P"})) if "F" not in flags else []
        if len(pieces) < 2:
            continue
        ground.clean()
        key = f"{job.folder + '/' if job.folder not in ('', '.') else ''}plan-sample.txt"
        texts = [_plain(str(job.row.get(name) or ""), job.up) for name in ("fails_on", "fails_with", "passes_on")]
        for change in sp._rows(job.up["task"], "changes"):
            texts += [_plain(change[name], job.up) for name in ("old", "new") if sp._is_text(change.get(name))]
        texts += [data.decode("utf-8", errors="replace") for name in _targets(ground, {})[:MOST_INPUTS] if (data := ground.bytes(name))]
        given = _Input({key: "\n".join(texts).encode("utf-8", errors="replace")})
        options = "".join(f"-{flag} " for flag in ("E", "P", "i", "w", "x") if flag in flags and not (program == "rg" and flag == "E"))
        for piece in pieces:
            text = f"Grep pattern={shlex.quote(piece)} path='plan-sample.txt' output_mode='content'" if program == "Grep" else f"{program} {options}-e {shlex.quote(piece)} plan-sample.txt"
            row = ground.result(text, given, reader=True)
            if row is None:
                return
            if not row["refusal"] and not row["output"].strip():
                ground.notes.append(f"{job.field}: the alternative `{piece}` of `{pattern}` hits neither the bad input nor a sample nor a file that it reads today. Give a line for it, or take it out")


def _split_pattern(pattern, extended):
    """The alternatives on the outer level of a pattern."""
    parts, depth, held, k = [""], 0, False, 0
    while k < len(pattern):
        two, sign = pattern[k:k + 2], pattern[k]
        if sign == "\\":
            if not held and two == "\\|" and not extended and depth == 0:
                parts.append("")
            else:
                depth += {"\\(": 1, "\\)": -1}.get(two, 0) if not extended and not held else 0
                parts[-1] += two
            k += 2
            continue
        if sign == "[" and not held:
            held = True
            more = re.match(r"\[\^?\]?", pattern[k:])[0]
            parts[-1] += more
            k += len(more)
            continue
        if sign == "]" and held:
            held = False
        elif extended and not held and sign in "()":
            depth += 1 if sign == "(" else -1
        elif extended and not held and sign == "|" and depth == 0:
            parts.append("")
            k += 1
            continue
        parts[-1] += sign
        k += 1
    return [part for part in parts if part]


# ---- a sample for the output of a program

def _sample_of_program(ground):
    """The finding for a `passes_on` that a program did not print and that no statement of it holds."""
    from lint_gate_notes import shell_stages
    from plan_fields import _plain
    from plan_resolve_rules import _is_command
    from plan_search_words import _searches
    from scaffold_plan import _file_key, _is_text, _rows
    job, run, up = ground.job, ground.run, ground.up
    if not _is_text(job.row.get("passes_on")) or _is_native(job.text):
        return []
    searches = _searches({**job.row, "command": job.text}, up, job.folder)
    made = {_file_key(_plain(out["path"], up), up): _plain(out["made_by"], up).strip("` ") for out in _rows(up["task"], "outputs") if _is_text(out.get("path")) and _is_text(out.get("made_by"))}
    key = next((name for search in searches for name in search.files or () if name in made and _is_command(made[name], up)), None)
    if key is None and not any(search.tools and not search.files for search in searches):
        return []
    if key:
        front = f"{made[key]} >/dev/null; cat {shlex.quote(key)}" if ">" not in made[key] else f"{made[key]}; cat {shlex.quote(key)}"
    else:
        stages = shell_stages(job.text)
        if not stages or stages[1]:
            return []
        at = next((k for k, stage in enumerate(stages[0]) if re.match(r"(?:grep|egrep|fgrep|rg)\s", stage)), len(stages[0]))
        front = " | ".join(stages[0][:at])
    lines = [line for line in _plain(job.row["passes_on"], up).split("\n") if line.strip()]
    printed = [f"{one.record.get('output')}\n{one.record.get('errors')}" for one in run.jobs if one.record]
    source, is_changed = _source_of_program(front, ground)
    lacking = [line for line in lines if not any(_same_line(line, text) for text in printed) and not _stated(line, source)]
    if not lacking or not front:
        return []
    told = ground.may(front)
    row = None if told else ground.result(front, _Input(), own=False)
    if row is None or row["refusal"] or is_changed:
        why = told or ("the task changes this program" if is_changed else row["refusal"] if row else "the time is over")
        ground.notes.append(f"{job.field}: nobody saw the program print {_shown(lacking[0])} of `passes_on`, because {why}. Type the text of the statement that prints it")
        return []
    lacking = [line for line in lacking if not _same_line(line, f"{row['output']}\n{row['errors']}")]
    if not lacking:
        return []
    return [("bad-input", (f"`passes_on` is {_shown(lacking[0])}, and neither `{front}` nor a statement of this program prints it. It printed {_shown(row['output'] or row['errors'])}. "
                          "Take a line that the program printed, or the text of the statement that prints it"))]


def _same_line(line, text):
    """A text holds a line. Another number is no other line."""
    def plain(one):
        return re.sub(r"\d+(?:\.\d+)?", "0", " ".join(one.split()))
    return plain(line) in plain(text)


def _source_of_program(front, ground):
    """(the text of each script that a command names, whether the task writes one of them)."""
    from scaffold_plan import _file_key, _is_text, _rows
    try:
        words = shlex.split(front)
    except ValueError:
        return "", False
    above = f"{ground.job.folder}/" if ground.job.folder not in ("", ".") else ""
    keys = [_file_key(above + word, ground.up) for word in words if re.search(r"\.\w+$", word) and not word.startswith("-")]
    texts = [data.decode("utf-8", errors="replace") for key in keys if (data := ground.bytes(key))]
    own = [out["path"] for out in _rows(ground.up["task"], "outputs") if _is_text(out.get("path")) and not out.get("made_by")]
    is_changed = any(_file_key(path, ground.up) in keys for path in own)
    texts += [change["new"] for change in _rows(ground.up["task"], "changes") if _is_text(change.get("new"))] if is_changed else []
    return "\n".join(texts), is_changed


def _stated(line, source):
    """A statement of a source holds a line, or a text with slots that gives it."""
    if " ".join(line.split()) in " ".join(source.split()):
        return True
    for found in re.finditer(r"\"((?:\\.|[^\"\\\n])*)\"|'((?:\\.|[^'\\\n])*)'", source):
        pieces = re.split(r"\{[^{}]*\}|%[-.\d]*[sdrfx]", found[1] or found[2] or "")
        if len(pieces) > 1 and any(re.search(r"[^\W\d_]", piece) for piece in pieces) and re.search(".*?".join(map(re.escape, pieces)), line):
            return True
    return False


# ---- an undo, and the rule of a verdict

def _own_ground(run, kind, field, row, up, command):
    """A ground for a command of the plan that is no check. Its job joins the run record."""
    from run_commands import _place_of
    job = _Job(kind, field, row, up, command)
    job.text, (job.folder, job.shell) = command, _place_of(up["task"], row)
    job.row = {key: value for key, value in row.items() if key == "minutes"}
    run.jobs.append(job)
    return _Ground(job, run.copies, spec=run.spec, config=run.config, notes=run.notes, run=run)


def _ends(ground, rows, told=None):
    """Keep the last result of a command that is no check."""
    ground.job.record = next((row for row in reversed(rows) if row), None)
    if ground.job.record is None or ground.is_over:
        ground.run.leave(ground.job, "the time of this call is over")
        return [ground.job]
    ground.job.states["proof"] = f"failed: {told}" if told else "passed"
    if told:
        ground.run.refuse(ground.job, "bad-input", told)
    return []


def _effects_of(run, where, up):
    """Each `undo` on a stand-in: its file is changed, the command runs, and the file has to be as before."""
    from plan_checks import short
    from plan_fields import _plain
    from scaffold_plan import _file_key, _is_text, _located
    left = []
    for at, effect in _located(up["task"], "effects", short(where)):
        if not _is_text(effect.get("undo")) or not _is_text(effect.get("target")):
            continue
        typed = _plain(effect["undo"], up)
        commands = [text.strip() for text in re.findall(r"`([^`]+)`", typed)]
        control = _plain(effect["control"], up).strip().strip("`") if _is_text(effect.get("control")) else ""
        if not commands:
            run.notes.append(f"NOT RUN {at}.undo: {typed} (it holds no command between backticks)")
            continue
        ground = _own_ground(run, "undo", f"{at}.undo", effect, up, "; ".join(commands))
        told = next((why for text in (*commands, control) if text and (why := ground.may(text))), None)
        told = told or (None if ground.job.shell == "bash" else "only `bash` runs it on a stand-in")
        key = _file_key(_plain(effect["target"], up), up)
        try:
            _clean(run)
            place = _free(run.copies, key, f"{at}.target") if told is None else None
            told = told or (f"{key} is a folder, and only a file gets a stand-in" if place.is_dir() else None)
        except CopyError as exc:
            told = str(exc)
        if told:
            run.leave(ground.job, told)
            continue
        first = ground.bytes(key) or b"the first state\n"
        files, makes_copy = {key: first}, False
        for command in commands:  # the copy that the text says was taken before
            words = command.split()
            if words[0] in ("cp", "mv") and len(words) > 2:
                source, target = (_file_key(f"{ground.job.folder + '/' if ground.job.folder not in ('', '.') else ''}{word}", up) for word in [word for word in words[1:] if not word.startswith("-")][-2:])
                makes_copy = makes_copy or source == key
                if target == key and not makes_copy:
                    files[source] = first
        name = os.path.relpath(Path(run.root, key), Path(run.root, ground.job.folder or ".")).replace("\\", "/")
        own = shlex.quote(name)
        change = f"rm {own}" if effect.get("kind") == "delete" else f"echo 'another state' > {own}"
        text = "; ".join([*commands[:1], change, *commands[1:]]) if makes_copy and len(commands) > 1 else "; ".join([change, *commands])
        kept = f"{key}.plan-first"
        files[kept] = first
        row = ground.result(f"{text}\ndiff --strip-trailing-cr {own} {shlex.quote(name + '.plan-first')}", _Input(files))
        if row is None:
            left += _ends(ground, [])
            continue
        if row["refusal"] and not (row["refusal"].startswith(MISSING) and name in row["refusal"]):
            run.leave(ground.job, row["refusal"])
            continue
        fault = f"its `undo` does not bring {key} back: {_shown(row['output'] or row['errors'])}" if row["refusal"] or row["exit"] else None
        rows = [row]
        if control and not fault:
            rows.append(ground.result(f"{text}\n{control}", _Input(files)))
            if rows[-1] and (rows[-1]["refusal"] or rows[-1]["exit"]):
                fault = f"its `control` `{control}` fails behind a correct undo: {_shown(rows[-1]['refusal'] or rows[-1]['output'] or rows[-1]['errors'] or 'exit ' + str(rows[-1]['exit']))}"
        left += _ends(ground, rows, fault)
    return left


def _verdicts_of(run, where, up):
    """Each `recompute` command on each row of `controls`, whose right answer the plan holds."""
    import scaffold_plan as sp
    from plan_checks import short
    from plan_fields import _plain
    from plan_resolve_rules import _is_command
    left = []
    for at, verdict in sp._located(up["task"], "verdicts", short(where)):
        controls = [row for row in sp._rows(verdict, "controls") if sp._is_text(row.get("item")) and sp._is_text(row.get("answer"))]
        if not controls or not sp._is_text(verdict.get("recompute")) or not _is_command(verdict["recompute"], up):
            continue
        command = _plain(verdict["recompute"], up).strip().strip("`")
        ground = _own_ground(run, "recompute", f"{at}.recompute", verdict, up, command)
        if told := ground.may(command):
            run.leave(ground.job, told)
            continue
        _clean(run)
        stands, _bare = _stands(ground)
        targets = _targets(ground, stands)
        if not targets:
            run.leave(ground.job, "nobody can see which file holds the evidence")
            continue
        answers = {_plain(row["answer"], up).strip() for row in controls}
        rows, fault = [], None
        for row in controls:
            item, answer = (_plain(row[key], up).strip() for key in ("item", "answer"))
            done = ground.result(command, _Input({**stands, targets[0]: (item + "\n").encode("utf-8", errors="surrogateescape")}))
            rows.append(done)
            if done is None:
                break
            said = {word for word in answers if re.search(rf"(?<!\w){re.escape(word)}(?!\w)", done["output"])}
            if answer not in said and said and not done["refusal"]:
                fault = f"for the control {_shown(item)} it gives {_shown(done['output'])}, and the right answer is `{answer}`"
                break
            if answer not in said:
                run.notes.append(f"{at}.recompute: for the control {_shown(item)} it gives no answer of `controls`: {_shown(done['refusal'] or done['output'] or done['errors'])}")
        left += _ends(ground, rows, fault)
    return left
