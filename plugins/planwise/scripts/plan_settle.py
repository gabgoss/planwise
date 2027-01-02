#!/usr/bin/env python3
"""Keep each warning of a check open until its author repairs the text or dismisses the hit, and count how often each check was right.

Functions:

* `settle(findings, answers, *, ran, sessions, bodies_dir=None, abbrev=None, notes=None)`: the open warnings, each with the added key `id`.
  `findings` are those of `run_checks` and of each other check that the caller ran.
  - `answers`: one list of the entries of `plan.answers` and `task.answers`. An answer to a question is passed over.
  - `ran`: {the id of a check that did its whole work: the sessions that it left out}, as `run_checks` fills it. A caller that ran another check adds it:
    `ran={**ran, "ledger-pin": set()}`. No hit of a check outside `ran` is closed, and no dismissal of one is called idle. The same holds for a hit in a
    session that its check left out. The argument is a duty, so nobody forgets it.
  - `sessions`: the sessions of the run, or None for all of them. A duty too
  - `bodies_dir`, `abbrev`: the folder and the first part of the name of `<abbrev>-outcomes.jsonl`. Give `ABC-META` for a Meta plan, because its
    sessions have the numbers of those of the other half. Without the two no outcome is kept, and a note says so.
  - `notes`: a list that receives the entries that close nothing, the number of hits that one entry closes, and each warning of a check that
    binds version 1 only. Such a warning opens nothing, because an old session has no `answers`.
  An error passes through no part of it: nobody can dismiss one, and the result leaves it out.

      notes, ran = [], {}
      found = run_checks(plan_dir, project_root=root, bodies_dir=bodies, sessions=None, at="build", notes=notes, ran=ran)
      left = settle(found, answers_of(spec), ran=ran, sessions=None, bodies_dir=bodies, abbrev="ABC", notes=notes)
* `hit_id(finding)`: `<check>:<12 hexadecimal characters>`, from the SHA-256 of check, field and `command`, with each run of white space as one blank.
  A changed text gives another id, so it opens the warning again. Two equal hits have one id, also in two sessions.
* `answers_of(spec)`: the entries of `plan.answers` and of the `answers` of each task of version 2, as one list.
* `score(plans_dir)`: (the number of outcomes files, {check: `Score(right, wrong, open, marked)`}) over all plans. A repaired hit was right, and a
  dismissed one was wrong. `marked` is true from 15 judged hits on with 95 percent right. A person decides whether such a check may refuse.
* `score_lines(plans_dir)`: the same as lines of text.

An entry of `answers` that closes one hit:

    {"ask": "open-option:1f0c9a7be412", "answer": "dismiss", "reason": "The user chooses at the gate"}

An entry that closes each hit of one check in one place. `about` is a file, a folder, or a session and a field, such as `S01-02 task[0].changes[1]`:

    {"ask": "ledger-pin:*", "about": "docs/archive", "answer": "dismiss", "reason": "The archive keeps its old values"}

It also closes a hit that comes later in the same place. `about` cannot be the whole project. A hit of `hidden-spend` in a comment of a file that a
command reaches is no spending: close it with a dismissal that says so.

The outcomes file has one JSON object per line: `id`, `check`, `session` (several with `, ` between them), `field`, `state`, `reason` and `hash`, the SHA-256
of the text. Nobody rewrites it. A changed hit gets one more line, and the last line of an id counts. The states:

* open: a call found the hit, and no entry closes it
* fixed: it was open, and a call that could find it did not: `ran` names its check, and the call and the check read its sessions
* dismissed: an entry closes it. It keeps this state when its text goes, because the hit was wrong

What it cannot see: whether a reason is true, whether a text went for another cause than the hit, and the text of a finding without `command`, whose
dismissal holds for each later text of the same field.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import contextlib
import hashlib
import json
import os
import posixpath
import re
import time
from collections import Counter, namedtuple
from pathlib import Path

from constants import PLAN_BUILD_DIRNAME
from lint_verification_gates import SEVERITY_ERROR, SEVERITY_WARNING

Score = namedtuple("Score", "right wrong open marked")

CRASHED = "the check crashed"  # how the message of a check begins that ended with an exception
HIT_ID_RE = re.compile(r"[\w-]+:[0-9a-f]{12}")
MANY_RE = re.compile(r"([\w-]+):\*")
SESSION_RE = re.compile(r"(S\d{2,}-\d{2,})\s")
SPRINT_FIELD = re.compile(r"S(\d{2,})(?![\w-])")  # how the field of a hit in a Sprint Plan begins, which has no session
STATES = ("open", "fixed", "dismissed")
JUDGED, RIGHT = 15, 95  # the hits and the percentage from which a check is marked
LOCK_AT, LOCK_SECONDS = 1 << 30, 5  # a byte far behind the text, so that a lock on Windows stops no reader


def _folded(value):
    return " ".join(str(value or "").split())


def _digest(text):
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def hit_id(finding):
    return f"{finding['check']}:{_digest(chr(0).join(_folded(finding.get(key)) for key in ('check', 'field', 'command')))[:12]}"


def answers_of(spec):
    from scaffold_plan import _answers
    return [answer for _where, _place, answer in _answers(spec)]


# ---- the dismissals

def _path(text):
    return posixpath.normpath(text.strip().replace("\\", "/"))


def _is_about(row, about):
    """The file, the folder or the field of an entry holds this hit. Where the system reads two letter cases of a path as one file, so does this."""
    file, place = (os.path.normcase(_path(text)).replace("\\", "/") for text in (str(row.get("file") or ""), about))
    field = " ".join(filter(None, (row.get("session"), row.get("field"))))
    return file == place or file.startswith(f"{place}/") or field == about.strip() or field.startswith((f"{about.strip()}.", f"{about.strip()}["))


def _reasons(hits, errors, answers, notes, covered):
    """The reason that closes each hit, or None, in the order of the hits. `covered` says whether this call could find the hits of an entry."""
    from scaffold_plan import _is_text
    found, idle = [None] * len(hits), []
    for entry in answers or ():
        ask = entry.get("ask") if isinstance(entry, dict) else None
        name = ask.strip() if isinstance(ask, str) else ""
        many = MANY_RE.fullmatch(name)
        if not many and not HIT_ID_RE.fullmatch(name):
            continue  # an answer to a question
        about, reason = entry.get("about"), entry.get("reason")
        if entry.get("answer") != "dismiss":
            notes.append(f"the entry of `answers` for {name} closes nothing. Its `answer` must be the word `dismiss`")
        elif not _is_text(reason) or not reason.strip():
            notes.append(f"the entry of `answers` for {name} closes nothing, because it lacks a `reason`")
        elif many and (not _is_text(about) or _path(about) in (".", "")):
            notes.append(f"the entry of `answers` for {name} closes nothing. Its `about` must name one file, one folder below the project root, or a session and a field, such as `S01-02 task[0]`")
        else:
            closed = [k for k, row in enumerate(hits) if (row["check"] == many[1] and _is_about(row, about) if many else row["id"] == name)]
            for k in closed:
                found[k] = found[k] or _folded(reason)
            if closed and many:
                notes.append(f"one entry of `answers` closes {len(closed)} hit{'' if len(closed) == 1 else 's'} of {many[1]} in {about.strip()}: {_folded(reason)}")
            elif not closed and name in errors:
                notes.append(f"the entry of `answers` for {name} closes nothing, because the finding is an error. Repair the text")
            elif not closed and covered(name, about if many else None):
                idle.append(f"{name} in {about.strip()}" if many else name)
    if idle:
        notes.append(f"these entries of `answers` name no hit of this call: {', '.join(dict.fromkeys(idle))}. Remove an entry whose text changed or went")
    return found


def settle(findings, answers, *, ran, sessions, bodies_dir=None, abbrev=None, notes=None):
    from plan_checks import CHECKS
    notes, ran, read = [] if notes is None else notes, dict(ran), None if sessions is None else set(sessions)
    old = {check["id"] for check in CHECKS if set(check["versions"]) == {1}}
    path = Path(bodies_dir) / f"{abbrev}-outcomes.jsonl" if bodies_dir is not None and abbrev else None
    hits, errors = [], set()
    for row in findings:
        if row["severity"] != SEVERITY_WARNING:
            errors.add(hit_id(row))
            if row["severity"] == SEVERITY_ERROR and str(row.get("message")).startswith(CRASHED):
                ran.pop(row["check"], None)
        elif row["check"] in old:
            place = f"{row['file']}:{row['line']}" if row.get("file") else ""
            notes.append(f"a warning on a session of version 1 opens nothing: {' '.join(filter(None, (row['check'], row.get('session'), place)))}: {row['message']}")
        else:
            hits.append({**row, "id": hit_id(row)})
    held = {}
    if path:
        with contextlib.suppress(OSError):  # `_keep` tells it
            held = _lines(path.read_bytes())

    def covered(name, about):
        """The check of an entry ran, and each session of its hits was read. A session that nobody knows counts as unread."""
        left = ran.get(name.partition(":")[0])
        if left is None or (read is None and not left):
            return left is not None
        if about:
            place = SESSION_RE.match(about.strip())
            return bool(place) and _was_read({"session": place[1]}, read, left)
        return name in held and _was_read(held[name], read, left)

    reasons = _reasons(hits, errors, answers, notes, covered)
    if path is None:
        notes.append("no bodies folder was given, so no outcome of a warning was kept")
    else:
        try:
            _keep(path, _states(hits, reasons), ran, read)
        except OSError as exc:
            notes.append(f"the outcomes of the warnings cannot be kept in {path.as_posix()}: {exc}")
    return [row for row, reason in zip(hits, reasons, strict=True) if reason is None]


# ---- the outcomes file

def _states(hits, reasons):
    """{id: the line of this call}. One open place keeps the whole id open."""
    found = {}
    for row, reason in zip(hits, reasons, strict=True):
        line = found.setdefault(row["id"], {"id": row["id"], "check": row["check"], "session": set(), "field": row.get("field") or "", "state": "dismissed", "reason": "",
                                            "hash": _digest(_folded(row.get("command")))})
        line["session"].add(row.get("session") or "")
        if reason is None:
            line.update(state="open", reason="")
        elif line["state"] == "dismissed":
            line["reason"] = line["reason"] or reason
    return found


def _lines(data):
    """{id: its last line}. A line that is cut or has another form says nothing."""
    found = {}
    for text in data.decode("utf-8", errors="replace").split("\n"):
        with contextlib.suppress(ValueError):
            row = json.loads(text)
            if isinstance(row, dict) and all(isinstance(row.get(key), str) for key in ("id", "check", "session", "state")) and row["state"] in STATES:
                found.pop(row["id"], None)
                found[row["id"]] = row
    return found


def _unread(line, read, left):
    """The sessions of a line that a call did not read. `read` is None for a call that read all of them, and `left` holds those that the check left out."""
    return {name for name in line["session"].split(", ") if name and (name in left or (read is not None and name not in read))}


def _was_read(line, read, left):
    """The call read each place of a line. A line of a Sprint Plan was not read when the check left out a session of this sprint."""
    sprint = None if line["session"] else SPRINT_FIELD.match(str(line.get("field")))
    return not _unread(line, read, left) and not (sprint and any(name.startswith(f"{sprint[0]}-") for name in left))


def _keep(path, now, ran, read):
    """Append one line for each hit whose state, reason or sessions changed."""
    if not now and not path.exists():
        return

    with _opened(path) as file:
        file.seek(0)
        data = file.read()
        held, new = _lines(data), []
        for name, line in now.items():
            former = held.get(name)
            unread = _unread(former, read, ran.get(line["check"], ())) if former and former["state"] != "fixed" else set()
            line = {**line, "session": ", ".join(sorted(filter(None, line["session"] | unread)))}
            if unread and former["state"] == "open":
                line.update(state="open", reason="")  # the open place can stand in a session that this call did not read
            if not former or any(former.get(key) != line[key] for key in ("state", "reason", "session")):
                new.append(line)
        new += [{**line, "state": "fixed", "reason": ""} for name, line in held.items() if name not in now and line["state"] == "open" and line["check"] in ran and _was_read(line, read, ran[line["check"]])]
        if new:
            text = "".join(f"{json.dumps(line, ensure_ascii=False)}\n" for line in new)
            file.write((b"\n" if data and not data.endswith(b"\n") else b"") + text.encode("utf-8", errors="replace"))


@contextlib.contextmanager
def _opened(path):
    """The file, open to read and to append. Another author waits, for a few seconds at most, and closing the file frees it."""
    from file_lock import NO_LOCKS, try_lock
    with path.open("a+b", buffering=0) as file:
        end = time.monotonic() + LOCK_SECONDS
        while True:
            os.lseek(file.fileno(), LOCK_AT, os.SEEK_SET)
            try:
                if try_lock(file.fileno()) or time.monotonic() > end:
                    break
            except OSError as exc:
                if exc.errno not in NO_LOCKS:
                    raise
                break
            time.sleep(0.01)
        yield file


# ---- the score

def score(plans_dir):
    files, counts = sorted((Path(plans_dir) / PLAN_BUILD_DIRNAME).rglob("*-outcomes.jsonl")), {}
    for path in files:
        for line in _lines(path.read_bytes()).values():
            counts.setdefault(line["check"], Counter())[line["state"]] += 1
    found = {}
    for check, row in sorted(counts.items()):
        right, wrong = row["fixed"], row["dismissed"]
        found[check] = Score(right, wrong, row["open"], right + wrong >= JUDGED and right * 100 >= RIGHT * (right + wrong))
    return len(files), found


def score_lines(plans_dir):
    files, found = score(plans_dir)
    lines = [f"files={files} checks={len(found)}"]
    for check, row in found.items():
        judged = row.right + row.wrong
        share = f" ({row.right * 100 // judged} percent right)" if judged else ""
        lines.append(f"SCORE: {check} right={row.right} wrong={row.wrong} open={row.open}{share}{' may refuse, when a person decides so' if row.marked else ''}")
    return lines
