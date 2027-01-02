#!/usr/bin/env python3
"""The typed commands of a session: collect them, give each one its text, run it in the copies and keep what it printed.

* `_Job`: one typed command with its place in the plan, its text, its folder and its shell, and what came out.
* `_Session`: one call of `run_session` of `check_runs.py`. `jobs` holds each `_Job`, `prepare` gives it its text, `execute` fills its `record` from
  the run record or from a run now, `refuse`, `fail` and `leave` report, and `records` gives the rows of the run record.
* `_earlier_writer`, `_maker` and `_step_of_file`: the task or the step that brings what a command lacks. `_looked` gives what a command reads, and `_lists_of` the lists of its filters.

What nobody can see here: a file that a command reads and that neither its text, its `reads` nor its error names.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import hashlib
import json
import math
import os
import posixpath
import re
import shlex
import time
from pathlib import Path

from run_commands import OUTPUT_RE, _place_of
from run_copies import listing, restore_copies
from run_programs import CUT, MISSING, OVER, CallOver, _limit, run_one
from run_records import (
    MOST_KEPT,
    commit_of,
    file_hashes,
    read_files,
    real_texts,
    written_paths,
)

CALL_SECONDS = 540  # one call of this script, so that it ends before the limit of a tool call
NOT_PROVEN = "not proven before the work"
READER_RE = re.compile(r"\b(?:Grep|Glob|grep|wc|ls)\b")  # only the files of these programs can be listed
ABSENT = (MISSING, "no program", "a program cannot start")
# A refusal that the tree decides. Any other one hangs on the machine, so the command is asked again.
OF_THE_TREE = (MISSING, "wrong usage", "nothing sets", "the shell stops", OVER, CUT)
# The file from which a filter takes its patterns or its paths.
LIST_RE = re.compile(r"""(?:\b(?:e|f)?(?:grep|rg)\b[^|;&\n]*?\s(?:-\w*f\s*|--file[= ])|\bxargs\b[^|;&\n]*?\s(?:-a\s*|--arg-file[= ]|<\s*)|\s--(?:files-from|pathspec-from-file)[= ]
                          |\bcat\s+(?=[^|;&\s]+\s*\|\s*xargs\b))('[^']+'|"[^"$]+"|[^\s|;&<>"'$()-][^\s|;&<>"'$()]*)""", re.VERBOSE)
RESULT_KEYS = ("output", "errors", "exit", "bytes", "seconds", "program", "version", "refusal")
FIRST_RUNS = {}  # {the start of a call: the seconds in front of its first command}
PLANNED_KEYS = (*RESULT_KEYS, "command", "folder", "shell", "tree", "moved")


def seconds_left(began):
    """What is left of the time of a call that began at this reading of the clock."""
    return CALL_SECONDS - (time.monotonic() - began)


class _Job:
    """One typed command. `chain` holds the jobs that run in front of it in one copy, and `record` what the run record gets."""

    def __init__(self, kind, field, row, up, command, *, name=None, expect=None, step=None, criterion=None):
        from scaffold_plan import _numbered_id
        self.kind, self.field, self.row, self.up, self.command = kind, field, row, up, command
        self.name, self.step, self.criterion = name, step, criterion or {}
        self.expect = [text for text in ([expect] if isinstance(expect, str) else expect if isinstance(expect, list) else []) if isinstance(text, str)]
        self.task = _numbered_id(up, up["task"]) if up["task"] else None
        self.text, self.folder, self.shell, self.waits = None, "", "bash", None
        self.chain, self.record, self.reason, self.states = (), None, None, {}
        self.planned = []  # the runs on planned trees and on bad inputs
        self.files = None  # [path, hash] of each file that the command reads, or None when nobody can list them
        self.evidence = {}  # what the later states saw, and what refuses nothing
        self.received = None  # {path: bytes or None} of the tree behind the own work, for a check that waited and holds there

    @property
    def at(self):
        """The path of the object that holds the command."""
        return self.field.rpartition(".")[0]


class _Session:
    """One call of `run_session`: the jobs, the copies, what stands in the run record, and the findings."""

    def __init__(self, spec, session, *, root, config, long, notes, whole=None, began=None):
        import plan_fields as pf
        from plan_moving_rules import _around, _writes
        from scaffold_plan import Site, _numbered_id
        self.spec, self.session, self.root, self.config, self.long, self.notes = spec, session, root, config, long, notes
        whole = self.whole = whole or spec  # with the sprints that stand on disk only. Their facts do not run
        self.began, self.findings, self.late, self.copies, self.laid = time.monotonic() if began is None else began, [], [], None, ()
        self.stuck = []  # (a job, what helps) for each one that a further call of this kind cannot run
        self.sprint = next(sprint for _at, sprint in pf._each(whole, "sprints") if any(row is session for _spot, row in pf._each(sprint, "sessions")))
        self.id = pf._session_id(self.sprint, session) or "S00-00"
        walk = list(pf._walk(whole, config, root))
        self.walk = [(where, up) for kind, where, up in walk if kind == "task"]
        self.tasks = [(where, up) for where, up in self.walk if up["session"] is session]
        self.up = {"config": config, "plan": spec, "sprint": self.sprint, "session": {}, "folder": None, "measured": {}, **(self.tasks[0][1] if self.tasks else {}), "task": {}}
        self.up.setdefault("site", Site(root, None, []))
        around = self.around = list(_around(whole, walk))
        self.order = {_numbered_id(up, up["task"]): k for k, up in enumerate(around)}
        self.writes = _writes(around)
        self.done = {act.task for up in around for act in up["site"].acts if act.done}  # the complete tasks
        self.old, self.flagged, self.values, self.census, self.at = {}, set(), {}, {}, "lint"
        self.repos = self._repositories()
        self.jobs = [*self._facts(), *self._task_jobs("claim"), *self._shared(), *self._task_jobs("run"), *self._task_jobs("check"), *self._task_jobs("repair")]

    def _repositories(self):
        from plan_fields import repository_of
        from scaffold_plan import _is_text, _rows
        paths = [self.root, *(Path(self.root, os.path.expanduser(row["path"])) for row in _rows(self.config, "repos") if _is_text(row.get("path")))]
        return [Path(repo) for repo in dict.fromkeys(repository_of(os.path.realpath(path)) for path in paths if path.is_dir()) if repo]

    @property
    def copies(self):
        return self._copies

    @copies.setter
    def copies(self, copies):
        """Each run in the copies ends with the time of this call, whoever starts it."""
        self._copies = copies
        if copies is not None:
            copies.cache["until"] = math.inf if self.long else self.began + CALL_SECONDS

    # ---- the typed commands

    def _facts(self):
        """The facts of this session, those without a session, and each one of another session that something here cites."""
        from plan_fields import SESSION_PREFIX_RE
        from scaffold_plan import _is_text, _rows
        rows, text, kept = _rows(self.spec, "facts"), json.dumps(self.session, ensure_ascii=False, default=str), []
        left = list(rows)
        while True:
            taken = [row for row in left if not (foreign := SESSION_PREFIX_RE.match(str(row.get("id")))) or foreign[1] == self.id or f"fact:{row.get('id')}}}" in text]
            if not taken:
                break
            kept += taken
            left = [row for row in left if not any(row is one for one in taken)]
            text += json.dumps(taken, ensure_ascii=False, default=str)
        kept = [row for row in rows if any(row is one for one in kept)]
        for row in rows:
            self._give(f"fact:{row.get('id')}", row)
        return [_Job("fact", f"facts[{row.get('id')}].command", row, self.up, row["command"], name=row.get("id")) for row in kept if _is_text(row.get("command"))]

    def _shared(self):
        from scaffold_plan import _is_text, _located
        jobs = [_Job("dependency", f"{at.partition('.')[2]}.command", row, self.up, row["command"], expect=row.get("expect"))
                for at, row in _located(self.spec, "dependencies", "plan") if _is_text(row.get("command"))]
        for at, repo in _located(self.config, "repos", "config"):
            jobs += [_Job("gate", f"{spot}.command", {**row, "repo": repo}, self.up, row["command"], expect=row.get("expect"))
                     for spot, row in _located(repo, "gates", at) if _is_text(row.get("command"))]
        return jobs

    def _task_jobs(self, wanted):
        from plan_checks import short
        from scaffold_plan import _is_text, _located
        jobs = []
        for where, up in self.tasks:
            task, at = up["task"], short(where)
            if wanted == "claim":
                for k, (spot, row) in enumerate(_located(task, "claims", at), 1):
                    name = row["id"] if _is_text(row.get("id")) else f"K{k}"
                    self._give(f"claim:{name}", row, task)
                    jobs.append(_Job("claim", f"{spot}.command", row, up, row.get("command"), name=name))
            elif wanted == "run":
                jobs += [_Job("run", f"{spot}.command", row, up, row.get("command"), step=n, expect=row.get("expect") or ["exit 0"])
                         for n, (step_at, step) in enumerate(_located(task, "steps", at), 1) for spot, row in _located(step, "runs", step_at)]
            elif wanted == "check":
                jobs += [_Job("check", f"{spot}.command", row, up, row.get("command"), name=row.get("id"), expect=row.get("expect"), criterion=criterion)
                         for criterion_at, criterion in _located(task, "criteria", at) for spot, row in _located(criterion, "checks", criterion_at)]
            else:
                jobs += self._repair_tests(task, at, up)
        return [job for job in jobs if _is_text(job.command)]

    def _repair_tests(self, task, at, up):
        """A job for each test of a repair that stands in the tree of today."""
        from scaffold_plan import _is_text, _located
        jobs = []
        for change_at, change in _located(task, "changes", at):
            for spot, case in _located(change, "cases", change_at) if change.get("kind") == "repair" else ():
                if case.get("kind") == "fails" and _is_text(case.get("test")) and (command := self._test_command(case["test"], task, up)):
                    jobs.append(_Job("repair", f"{spot}.test", {"folder": ".", **command}, up, command["command"]))
        return jobs

    def _test_command(self, test, task, up):
        """{"command", "folder", "shell"} for a test that exists today, or None. A check of the task that runs its file gives the command."""
        from plan_case_rules import _test_files
        from plan_fields import _files, _plain
        from plan_measured_rules import _names_part
        from scaffold_plan import _rows
        typed = _test_files(test, up) or []
        name = _plain(test, up).strip().partition("::")[2].strip()
        if len(typed) != 1 or not name or re.search(r"\s", name):
            return None
        given = typed[0].replace("\\", "/").removeprefix("./")
        if "files" not in self.up["measured"]:
            self.up["measured"]["files"] = _files(self.config, self.root)
        found = [path for path in self.up["measured"]["files"] if path == given] or [path for path in self.up["measured"]["files"] if path.endswith(f"/{given}")]
        try:
            code = (self.root / found[0]).read_text(encoding="utf-8", errors="replace") if len(found) == 1 else ""
        except OSError:
            code = ""
        if not _names_part(code, name.rpartition("::")[2].partition("[")[0]):
            return None
        for check in (check for criterion in _rows(task, "criteria") for check in _rows(criterion, "checks")):
            command = str(check.get("command") or "")
            if "pytest" in command and (match := re.search(rf"(?<!\S){re.escape(found[0])}(?!\S)", command)):
                folder, shell = _place_of(task, check)
                return {"command": f"{command[:match.end()]}::{name}{command[match.end():]}", "folder": folder, "shell": shell}
        return {"command": f"python -m pytest -q {shlex.quote(f'{found[0]}::{name}')}", "folder": ".", "shell": "bash"} if found[0].endswith(".py") else None

    # ---- the values

    def _give(self, name, row, task=None):
        """Note the value of a fact or a claim, for the `expect` and for the commands that cite it."""
        if row.get("value") not in (None, "", []):
            self.values[id(task) if task else None, name] = row["value"]

    def value(self, name, job):
        return self.values.get((id(job.up["task"]), name), self.values.get((None, name)))

    def judged_values(self, job):
        """What the forms of `expect` can name."""
        from plan_fields import CITATION_RE
        from scaffold_plan import _spec_strings
        names = {f"{kind}:{name}" for text in _spec_strings(job.expect) for kind, name in CITATION_RE.findall(text)}
        found = {name: value for name in names if (value := self.value(name, job)) is not None}
        return {**found, "items": self._items(job)} if job.criterion.get("items") else found

    def _items(self, job):
        from plan_fields import _plain
        from scaffold_plan import _spec_strings
        items = []
        for text in _spec_strings(job.criterion.get("items")):
            listed = self.value(text.strip()[1:-1], job) if re.fullmatch(r"\{fact:[^{}]+\}", text.strip()) else None
            items += list(map(str, listed)) if isinstance(listed, list) else [_plain(text, job.up)]
        return items

    # ---- the text of a command

    def prepare(self, job):
        """Give a job the text that runs, its folder and its shell. Without a text `reason` says what is unknown."""
        from plan_fields import _plain, substitute
        from plan_moving_rules import BASE_RE
        from plan_reach import PLUGIN
        from scaffold_render import RUNTIME_NAME_RE
        if job.text is not None or job.waits:
            return
        job.reason = None
        folder, shell = ("", "bash") if job.kind in ("fact", "dependency", "gate") else _place_of(job.up["task"], job.row)
        job.folder, job.shell = _plain(folder, job.up), shell
        if job.kind == "gate":
            text = self._gate_text(job)
        else:
            text, errors = substitute(job.command, self.spec, job.up["task"] or None, command=True, root=self.root)
            job.reason = errors[0] if errors else None

        def value(match):
            given = next((found for kind in ("claim", "fact") if (found := self.value(f"{kind}:{match[1]}", job)) is not None), None)
            if given is None:
                job.waits = job.waits or next((other.waits for other in self.jobs if other.name == match[1] and other.waits and other.kind in ("fact", "claim")), None)
                job.reason = job.reason or f"nobody has the value of {match[1]} yet"
                return match[0]
            return " ".join(shlex.quote(str(one)) for one in given) if isinstance(given, list) else str(given)
        if text is not None:
            text = re.sub(r"\{census:([^{}]+)\}", value, text)
            text = BASE_RE.sub(lambda _base: self.commit(job.folder), text).replace("{plugin_root}", PLUGIN.as_posix())
            unknown = [name for name in re.findall(r"(?<![{$])\{([^{}\s]+)\}(?!\})", text) if job.kind != "gate" and RUNTIME_NAME_RE.fullmatch(name)]
            job.reason = job.reason or (f"only a run knows {{{unknown[0]}}}" if unknown else None)
        job.text = None if job.reason else text

    def _gate_text(self, job, keys=None):
        """A gate with the files that it checks: those of `keys`, or those of this session that exist today."""
        from plan_derive_rules import _glob_re
        from scaffold_plan import _file_key, _is_text, _rows, _spec_strings
        if "{path}" not in job.command:
            return job.command
        globs = [_glob_re(pattern) for pattern in _spec_strings(job.row.get("paths"))]
        repo = posixpath.normpath(str(job.row["repo"].get("path") or ".").replace("\\", "/"))
        planned = keys is not None
        keys = keys if planned else [_file_key(out["path"], up) for _where, up in self.tasks for out in _rows(up["task"], "outputs") if _is_text(out.get("path"))]
        names = [key for key in dict.fromkeys(keys) if (planned or (self.root / key).is_file()) and (repo == "." or key.startswith(f"{repo}/")) and (
            not globs or any(glob.fullmatch(key if repo == "." else key[len(repo) + 1:]) or glob.fullmatch(key) for glob in globs))]
        if not names and planned:
            return None
        if not names:
            job.reason = "no file of this session that exists today falls under it"
            return None
        return job.command.replace("{path}", " ".join(map(shlex.quote, names)))

    def commit(self, folder):
        place = Path(os.path.abspath(self.root / (folder or ".")))
        above = [repo for repo in self.repos if place.is_relative_to(repo)]
        return commit_of(max(above, key=lambda repo: len(repo.parts))) if above else ""

    # ---- one run

    def laid_state(self, chain):
        """The hash of the tree that a command meets: that of today, and the commands in front of it."""
        rows = [[job.text, job.folder, job.shell] for job in chain]
        return hashlib.sha256(json.dumps([self.tree, rows]).encode("utf-8", errors="replace")).hexdigest() if rows else self.tree

    def state_of(self, job):
        """The hash of what a command meets: the files that it reads, or the whole tree when nobody can list them."""
        return self.laid_state(job.chain) if job.files is None else _hash_of(job.files)

    def look(self, job):
        """List the files that a command reads, in the copies as they were made."""
        if job.chain or job.files is not None or not READER_RE.search(job.text):
            return
        if self.laid:
            restore_copies(self.copies)
            self.laid = ()
        names = read_files(job.text, copies=self.copies, folder=job.folder, shell=job.shell)
        job.files = None if names is None else file_hashes(names, self.copies)

    def judged(self, job):
        """A hash over what the plan expects of a command and the state of its task, for an output that is too long to keep."""
        rows = [job.kind, job.expect, self.judged_values(job), job.row.get("kind"), job.row.get("value"), job.row.get("exempt"), job.up.get("pending", True), job.task in self.done]
        return hashlib.sha256(json.dumps(rows, sort_keys=True, default=str).encode("utf-8", errors="replace")).hexdigest()

    def held(self, job):
        """The stored run of a job when it still holds, or None."""
        row = self.old.get((job.text, job.folder, job.shell, self.state_of(job)))
        refusal = str(row.get("refusal") or "") if row else ""
        if row is None or (refusal and not refusal.startswith(OF_THE_TREE)):
            return None
        if refusal.startswith(OVER) and _limit(job.row.get("minutes"), self.long) > float(row.get("seconds") or 0) + 1:
            return None
        return None if row.get("cut") and (job.kind in ("claim", "fact") or row.get("judged") != self.judged(job)) else row

    def left(self):
        """The seconds that are left of this call."""
        return math.inf if self.long else seconds_left(self.began)

    def took(self, one):
        """The seconds that a command in front of another one takes: those of its last run, or else its limit."""
        seconds = (getattr(one, "record", None) or {}).get("seconds")
        return seconds if type(seconds) in (int, float) else _limit(one.row.get("minutes"), self.long)

    def covered(self, job, chain=()):
        """The time of this call covers a command and the jobs of `chain`, which run again in front of it. A command that is no job is looked at when its turn comes."""
        if self.long:
            return True
        needed = sum(self.took(one) for one in chain if isinstance(one, _Job)) + _limit(job.row.get("minutes"))
        spent = CALL_SECONDS - self.left()
        first = FIRST_RUNS.get(self.began, spent)
        if spent + needed <= CALL_SECONDS:
            FIRST_RUNS[self.began] = first
            return True
        if first + needed >= CALL_SECONDS and not any(job is one for one, _told in self.stuck):
            ways = "Only `--long` helps" if needed >= CALL_SECONDS else f"Name one session with `--session {self.id}`, or use `--long`"
            behind = "" if needed >= CALL_SECONDS else f", this call needed {math.ceil(first)} s in front of its first command"
            self.stuck.append((job, f"{ways}, because `{job.text}` may take {math.ceil(needed)} s with the commands that run again in front of it{behind}, and one call has {CALL_SECONDS} s"))
        return False

    def again(self, jobs):
        """What helps when the time of the call was over before these jobs ran."""
        for job, told in self.stuck:
            if any(job is one for one in jobs):
                return told
        return "Call the script again, and it goes on with the rest. `--long` has no such limit"

    def not_finished(self, jobs, what):
        """The finding for the jobs that the time of this call left out. `what` names them."""
        if jobs:
            self.refuse(jobs[0], "not-finished", f"the time of this call was over before {what}. {self.again(jobs)}")

    def execute(self, job):
        """Fill `job.record` from the run record or from a run now. Returns False when the time of this call is over."""
        self.look(job)
        row = self.held(job)
        if row is None:
            rest = job.chain[len(self.laid):] if self.laid == job.chain[:len(self.laid)] else job.chain
            if self.late or not self.covered(job, rest):
                self.late.append(job)
                return False
            try:
                self.lay(job.chain)
                if not self.covered(job):
                    raise CallOver
                row = self._run(job)
            except CallOver:
                self.laid = (*self.laid, None)  # nobody knows what a stopped command left in the copies
                self.late.append(job)
                return False
        job.record = {key: value for key, value in row.items() if key != "not_run"}
        seconds = row.get("seconds") or 0
        if job.kind in ("run", "check") and not row.get("refusal") and job.row.get("minutes") in (None, ""):
            job.row["minutes"] = max(1, math.ceil(seconds / 60))
        return True

    def lay(self, chain):
        """Bring the copies into the state behind the jobs of `chain`. Raises `CallOver`."""
        if self.laid != chain[:len(self.laid)]:
            restore_copies(self.copies)
            self.laid = ()
        for job in chain[len(self.laid):]:
            if self.left() < self.took(job):
                raise CallOver
            run_one(job.text, job.folder, job.shell, copies=self.copies, minutes=job.row.get("minutes"), long=self.long)
            self.laid = (*self.laid, job)

    def _run(self, job):
        before = listing(self.copies) if job.chain else None
        done = run_one(job.text, job.folder, job.shell, copies=self.copies, minutes=job.row.get("minutes"), long=self.long)
        self.laid = (*job.chain, job)
        row = {**done, **{key: real_texts(done[key], self.copies) for key in ("output", "errors", "refusal") if done[key]}}
        if row["refusal"] and row["refusal"].startswith(OVER):
            row["seconds"] = max(row["seconds"], _limit(job.row.get("minutes"), self.long))
        row.update(command=job.text, folder=job.folder, shell=job.shell, commit=self.commit(job.folder),
                   **({"tree": self.laid_state(job.chain)} if job.files is None else {"files": job.files}), date=time.strftime("%Y-%m-%d"), writes=written_paths(self.copies, before))
        if max(len(str(row[key] or "").encode("utf-8", errors="replace")) for key in ("output", "errors")) > MOST_KEPT:
            row["judged"] = self.judged(job)
        self.old[job.text, job.folder, job.shell, self.state_of(job)] = row
        return row

    # ---- what comes out

    def refuse(self, job, check, message, field=None, command=None):
        from plan_checks import SEVERITY_ERROR, finding
        command = command if command is not None else job.text or job.command if job else ""
        self.findings.append(finding(check=check, severity=SEVERITY_ERROR, message=message, command=command, field=field or job.field, session=self.id))

    def leave(self, job, reason):
        """A command that proves nothing yet: the run record and the notes say why."""
        job.reason = reason
        self.notes.append(f"NOT RUN {job.field}: {job.text or job.command} ({reason})")

    def fail(self, job, check, message, field=None):
        job.states["today"] = f"failed: {message}"
        self.refuse(job, check, message, field)

    def records(self):
        rows = []
        for job in self.jobs:
            if any(job is late for late in self.late):
                continue
            empty = {**dict.fromkeys(RESULT_KEYS), "output": "", "errors": "", "bytes": 0, "seconds": 0.0, "commit": self.commit(job.folder),
                     "date": time.strftime("%Y-%m-%d"), "tree": self.tree, "writes": []}
            rows.append({**empty, **(job.record or {}), "field": job.field, "id": job.name, "task": job.task, "command": job.text or job.command,
                         "folder": job.folder, "shell": job.shell, "states": job.states, "not_run": job.reason,
                         "planned": [{key: row[key] for key in PLANNED_KEYS} for row in job.planned], **({"evidence": job.evidence} if job.evidence else {})})
            if "files" in rows[-1]:
                del rows[-1]["tree"]
        return rows

    # ---- the run at the start of the session and at the dispatch of a task

    def later(self, at, task, data):
        """Keep the jobs of a later moment. The earlier tasks have ended then, so no command waits for one of them."""
        own = [up for _where, up in self.tasks if task is None or _id_of(up) == task]
        if task is not None and not own:
            raise ValueError(f"the session {self.id} holds no task {task}")
        first = min((self.order[_id_of(up)] for up in own), default=0)
        self.at, self.writes = at, [write for write in self.writes if self.order.get(write.task, first) >= first]
        if task is not None:
            own[0]["pending"] = True  # its work starts now, whatever its status says
            self.tasks = [(where, up) for where, up in self.tasks if up is own[0]]
            self.jobs = self._of_task(own[0]["task"], {row.get("field"): row for row in (data or {}).get("records", ())})
        for job in [job for job in self.jobs if drift_of(job) == "pinned"]:
            if at == "start":
                self.notes.append(f"pinned {job.field}: {job.command}")
                self.tell(job, job.row.get("value"))
        self.jobs = [job for job in self.jobs if drift_of(job) != "pinned"]

    def _of_task(self, task, old):
        """The claims of a task, each fact that it cites, each check that waited or failed, and the runs that make the files of these checks."""
        text, facts = json.dumps(task, ensure_ascii=False, default=str), []
        left = [job for job in self.jobs if job.kind == "fact"]
        while cited := [job for job in left if f"fact:{job.name}}}" in text]:
            facts += cited
            left = [job for job in left if not any(job is one for one in cited)]
            text += json.dumps([job.row for job in cited], ensure_ascii=False, default=str)

        def is_open(job):
            row = old.get(job.field)
            states = row.get("states") if row and row.get("command") in (job.command, job.text) else None
            return not isinstance(states, dict) or str(states.get("today", "")).startswith(("waits for", "failed", "over"))
        own = [job for job in self.jobs if job.up["task"] is task]
        for job in [*facts, *own]:
            self.prepare(job)
        checks = [job for job in own if job.kind == "check" and is_open(job)]
        needed = [maker.step for job in checks if job.text is not None and (maker := _step_of_file(self, job))]
        kept = [*facts, *(job for job in own if job.kind == "claim"), *checks, *(job for job in own if job.kind == "run" and job.step <= max(needed, default=0))]
        for job in kept:  # a value that moves now has to reach the texts
            job.text, job.waits, job.reason = None, None, None
        return [job for job in self.jobs if any(job is one for one in kept)]

    def tell(self, job, value):
        """Keep the value for the `CENSUS` line. Its name is the text inside the placeholder."""
        rows = value if isinstance(value, list) else str(value).split("\n")
        if value not in (None, "", []) and not re.search(r"\s", str(job.name)):
            self.census[str(job.name)] = " ".join(" ".join(map(str, rows)).split())

    def joined(self, data):
        """The rows of a later moment beside those of the run record that it did not run again."""
        rows, found = {row["field"]: row for row in self.records()}, []
        for old in (data or {}).get("records", ()):
            new = rows.pop(old.get("field"), None)
            if new is None:
                found.append(old)
                continue
            states = old.get("states") if old.get("command") == new["command"] and isinstance(old.get("states"), dict) else {}
            found.append({**{key: value for key, value in old.items() if key not in ("cut", "judged", "tree", "files")}, **new, "states": {**states, **new["states"]},
                          "planned": new["planned"] or old.get("planned") or []})
        return [*found, *rows.values()]

    def load(self, data):
        """Take over the runs of the last run record."""
        for row in (data or {}).get("records", ()):
            state = _hash_of(row["files"]) if isinstance(row.get("files"), list) else row.get("tree")
            key, states = (*(row.get(name) for name in ("command", "folder", "shell")), state), row.get("states")
            if not all(isinstance(part, str) for part in key) or not isinstance(states, dict):
                continue
            for one in row.get("planned") if isinstance(row.get("planned"), list) else ():
                if isinstance(one, dict) and all(name in one for name in PLANNED_KEYS) and all(isinstance(one[name], str) for name in PLANNED_KEYS[-5:-1]):
                    self.old.setdefault(tuple(one[name] for name in PLANNED_KEYS[-5:-1]), one)
            if states.get("flags") == "passed":
                self.flagged.add(key)
            if not any(name not in row for name in RESULT_KEYS) and (not row.get("not_run") or str(row["not_run"]).startswith((NOT_PROVEN, "waits for"))) and row["program"]:
                self.old.setdefault(key, {name: value for name, value in row.items() if name not in ("not_run", "field", "id", "task", "planned", "evidence")})


def _hash_of(files):
    return hashlib.sha256(json.dumps(files).encode("utf-8", errors="replace")).hexdigest()


def drift_of(job):
    """The word of `on_drift` of a claim or a fact: `substitute`, `halt` or `pinned`, or None."""
    from plan_moving_rules import DRIFT_RE
    word = job.row.get("on_drift") if job.kind in ("claim", "fact") else None
    found = DRIFT_RE.fullmatch(word.strip()) if isinstance(word, str) else None
    return found[1] if found else None


def _is_work(job):
    """A check that must fail before the work. The one of a task that is not pending owes no failure any more."""
    return job.kind == "check" and job.up.get("pending", True) and job.row.get("kind", "work" if job.row.get("fails_on") == "today" else "invariant") == "work"


# ---- who writes what a command lacks

def _looked(job):
    """Each `Look` of a job: what its text and its `reads` name."""
    from plan_fields import _plain
    from plan_moving_rules import Look, _looks
    from scaffold_plan import _file_key, _spec_strings
    row = {**job.row, "folder": job.folder, "shell": job.shell}
    reads = [text for text in _spec_strings(job.row.get("reads")) if text.strip() != "none"] if job.kind == "check" else []
    return [*_looks(job.text, row, job.up), *(Look(_file_key(_plain(text, job.up), job.up), False, True, False) for text in reads)]


def _lists_of(job):
    """The path of each file from which a filter of a command takes its patterns or its paths."""
    from run_commands import _is_native
    from scaffold_plan import _file_key
    names = [] if _is_native(job.text) else [name.strip("'\"") for name in LIST_RE.findall(job.text)]
    return list(dict.fromkeys(_file_key(posixpath.join(job.folder or ".", name), job.up) for name in names if name.strip(".-/") and not re.search(r"[*?\[{]", name)))


def _targets_of(job):
    from plan_output_rules import _targets
    from scaffold_plan import _file_key
    rows = _targets(job.text, {**job.row, "folder": job.folder, "shell": job.shell}, job.up)
    return {_file_key(path, job.up) for _verb, paths, others in rows for path in (*paths, *others)}


def _options_of(job):
    """The files that an option such as `-o` or `--out` of a command names."""
    from plan_output_rules import _parts
    from scaffold_plan import _file_key, _in_folder
    found = set()
    for part in _parts(job.text, job.up, {"folder": job.folder, "shell": job.shell}):
        words = [str(word) for word in part.bare]
        for k, word in enumerate(words):
            if named := OUTPUT_RE.fullmatch(word):
                target = named[2] if named[2] is not None else next(iter(words[k + 1:]), "")
                found |= {_file_key(_in_folder(_in_folder(job.folder, part.folder), target), job.up)} if target else set()
    return found


def _is_scratch(job, refusal):
    """A refused command lacks a scratch file that `takes` of its task names."""
    from plan_fields import _plain
    from plan_moving_rules import Write, _touches
    from scaffold_plan import _file_key, _is_text, _rows
    names = [row["name"] for row in _rows(job.up["task"], "takes") if row.get("kind") in ("scratch", "temp name") and _is_text(row.get("name"))]
    return refusal.startswith(ABSENT) and any(_touches(look, Write("", _file_key(_plain(name, job.up), job.up), "new"), None) for name in names for look in _looked(job))


def _earlier_writer(run, job):
    """The last earlier task that writes a file which a command reads, or None."""
    from plan_moving_rules import _touches
    looks, here = _looked(job), run.order.get(job.task, len(run.order))
    found = [write.task for write in run.writes if run.order.get(write.task, here) < here and any(_touches(look, write, run.root) for look in looks)]
    return max(found, key=run.order.get, default=None)


def _maker(run, job, refusal):
    """The last task up to this one that brings what a refused command lacks, or None. What the command writes itself is no excuse."""
    from plan_moving_rules import _touches
    from scaffold_plan import _below, _file_key
    looks, targets = _looked(job), _targets_of(job)
    here = run.order.get(job.task, len(run.order))
    maker = str(job.row.get("made_by") or "").split(" ")[0] if job.kind == "fact" else None
    if maker in run.order:
        return maker
    absent = refusal.startswith(ABSENT)
    folders = [folder for folder in {*map(posixpath.dirname, targets), _file_key(job.folder or ".", job.up)} if folder not in ("", ".") and not (run.root / folder).is_dir()]
    found = []
    for write in run.writes:
        if write.kind == "number" or run.order.get(write.task, here + 1) > here or write.key in targets:
            continue
        if absent and (run.root / write.key).exists():
            continue
        name = posixpath.basename(write.key)
        said = re.search(rf"(?<![\w.-]){re.escape(name)}(?![\w-]|\.\w)", refusal) and name not in job.text
        inside = absent and any("*" in look.key and _below(look.key, write.key) for look in looks)  # the files of a folder whose names no field lists
        if said or inside or any(_touches(look, write, run.root) for look in looks) or (absent and any(_below(write.key, folder) for folder in folders)):
            found.append(write.task)
    return max(found, key=run.order.get, default=None)


def _step_of_file(run, job):
    """The runs of the own task that make an absent file which a check reads: (the job that makes it, the number of its step), or None."""
    from plan_moving_rules import Write, _touches
    from plan_output_rules import _runs
    from scaffold_plan import _file_key, _is_text, _rows
    if job.kind != "check" or not job.up["task"]:
        return None
    task, looks = job.up["task"], _looked(job)
    outputs = {_file_key(out["path"], job.up): out for out in _rows(task, "outputs") if _is_text(out.get("path"))}
    for other in run.jobs:
        if other.kind != "run" or other.up["task"] is not task:
            continue
        made = _targets_of(other) | _options_of(other) if other.text else set()
        made |= {key for key, out in outputs.items() if _is_text(out.get("made_by")) and _runs({"runs": [other.row]}, out["made_by"], job.up)}
        for key in made:
            # The work itself is absent before the work, so a check that must fail today needs no step for it.
            if (key in outputs and _is_work(job)) or (run.root / key).exists():
                continue
            if any(_touches(look, Write(job.task, key, "new"), run.root) for look in looks):
                return other
    return None


def _id_of(up):
    from scaffold_plan import _numbered_id
    return _numbered_id(up, up["task"])
