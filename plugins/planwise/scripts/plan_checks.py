#!/usr/bin/env python3
"""The one list of checks on a built plan, and the command that runs them. Most checks bind the sessions of version 2.

    plan_checks.py --plan <folder> [--bodies-dir <folder>] [--session S01-02 ...] [--at <moment>]
    plan_checks.py --paid-patterns [--plan <folder> --task <task id>]
    plan_checks.py --self-test [--plan <folder>]
    plan_checks.py --score [--plans <folder>]

* `--plan`: the folder that holds the `Sprint-NN-*` folders.
* `--bodies-dir`: the folder with the bodies files and the plan notes. A call without it skips the checks that read the notes, and keeps no outcome.
* `--session`: report only this session. It can stand several times. A fact of the shared spec is always reported.
* `--at`: the moment: lint, build, review, dispatch or close. A check runs at its own moments. The default is build.
* `--paid-patterns`: print a line `pattern: <regex>` for each pattern of a paid command, and run no check.
* `--task`: with `--paid-patterns`, print also `run: <command>` for the run of each paid or live effect of this task, and
  `rehearsal: <command>` for each of its rehearsals. The later lines of a command begin with two blanks.
* `--self-test`: run both samples of each check and each question by `plan_sample_runs.py`, with those of the config above `--plan` or above the working
  folder. The first line reads `checks=<n> questions=<n>`, and one line per failed sample follows.
* `--score`: print the right and wrong hits of each check over all plans, by `plan_settle.py`. It changes nothing.
* `--plans`: with `--score`: the folder that holds `Plan-Build`. Without it the config above the working folder names it.

A run prints `OPEN: <id> <file>:<line>: <message>` for each open warning. The author repairs the text, or types an entry in `answers` with this id as
`ask`, the word `dismiss` as `answer` and a `reason`. The docstring of `plan_settle.py` states the form of an id and of an entry, and the states of a hit.

Exit codes: 0 no error and no warning is open, and no sample failed. 1 an error or a warning is open, or a sample failed. 2 the call is wrong, or the plan,
the config or an outcomes file cannot be read. A warning of a check that binds version 1 only leaves the code at 0, because an old session has no `answers`.

Functions:

* `run_checks(plan_dir, *, project_root, bodies_dir=None, sessions=None, at="build", notes=None, ran=None, checks=None)`: the list of findings. `plan_dir` is a
  folder, or a mapping from the path of a plan file to its text. `notes` receives what no finding says: the sessions of version 1, which
  only a check of that version reads, and the checks that did not run. A plan that cannot be read raises `PlanError`.
  `ran` is a dict that receives the id of each check that did its whole work, with the set of the sessions that it left out. The set is empty for a
  check that read all of them. `checks` replaces the list, and then the checks of the project do not run.
* `settle(findings, answers, *, ran, sessions, ...)` of `plan_settle.py`: the open warnings of a list of findings. Give it the same `ran` and `sessions`:

      notes, ran = [], {}
      found = run_checks(plan_dir, project_root=root, bodies_dir=bodies, sessions=None, at="build", notes=notes, ran=ran)
      left = settle(found, answers_of(spec), ran=ran, sessions=None, bodies_dir=bodies, abbrev="ABC", notes=notes)

* `plan.incomplete(why)` in a check: it could not do its work or a part of it, such as a search without git or a file that nobody can read. The author
  gets a note, `ran` lacks the check, and `settle` closes none of its older hits. What the check found still counts.
* `plan.left_out(sessions)` in a check: it did not read these sessions, or a part of them, because of their state, such as a session that began. No note
  tells it. `settle` keeps each open hit there, and calls no dismissal there idle.
* `plan.finding(message, involves=(...), ...)`: a finding of several sessions. It is reported when the call asks for one of them. Choose its field and its
  session without a look at the call, because the id of the hit comes from them.
* `authored_texts(tree, copies)` of `plan_texts.py`: the sentences that a person wrote. A check reads `plan.texts`.
* `load_project_checks(config)` of `plan_project_checks.py`: the checks and questions of the block `plan_checks` of the config. `run_checks` runs these
  checks behind those of `CHECKS`, and reports a wrong entry as an error of the check `project-checks`.
* `finding(...)`: a finding with the six keys of `make_finding`, and `field` and `session`.

An entry of `CHECKS` is a dict, so another script can define one and import nothing from here:

* `id`, `versions`, `moments` and `severity` (`ERROR` for typed values, `WARNING` for free text)
* `run`: a function of a `Plan` that gives findings, each made by `plan.finding(message, ...)`
* `bad` and `good`: a sample that the check reports, and one that it passes. `tree` is a plan as a mapping, and `files` holds project files.
  The docstring of `plan_sample_runs.py` states the other parts of a sample.
* `reads_notes` (optional): true for a check that needs the bodies folder

Each script of `SUBJECTS` holds the entries of one subject in a tuple `CHECKS`, and imports nothing from here at its top. The docstring of
`plan_texts.py` shows such an entry with its samples.

The checks of this file:

* doubles: no two facts or claims run one command from one folder. It warns of two facts with one kind and value, of two tasks that exempt
  one thing with different reasons, and of two tasks with one gate and path of which only one names the exemption.
* session-mode: the Required Context of a DELEGATED Orchestration names only plan files.
* item-cover: each task that an item names performs or proves it, by the rule `item_cover` of `plan_cover_rules.py`. Behind the moment `lint` it also
  compares the item texts of the files with the items, by `plan_item_texts.py`, and leaves each text that `stale-block` compares to that check.
* lost-part: each named part stands in its file, and each read of an earlier task finds what that task promises, by two rules of `plan_part_rules.py`.
* growth-cap: each file and task over its limit has a decision, by the rule `limits` of `plan_limit_rules.py`, and each built plan file that a runner reads
  stays under the limits of one read. A message opens with `warn:` above 95 percent of the first limit and with `hard:` above the second one.
  For a plan file `warn:` is a warning. Each other finding is an error.
* verify-callout: a task file of a session of version 1 whose task writes code, a notebook or a migration has a `[!verify]` callout with a Before
  and an After part, and a command for each of its file types. It calls `run` of `lint_task_file_structure.py`.
* loose-command: a command in a step text or in an authored part of a task file stands in a run or a check of the task, by `typed_gates.py`.

What it cannot see: a plan of version 2 in which no session has a fields copy. It reads as a plan of version 1.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import argparse
import copy
import json
import os
import posixpath
import re
from collections import namedtuple
from collections.abc import Mapping
from pathlib import Path

import plan_blind_checks
import plan_block_checks
import plan_built_checks
import plan_citation_checks
import plan_code_checks
import plan_design_checks
import plan_drift_checks
import plan_fields as pf
import plan_foreign_checks
import plan_list_checks
import plan_name_checks
import plan_open_checks
import plan_path_checks
import plan_project_checks
import plan_spend_checks
import plan_value_checks
import plan_wording_checks
from lint_verification_gates import SEVERITY_ERROR, SEVERITY_WARNING, make_finding
from plan_copies import Copy, DoubleFolder, check_folders, joined, one_of
from plan_copies import _spelled as on_disk
from plan_project_checks import load_project_checks
from plan_settle import CRASHED, settle
from plan_spend_checks import PAID_COMMANDS, SAMPLE_FOLDER, reachable
from plan_texts import Disk, authored_texts

__all__ = ["CHECKS", "MOMENTS", "PAID_COMMANDS", "Plan", "PlanError", "authored_texts", "finding", "load_project_checks", "main", "reachable", "run_checks", "settle"]

# The scripts of the subjects, in the order of their findings.
SUBJECTS = (
    plan_wording_checks,
    plan_value_checks,
    plan_name_checks,
    plan_foreign_checks,
    plan_path_checks,
    plan_citation_checks,
    plan_open_checks,
    plan_blind_checks,
    plan_built_checks,
    plan_code_checks,
    plan_drift_checks,
    plan_list_checks,
    plan_design_checks,
    plan_block_checks,
)
MOMENTS = ("lint", "build", "review", "dispatch", "close")
SESSION_FILE_RE = re.compile(r"(Sprint-(\d+)-[^/]*/Session-(\d+)-[^/]*)/(.+)", re.DOTALL)
COPY_RE = re.compile(r"[^/]*-S\d+-\d+-Fields\.json")
SESSION_ID_RE = re.compile(r"S\d{2,}-\d{2,}")
TASK_FILE_RE = re.compile(r"[^/]+-S\d+-\d+-(\d+)-[^/]+\.md")
PAIR_RE = re.compile(r"^<!-- from: \S+ -->$", re.MULTILINE)  # only a session of version 2 has generated blocks


class PlanError(ValueError):
    """The plan, or a folder that the call names, cannot be read."""


# `data` is the session of the fields copy `copy`, and `whole` the parsed copy.
Session = namedtuple("Session", "id folder copy data whole")
# One typed command. `kind` is run, check, claim, fact or gate, `step` the number of the step of a run, and `up` the objects around it.
Command = namedtuple("Command", "text row up kind field session step")


def finding(*, check, severity, message, file="", line=1, command="", field="", session=""):
    """A finding: the six keys of `make_finding`, the path of the field at fault, and the id of the session."""
    return {**make_finding(check=check, severity=severity, file=file, line=line, command=command, message=message), "field": field, "session": session}


# ---- the plan files

class Tree:
    """The files of a plan, in a folder or in memory. A text has plain line ends in both forms."""

    def __init__(self, plan_dir, root):
        self.root, self.folder, self.texts = root, None, {}
        if isinstance(plan_dir, Mapping):
            self.texts = {posixpath.normpath(str(name).replace("\\", "/")): text.replace("\r\n", "\n") for name, text in plan_dir.items()}
            self.names = sorted(self.texts)
            return
        self.folder = on_disk(plan_dir)  # the checks compare names letter by letter
        if not self.folder.is_dir():
            raise PlanError(f"{plan_dir} is no folder. Name the folder that holds the `Sprint-NN-*` folders of the plan")
        self.names = sorted((Path(above) / name).relative_to(self.folder).as_posix() for above, _below, files in os.walk(self.folder) for name in files)

    def text(self, name):
        if name not in self.texts:
            try:
                self.texts[name] = (self.folder / name).read_bytes().decode("utf-8-sig").replace("\r\n", "\n")
            except (OSError, UnicodeDecodeError) as exc:
                raise PlanError(f"{name} cannot be read: {exc}") from exc
        return self.texts[name]

    def shown(self, name):
        """The path of a plan file from the project root. A tree in memory has no place there, so its names stay."""
        if not self.folder:
            return name
        path = self.folder / name
        return path.relative_to(self.root).as_posix() if path.is_relative_to(self.root) else path.as_posix()


def _read_copy(tree, name):
    try:
        data = json.loads(tree.text(name))
    except ValueError as exc:
        raise PlanError(f"{name} is no JSON: {exc}. Build the plan again, because nobody edits this file") from exc
    if not isinstance(data, dict) or not all(isinstance(data.get(key), dict) for key in ("plan", "sprint", "session")):
        raise PlanError(f"{name} does not hold the objects `plan`, `sprint` and `session`. Build the plan again, because nobody edits this file")
    return data


def _read_sessions(tree, notes):
    """({(sprint number, session number): (folder, copy, data)} of version 2, the same for version 1 without data). `check_folders` stops two folders with one number, and `one_of` settles those without a file of the plan."""
    if tree.folder:
        try:
            check_folders(tree.folder)
        except DoubleFolder as exc:
            raise PlanError(str(exc)) from exc
    sprints = {}
    for name in tree.names:
        if found := SESSION_FILE_RE.fullmatch(name):
            copies = sprints.setdefault(int(found[2]), {}).setdefault(found[1].split("/")[0], {}).setdefault(int(found[3]), {}).setdefault(found[1], [])
            if COPY_RE.fullmatch(found[4]):
                copies.append(name)
    if not sprints:
        halves = sorted({name.split("/")[0] for name in tree.names if re.match(r"[^/]+/Sprint-\d+-[^/]*/Session-\d+-", name)})
        raise PlanError("the plan holds no session folder such as `Sprint-{NN}-{Name}/Session-{NN}-{Name}`. " + (
            f"Name the folder below it: {', '.join(halves)}" if halves else "Name the folder that holds the `Sprint-NN-*` folders"))

    def chosen(places):
        """Two folders without a copy have version 1, whose report stays as it was."""
        return one_of(places, notes if any(places.values()) else []) if len(places) > 1 else next(iter(places))

    folders = {}
    for sprint, places in sprints.items():
        held = places[chosen({place: any(copies for rows in below.values() for copies in rows.values()) for place, below in places.items()})]
        for number, rows in held.items():
            folder = chosen({place: bool(copies) for place, copies in rows.items()})
            folders[sprint, number] = folder, rows[folder]
    new, old = {}, {}
    for key, (folder, copies) in sorted(folders.items()):
        data = _read_copy(tree, copies[0]) if copies else None
        if data and pf.version_of(data["plan"], data["session"]) == 2:
            new[key] = (folder, copies[0], data)
        else:
            old[key] = folder
    whole = any(pf.version_of(data["plan"]) == 2 for _folder, _copy, data in new.values())
    files = [name for name in tree.names if name.endswith(".md")] if whole else []
    if lost := [_id(key) for key, folder in old.items() if any(posixpath.dirname(name) == folder and PAIR_RE.search(tree.text(name)) for name in files)]:
        raise PlanError(f"{', '.join(lost)}: the files of this session were built for version 2, and it holds no `*-Fields.json` of version 2. Build the plan again")
    return new, old


def _id(key):
    return "S{:02d}-{:02d}".format(*key)


# ---- what a check reads

class Plan:
    """A built plan as a check sees it.

    `sessions` holds a `Session` for each one of version 2, `old` the ids of those of version 1, and `spec` the merged spec. `tasks` holds
    (the path of the field, the objects around the task, the task). `chosen` holds the ids to report, or None for all of them. `notes` says where
    two copies differ, and which value counts. `disk` is the `Disk` of the plan. What one check computed stands in `shared` for the next one.
    """

    def __init__(self, plan_dir, root, bodies_dir=None, chosen=None, at="build"):
        from scaffold_plan import _found_config
        self.root, self.bodies_dir, self.chosen, self.at, self.check = root, bodies_dir, chosen, at, {}
        self.tree, self.notes, self.shared, self.unfinished = Tree(plan_dir, root), [], {}, set()
        self.unread = {}  # {the id of a check: the sessions that it left out}
        self.disk = Disk(self.tree, root)
        found, old = _read_sessions(self.tree, self.notes)
        self.old = [_id(key) for key in old]
        self.sessions = [Session(_id(key), folder, name, data["session"], data) for key, (folder, name, data) in found.items()]
        if unknown := sorted(set(chosen or ()) - {session.id for session in self.sessions} - set(self.old)):
            raise PlanError(f"{', '.join(unknown)} is no session of this plan. It holds {', '.join(sorted([*self.old, *(session.id for session in self.sessions)]))}")
        self.spec = joined([Copy(*key, Path(name), data) for key, (_folder, name, data) in found.items()], self.notes)
        self.config = _found_config(root)
        self.walk = [(kind, where, up) for kind, where, up in pf._walk(self.spec, self.config, root)] if found else []
        self.tasks = [(where, up, up["task"]) for kind, where, up in self.walk if kind == "task"]

    def finding(self, message, *, severity=None, involves=None, **where):
        """A finding of the running check. The other keywords are those of `finding`. `run_checks` takes the key `involves` out again."""
        row = finding(check=self.check.get("id"), severity=severity or self.check.get("severity"), message=message, **where)
        return row if involves is None else {**row, "involves": tuple(involves)}

    def incomplete(self, why):
        """The running check could not do its whole work, so its silence proves nothing. The author reads why."""
        name = self.check.get("id")
        self.unfinished.add(name)
        if (note := f"{name} did not do its whole work, so it closes no older hit: {why}") not in self.notes:
            self.notes.append(note)

    def left_out(self, sessions):
        """The running check leaves out these sessions because of their state, so its silence about them proves nothing."""
        self.unread.setdefault(self.check.get("id"), set()).update(filter(None, sessions))

    def reports(self, session):
        return self.chosen is None or not session or session in self.chosen

    def session_of(self, up):
        return next((session.id for session in self.sessions if session.data is up.get("session")), "")

    def task_id(self, up):
        from scaffold_plan import _numbered_id
        return _numbered_id(up, up["task"])

    def place(self, session, value=None):
        """`file` and `line` of a typed value in the fields copy of a session. Without a session it is the first copy that holds the value."""
        text = json.dumps(value, ensure_ascii=False) if value is not None else None
        copies = [own for own in self.sessions if own.id == session] or self.sessions
        for own in copies:
            lines = self.tree.text(own.copy).split("\n")
            at = next((k for k, line in enumerate(lines, 1) if text and text in line), None)
            if at:
                return {"file": self.tree.shown(own.copy), "line": at}
        return {"file": self.tree.shown(copies[0].copy) if copies else "", "line": 1}

    @property
    def commands(self):
        """Each typed command of the plan: those of the steps, checks and claims, of the facts, and of the gates of `repos`."""
        return self._once("commands", lambda: list(self._typed()))

    @property
    def texts(self):
        """Each sentence that a person wrote, as a `Text` of `plan_texts.py`."""
        return self._once("texts", lambda: authored_texts(self.tree, self.sessions))

    @property
    def texts_with_code(self):
        """The same with the lines of the callouts and the fences."""
        return self._once("texts with code", lambda: authored_texts(self.tree, self.sessions, code=True))

    def _once(self, name, make):
        if name not in self.shared:
            self.shared[name] = make()
        return self.shared[name]

    def _typed(self):
        from scaffold_plan import _is_text, _located, _rows
        for where, up, task in self.tasks:
            session, at = self.session_of(up), short(where)
            rows = [("run", n, *run) for n, (step_at, step) in enumerate(_located(task, "steps", at), 1) for run in _located(step, "runs", step_at)]
            rows += [("check", None, *check) for criterion_at, criterion in _located(task, "criteria", at) for check in _located(criterion, "checks", criterion_at)]
            rows += [("claim", None, *claim) for claim in _located(task, "claims", at)]
            for kind, step, field, row in rows:
                if _is_text(row.get("command")):
                    yield Command(row["command"], row, up, kind, f"{field}.command", session, step)
        if not self.tasks:
            return
        up = {**self.tasks[0][1], "session": {}, "task": {}}
        for fact in _rows(self.spec, "facts"):
            if _is_text(fact.get("command")):
                own = pf.SESSION_PREFIX_RE.match(str(fact.get("id")))
                yield Command(fact["command"], fact, up, "fact", f"facts[{fact.get('id')}].command", own[1] if own else "", None)
        for at, repo in _located(self.config or {}, "repos", "config"):
            for spot, row in _located(repo, "gates", at):
                if _is_text(row.get("command")):
                    yield Command(row["command"], row, up, "gate", f"{spot}.command", "", None)


def short(where):
    """The path of a field from its task on, because the key `session` of a finding holds the rest."""
    return where.rsplit(".", 1)[-1] if re.fullmatch(r"sprint\[\d+\]\.session\[\d+\]\.task\[\d+\]", where) else where


# ---- doubles

def _spelled(command, up):
    """One spelling of a command, whatever blanks and quotes it has. A `$` reads in another way between single quotes, so such a text stays.
    The text of a here-document belongs to it, with each blank."""
    from scaffold_plan import _is_powershell, _scan
    text = pf._spread(command.text, up)
    if "$" in text or "`" in text:
        return text.strip() if "<<" in text else " ".join(text.split())
    return tuple((part.before, *map(str, part.typed), *(target for sign, target in part.redirects if "<<" in sign)) for part in _scan(text, _is_powershell(command.row, up["task"])).parts)


def _folder_of(command):
    from scaffold_plan import _file_key
    folder = command.row.get("folder") or command.up["task"].get("folder") or "."
    return _file_key(pf._plain(str(folder), command.up), command.up)


def _groups(pairs):
    found = {}
    for key, value in pairs:
        found.setdefault(key, []).append(value)
    return found


def _doubles(plan):
    typed = [command for kind in ("fact", "claim") for command in plan.commands if command.kind == kind]

    def named(command):
        return f"the fact {command.row.get('id')}" if command.kind == "fact" else f"the claim {command.row.get('id') or command.field} of {plan.task_id(command.up)}"

    # A handoff is measured behind the task that makes it, so the same command gives another value there.
    same = _groups(((_spelled(command, command.up), _folder_of(command), str(command.row.get("made_by") or "")), command) for command in typed)
    refused = set()
    for rows in same.values():
        refused.add(frozenset(str(row.row.get("id")) for row in rows if row.kind == "fact"))
        if len(rows) > 1:
            last = rows[-1]
            fact = next((row.row["id"] for row in rows if row.kind == "fact" and not row.session), None)
            remedy = f"Keep the fact {fact}, delete the others, and cite it as {{fact:{fact}}}" if fact else (
                "Type it once in `facts` of the shared spec, delete the others, and cite it as {fact:<id>}")
            yield plan.finding(f"{', '.join(map(named, rows))} run one command. {remedy}", command=last.text, field=last.field, session=last.session,
                               involves={row.session for row in rows}, **plan.place(last.session, last.text))
    yield from _same_values(plan, refused)
    yield from _exempted(plan)
    yield from _dismissed(plan)


def _same_values(plan, refused):
    """Two facts with one kind and value. A pair that runs one command is refused already."""
    from scaffold_plan import _rows

    def session_of(fact):
        own = pf.SESSION_PREFIX_RE.match(str(fact.get("id")))
        return own[1] if own else ""

    def key(fact):
        value = fact["value"]
        if fact.get("kind") == "set" and isinstance(value, list):
            value = sorted(value, key=json.dumps)
        return str(fact.get("kind")), json.dumps(value.strip() if isinstance(value, str) else value, sort_keys=True, ensure_ascii=False)

    facts = [fact for fact in _rows(plan.spec, "facts") if fact.get("value") is not None]
    for (kind, value), rows in _groups((key(fact), fact) for fact in facts).items():
        names = [str(fact.get("id")) for fact in rows]
        if len(rows) > 1 and not any(set(names) <= own for own in refused):
            last = rows[-1]
            yield plan.finding(f"the facts {', '.join(names)} have the kind {kind} and the value {value}. If they mean one thing, type it once in `facts` of "
                               "the shared spec and cite it as {fact:<id>}", severity=SEVERITY_WARNING, command=value, field=f"facts[{last.get('id')}].value", session=session_of(last),
                               involves=set(map(session_of, rows)), **plan.place(session_of(last), last["value"] if not isinstance(last["value"], list) else last.get("id")))


def _reason(text):
    return " ".join(text.split()).rstrip(".").casefold()


def _exempted(plan):
    """Two tasks run one gate over one path. Both name the exemption, with one reason, or none does."""
    from plan_output_rules import _parts, _started
    from scaffold_plan import _file_key, _in_folder, _is_path_word, _is_text, _rows
    gates = {}
    for command in plan.commands:
        if command.kind != "check":
            continue
        up, base = command.up, _folder_of(command)
        exempt = command.row.get("exempt")
        if _is_text(exempt):
            cited = re.fullmatch(r"\s*\{?(?:claim:)?([\w.-]+)\}?\s*", exempt)
            claim = next((row for row in _rows(up["task"], "claims") if cited and row.get("id") == cited[1]), None)
            exempt = claim["statement"] if claim and _is_text(claim.get("statement")) else exempt
        for part in _parts(command.text, up, command.row):
            folder = _in_folder(base, part.folder)
            for program, rest in _started(part)[-1:]:
                def key(word, up=up, folder=folder):
                    return _file_key(_in_folder(folder, word), up)
                paths = [word for word in rest if not word.startswith("-") and _is_path_word(word)]
                gate = (key(program) if _is_path_word(program) else program, *(word for word in rest if word not in paths))
                for path in dict.fromkeys(map(key, paths)):
                    gates.setdefault((gate, path), {}).setdefault(plan.task_id(up), []).append((command, exempt if _is_text(exempt) else None))
    for (_gate, path), tasks in gates.items():
        reasons = {name: next((why for _command, why in rows if why), None) for name, rows in tasks.items()}
        given = {name: why for name, why in reasons.items() if why}
        silent = [name for name in reasons if name not in given]
        if len(tasks) < 2 or not given or (not silent and len(set(map(_reason, given.values()))) == 1):
            continue
        rows = [rows[0][0] for name, rows in tasks.items() if not silent or name in silent] + [rows[0][0] for name, rows in tasks.items() if silent and name in given]
        first = rows[0]
        told = "; ".join(f"{name}: {why}" for name, why in given.items())
        message = f"{', '.join(tasks)} run one gate over {path}, and " + (
            f"only some of them name why a hit may stay ({told}). Add the same claim as `exempt` to the check of {', '.join(silent)}, or remove it from the others" if silent
            else f"they give different reasons why a hit may stay ({told}). Give both the same statement")
        yield plan.finding(message, severity=SEVERITY_WARNING, command=first.text, field=first.field.removesuffix("command") + "exempt", session=first.session,
                           involves={row.session for row in rows}, **plan.place(first.session, first.text))


def _dismissed(plan):
    """Two tasks dismiss one path, or one hit of a check, with different reasons."""
    from scaffold_plan import _file_key, _is_text, _located
    found = []
    for where, up, task in plan.tasks:
        at = short(where)
        rows = [(_file_key(pf._plain(row["path"], up), up), f"{spot}.why", row["why"]) for change_at, change in _located(task, "changes", at)
                for spot, row in _located(change, "dismiss", change_at) if _is_text(row.get("path")) and _is_text(row.get("why"))]
        rows += [(f"{row['ask']} {row.get('about') or ''}".strip(), f"{spot}.reason", row["reason"]) for spot, row in _located(task, "answers", at)
                 if row.get("answer") == "dismiss" and _is_text(row.get("ask")) and _is_text(row.get("reason"))]
        found += [(subject, (plan.task_id(up), plan.session_of(up), field, why)) for subject, field, why in rows]
    for subject, rows in _groups(found).items():
        last = rows[-1]
        if len({row[0] for row in rows}) > 1 and len({_reason(row[3]) for row in rows}) > 1:
            told = "; ".join(f"{name}: {why}" for name, _session, _field, why in rows)
            yield plan.finding(f"tasks dismiss {subject} with different reasons ({told}). Give them the same reason", severity=SEVERITY_WARNING,
                               command=last[3], field=last[2], session=last[1], involves={row[1] for row in rows}, **plan.place(last[1], last[3]))


# ---- session-mode

def _session_mode(plan):
    """The text of an Orchestration, which somebody may have edited behind the build."""
    from lint_plan_strategy import check_boundary, mode_of
    for session in plan.sessions:
        files = [name for name in plan.tree.names if posixpath.dirname(name) == session.folder]
        tasks = {int(found[1]): Path(name) for name in files if (found := TASK_FILE_RE.fullmatch(posixpath.basename(name)))}
        for name in files:
            text = plan.tree.text(name) if name.endswith("-Orchestration.md") else ""
            if not text or mode_of(text)[0] != "DELEGATED":
                continue
            for line in check_boundary(Path("orchestration"), text, tasks):
                number, told = re.match(r"orchestration:(\d+): (?:\[[^\]]*\] )?(.*)", line, re.DOTALL).groups()
                yield plan.finding(f"{told}. The orchestrator reads only plan files. Delete the row from Required Context, and name the file in the task file that needs it",
                                   command=text.split("\n")[int(number) - 1].strip(), file=plan.tree.shown(name), line=int(number), session=session.id)


# ---- item-cover

def _item_cover(plan):
    """The items that a task of the built plan neither performs nor proves, and the item texts of its files that differ from the items."""
    from plan_cover_rules import uncovered
    from plan_item_texts import differences
    for gap in uncovered(plan.spec, plan.walk):
        session = plan.session_of(gap.up)
        yield plan.finding(f"{plan.task_id(gap.up)}: {gap.message}", field=short(gap.place), session=session, **plan.place(session, gap.up["task"].get("name")))
    for one in differences(plan):
        yield plan.finding(one.message, command=one.item, file=plan.tree.shown(one.file), line=one.line, field=f"items[{one.item}].statement" if one.item else "items", session=one.session)


# ---- lost-part

def _lost_part(plan):
    """The parts that no file and no earlier task has."""
    from plan_part_rules import lost_parts, unpromised
    for place, message in (*lost_parts(plan.spec, plan.config, plan.root, plan.walk), *unpromised(plan.spec, plan.walk, plan.root)):
        up = next((up for where, up, _task in plan.tasks if place.startswith(f"{where}.")), None)
        session = plan.session_of(up) if up else ""
        yield plan.finding(f"{plan.task_id(up)}: {message}" if up else message, field=re.sub(r"^sprint\[\d+\]\.session\[\d+\]\.(?=task)", "", place), session=session,
                           **plan.place(session, up["task"].get("name") if up else None))


# ---- growth-cap

def _growth_cap(plan):
    """The files and tasks over a limit that no entry settles, and the plan files over the limits of one read."""
    from plan_limit_rules import excesses, oversized
    from scaffold_plan import file_kind
    for row in excesses(plan.spec, plan.config, plan.root, plan.walk):
        session = plan.session_of(row.up)
        yield plan.finding(f"{row.level}: {row.message}" if row.level else row.message, field=re.sub(r"^sprint\[\d+\]\.session\[\d+\]\.", "", row.place), session=session,
                           **plan.place(session, row.up["task"].get("name")))
    folders = {session.folder: session.id for session in plan.sessions}
    for name in plan.tree.names:
        folder = posixpath.dirname(name)
        if file_kind(name) and not {"Outputs", "Reviews"} & set(folder.split("/")) and (found := oversized(plan.tree.text(name))):
            yield plan.finding(f"{found[0]}: {found[1]}", severity=SEVERITY_WARNING if found[0] == "warn" else None, command=name, file=plan.tree.shown(name), session=folders.get(folder, ""))


# ---- verify-callout

def _verify_callout(plan):
    """The task files of version 1 without a callout, a part of it, or a command for one of their file types."""
    from lint_task_file_structure import run
    for row in run(plan.tree.folder or plan.tree.texts, project_root=plan.root):
        if row["session"] in plan.old:
            yield {**row, "check": plan.check["id"]}


# ---- loose-command

def _loose_command(plan):
    """The commands that a text of a task holds, and none of its runs and checks."""
    from typed_gates import loose_commands
    files = {}
    for session in plan.sessions:
        for name in plan.tree.names:
            if posixpath.dirname(name) == session.folder and (found := TASK_FILE_RE.fullmatch(posixpath.basename(name))):
                files.setdefault((session.id, int(found[1])), name)
    for where, up, task in plan.tasks:
        session = plan.session_of(up)
        name = files.get((session, task.get("number")))
        for loose in loose_commands(up, plan.tree.text(name) if name else ""):
            in_step = loose.step is not None
            place = plan.place(session, task["steps"][loose.step]["text"]) if in_step else {"file": plan.tree.shown(name), "line": loose.line}
            yield plan.finding(f"{plan.task_id(up)}: only a text holds the command `{loose.command}`, and no run and no check of the task. If the runner has to run it, type it in "
                               "`runs` of its step or as a check. If the text only names it, take it out of the code marks", command=loose.command,
                               field=f"{short(where)}.steps[{loose.step}].text" if in_step else "", session=session, **place)


# ---- the list

def _sample(*tasks, facts=(), items=(), listed="ABC-S01-01-Recovery.md"):
    """A plan with one session."""
    folder = SAMPLE_FOLDER
    data = {"plan": {"spec_version": 2, "plan_name": "One", "abbrev": "ABC", "facts": list(facts), "items": list(items)}, "sprint": {"number": 1, "name": "One"}, "session": {
        "number": 1, "name": "One", "mode": "DELEGATED", "tasks": [{"number": n, "name": "One", "outputs": [], **task} for n, task in enumerate(tasks, 1)]}}
    return {"tree": {f"{folder}/ABC-S01-01-Fields.json": json.dumps(data, indent=1), f"{folder}/ABC-S01-01-Orchestration.md": (
        f"# One\n\n## Execution Strategy\n\n**Mode:** DELEGATED\n\n## Required Context\n\n| Priority | File |\n|---|---|\n| 1 | `{listed}` |\n")}}


def _counted(name, command):
    return {"id": name, "kind": "measured", "command": command}


_BOUND = {"id": "G1", "kind": "guardrail", "statement": "No row is lost.", "tasks": ["ABC-S01-01-01"]}
_PROOF = {"id": "C1", "text": "No row is lost.", "checks": [{"command": "wc -l docs/rows.md", "expect": ["= 3"]}]}
_ROWS = {"outputs": [{"path": "docs/rows.md", "action": "create", "adds_bytes": 40, "holds": [
    {"name": name, "kind": "column", "from": "step 1"} for name in ("Id", "State")]}], "steps": [{"text": "Write the rows."}]}


def _reader(column):
    return {"steps": [{"text": "Count the rows.", "reads": [{"path": "docs/rows.md", "part": column, "for": "The rows"}]}]}


def _with_master(rows):
    """The same plan with a Master Plan of this many lines."""
    sample = _sample({})
    return {**sample, "tree": {**sample["tree"], "ABC-Master-Plan.md": "# One\n\n## Rows\n\n" + "A row.\n" * rows}}


def _old_task(output):
    """A plan of version 1 with one task that types no command."""
    return {"tree": {f"{SAMPLE_FOLDER}/ABC-S01-01-01-Sonnet-One.md": f"# One\n\n**Task ID:** ABC-S01-01-01\n**Output:** `{output}`\n\n## Verification Commands\n\nNone.\n"}}


CHECKS = (
    {"id": "doubles", "versions": (2,), "moments": ("lint", "build", "dispatch"), "severity": SEVERITY_ERROR, "run": _doubles,
     "bad": _sample({}, facts=(_counted("rows", "wc -l docs/rows.md"), _counted("S01-01.size", "wc  -l 'docs/rows.md'"))),
     "good": _sample({}, facts=(_counted("rows", "wc -l docs/rows.md"), _counted("S01-01.size", "wc -c docs/rows.md")))},
    {"id": "session-mode", "versions": (2,), "moments": ("lint", "build", "dispatch"), "severity": SEVERITY_WARNING, "run": _session_mode,
     "bad": _sample({}, listed="docs/rows.md"), "good": _sample({})},
    {"id": "item-cover", "versions": (2,), "moments": MOMENTS, "severity": SEVERITY_ERROR, "run": _item_cover,
     "bad": _sample({"criteria": [_PROOF]}, items=[_BOUND]), "good": _sample({"criteria": [{**_PROOF, "covers": ["G1"]}]}, items=[_BOUND])},
    {"id": "lost-part", "versions": (2,), "moments": ("lint", "build", "dispatch"), "severity": SEVERITY_ERROR, "run": _lost_part,
     "bad": _sample(_ROWS, _reader("Owner")), "good": _sample(_ROWS, _reader("State"))},
    {"id": "growth-cap", "versions": (2,), "moments": ("lint", "build", "dispatch"), "severity": SEVERITY_ERROR, "run": _growth_cap,
     "bad": _with_master(9_000), "good": _with_master(90)},
    *plan_spend_checks.CHECKS,
    {"id": "verify-callout", "versions": (1,), "moments": ("lint", "build", "review"), "severity": SEVERITY_WARNING, "run": _verify_callout,
     "bad": _old_task("tools/rows.py"), "good": _old_task("docs/rows.md")},
    {"id": "loose-command", "versions": (2,), "moments": ("lint", "build", "review"), "severity": SEVERITY_WARNING, "run": _loose_command,
     "bad": _sample({"steps": [{"text": "Run `python tools/gen.py --check`."}]}),
     "good": _sample({"steps": [{"text": "Run `python tools/gen.py --check`.", "runs": [{"command": "python tools/gen.py  --check"}]}]})},
    *(check for subject in SUBJECTS for check in subject.CHECKS),
)


def run_checks(plan_dir, *, project_root, bodies_dir=None, sessions=None, at="build", notes=None, ran=None, checks=None):
    """The findings of each check that runs at this moment, in the order of `CHECKS`, with those that the project adds.

    Hand `ran` and `sessions` on to `settle`, as the example at the top of this file shows."""
    if ran is not None and not isinstance(ran, dict):
        raise TypeError("`ran` must be a dict. The example at the top of this file shows the call")
    if at not in MOMENTS:
        raise ValueError(f"{at!r} is no moment. Use one of {', '.join(MOMENTS)}")
    root, notes = Path(os.path.abspath(project_root)), [] if notes is None else notes
    if bodies_dir is not None and not Path(bodies_dir).is_dir():
        raise PlanError(f"the bodies folder {bodies_dir} does not exist")
    plan = Plan(plan_dir, root, bodies_dir, set(sessions) if sessions else None, at)
    if plan.old:
        notes.append(f"{_count(len(plan.old), 'session')} of version 1 left out: {', '.join(plan.old)}")
    versions = {number for number, sessions in ((1, plan.old), (2, plan.sessions)) if sessions}
    added, found = plan_project_checks.of_project(plan) if checks is None else ((), [])
    here = [check for check in (*(CHECKS if checks is None else checks), *added) if at in check["moments"] and versions & set(check["versions"])]
    skipped = [check["id"] for check in here if check.get("reads_notes") and bodies_dir is None]
    if skipped:
        notes.append(f"no bodies folder was given, so these checks did not run: {', '.join(skipped)}")
    try:
        for check in here:
            if check["id"] in skipped:
                continue
            own = copy.copy(plan)
            own.check = check
            try:
                for row in check["run"](own):
                    if any(map(plan.reports, row.pop("involves", (row["session"],)))):
                        found.append(row)
                if ran is not None and check["id"] not in plan.unfinished:
                    ran[check["id"]] = set(plan.unread.get(check["id"], ()))
            except PlanError:
                raise  # nobody can read a file of the plan, so each check that needs it would say the same
            except (Exception, SystemExit) as exc:  # noqa: BLE001
                found.append(finding(check=check["id"], severity=SEVERITY_ERROR, message=f"{CRASHED}, so nobody knows what it would report: {type(exc).__name__}: {exc}"))
    finally:
        plan.disk.close()
    notes += plan.notes  # a check can add one too
    return found


def _count(number, word):
    return f"{number} {word}{'' if number == 1 else 's'}"


# ---- the command

def _session_name(text):
    if not SESSION_ID_RE.fullmatch(text):
        raise argparse.ArgumentTypeError(f"{text!r} is no session. Type its two numbers, as in S01-02")
    return text


def _root_of(folder):
    """The project root that the config above the plan names, else the repository of the plan, else the working folder."""
    import config_loader
    from scaffold_plan import config_root
    return config_root(config_loader.find_config_upward(Path(os.path.abspath(folder)))) or pf.repository_of(folder) or Path.cwd()


def _paid_lines(plan, task_id):
    lines = [("pattern", pattern) for pattern in PAID_COMMANDS]
    if task_id:
        up = next((up for _where, up, _task in plan.tasks if plan.task_id(up) == task_id), None)
        if up is None:
            raise PlanError(f"{task_id} is no task of version 2 in this plan. It holds {', '.join(plan.task_id(up) for _where, up, _task in plan.tasks) or 'none'}")
        lines += plan_spend_checks.paid_commands_of(plan, up["task"])
    return [f"{word}: " + text.strip().replace("\r\n", "\n").replace("\n", "\n  ") for word, text in lines]


def _open_warnings(folder, found, ran, args, notes):
    """The warnings that nobody repaired or dismissed. A plan of version 1 has no `answers`, so none of its warnings is open."""
    from plan_build_checks import open_warnings
    from plan_copies import spec_from_copies
    try:
        spec = spec_from_copies(folder)
    except (ValueError, OSError) as exc:
        raise PlanError(str(exc)) from exc
    if spec is None:
        return []
    return open_warnings(spec, [row for row in found if not _binds_version_1(row)], ran, sessions=args.session, bodies_dir=args.bodies_dir, notes=notes)


def _binds_version_1(row):
    return any(row["check"] == check["id"] and check["versions"] == (1,) for check in CHECKS)


def _self_test(folder):
    from plan_sample_runs import self_test
    from scaffold_plan import _found_config
    root = Path(os.path.abspath(_root_of(folder)))
    lines = self_test(checks=CHECKS, config=_found_config(root))
    print("\n".join(lines))
    if unread := plan_project_checks._unread(root):
        print(f"NOTE: {unread}")
    return 1 if len(lines) > 1 else 0


def _score(folder):
    from plan_settle import score_lines
    from scaffold_plan import _found_config
    if folder is None:
        config = _found_config(Path(os.path.abspath(_root_of("."))))
        if not config:
            raise PlanError("no config stands above the working folder. Name the plans folder with --plans")
        folder = config["_plans_dir"]
    if not Path(folder).is_dir():
        raise PlanError(f"the plans folder {folder} does not exist")
    try:
        print("\n".join(score_lines(folder)))
    except OSError as exc:
        raise PlanError(f"an outcomes file cannot be read: {exc}") from exc
    return 0


def _show(row, first):
    print(f"{first}: {row['message']}")
    if "id" in row:
        print("  " + " ".join(filter(None, (row["severity"], row["check"], row["session"], row["field"]))))
    if row["command"]:
        print("  command: " + row["command"].replace("\n", "\n    "))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run the checks on a built plan.")
    parser.add_argument("--plan", metavar="FOLDER", help="the folder that holds the Sprint-NN-* folders")
    parser.add_argument("--bodies-dir", metavar="DIR", help="the folder with the bodies files and the plan notes")
    parser.add_argument("--session", metavar="SXX-YY", action="append", type=_session_name, help="report only this session; it can stand several times")
    parser.add_argument("--at", choices=MOMENTS, default="build", help="the moment (default: build)")
    alone = parser.add_mutually_exclusive_group()
    alone.add_argument("--paid-patterns", action="store_true", help="print the patterns of the paid commands and run no check")
    alone.add_argument("--self-test", action="store_true", help="run both samples of each check and each question")
    alone.add_argument("--score", action="store_true", help="print the right and wrong hits of each check over all plans")
    parser.add_argument("--task", metavar="ID", help="with --paid-patterns: print also the paid runs and the rehearsals of this task")
    parser.add_argument("--plans", metavar="DIR", help="with --score: the folder that holds all plans")
    args = parser.parse_args(argv)
    if args.task and not args.paid_patterns:
        parser.error("--task needs --paid-patterns")
    if args.task and not args.plan:
        parser.error("--task needs --plan with the folder of its plan")
    if args.plans is not None and not args.score:
        parser.error("--plans needs --score")
    if args.score and args.plan:
        parser.error("--score reads all plans. Name their folder with --plans, and leave out --plan")
    if not args.plan and not (args.paid_patterns or args.self_test or args.score):
        parser.error("--plan is missing. Name the folder that holds the Sprint-NN-* folders")
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        if args.paid_patterns:
            plan = Plan(args.plan, Path(os.path.abspath(_root_of(args.plan)))) if args.task else None
            print("\n".join(_paid_lines(plan, args.task)))
            return 0
        if args.self_test:
            return _self_test(args.plan or ".")
        if args.score:
            return _score(args.plans)
        notes, ran = [], {}
        found = run_checks(args.plan, project_root=_root_of(args.plan), bodies_dir=args.bodies_dir, sessions=args.session, at=args.at, notes=notes, ran=ran)
        left = _open_warnings(args.plan, found, ran, args, notes)
    except PlanError as exc:
        print(f"plan_checks: {exc}", file=sys.stderr)
        return 2
    errors = sum(row["severity"] == SEVERITY_ERROR for row in found)
    told = [row for row in found if row["severity"] == SEVERITY_ERROR or _binds_version_1(row)]
    for row in told:
        _show(row, " ".join(filter(None, (row["severity"], row["check"], row["session"], f"{row['file']}:{row['line']}" if row["file"] else "", row["field"]))))
    for row in left:
        _show(row, f"OPEN: {row['id']}" + (f" {row['file']}:{row['line']}" if row["file"] else ""))
    for note in notes:
        print(f"NOTE: {note}")
    closed = len(found) - len(told) - len(left)
    print(f"{_count(errors, 'error')}, {_count(len(told) - errors + len(left), 'warning')}" + (f", {closed} dismissed" if closed else ""))
    return 1 if errors or left else 0


if __name__ == "__main__":
    sys.exit(main())
