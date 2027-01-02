#!/usr/bin/env python3
"""Run each check on small variants of a correct sample, and refuse one that line ends, a place or the state of git fools. Show the weak copies that it accepts.

* `variants(check, *, spec, copies, config=None, notes=None)`: the findings of one typed check, with the id `fooled`, and an empty list when no variant fools it.
  `restore_copies` brings the copies back.
* `weaken(check, *, spec, copies, config=None, notes=None)`: the evidence of one typed check, and no finding. `weak` holds one entry per weak copy that still passes,
  with `copy` and `change`, the changed text. `no_copy` says why nobody can make one. An empty dict: the check fails on every copy, or nobody can run it.
* `_weak(run)`: the state `weak`. It keeps this evidence in the run record, also for a check that holds in the state `received`, and refuses nothing. A `method` gets a
  row without a run.
* `_variants(run)`: the state `variants` of `check_runs.py`. `run` is the `_Session` of `run_jobs.py`. It also runs the command of a number fact on files without a
  text, when `on_drift` or an `expect` speaks of 0, and gives `wrong-output` when the command prints no 0 there.
* `_Try` and `_go(rows)`: one check with its correct input, and the runs of many generators that yield an `_Input` and get its result. Runs on the same input share one copy.

The correct input is the planned tree of the task, or the tree of today for an invariant that nobody ran there.

| Variant | Which checks | Refused when |
|---|---|---|
| the line ends | a search with an anchor, over text | the result differs between LF and CRLF |
| another part | `proves`, `section` or the one heading that `holds` gives the criterion names a part, and the check needs the text below it | it still passes when this text stands below another heading |
| the state of git | `git diff` or `git status` whose output no filter reads, and no check of the orchestrator | an edit in its scope that is uncommitted, untracked or committed leaves the output as it was |
| the same bytes | `cmp`, `diff` or a hash beside a file that git prints | an unchanged file with CRLF line ends counts as changed |
| an empty list | `grep -f`, `xargs` and their kin | it passes on its bad input when the list is empty |
| a line break | an absence of a phrase of several words, where the files break their prose | it passes on its bad input when a line break stands inside the phrase |
| removed lines | a search for removed lines in `git diff` that expects none | it sees a removed line of plain words, and no bullet, rule, blank line or heading |

A weak copy changes the text that the check asks for: the part that the plan names, else the lines that its pattern hits with the text below such a heading, else the
whole file. `empty-part` lacks the text below a heading, `other-number` has another number, `other-verdict` has FAIL in place of PASS, and `missing-member` lacks the last
entry of a list. An absence check gets none, because less text never makes it fail.

What nobody can see here: a check whose files nobody knows, and one whose bad input nobody can make.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import os
import posixpath
import re
import shlex
from pathlib import Path

from run_commands import _is_native, _number, _shown
from run_copies import CopyError, _put, git
from run_jobs import _is_work, _Job, _lists_of
from run_proofs import (
    _Ground,
    _Input,
    _inputs,
    _planned_input,
    _searched,
    _stands,
    _targets,
    _told,
    _typed,
    _Unmade,
    _wants_nothing,
)
from run_records import PASSES_PIPE, read_files

ANCHOR_RE = re.compile(r"\$|\\[rnsSZ]|(?<!\S)-\w*x")
SEARCHER_RE = re.compile(r"(?<![\w./-])(?:Grep|e?grep|rg|awk|gawk|sed|perl)(?![\w-])")
COMPARER_RE = re.compile(r"(?<![\w.-])(?:cmp|diff|comm|(?:sha\d*|md5|b2)sum)(?![\w.-])")
GIT_BYTES_RE = re.compile(r"(?<![\w.-])git\s(?:[^|;&\n]*\s)?(?:show|cat-file|hash-object|archive)(?![\w-])")
PHRASE_RE = re.compile(r"(?:\\b)?(\w[\w',-]*(?: \w[\w',-]*)+)[.:]?(?:\\b)?")
COMMIT = "git -c core.hooksPath=/dev/null -c commit.gpgsign=false commit --quiet --no-verify -m variant -- "
WEAK = ("empty-part", "other-number", "other-verdict", "missing-member")
NUMBER_RE = re.compile(r"(?<![\w.,:/#-])(?!\d+[.)]\s)\d+(?![\w:/-]|[.,]\d)")  # no part of a date, a path, a version or an id
VERDICT_RE = re.compile(r"\bPASS(ED)?\b")
BY_HAND = "a person reads what its `method` names, so no command runs on a copy"
REMOVED = {"line of plain words": "plain words", "bullet": "- plan bullet", "rule": "---", "blank line": "", "heading": "# Plan heading"}


# ---- one check, and the runs of many

class _Try:
    """One check with its correct input. The questions about the files come before the first run."""

    def __init__(self, ground, good):
        self.ground, self.job, self.good, self.nothing = ground, ground.job, good, _wants_nothing(ground.job.expect)
        self.stands = _stands(ground)[0] if not _is_work(ground.job) else {}
        names = read_files(self.job.text, copies=ground.copies, folder=self.job.folder, shell=self.job.shell)
        self.reader, self.files = names is not None, [key for key in _targets(ground, self.stands) if self.data(key) is not None]
        self.base = str(self.job.record.get("output") or "") if self.job.record else None
        self.bad = None

    def data(self, key):
        """The bytes of a file on the correct input, or None."""
        return self.good.files[key] if key in self.good.files else self.ground.bytes(key)

    def with_files(self, files, told, command=None):
        return _Input({**self.good.files, **files}, command, told)

    def passes(self, row):
        return not row["refusal"] and not self.ground.unmet(row, self.base)

    def look_for_bad(self):
        """Each bad input of the check. It needs the copies as they were made."""
        if self.bad is None:
            try:
                self.bad = [given for given in _inputs(self.ground, self.stands or _stands(self.ground)[0]) if not given.command]
            except (_Unmade, CopyError):
                self.bad = []  # the state `proof` says so
        return self.bad

    def failing(self, wanted=lambda _given: True):
        """The first bad input on which the check fails, or None."""
        for given in [one for one in self.look_for_bad() if wanted(one)]:
            row = yield given
            if not row["refusal"] and not self.passes(row):
                return given
        return None


def _go(rows):
    """Run the generators of `rows`, [(a `_Try`, its generator)]. Returns ([(the `_Try`, what its generator returns)], the `_Try`s whose time was over)."""
    waiting, done, late, state = [], [], [], None

    def step(one, work, row=None):
        try:
            waiting.append((one, work, work.send(row)))
        except StopIteration as end:
            done.append((one, end.value))
        except (CopyError, OSError, ValueError, TypeError) as exc:
            one.ground.notes.append(f"{one.job.field}: nobody tried a variant of this check: {exc}")
    for one, work in rows:
        step(one, work)
    while waiting:
        first = waiting[0]
        same = [row for row in waiting if row[2].digest() == first[2].digest() and row[0].job.chain == first[0].job.chain and row[0].job.folder == first[0].job.folder]
        waiting = [row for row in waiting if not any(row is one for one in same)]
        state = None if state is None or state[1] != first[0].job.chain else state
        for one, work, given in same:
            one.ground.state = state[0] if state else None
            try:
                row = one.ground.result(getattr(given, "text", one.job.text), given, reader=one.reader)
            except (CopyError, _Unmade) as exc:
                one.ground.notes.append(f"{one.job.field}: nobody tried a variant of this check: {exc}")
                state = None
                continue
            state = (one.ground.state, one.job.chain) if one.ground.state else None
            if row is None:
                late += [one] if one not in late else []
            else:
                step(one, work, row)
    return done, late


# ---- the line ends, and the bytes

def _ends(data, sign):
    return data.replace(b"\r\n", b"\n").replace(b"\n", sign)


def _converted(one, keys, sign):
    """{path: its bytes} for each text that gets other line ends."""
    held = {key: data for key in keys if (data := one.data(key)) and b"\0" not in data}
    return {key: new for key, data in held.items() if (new := _ends(data, sign)) != data}


def _asks_for_ends(one):
    return bool(SEARCHER_RE.search(one.job.text) and ANCHOR_RE.search(one.job.text))


def _line_ends(one, keys):
    forms = {"CRLF": b"\r\n", "LF": b"\n"}
    inputs = [(name, one.with_files(files, f"{name} line ends")) for name, sign in forms.items() if (files := _converted(one, keys, sign))]
    patterns = ", ".join(f"`{pattern}`" for _program, pattern, _flags in _searched(one.job) if ANCHOR_RE.search(pattern)) or "its pattern"
    repair = f"The sign in front of the line end is part of the line there. Correct {patterns}, as in `words\\r?$` for the Grep tool or `words[[:space:]]*$` for a shell"
    one.look_for_bad()
    for name, given in inputs:
        row = yield given
        if not row["refusal"] and not one.passes(row):
            return f"it holds on the correct text, and no longer with {name} line ends: it printed {_shown(row['output'])}. {repair}"
    if not one.nothing:
        return None
    bad = yield from one.failing()
    for name, sign in forms.items() if bad else ():
        files = {key: new for key in {*one.files, *bad.files} if (data := bad.files.get(key, one.data(key))) and b"\0" not in data and (new := _ends(data, sign)) != data}
        row = (yield _Input({**bad.files, **files}, None, f"{bad.told}, with {name} line ends")) if files else None
        if row and one.passes(row):
            return f"it fails on its bad input, and passes there with {name} line ends. {repair}"
    return None


def _same_bytes(one, keys):
    files = _converted(one, keys, b"\r\n")
    if files:
        row = yield one.with_files(files, "an unchanged copy with CRLF line ends", "git config core.autocrlf true")
        if not row["refusal"] and not one.passes(row):
            return (f"it reports a difference on an unchanged copy whose files have CRLF line ends, as git writes them on Windows. The first difference: "
                    f"{_shown(row['output'] or row['errors'] or 'exit ' + str(row['exit']))}. Compare `git hash-object <path>` with the id of the blob, or leave the line ends out")
    return None


# ---- another part

def _parts_of(one):
    """(the path, the heading) of the part that the plan names for the result of a check, or None."""
    from plan_fields import _plain
    from plan_moving_rules import Write, _touches
    from run_jobs import _looked
    from scaffold_plan import _criterion_id, _file_key, _is_text, _rows, _spec_strings
    job, up, root = one.job, one.job.up, one.ground.copies.root
    found = []
    for text in _spec_strings(job.row.get("proves")):
        path, _space, part = _plain(text, up).strip().partition(" ")
        found.append((_file_key(path, up), part.strip()))
    criterion = next((row for row in _rows(up["task"], "criteria") if any(check is job.row for check in _rows(row, "checks"))), None)
    for out in _rows(up["task"], "outputs") if criterion else ():
        if not _is_text(out.get("path")):
            continue
        key = _file_key(_plain(out["path"], up), up)
        if any(_touches(look, Write("", key, "edit"), root) for look in _looked(job)):
            own = [part for part in _rows(out, "holds") if part.get("criterion") == _criterion_id(criterion, up["task"]) and _is_text(part.get("name"))]
            named = [part["name"] for part in own] if len(own) == 1 else []
            found += [(key, _plain(name, up).strip()) for name in [out.get("section"), *named] if _is_text(name)]
    return next(((key, part) for key, part in found if re.match(r"#{1,6}\s+\S", part) and "\n" not in part), None)


def _another_part(one):
    from run_trees import _section
    named = _parts_of(one) if not one.nothing else None
    data = one.data(named[0]) if named else None
    found = _section(data.decode("utf-8", errors="surrogateescape").replace("\r\n", "\n"), named[1]) if data else None
    title, _line, body = found[1].partition("\n") if found else ("", "", "")
    if not body.strip():
        return None
    sign = b"\r\n" if b"\r\n" in data else b"\n"

    def text(lines):
        return {named[0]: _ends("\n".join(lines).encode("utf-8", errors="surrogateescape"), sign)}
    level = min(2, len(named[1]) - len(named[1].lstrip("#")))
    row = yield one.with_files(text([*found[0], title, "", *found[2]]), f"{named[0]} without the text below `{named[1]}`")
    if row["refusal"] or one.passes(row):
        return None  # it does not ask for this text
    row = yield one.with_files(text([*found[0], title, "", *found[2], "", f"{'#' * level} Another place", "", body.strip("\n"), ""]), "the text in another part")
    if one.passes(row):
        return (f"it needs the text below `{named[1]}` of {named[0]}, and it passes too when this text stands in another part of the file. Cut out the part first, as in "
                f"`sed -n '/^{named[1]}/,/^{'#' * level} /p' {named[0]} | grep ...`")
    return None


# ---- the state of git

def _git_scope(one):
    """(the verbs of git in a command, the paths behind `--`, the other programs), or None when nobody knows its scope."""
    from lint_gate_notes import shell_stages
    if _is_native(one.job.text) or one.job.shell != "bash":
        return None
    stages, verbs, specs, others = shell_stages(one.job.text), [], [], []
    for stage in stages[0] if stages else ():
        words = shlex.split(stage.strip().strip("(){} "))
        words = words[1:] if words[:1] == ["!"] else words
        if words[:1] != ["git"]:
            others += words[:1]
            continue
        while words[1:2] and words[1].startswith("-"):
            if words[1] == "-C":
                return None
            del words[1:3 if words[1] == "-c" else 2]
        verbs.append(words[1:])
        specs = specs or (words[words.index("--") + 1:] if "--" in words else [])
    return verbs, specs or ["."], others


def _tracked(one, specs):
    """The paths of texts in the scope that git tracks, 20 at most. Those that the task leaves alone come first."""
    copies, job = one.ground.copies, one.job
    place = copies.place(Path(copies.root, job.folder or "."))
    listed = git(place, "ls-files", "-z", "--", *specs, fails=False) if place and place.is_dir() else None
    names = [posixpath.normpath(posixpath.join(job.folder or ".", os.fsdecode(name))) for name in (listed or b"").split(b"\0") if name]
    return [name for name in sorted(names, key=lambda name: (name in one.good.files, not name.endswith(".md"), name))[:20] if (data := one.data(name)) is not None and b"\0" not in data]


def _clean_ones(one, names):
    """Those of these paths that read on the correct input as the last commit holds them."""
    copies = one.ground.copies
    place = copies.place(Path(copies.root, one.job.folder or "."))
    top = max((copy for copy in copies.values() if place.is_relative_to(copy)), key=lambda copy: len(copy.parts))
    told = git(top, "diff", "--name-only", "-z", "HEAD", fails=False)
    changed = {os.path.normcase(top / os.fsdecode(name)) for name in (told or b"").split(b"\0") if name}
    return [] if told is None else [name for name in names if name not in one.good.files and os.path.normcase(copies.place(Path(copies.root, name))) not in changed]


def _path_of(one, key):
    """A path from the project root as the command of a check types it."""
    return shlex.quote(posixpath.relpath(key, one.job.folder or "."))


def _git_state(one):
    scope = _git_scope(one) if re.search(r"(?<![\w.-])git(?![\w-])", one.job.text) and one.job.row.get("owner") != "orchestrator" else None
    if not scope or set(scope[2]) - PASSES_PIPE - {"cat"} or not any(words[:1] in (["diff"], ["status"]) for words in scope[0]):
        return None
    words = [word for verb in scope[0] for word in verb]
    if any(re.match(r"--(?:cached|staged|no-index|check|diff-filter)|-[SG]", word) or ".." in word.replace("../", "") for word in words):
        return None  # it asks for another thing than each change
    copies, names = one.ground.copies, _tracked(one, scope[1])
    if not names:
        return None
    first, clean = names[0], _clean_ones(one, names)
    new = posixpath.join(posixpath.dirname(first), f"plan-new-file{posixpath.splitext(first)[1]}")
    _put(copies, {new: b"one more line\n"}, one.job.field)
    place = copies.place(Path(copies.root, one.job.folder or "."))
    is_inside = bool(git(place, "ls-files", "-z", "--others", "--exclude-standard", "--", *scope[1], f":(exclude){_path_of(one, first).strip(chr(39))}", fails=False))
    _put(copies, {new: None}, one.job.field)
    before = yield one.good
    inputs = {f"a new file {new} that git does not track": one.with_files({new: b"one more line\n"}, "a new file")} if is_inside else {}
    # An edit of a file that the command names already prints the same line, so it shows nothing.
    if key := next((name for name in clean if not re.search(rf"(?<![\w.-]){re.escape(posixpath.basename(name))}(?![\w-])", before["output"])), None):
        data = one.data(key)
        edited = {key: data + (b"" if data.endswith(b"\n") or not data else b"\n") + b"one more line\n"}
        inputs = {f"an edit of {key} that is not committed": one.with_files(edited, "an edit"), **inputs,
                  f"an edit of {key} that is committed": one.with_files(edited, "a committed edit", COMMIT + _path_of(one, key))}
    missed = []
    for told, given in inputs.items():
        row = yield given
        if not row["refusal"] and not before["refusal"] and all(row[key] == before[key] for key in ("output", "exit")):
            missed.append(told)
    if not missed:
        return None
    return (f"it does not see {', and not '.join(missed)}: it prints what it printed before. These two together see each change: "
            f"`git status --porcelain --untracked-files=all -- <paths>; git diff --name-only {{base}} -- <paths>`")


def _removed_lines(one):
    """A search for removed lines has to see each kind of line, when it sees a line of plain words."""
    text = one.job.text
    scope = _git_scope(one) if one.nothing and re.search(r"\bgit\b[^|;&\n]*\bdiff\b[^|;&]*\|", text) and re.search(r"\^(?:\[-\]|\\?-)", text) else None
    first = next(iter(_tracked(one, scope[1])), None) if scope else None
    if first is None:
        return None
    sign = b"\r\n" if b"\r\n" in one.data(first) else b"\n"

    def sample(without=None):
        lines = [line for k, (name, line) in enumerate(REMOVED.items()) for line in (f"plan line {k}", *([] if name == without else [line]))]
        return one.data(first).rstrip(b"\r\n") + sign + sign.join(line.encode() for line in [*lines, "plan line 5", ""])
    kept, path = f"{first}.plan-next", _path_of(one, first)

    def given(without=None):
        made = one.with_files({first: sample(), kept: sample(without)}, "removed lines", f"{COMMIT}{path} && mv {shlex.quote(shlex.split(path)[0] + '.plan-next')} {path}")
        made.text = re.sub(r"(?<![0-9a-f])[0-9a-f]{40}(?![0-9a-f])", "HEAD", text)  # the sample has to stand in the base
        return made
    row = yield given()
    if not one.passes(row):
        return None
    missed = []
    for name in REMOVED:
        row = yield given(name)
        if row["refusal"] or (not missed and name == "line of plain words" and one.passes(row)):
            return None  # it asks for other lines
        missed += [name] if one.passes(row) else []
    return (f"it sees a removed line of plain words, and not a removed {', a removed '.join(missed)}. A removed `- item` reads `-- item` in a diff, and a removed blank line is `-` alone. "
            "Take each line behind `^-`, and leave out the line with the file name by `^--- a/`") if missed else None


# ---- an empty list, and a line break

def _empty_list(one):
    lists = _lists_of(one.job)
    bad = (yield from one.failing(lambda given: all(given.files.get(key, one.data(key)) == one.data(key) for key in lists))) if lists else None
    for key in lists if bad else ():
        for data in (b"", b"\n"):  # the second one is a list with one blank line
            row = yield _Input({**bad.files, key: data}, None, f"{bad.told}, with the empty list {key}")
            if one.passes(row):
                return (f"it turns into a pass on its bad input when {key} is an empty list{' with one blank line' if data else ''}. "
                        f"Ask for the list first, as in `grep -q . {key} && ...`")
    return None


def _breaks_prose(data):
    """A paragraph of a text goes on in a second line."""
    from markdown_parser import fenced_lines
    lines = data.decode("utf-8", errors="replace").replace("\r\n", "\n").split("\n")
    fenced = fenced_lines(lines)
    plain = [k not in fenced and re.match(r"\w", line) is not None for k, line in enumerate(lines)]
    return any(plain[k] and plain[k + 1] and len(lines[k]) > 40 and lines[k].count(" ") > 4 for k in range(len(lines) - 1))


def _line_break(one):
    phrases = [found[1] for _program, pattern, _flags in _searched(one.job) if (found := PHRASE_RE.fullmatch(pattern))] if one.nothing else []
    if not phrases or not any(key.lower().endswith((".md", ".markdown", ".txt", ".rst")) and _breaks_prose(one.data(key) or b"") for key in one.files):
        return None
    bad = yield from one.failing(lambda given: any(phrase.encode() in (data or b"") for phrase in phrases for data in given.files.values()))
    for phrase in phrases if bad else ():
        words = phrase.encode()
        files = {key: data.replace(words, words.replace(b" ", b"\n", 1)) for key, data in bad.files.items() if data and words in data}
        row = (yield _Input({**bad.files, **files}, None, f"{bad.told}, with a line break")) if files else None
        if row and one.passes(row):
            return (f"it does not find its phrase with a line break inside `{phrase}`, and the prose that it searches has such breaks. Search over the line ends, as in "
                    f"`grep -rzlE '{phrase.replace(' ', '[[:space:]]+')}' <paths>`, or with `multiline=true` of the Grep tool")
    return None


# ---- the findings, and the state `variants`

def _works(tries):
    """[(a `_Try`, one of its variants)]."""
    from scaffold_plan import path_kind
    searches = [one for one in tries if _asks_for_ends(one)]
    bytes_of = [one for one in tries if COMPARER_RE.search(one.job.text) and GIT_BYTES_RE.search(one.job.text)]
    found = []
    for group, work in ((searches, _line_ends), (bytes_of, _same_bytes)):  # one laid copy serves them all
        keys = sorted({key for one in group for key in one.files if path_kind(key) != "media"})
        found += [(one, work(one, keys)) for one in group]
    return [*found, *((one, work(one)) for one in tries for work in (_another_part, _git_state, _empty_list, _line_break, _removed_lines))]


def variants(check, *, spec, copies, config=None, notes=None):
    ground = _typed(check, spec, copies, config, notes)
    one = _try_alone(ground)
    return _told(ground, [("fooled", told) for _one, told in _go(_works([one]))[0] if told][:1]) if one else []


def _try_alone(ground, held=True):
    """The `_Try` of a check outside a session. None: with `held` it does not hold on its correct input, or this input cannot be made."""
    if ground is None:
        return None
    ground.clean()
    try:
        given = _planned_input(ground) if _is_work(ground.job) else _Input()
        one = _Try(ground, given) if given else None
        passes = one is not None and (not held or one.passes(ground.result(ground.job.text, given, reader=one.reader)))
    except (CopyError, _Unmade) as exc:
        ground.notes.append(f"{ground.job.field}: nobody tried a variant of this check: {exc}")
        return None
    ground.clean()
    return one if passes else None


def _tries(run, state, waits=lambda _job: False):
    """[the `_Try`s of a task] for each task, with the checks that nobody refused and that hold on a correct input, or that wait and meet `waits`. The copies are clean."""
    from run_trees import WAITS, _Tree
    for where, up in run.tasks:
        jobs = [job for job in run.jobs if job.kind == "check" and job.up["task"] is up["task"] and job.text is not None and (job.received is not None or (job.record and not job.waits))
                and not any(row["field"].startswith(f"{job.at}.") for row in run.findings)]
        planned, found = None, []
        for job in jobs:
            ground = _Ground(job, run.copies, spec=run.spec, config=run.config, notes=run.notes, run=run)
            try:
                if job.received is not None:
                    good = _Input(job.received)
                elif job.states.get("after") == "passed" or (job.states.get("after") == WAITS and waits(job)) or (_is_work(job) and "after" not in job.states):
                    planned = planned or _Input(_Tree(where, up, run.copies, []).changes())
                    good = planned
                elif not _is_work(job) and job.states.get("today") == "passed":
                    good = _Input()
                else:
                    continue
                if not found:
                    ground.clean()
                found.append(_Try(ground, good))
            except CopyError as exc:
                run.notes.append(f"{job.field}: nobody tried a variant of this check: {exc}")
                continue
            job.states[state] = "passed"
        if found:
            yield found


def _report(run, state, check, done, late):
    """Give one finding per check, and one for the commands that the time of the call left out."""
    told = {}
    for one, message in done:
        if message:
            told.setdefault(id(one.job), (one.job, []))[1].append(message)
    for job, messages in [told[id(job)] for job in run.jobs if id(job) in told]:
        job.states[state] = f"failed: {messages[0]}"
        run.refuse(job, check, ". Further, ".join(messages))
    for one in late:
        one.job.states[state] = "not finished"
    if late:
        run.not_finished([one.job for one in late], f"{len(late)} checks ran on their {state}")


def _variants(run):
    if run.late:
        return
    done, late = [], []
    for tries in _tries(run, "variants"):
        more = _go(_works(tries))
        done, late = [*done, *more[0]], [*late, *more[1]]
    _report(run, "variants", "fooled", done, late)
    _facts_at_zero(run)


# ---- the weak copies

def _asked(one, key, lines):
    """(the numbers of the lines that a check asks for in a file, {the number of a heading: the line behind its section})."""
    from markdown_parser import fenced_lines
    from plan_change_rules import HEADING_FILES, _headings
    from plan_search_words import _python_re
    titles = _headings(lines, fenced_lines(lines)) if posixpath.splitext(key)[1].lower() in HEADING_FILES else []
    ends = {k: next((n for n, other, _words in titles if n > k and other <= level), len(lines)) for k, level, _words in titles}
    named = _parts_of(one)
    if named and named[0] == key and (k := next((k for k in ends if lines[k].strip() == named[1]), None)) is not None:
        return list(range(k, ends[k])), ends
    forms = []
    for program, pattern, flags in _searched(one.job):
        try:
            forms.append(re.compile(_python_re(pattern, flags, "rg" if program in ("Grep", "rg") else "grep"), re.IGNORECASE if "i" in flags else 0))
        except (re.error, OverflowError):
            return list(range(len(lines))), ends
    if not forms:
        return list(range(len(lines))), ends
    hits = {k for k, line in enumerate(lines) if any(form.search(line) for form in forms)}
    return sorted(hits.union(*(range(k, ends[k]) for k in hits if k in ends))), ends


def _members(one, lines, asked):
    """The lines of a list among the asked ones: those that hold an item of the criterion, else the entries and the rows of a table."""
    from run_rows import _items, _tables
    items = _items(one)
    rows = {k for _head, first, stop in _tables(lines) for k in range(first, stop)}
    found = [k for k in asked if items and any(item in lines[k] for item in items)]
    return found if len(found) > 1 else [k for k in asked if k in rows or re.match(r"\s*(?:[-*+]|\d+[.)])\s+\S", lines[k])]


def _weak_copies(one):
    """{the name of a weak copy: (what it changes, the path, its lines)}, from the first file that allows it. The files of the task come first."""
    found = {}
    for key in sorted(one.files, key=lambda key: (key not in one.good.files, key)):
        data = one.data(key)
        if not data or b"\0" in data or len(found) == 4:
            continue
        lines = data.decode("utf-8", errors="surrogateescape").replace("\r\n", "\n").split("\n")
        asked, ends = _asked(one, key, lines)
        plain = [k for k in asked if k not in ends]

        def give(name, told, new, key=key):
            found.setdefault(name, (f"{key}{told}", key, new))
        heads = [max((k for k in ends if k <= line < ends[k]), default=None) for line in asked[:1]]
        for k in [k for k in heads if k is not None and "".join(lines[k + 1:ends[k]]).strip()]:
            give("empty-part", f" without the text below `{lines[k].strip()}`: {_shown(chr(10).join(lines[k + 1:ends[k]]).strip())}", [*lines[:k + 1], "", *lines[ends[k]:]])
        for name, form, change, rows in (("other-number", NUMBER_RE, lambda hit: str(int(hit[0]) + 1), plain), ("other-verdict", VERDICT_RE, lambda hit: f"FAIL{'ED' if hit[1] else ''}", asked)):
            for k, hit in [(k, hit) for k in rows if (hit := form.search(lines[k]))][:1]:
                new = f"{lines[k][:hit.start()]}{change(hit)}{lines[k][hit.end():]}"
                give(name, f" with `{new.strip()}` in place of `{lines[k].strip()}`", [*lines[:k], new, *lines[k + 1:]])
        members = _members(one, lines, asked)
        if len(members) > 1:
            give("missing-member", f" without `{lines[members[-1]].strip()}`", [*lines[:members[-1]], *lines[members[-1] + 1:]])
    return found


def _weakened(one):
    """The evidence of one check. The weak copies of two checks that read the same part are one input."""
    if one.nothing:
        return {"no_copy": "it asks for an absence, and a copy with less text or another text cannot make it fail"}
    if not one.files:
        return {"no_copy": "nobody knows a file that it reads"}
    copies, weak = _weak_copies(one), []
    for name in sorted(copies, key=WEAK.index):
        change, key, lines = copies[name]
        sign = b"\r\n" if b"\r\n" in one.data(key) else b"\n"
        row = yield one.with_files({key: _ends("\n".join(lines).encode("utf-8", errors="surrogateescape"), sign)}, f"the weak copy {name}")
        weak += [{"copy": name, "change": change}] if one.passes(row) else []
    if not copies:
        return {"no_copy": "the text that it asks for holds no heading with a text, no number, no verdict and no list"}
    return {"weak": weak} if weak else {}


def weaken(check, *, spec, copies, config=None, notes=None):
    from scaffold_plan import _is_text
    if not _is_text(check.get("command")) and _is_text(check.get("method")):
        return {"no_copy": BY_HAND}
    one = _try_alone(_typed(check, spec, copies, config, notes))
    return next((found for _one, found in _go([(one, _weakened(one))])[0]), {}) if one else {}


def _weak(run):
    from plan_checks import short
    from scaffold_plan import _is_text, _located
    if run.late:
        return
    late = []
    for tries in _tries(run, "weak"):
        done, left = _go([(one, _weakened(one)) for one in tries])
        for one, found in done:
            one.job.evidence.update(found)
        late += left
    _report(run, "weak", "", [], late)
    for where, up in run.tasks:
        for criterion_at, criterion in _located(up["task"], "criteria", short(where)):
            for spot, check in _located(criterion, "checks", criterion_at):
                if _is_text(check.get("method")) and not _is_text(check.get("command")):
                    job = _Job("method", f"{spot}.method", check, up, check["method"], name=check.get("id"), criterion=criterion)
                    job.reason, job.evidence = BY_HAND, {"no_copy": BY_HAND}
                    run.jobs.append(job)


def _facts_at_zero(run):
    """The command of a number fact prints 0 on files without a text, when somebody asks for 0."""
    for job in [job for job in run.jobs if job.kind == "fact" and job.text and job.record and not job.record.get("refusal")]:
        if not _number(str(job.record.get("output") or "")):
            continue  # it printed 0 today, or no number
        cites = f"{{fact:{job.name}}}"
        asked = [text for other in run.jobs if other.kind in ("check", "run") and (other.text == job.text or cites in f"{other.command} {other.expect}") for text in other.expect]
        if not any(re.fullmatch(r"\s*(?:=|<=) 0\s*", text) for text in asked) and not re.search(r"(?<![\w.,-])0(?![\w.,])", str(job.row.get("on_drift") or "")):
            continue
        ground, row = _Ground(job, run.copies, spec=run.spec, config=run.config, notes=run.notes, run=run), None
        names = read_files(job.text, copies=run.copies, folder=job.folder, shell=job.shell) if ground.clean() is None else None
        try:
            files = {name: b"" for name in names or () if ground.bytes(name) is not None}
            row = ground.result(job.text, _Input(files), reader=True) if files else None
        except CopyError:
            pass
        printed = _number(row["output"]) if row and not row["refusal"] else None
        if row is None or row["refusal"] or printed:
            run.notes.append(f"{job.field}: nobody can make an input without a hit, so nobody saw this command print 0")
        elif printed is None:
            run.refuse(job, "wrong-output", f"without a hit it has to print 0, and it printed {_shown(row['output'])}. Count with `grep -c`, or end the line with `| wc -l`")
