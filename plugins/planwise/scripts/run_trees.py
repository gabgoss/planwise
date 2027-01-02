#!/usr/bin/env python3
"""Lay the tree that the fields of a task order over the copies, and run the checks of the task there.

* `planned_copy(task, *, spec, copies, config=None, notes=None)`: write the planned state of one task over what stands in the copies, and return the
  changed paths from the project root, sorted. `restore_copies` brings the copies back. Each path is checked before the first write. A path that
  leads out of the copies, into a `.git` folder or through a link is a `CopyError` that names the field, and nothing is written.
* `received_copy(task, *, spec, copies, config=None, notes=None)`: lay the planned state of each task that `edges` puts before this one over the copies, in the
  order of the plan, and return the changed paths. An absent file that only a run writes gets the text of `stand_in`. The caller brings the copies back.
* `_after(run)`: the state `after` of `check_runs.py`. It refuses with `wrong-after`. `run` is the `_Session` of `run_jobs.py`.
* `_received(run)`: the state `received`. It refuses with `wrong-received`.

What the fields order:

| Field | In the planned tree |
|---|---|
| `outputs[].action` | a created file, a moved one at its new place, and no deleted one. A file with `made_by` stays as it is |
| `changes[]` with `old` and `new` | `new` in place of each `old` in the files of `home`. The section of a heading goes, or moves to the other files of `home` |
| `changes[]` of the kind `add` | `new` behind `after`, or at the end |
| `holds[].name`, `keeps`, `passes_on` of a search | the text at the end of its file, unless the file or a longer text holds it |

What the state refuses: a check that fails there, with the hit and the field that orders it; a runner check that needs a commit or a stage; a check
whose result an earlier command of the After block changes; a hit of `search` that is left in an output and that `dismiss` does not name; a gate of
`repos` that the ordered text breaks; and a check that fails once the plan has closed its backlog items. A program that runs code which nobody has written gets
`waits for this task`. Of such a code only a typed case is compared: its `given` stands in the command, and its `result` is a number or `exit <n>`.

The state `received` runs each check that waits for an earlier task on the tree that the earlier tasks leave, and then behind the own work. It refuses a
`work` check that already holds there, an invariant that fails there, a check that lacks a file or a module that no task writes, an `old`, an `after` or a
`part` that an earlier task takes away, and an added text that an earlier task writes already. A check waits on when only a run decides its file. Where the
writer of a file may add lines, a missing line proves nothing.

What nobody can see here: text that the runner writes and that no field holds.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import copy
import hashlib
import json
import os
import re
from pathlib import Path
from types import SimpleNamespace

from run_commands import _is_native, _number, _shown, judge, may_run
from run_copies import CopyError, _free, _inside, _remove, git, listing, restore_copies
from run_copies import _put as _lay_files
from run_jobs import ABSENT, OF_THE_TREE, _is_scratch, _is_work, _looked, _maker
from run_programs import CUT, OVER, CallOver, run_one
from run_records import MOST_KEPT, from_root, real_texts, written_paths
from run_today import _may_stay, _output, _unmet, _wants_number

WAITS = "waits for this task"
RENAMES = ("rename", "change signature")
CUTS = ("remove", "move", "split", "merge", "shorten")
CARRIES = ("move", "split", "merge")
WHOLE = ("rename", "change text", "change setting", "remove")  # behind these kinds the text of a code file is complete
SLOT_RE = re.compile(r"[{}*?<>|\0\r\n]")
LINTERS = {"ruff", "flake8", "pylint", "mypy", "pyright", "black", "isort", "pycodestyle", "bandit", "eslint", "prettier", "tsc", "shellcheck", "py_compile", "compileall"}


def _holds(text, part):
    """A text holds a part: a heading as a line, and any other one between signs that are no letters."""
    part = part.strip()
    if re.match(r"#{1,6}\s", part) and "\n" not in part:
        return any(line.strip() == part for line in text.split("\n"))
    return re.search(rf"{_edge(part[:1], '<!')}{re.escape(part)}{_edge(part[-1:], '!')}", text) is not None


def _edge(sign, look):
    return rf"(?{look}\w)" if re.match(r"\w", sign) else ""


def _form_of(old):
    """`old` as a pattern. Any white space stands between its words."""
    words = r"\s+".join(map(re.escape, old.split()))
    return re.compile(_edge(old.strip()[:1], "<!") + words + _edge(old.strip()[-1:], "!"))


class _File:
    def __init__(self, place, code, data):
        self.place, self.code, self.was = place, code, data
        text = (data or b"").decode("utf-8", errors="surrogateescape")
        self.line_end = "\r\n" if "\r\n" in text else "\n"
        self.text, self.wants, self.partial, self.fixed = text.replace("\r\n", "\n"), [], False, data is not None and b"\0" in data
        self.loose = data is None  # the runner can write lines that no field holds

    def want(self, field, text, after=""):
        if text.strip():
            self.wants.append([field, text.strip("\n"), after])

    def settle(self):
        """Put each wanted text that the file lacks at its place."""
        wants = [row for row in self.wants if not _holds(self.text, row[1])]
        for k, row in enumerate(wants):
            longer = next((other for n, other in enumerate(wants) if n != k and _holds(other[1], row[1]) and (len(other[1]) > len(row[1]) or n < k)), None)
            if longer:
                longer[2] = longer[2] or row[2]
                row[1] = ""
        for field, text, after in wants:
            if text:
                self.partial, self.loose = True, self.loose or ".changes[" not in field
                self.text = _put(self.text, text, after)

    def data(self):
        return self.was if self.fixed else None if self.text is None else self.text.replace("\n", self.line_end).encode("utf-8", errors="surrogateescape")


def _line_of(lines, after):
    """The number of the line that an `after` names, or None."""
    sought = after.strip().strip("\"'`")
    return next((k for k, line in enumerate(lines) if (line.strip() == sought if sought.startswith("#") else sought in line)), None) if sought else None


def _put(text, part, after):
    lines = text.split("\n")
    at = _line_of(lines, after)
    if at is None:
        base = text.rstrip("\n")
        return (f"{base}\n\n" if base else "") + f"{part}\n"
    return "\n".join([*lines[:at + 1], "", part, *([""] if lines[at + 1:at + 2] not in ([], [""]) else []), *lines[at + 1:]])


def _section(text, old):
    """(the text without the section of a heading, this section), or None without the heading."""
    from markdown_parser import fenced_lines
    from plan_change_rules import HEADING_RE, _headings, _norm
    form, lines = HEADING_RE.fullmatch(old), text.split("\n")
    titles = _headings(lines, fenced_lines(lines)) if form else []
    start = next((k for k, level, words in titles if level == len(form[1]) and _norm(f"# {words}") == _norm(f"# {form[2]}")), None)
    if start is None:
        return None
    end = next((k for k, level, _words in titles if k > start and level <= len(form[1])), len(lines))
    return lines[:start], "\n".join(lines[start:end]).strip("\n"), lines[end:]


class _Tree:
    """The planned files of one task: `files` {path from the project root: a `_File`, or None for one that goes}, and `orders` [(field, text, path)].

    `under` is {path: bytes or None} of the earlier tasks. It stands in the copies already, and `write` lays it again behind `restore_copies`.
    """

    def __init__(self, where, up, copies, notes=None, under=None):
        from plan_checks import short
        from scaffold_plan import _is_text, _located
        self.up, self.task, self.copies, self.at = up, up["task"], copies, short(where)
        self.files, self.gone, self.folders, self.orders, self.unmade, self.done = {}, {}, {}, [], set(), {}
        self.notes, self.own, self.under = [] if notes is None else notes, {}, under or {}
        for spot, out in _located(self.task, "outputs", self.at):
            if _is_text(out.get("path")):
                self.own[id(out)] = self._output(spot, out)
        for spot, change in _located(self.task, "changes", self.at):
            self._change(spot, change)
        self._parts()
        for file in self.files.values():
            file.settle()

    def _text(self, row, key):
        from plan_fields import _plain
        from scaffold_plan import _is_text
        return _plain(row[key], self.up).strip("\n") if _is_text(row.get(key)) else ""

    # ---- the files

    def key(self, path):
        from plan_fields import _plain
        from scaffold_plan import _file_key
        return _file_key(_plain(path, self.up), self.up)

    def place(self, key, field):
        """The checked path in the copies for a path of a field."""
        return _free(self.copies, key, field, "nothing of the planned state is written")

    def _read(self, key, field, fresh=False):
        """The `_File` of a path, with the text of the copy unless it is `fresh`."""
        from scaffold_plan import path_kind
        if key not in self.files:
            place = self.place(key, field)
            try:
                data = place.read_bytes() if place.is_file() and not fresh else None
            except OSError as exc:
                raise CopyError(f"{field}: {key} cannot be read: {exc}") from exc
            self.files[key] = _File(place, path_kind(key) == "code", data)
        return self.files[key]

    def _output(self, spot, out):
        """Take over what an output does with its file, and return its paths."""
        from scaffold_plan import _has, _is_text, _split_paths
        field, action, key = f"{spot}.path", out.get("action"), self.key(out["path"])
        if SLOT_RE.search(key):
            self.notes.append(f"{field}: {out['path']!r} names no single file, so the planned tree lacks it")
            return []
        place = self.place(key, field)
        if _has(out, "made_by"):
            self.unmade.add(key)
            return []
        if action == "delete":
            self.gone[key] = place
            return []
        if out["path"].replace("\\", "/").endswith("/") or place.is_dir():
            self.folders[key] = place
            names = [Path(above, name) for above, _below, found in os.walk(place) for name in found]
            keys = [f"{key}/{name.relative_to(place).as_posix()}" for name in names]
            return [own for own in keys if not any(part.lower() == ".git" for part in own.split("/"))]
        if action == "move" and _is_text(out.get("moved_from")) and not SLOT_RE.search(old := self.key(out["moved_from"])):
            source = self._read(old, f"{spot}.moved_from")
            self.files[key] = _File(place, source.code, None)
            self.files[key].text, self.files[key].line_end = self.files.pop(old).text, source.line_end
            self.files[key].loose = source.loose
            self.gone[old] = source.place
        else:
            self._read(key, field, fresh=action == "create")
        parts = [part for path in _split_paths(out) if not SLOT_RE.search(part := self.key(path))]
        for part in parts:
            self._read(part, f"{spot}.split")
        return [key, *parts]

    # ---- the changes

    def _named_file(self, old, field):
        """(the path in front of `old`, or None, and the rest of `old`)."""
        from scaffold_plan import _is_path_word
        words = old.split(None, 1)
        first = words[0].strip("`\"'") if words else ""
        if not first or first.startswith("#") or SLOT_RE.search(first) or not _is_path_word(first):
            return None, old
        key = self.key(first)
        known = key in self.files or key in self.gone or key in self.unmade
        if not known:
            try:
                known = self.place(key, field).is_file()
            except CopyError:
                return None, old
        return (key, words[1].strip() if len(words) > 1 else "") if known else (None, old)

    def _change(self, at, change):
        from scaffold_plan import _home_outputs, _is_path_word
        kind, old, new = change.get("kind"), self._text(change, "old"), self._text(change, "new")
        homes = [key for out in _home_outputs(change, self.task, self.up) for key in self.own.get(id(out), ()) if not (key in self.files and self.files[key].fixed)]
        if kind in ("add", "copy"):  # a folder gets such a text in a new file, and not in each one that it holds
            homes = [key for key in homes if not any(key.startswith(f"{folder}/") for folder in self.folders)]
        if not isinstance(kind, str) or kind == "design" or not homes:
            return
        if new and not new.startswith("#") and "\n" not in new and " " not in new and _is_path_word(new.strip("`")) and self.key(new.strip("`")) in (*self.files, *self.folders):
            new = ""  # it names the new place, and not a text
        file, rest = self._named_file(old, f"{at}.old")
        carried, found = "", []
        if kind == "copy":
            if file:
                source = self.files[file] if file in self.files else self._source(file, at)
                part = _section(source, rest) if isinstance(source, str) else _section(source.text, rest)
                text = source if isinstance(source, str) else source.text
                carried = part[1] if part else "" if rest else text
        elif kind != "add" and old:
            old = rest if file else old
            for key in homes if old else ():
                one = self._read(key, f"{at}.home")
                part = _section(one.text, old) if kind in CUTS else None
                if part:
                    carried, left = part[1], []
                    if kind == "shorten":
                        title = part[1].split("\n")[0]
                        left = [*([title, ""] if not _holds(new, title) else []), *([new, ""] if new else [])]
                    one.text = "\n".join([*part[0], *left, *part[2]])
                else:
                    one.text, count = self._swap(one.text, old, new, kind)
                    if not count:
                        continue
                one.partial = one.partial or (one.code and kind not in WHOLE)
                found.append(key)
        others = [key for key in homes if key not in found]
        if carried and kind in (*CARRIES, "copy"):
            if new.startswith("#") and carried.startswith("#"):
                carried, new = "\n".join([new, *carried.split("\n")[1:]]), ""
            self._order(f"{at}.old", carried, others)
        takes = homes if kind in ("add", "copy") or not found else others if kind in CARRIES else [key for key in others if self.files[key].was is None]
        self._order(f"{at}.new", new, takes, self._text(change, "after"))
        if found:
            self.orders += [(f"{at}.new", new, key) for key in found if new]
            self.done[at] = (change, [text for text in (new, carried) if text])
        self._keeps(at, change, homes)

    def _source(self, key, at):
        place = self.place(key, f"{at}.old")
        return place.read_bytes().decode("utf-8", errors="replace").replace("\r\n", "\n") if place.is_file() else ""

    def _order(self, field, text, keys, after=""):
        for key in keys if text.strip() else ():
            self._read(key, field).want(field, text, after)
            self.orders.append((field, text, key))

    @staticmethod
    def _swap(text, old, new, kind):
        """(the text with `new` in place of each `old`, how many there were)."""
        for spelled in dict.fromkeys((old, old.strip("`"))):
            if not spelled.split():
                continue
            if kind != "remove":
                text, count = _form_of(spelled).subn(lambda _hit: new, text)
            else:
                marked, count = _form_of(spelled).subn("\0", text)
                lines = [(line, line.replace("\0", "")) for line in marked.split("\n")]
                text = "\n".join(left for line, left in lines if "\0" not in line or re.search(r"\w", left)) if count else text
            if count:
                return text, count
        return text, 0

    def _keeps(self, at, change, homes):
        from plan_change_rules import ARROW_RE
        from plan_fields import _plain
        from scaffold_plan import _outputs_named, _spec_strings
        for k, text in enumerate(_spec_strings(change.get("keeps"))):
            member, *place = ARROW_RE.split(_plain(text, self.up).strip(), maxsplit=1)
            named = [key for out in _outputs_named(place, self.task, self.up) for key in self.own.get(id(out), ())] if place and place[0].strip() != "stays" else []
            named = [key for key in named if key == self.key(place[0].strip())] or named[:1]
            keys = named or homes
            if member.strip() and not any(_holds("\n".join([self._read(key, f"{at}.keeps").text, *(row[1] for row in self.files[key].wants)]), member) for key in keys):
                self._order(f"{at}.keeps[{k}]", member, keys[:1])

    # ---- the parts and the samples

    def _parts(self):
        from plan_fields import _plain
        from plan_moving_rules import Write, _looks, _touches
        from scaffold_plan import _is_text, _located
        for spot, out in _located(self.task, "outputs", self.at):
            for part_at, part in _located(out, "holds", spot):
                if _is_text(part.get("name")):
                    self._order(f"{part_at}.name", _plain(part["name"], self.up), self.own.get(id(out), ()))
        for criterion_at, criterion in _located(self.task, "criteria", self.at):
            for spot, check in _located(criterion, "checks", criterion_at):
                sample = self._text(check, "passes_on")
                if not sample.strip() or not _is_text(check.get("command")):
                    continue
                looks = [look for look in _looks(check["command"], check, self.up) if look.search]
                keys = [key for key in self.files if any(_touches(look, Write("", key, "edit"), self.copies.root) for look in looks)]
                if keys and not any(_holds(self.files[key].text, sample) for key in keys):
                    self._order(f"{spot}.passes_on", sample, keys[:1])

    # ---- the tree

    def changes(self):
        """{path: its bytes, or None for one that goes} of what differs from the copies as they were read."""
        found = {key: None for key in self.gone if key not in self.files}
        return {**found, **{key: data for key, file in self.files.items() if (data := file.data()) != file.was}}

    def digest(self):
        rows = sorted((key, data if data is None else hashlib.sha256(data).hexdigest()) for key, data in self.changes().items())
        under = sorted((key, data if data is None else hashlib.sha256(data).hexdigest()) for key, data in self.under.items())
        return json.dumps([rows, sorted(self.folders), *([under] if under else [])])

    def write(self):
        """Write the files, each one to the path that `_inside` returns now."""
        scratch, rows = self.copies.scratch, self.changes()
        if self.under:
            _lay_files(self.copies, self.under, "the work of the earlier tasks")
        places = {key: self.gone[key] if key in self.gone and key not in self.files else self.files[key].place for key in rows}
        for place in (*places.values(), *self.folders.values()):
            _inside(place, scratch)
        for key, place in self.folders.items():
            self._make(key, _inside(place, scratch))
        for key, data in sorted(rows.items(), key=lambda row: row[1] is not None):  # what goes makes room first
            place = _inside(places[key], scratch)
            try:
                mode = os.stat(place).st_mode if place.is_file() else None
                if os.path.lexists(place) and not _remove(place, scratch):  # a second name of the file would get the bytes too
                    raise CopyError(f"{key} cannot be replaced in its copy")
                if data is not None:
                    self._make(key, place.parent)
                    _inside(place, scratch).write_bytes(data)
                    if mode is not None:
                        os.chmod(place, mode)
            except OSError as exc:
                raise CopyError(f"{key} cannot be written in its copy: {exc}") from exc
        return sorted(rows)

    def _make(self, key, folder):
        if folder not in self.copies.values():
            try:
                _inside(folder, self.copies.scratch).mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise CopyError(f"the folder of {key} cannot be made in its copy: {exc}") from exc


def planned_copy(task, *, spec, copies, config=None, notes=None):
    from plan_fields import _walk
    from scaffold_plan import _found_config
    config = (_found_config(copies.root) if config is None else config) or {}
    found = next(((where, up) for kind, where, up in _walk(spec, config, copies.root) if kind == "task" and up["task"] is task), None)
    if found is None:
        raise CopyError("the task stands in no session of version 2 of this plan, so nobody knows its planned state")
    return _Tree(*found, copies, notes).write()


# ---- the state `after`

def _after(run):
    if run.late:
        return
    trees = []
    for where, up in run.tasks:
        if not up.get("pending", True):
            continue
        try:
            trees.append(_Tree(where, up, run.copies, run.notes))
        except CopyError as exc:
            run.notes.append(f"nobody ran the checks of {_name(up)} on its planned tree: {exc}")
    left = []
    for tree in trees:
        block = _Block(run, tree)
        for work in (block.checks, block.searches, block.gates):
            work()
        left += block.left
    run.not_finished(left, f"{len(left)} commands ran on the planned tree")


def _name(up):
    from scaffold_plan import _numbered_id
    return _numbered_id(up, up["task"])


def _command(text, folder=""):
    """A command that the state adds in front of another one."""
    return SimpleNamespace(text=text, folder=folder, shell="bash", row={})


class _Block:
    """The checks, the searches and the gates of one task on its planned tree."""

    def __init__(self, run, tree, jobs=None, check="wrong-after", told=""):
        self.run, self.tree, self.left, self.laid, self.check, self.told = run, tree, [], None, check, told
        self.jobs = [job for job in run.jobs if job.kind == "check" and job.up["task"] is tree.task and job.text is not None and job.record and not job.waits] if jobs is None else jobs
        self.closing = self._closing()
        self.unwritten = any(file.code and file.partial for file in tree.files.values())
        self.partial = {key for key, file in tree.files.items() if file.partial} | tree.unmade

    # ---- one run

    def row(self, job, chain=(), closed=False):
        """The result of a command behind the commands of `chain`, from the run record or from a run now. None when the time is over."""
        run, chain = self.run, tuple(chain)
        rows = [run.tree if chain else run.state_of(job), self.tree.digest(), sorted(self.closing) if closed else [], [[one.text, one.folder, one.shell] for one in chain]]
        laid = hashlib.sha256(json.dumps(rows).encode("utf-8", errors="replace")).hexdigest()
        held = run.old.get((job.text, job.folder, job.shell, laid))
        if not held or "moved" not in held or (held["refusal"] and not held["refusal"].startswith(OF_THE_TREE)) or str(held["refusal"]).startswith(OVER):
            rest = () if self.laid == (chain, closed) else chain
            try:
                if any(job is late for late in self.left) or not run.covered(job, rest) or not self.lay(chain, closed) or not run.covered(job):
                    raise CallOver
                before, state = listing(run.copies), self._git_state()
                done = run_one(job.text, job.folder, job.shell, copies=run.copies, minutes=job.row.get("minutes"), long=run.long)
            except CallOver:
                self.left.append(job)
                self.laid = None
                return None
            held = {**done, **{key: real_texts(done[key], run.copies) for key in ("output", "errors", "refusal") if done[key]}, "command": job.text, "folder": job.folder,
                    "shell": job.shell, "tree": laid, "moved": bool(written_paths(run.copies, before)) or state != self._git_state()}
            self.laid = (chain, closed) if not held["moved"] else None
            run.old[job.text, job.folder, job.shell, laid] = held
        if max(len(str(held[key] or "").encode("utf-8", errors="replace")) for key in ("output", "errors")) <= MOST_KEPT and not any(held is one for one in job.planned):
            job.planned.append(held)
        return held

    def lay(self, chain, closed):
        """Lay the planned tree and run `chain` there. Returns False when the time of this call is over."""
        if self.laid == (chain, closed):
            return True
        run = self.run
        restore_copies(run.copies)
        run.laid, self.laid = (*run.laid, None), None  # the next state starts with the copies as they were made
        self.tree.write()
        if closed:
            self._close()
        for one in chain:
            if run.left() < run.took(one):
                return False
            run_one(one.text, one.folder, one.shell, copies=run.copies, minutes=one.row.get("minutes"), long=run.long)
        self.laid = chain, closed
        return True

    def _git_state(self):
        """What a commit or a stage changes in the copies."""
        found = []
        for own in self.run.copies.values():
            found += [git(own, *args, fails=False) for args in (("rev-parse", "HEAD"), ("ls-files", "--stage", "-z"), ("for-each-ref",))]
        return found

    # ---- the checks

    def checks(self):
        movers = []
        for job in self.jobs:
            told = self._check(job, movers)
            if told or any(job is one for one in self.left):
                job.states["after"] = told or "not finished"

    def _check(self, job, movers):
        run = self.run
        if any(row["field"] == job.field for row in run.findings):
            return None
        runs_code = self._runs_code(job)
        if runs_code and self.unwritten:
            return self._by_cases(job) or WAITS
        row = self.row(job, job.chain)
        if row is None:
            return None
        told = self._verdict(job, row, runs_code)
        earlier = list(movers)
        if row["moved"]:
            movers.append(job)
        if told == WAITS:
            return WAITS
        if earlier and not told:
            behind = self.row(job, (*job.chain, *earlier))
            if behind is not None and (behind["refusal"] or self._unmet(job, behind)):
                return self._fail(job, f"it holds on the planned tree, and no longer behind `{earlier[-1].text}` ({earlier[-1].field}), which stands in front of it in the After block and changes "
                                       f"what it reads: it then printed {_shown(behind['output'])}. Put this check first, or let the earlier command write elsewhere")
        if earlier and told:
            behind = self.row(job, (*job.chain, *earlier))
            if behind is not None and not behind["refusal"] and not self._unmet(job, behind):
                return self._fail(job, f"it holds only behind `{earlier[-1].text}` ({earlier[-1].field}) of the After block. {told}")
        if not told and self.closing and self._reads_closed(job):
            closed = self.row(job, job.chain, closed=True)
            if closed is not None and (closed["refusal"] or self._unmet(job, closed)):
                why = closed["refusal"] or self._unmet(job, closed)[0]
                return self._fail(job, f"it holds behind the work, and fails when the plan closes {', '.join(sorted(self.closing))}: {why}. Search both places of the item, or check it before the close")
        return self._fail(job, told) if told else "passed"

    def _unmet(self, job, row):
        shadow = copy.copy(job)
        shadow.record = row
        base = _output(job) if job.record and not job.record.get("refusal") else None
        unmet = _unmet(self.run, shadow, base)
        return [] if unmet and job.row.get("exempt") and _may_stay(self.run, shadow) else unmet

    def _verdict(self, job, row, runs_code):
        """Why the check fails on correct work, "" when it holds there, or `WAITS`."""
        run = self.run
        if row["refusal"]:
            return row["refusal"] if row["refusal"].startswith(CUT) else WAITS
        unmet = self._unmet(job, row)
        by_orchestrator = job.row.get("owner") == "orchestrator"
        if not unmet:
            return ""
        if re.search(r"(?<![\w.-])git(?![\w-])", job.text):
            stage, commit = ([_command(text, str(repo)) for repo in run.copies] for text in ("git add -A", "git add -A && git commit --quiet --no-verify -m planned"))
            for chain, needs in ((stage, "a staged file"), (commit, "a commit")):
                behind = self.row(job, (*job.chain, *chain))
                if behind is not None and not behind["refusal"] and not (left := self._unmet(job, behind)):
                    return "" if by_orchestrator else (f"it needs {needs}, and the runner makes none: {unmet[0]}. Read the working tree, or type `owner: orchestrator`")
            if by_orchestrator and behind is not None and not behind["refusal"]:
                unmet, row = left, behind
        searches = _is_native(job.text) or any(look.search for look in _looked(job))
        if self._reads(job, self.tree.unmade) or ((runs_code or not searches) and self.partial and (runs_code or self._reads(job, self.partial))):
            return WAITS
        if _wants_number(job) and row["output"].strip() and _number(row["output"]) is None:
            return unmet[0]
        return f"it fails behind the work that the fields order: {unmet[0]}{self._hit(job, row)}"

    def _reads(self, job, keys):
        from plan_moving_rules import Write, _touches
        return any(_touches(look, Write("", key, "new"), self.run.root) for look in _looked(job) for key in keys)

    def _runs_code(self, job):
        """A part of the command starts a program that does more than read text."""
        import scaffold_plan as sp
        from plan_measured_rules import READERS
        from plan_output_rules import _name_of, _parts, _words_of
        if _is_native(job.text):
            return False
        names = [_name_of(sp._listed(_words_of(part))) for part in _parts(job.text, job.up, {"folder": job.folder, "shell": job.shell})]
        return any(name and name not in READERS - LINTERS for name in names)

    def _by_cases(self, job):
        """Compare a typed case of the code that nobody has written with `expect`."""
        from scaffold_plan import _located
        for at, change in _located(self.tree.task, "changes", self.tree.at):
            for spot, case in _located(change, "cases", at):
                given, result = self.tree._text(case, "given").strip().strip("`"), self.tree._text(case, "result").strip().strip("`")
                if not given or not _holds(job.text, given):
                    continue
                code = re.fullmatch(r"exit (\d+)", result)
                number = None if code else _number(result)
                wanted = [text for text in job.expect if (code and re.match(r"\s*exit ", text)) or (number is not None and re.match(r"\s*(?:=|>=|<=) ", text))]
                done = {"output": "" if code else result, "errors": "", "exit": int(code[1]) if code else 0}
                if wanted and (unmet := judge(wanted, done, values=self.run.judged_values(job))):
                    return self._fail(job, f"the case `{given}` of {spot} returns `{result}`, and the check wants another result: {unmet[0]}")
        return None

    def _hit(self, job, row):
        """The first hit of an absence check, and the field that orders its text."""
        if not any(re.match(r"\s*(?:empty|= 0|<= \S+|not |exit 1)", text) for text in job.expect):
            return ""
        text = re.sub(r"\|\s*wc\s+-l\s*$", "", job.text).rstrip()
        text = re.sub(r"(?<!\S)-([A-Za-z]*)c([A-Za-z]*)(?!\S)", r"-\1n\2", text, count=1) if re.search(r"(?<![\w-])(?:grep|rg)\s", text) else text
        if text != job.text and not _is_native(job.text):
            shown = copy.copy(job)
            shown.text = text
            row = self.row(shown, job.chain) or row
        lines = [line.strip() for line in str(row["output"]).split("\n") if line.strip()]
        hits = [line for line in lines if not re.fullmatch(r"\d+", line)]
        if row["refusal"] or not hits:
            return ""
        orders = sorted(((field, text) for field, text, _key in self.tree.orders), key=lambda order: -len(order[1]))
        said = next(((hit, field) for hit in hits for field, text in orders if any(line.strip() in hit for line in text.split("\n") if line.strip())), None)
        return f". {said[1]} orders the hit {_shown(said[0])}" if said else f". The hit {_shown(chr(10).join(hits))} stands there today, and no change of the task takes it away"

    def _fail(self, job, message):
        self.run.refuse(job, "cut-list" if message.startswith(CUT) else self.check, f"{message}{self.told}")
        return f"failed: {message}"

    # ---- the items that the plan closes

    def _closing(self):
        """{the id of a backlog item that the plan closes: the path of its file}."""
        from scaffold_plan import _spec_strings
        folder, found = self.run.config.get("_backlog_dir"), {}
        for name in _spec_strings(self.run.spec.get("resolves")) if folder else ():
            if re.fullmatch(r"[\w-]+", name) and Path(folder).is_dir():
                files = [path for path in sorted(Path(folder).glob(f"{name}*.md")) if re.match(rf"{re.escape(name)}(?!\w)", path.name)]
                found.update(dict.fromkeys([name], files[0]) if files else {})
        return found

    def _reads_closed(self, job):
        return self._reads(job, [from_root(path, self.run.root) for path in self.closing.values()])

    def _close(self):
        """Close each item as the last session does: the status, and the place below `Archive`."""
        for path in self.closing.values():
            key = from_root(path, self.run.root)
            old, new = self.tree.place(key, "resolves"), self.tree.place(from_root(Path(self.run.config.get("_archive_dir") or path.parent / "Archive") / path.name, self.run.root), "resolves")
            if old.is_file():
                data = re.sub(rb"(?m)^(status:[ \t]*)[^\r\n]*", rb"\1COMPLETE", old.read_bytes(), count=1)
                _remove(old, self.run.copies.scratch)
                self.tree._make(key, new.parent)
                _inside(new, self.run.copies.scratch).write_bytes(data)

    # ---- the searches of the changes

    def searches(self):
        from plan_search_words import _python_re
        from scaffold_plan import _below, _is_text, _rows
        for at, (change, texts) in self.tree.done.items():
            typed, field = self.tree._text(change, "search"), f"{at}.search"
            if not typed and change["kind"] in RENAMES:
                typed, field = rf"\b{re.escape(self.tree._text(change, 'old').strip('`'))}\b", f"{at}.old"
            try:
                form = re.compile(_python_re(typed, {"P"}, "rg"), re.MULTILINE) if typed else None
            except (re.error, OverflowError):
                continue  # the lint refuses such a pattern
            if form is None or form.search(""):
                continue
            settled = [self.tree.key(row["path"]) for row in _rows(change, "dismiss") if _is_text(row.get("path"))]
            own = [text for text in (*texts, *(text for name, text, _key in self.tree.orders if name.startswith(f"{at}.keeps"))) if text.strip()]
            for key, file in self.tree.files.items():
                text = file.text
                if file.fixed or any(_below(key, path) is not None for path in settled):
                    continue
                for part in own:
                    text = text.replace(part, re.sub(r"[^\n]", "\1", part))
                if hit := form.search(text):
                    number = text.count("\n", 0, hit.start()) + 1
                    self.run.refuse(None, "wrong-after", f"the search `{typed}` still finds {_shown(file.text.split(chr(10))[number - 1])} at {key}:{number} behind the change. "
                                    "Change it too, or name the file in `dismiss`", field, typed)

    # ---- the gates of the config

    def gates(self):
        """Run each gate over the planned files that hold their whole text."""
        run = self.run
        keys = [key for key, file in self.tree.files.items() if not file.fixed and not (file.code and file.partial)]
        for gate in [job for job in run.jobs if job.kind == "gate" and keys and not str(job.states.get("today", "")).startswith("failed")]:
            if "{path}" not in gate.command and (self.unwritten or not gate.record):
                continue
            job = copy.copy(gate)
            job.files = None  # it runs over other files than the gate of today
            job.text = run._gate_text(gate, keys)
            if job.text is None or may_run(job.text, None, copies=run.copies, config=run.config, row={**job.row, "folder": job.folder or ".", "shell": job.shell}):
                continue
            row = self.row(job)
            if row is None or row["refusal"]:
                continue
            job.expect = gate.expect or ["exit 0"]
            if unmet := self._unmet(job, row):
                gate.states["after"] = self._fail(job, f"the text that {_name(self.tree.up)} orders breaks this gate, run as {_shown(job.text)}: {unmet[0]}{self._hit(job, row)}")


# ---- the tree that a task receives

def _earlier(spec, root, rows):
    """{task id: [(where, up)] of each task that `edges` puts before it, in the order of the plan}. `rows` holds (where, up) of each task."""
    from plan_fields import edges
    causes, names, found = edges(spec, root=root), [_name(up) for _where, up in rows], {}
    for name in names:
        seen, left = set(), [name]
        while left:
            new = {row["task"] for row in causes.get(left.pop(), ())} - seen - {name}
            seen |= new
            left += new
        found[name] = [row for own, row in zip(names, rows) if own in seen and row[1].get("pending", True)]  # the tree of today holds a complete task
    return found


def _lay_one(where, up, copies, notes):
    """Lay the work of one task over what stands in the copies. Returns (its `_Tree`, {path: bytes, or None for one that goes})."""
    from run_proofs import _stand_text
    from scaffold_plan import _has, _is_text, _rows
    tree = _Tree(where, up, copies, notes)
    files, stands = tree.changes(), {}
    tree.write()
    for out in _rows(up["task"], "outputs"):
        if _has(out, "made_by") and _is_text(out.get("path")) and not SLOT_RE.search(tree.key(out["path"])):
            key, data = _stand_text(out, up, copies)
            if not _free(copies, key, "outputs[].path").exists():
                stands[key] = data
    _lay_files(copies, stands, "outputs[].path")
    return tree, {**files, **stands}


def received_copy(task, *, spec, copies, config=None, notes=None):
    from plan_fields import _walk
    from scaffold_plan import _found_config
    config = (_found_config(copies.root) if config is None else config) or {}
    rows = [(where, up) for kind, where, up in _walk(spec, config, copies.root) if kind == "task"]
    own = next((up for _where, up in rows if up["task"] is task), None)
    if own is None:
        raise CopyError("the task stands in no session of version 2 of this plan, so nobody knows the tree that it receives")
    changed = set()
    for where, up in _earlier(spec, copies.root, rows)[_name(own)]:
        changed |= set(_lay_one(where, up, copies, notes)[1])
    return sorted(changed)


class _Front:
    """What the earlier tasks leave: `files` {path: bytes or None}, and `steps` [(the task, what it laid)].

    Only a run decides the files of `unmade`. The writer of a file of `loose` may add lines. With `unwritten` a code file lacks text.
    """

    def __init__(self, run):
        self.run, self.names, self.files, self.steps, self.unmade, self.loose, self.unwritten = run, [], {}, [], set(), set(), False

    def reach(self, rows):
        """Bring the copies into the state behind these tasks. It goes on from the tasks before, when they stand in front here too."""
        run, names = self.run, [_name(up) for _where, up in rows]
        if names[:len(self.names)] != self.names:
            self.__init__(run)
        restore_copies(run.copies)
        run.laid = (None,)  # the next state starts with the copies as they were made
        _lay_files(run.copies, self.files, "the work of the earlier tasks")
        for name, (where, up) in list(zip(names, rows))[len(self.names):]:
            files = {}
            try:
                tree, files = _lay_one(where, up, run.copies, [])
            except CopyError as exc:
                run.notes.append(f"nobody laid the work of {name} below the tasks behind it: {exc}")
                self.unmade |= {write.key for write in run.writes if write.task == name}
            else:
                self.unmade |= tree.unmade | set(tree.folders)
                self.loose |= {key for key, file in tree.files.items() if file.loose or (file.code and file.partial) or file.data() == file.was}
                self.unwritten = self.unwritten or any(file.code and file.partial for file in tree.files.values())
            self.names.append(name)
            self.files.update(files)
            self.steps.append((name, files))

    def text(self, key):
        """The text of a file today, or None."""
        try:
            return _text_of(Path(self.run.root, key).read_bytes())
        except (OSError, ValueError):
            return None

    def turned(self, key, held, to):
        """The last task behind which `held(text)` became `to` in a file, or None when it reads otherwise at the end or never changed."""
        now, name = bool(held(self.text(key))), None
        for task, files in self.steps:
            if key in files and (new := bool(held(_text_of(files[key])))) != now:
                now, name = new, task
        return name if now == to else None


def _text_of(data):
    return None if data is None else data.decode("utf-8", errors="surrogateescape").replace("\r\n", "\n")


def _received(run):
    from plan_fields import _sessions, version_of
    tasks = [(where, up) for where, up in run.tasks if up.get("pending", True)]
    if run.late or not tasks or len(run.around) < 2:
        return
    if old := sum(version_of(run.whole, session) == 1 for _at, _name_of, session in _sessions(run.whole)):
        run.notes.append(f"{old} session{'s have' if old > 1 else ' has'} no fields, so nobody lays the work of version 1 below this session")
    earlier, front, left = _earlier(run.whole, run.root, run.walk), _Front(run), []
    for where, up in tasks:
        rows = earlier.get(_name(up))
        if not rows:
            continue
        jobs = [job for job in run.jobs if job.kind == "check" and job.up["task"] is up["task"] and job.text is not None and job.waits and not any(row["field"] == job.field for row in run.findings)]
        for job in jobs:
            run.look(job)  # it needs the copies as they were made
        try:
            front.reach(rows)
            tree = _Tree(where, up, run.copies, [], under=front.files)
            base = _Tree(where, {**up, "task": {}}, run.copies, [], under=front.files)
        except CopyError as exc:
            run.notes.append(f"nobody ran the checks of {_name(up)} on the tree that it receives: {exc}")
            continue
        if _taken(run, tree, front) or not jobs:
            continue  # its checks would show the same fault again
        left += _on_received(run, tree, base, front, jobs)
    run.not_finished(left, f"{len(left)} commands ran on the tree that the earlier tasks leave")


def _on_received(run, tree, base, front, jobs):
    told = f". The tree is the one behind {', '.join(front.names)}"
    first, last, movers = _Block(run, base, jobs, "wrong-received", told), _Block(run, tree, jobs, "wrong-received", told), []
    last.unwritten = last.unwritten or front.unwritten
    for job in jobs:
        state = _before_work(first, job, front)
        if state is None:
            state = last._check(job, movers)
            if state == "passed":
                job.received = {**front.files, **tree.changes()}
        late = any(job is one for one in (*first.left, *last.left))
        job.states["received"] = "not finished" if late else f"waits for {job.waits}" if state in (None, WAITS) else state
    return [*first.left, *(job for job in last.left if not any(job is one for one in first.left))]


def _before_work(block, job, front):
    """What a check does in front of the work of its task: a failure, `WAITS`, or None when it may go on."""
    row = block.row(job, job.chain)
    if row is None:
        return WAITS
    if told := _lacks(block.run, job, row, front):
        return block._fail(job, told)
    if block._reads(job, front.unmade) or (front.unwritten and block._runs_code(job)):
        return WAITS
    if row["refusal"]:  # `_lacks` found a task that writes what it lacks
        return None if _maker(_left_of(block.run, job, front), job, row["refusal"]) == job.task else WAITS
    unmet, loose = block._unmet(job, row), block._reads(job, front.loose)
    # A line that stands there stays, and the writer of such a file may still add one.
    grows = all(re.match(r"\s*(?:>=|has) ", text) for text in job.expect)
    absence = any(re.fullmatch(r"\s*(?:empty|(?:=|<=) 0+|exit 1|not .*)\s*", text) for text in job.expect)
    if not unmet and _is_work(job) and (grows or not loose) and not any("same as base" in text for text in job.expect):
        return block._fail(job, f"it meets its `expect` already, before the work of its task, and printed {_shown(row['output'])}. Another task does this work, or the check does not see it")
    if unmet and not _is_work(job) and (absence or not loose):
        return block._fail(job, f"it fails before the work of its task, although it is an invariant: {unmet[0]}{block._hit(job, row)}")
    return WAITS if loose else None


def _left_of(run, job, front):
    """What `_maker` reads of a session, without the files that stand there already."""
    return SimpleNamespace(order=run.order, root=run.root, writes=[write for write in run.writes if write.task == job.task or write.key not in front.files])


def _lacks(run, job, row, front):
    """A file, a module or a program that is absent there and that no task up to this one writes, or None."""
    from scaffold_plan import _below
    if row["refusal"]:
        absent = row["refusal"].startswith(ABSENT) and not _is_scratch(job, row["refusal"]) and _maker(_left_of(run, job, front), job, row["refusal"]) is None
        return f"it cannot run there, and no task up to this one writes what it lacks: {row['refusal']}" if absent else None
    found = re.search(r"No module named '?([\w.]+)", f"{row['errors']}\n{row['output']}") if row["exit"] else None
    path, here = found[1].replace(".", "/") if found else "", run.order.get(job.task, 0)
    if not found or any(run.order.get(write.task, 0) <= here and (f"/{write.key}".endswith((f"/{path}.py", f"/{path}/__init__.py")) or _below(f"{write.key}/", path) is not None or f"/{path}/" in f"/{write.key}")
                        for write in run.writes):
        return None
    return f"it fails because the module {found[1]} is absent, and no task up to this one writes it"


def _taken(run, tree, front):
    """Refuse an `old`, an `after` and a `part` that an earlier task takes away, and an added text that one writes already."""
    from plan_change_rules import HEADING_FILES
    from plan_part_rules import _places
    from scaffold_plan import _home_outputs, _is_path_word, _is_text, _located
    count = len(run.findings)

    def gone(field, word, typed, keys, held):
        keys = [key for key in dict.fromkeys(keys) if key not in front.unmade]
        names = [(front.turned(key, held, False), key) for key in keys]
        if any(name for name, _key in names) and not any(held(front.text(key)) if key not in front.files else held(_text_of(front.files[key])) for key in keys):
            name, key = next(row for row in names if row[0])
            run.refuse(None, "wrong-received", f"{name} takes the `{word}` {_shown(typed)} of this task out of {key}, so this task does not find it. Type what stands there behind {name}", field, "")
    for at, change in _located(tree.task, "changes", tree.at):
        old, new, after = (tree._text(change, key) for key in ("old", "new", "after"))
        keys = [tree.key(out["path"]) for out in _home_outputs(change, tree.task, tree.up) if _is_text(out.get("path"))]
        kind, first = change.get("kind"), old.split()[:1]
        if old.strip() and kind not in ("add", "design"):
            rest, homes = old, keys
            named = first[0].strip("`\"'")
            if not named.startswith("#") and not SLOT_RE.search(named) and _is_path_word(named) and (tree.key(named) in front.files or front.text(tree.key(named)) is not None):
                rest, homes = old.split(None, 1)[1] if len(old.split(None, 1)) > 1 else "", [tree.key(named)]
            gone(f"{at}.old", "old", old, homes, lambda text, rest=rest: text is not None and (not rest.strip() or _stands_in(text, rest)))
        if after.strip():
            gone(f"{at}.after", "after", after, keys, lambda text, sought=after: text is not None and _line_of(text.split("\n"), sought) is not None)
        if kind == "add" and new.strip():
            def written(text, new=new, after=after):
                part = _section(text or "", after.strip()) if after.strip().startswith("#") else None
                return _holds(part[1] if part else text or "", new)
            name, key = next(((name, key) for key in keys if (name := front.turned(key, written, True))), (None, None))
            if name:
                run.refuse(None, "wrong-received", f"{name} writes {_shown(new)} into {key} already, so this task would add it a second time. Leave it to one of the two tasks", f"{at}.new", "")
    for step_at, step in _located(tree.task, "steps", tree.at):
        for spot, read in _located(step, "reads", step_at):
            part, path = tree._text(read, "part"), tree._text(read, "path")
            if part.strip() and path.strip() and not SLOT_RE.search(tree.key(path)):
                name = Path(tree.key(path))
                gone(f"{spot}.part", "part", part, [tree.key(path)], lambda text, part=part, name=name: text is not None and bool(_places(text.split("\n"), part, name.suffix.lower() in HEADING_FILES, name.stem)))
    return len(run.findings) > count


def _stands_in(text, old):
    return _section(text, old) is not None or any(one.split() and _form_of(one).search(text) for one in (old, old.strip("`")))
