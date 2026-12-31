#!/usr/bin/env python3
"""Test and store the entries of `plan.answers` and `task.answers` of version 2. `scaffold_plan.py` offers these functions again.

An entry answers a question or dismisses the hit of a check. Its `ask` is one of these:

* the id of a question of `plan_questions.QUESTIONS`, of a clause of `SCHEMA_2`, or of the block `plan_checks` of the config. Its `about` names a
  field of the spec or a part of a file, and somebody must have asked the question there.
* the id of a hit, `<check>:<12 hexadecimal characters>`. The id says which text it means, so the entry owes no `about`, and nothing reads one.
* `<check>:*`, for each hit of a check in one place. Its `about` names that place: a file or a folder below the project root, or a session and a
  field, such as `S01-02 task[0].steps[1]`. A file need not exist yet, because the build can write it.

The check is one of `CHECKS` of `plan_checks.py`, a check of the config, or `ledger-pin`. A dismissal holds the word `dismiss` as `answer`, and a `reason`.

Functions:

* `_lint_answers(spec, errors, site, config)`: adds an error for each entry that breaks these rules, and for each wrong entry of the block
  `plan_checks`. An answer to the question of a wrong entry, or a dismissal of its check, gives no second error.
* `_answers(spec)`: `[(where, place, entry)]` for each entry, with the place of the object that holds it. An entry without `about` has an empty text there.
* `store_answers(spec, folder, project_root=None, config=None)`: writes the answers file and returns its path, or None.
* `_without_answers(value)`: a value of the spec without each key `answers`.
* `_plan_changed(about, spec, config, root)`: a task that has started writes the file that an answer is about.

What it cannot see: whether a check still reports the hit of an id. `settle` of `plan_settle.py` names an entry that closes nothing.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import hashlib
import json
import re
from pathlib import Path

import plan_questions

ELSEWHERE = ("ledger-pin",)  # the checks whose hits an entry can dismiss and which stand outside `CHECKS`
IN_SESSION_RE = re.compile(r"(S\d{2,}-\d{2,})(?:\s+(\S.*))?", re.DOTALL)


def _answers(spec):
    """(where, place of the object that holds it, answer) for each answer of a version 2 plan and of its version 2 sessions."""
    import scaffold_plan as sp
    version = spec.get("spec_version", 1)
    found = [(at, (), answer) for at, answer in sp._located(spec, "answers", "plan")] if version == 2 else []
    for sprint_at, sprint in sp._located(spec, "sprints", "plan"):
        for session_at, session in sp._located(sprint, "sessions", sprint_at):
            for task_at, task in sp._located(session, "tasks", session_at) if session.get("spec_version", version) == 2 else ():
                at = re.sub(r"(sprint|session|task)s\[", r"\1[", task_at.removeprefix("plan."))
                found += [(where, sp._place_of(at, ()), answer) for where, answer in sp._located(task, "answers", at)]
    return [(where, base, {"about": "", **answer}) for where, base, answer in found]


def _asked(spec, names, root, config):
    """(the asked questions with these ids, answered or not; the ids of which nobody can say whether they are asked).

    Without a project root the second value holds each question whose condition looks at the project. It also holds the questions of
    a moment whose conditions cannot read a design or the config.
    """
    import scaffold_plan as sp
    from plan_project_checks import project_questions
    questions, asks, unsure = (*plan_questions.QUESTIONS, *project_questions(config)), [], set()
    with sp._work_folder(root or Path.cwd()):
        for moment in dict.fromkeys(question.moment for question in questions if question.id in names):
            looked = set()
            try:
                asks += [ask for ask in plan_questions.owed(spec, moment, answered=True, config=config, looked=looked) if ask.id in names]
            except (plan_questions.DesignError, OSError, UnicodeDecodeError):
                looked = {question.id for question in questions if question.moment == moment}
                unsure |= looked
            unsure |= set() if root else looked
    return asks, unsure


def _asks_for(asks, name, about, base):
    """The asked questions with this id, and the one of them that is about this place, or None."""
    import scaffold_plan as sp
    same, place = [ask for ask in asks if ask.id == name], sp._place_of(about, base)
    return same, next((ask for ask in same if ask.about == about or (place is not None and place in (sp._place_of(ask.about, base), sp._place_of(ask.about, ())))), None)


def _wrong_dismissal(name, answer, spec, checks):
    """What is wrong with an entry that dismisses the hit of a check, or None."""
    import scaffold_plan as sp
    from plan_settle import HIT_ID_RE, MANY_RE
    many, check, about = MANY_RE.fullmatch(name), name.partition(":")[0], answer["about"]
    if check not in checks:
        return f"'ask' names a hit of {sp._quoted(check)}, which is no check. The checks are {', '.join(sorted(checks))}"
    if not many and not HIT_ID_RE.fullmatch(name):
        return (f"'ask' must be the id of a hit as `plan_checks.py` prints it, `{check}:<12 hexadecimal characters>`, or `{check}:*` for each hit in the place "
                f"of 'about', got {sp._quoted(name)}")
    if answer.get("answer") != "dismiss":
        return f"'answer' must be the word `dismiss`, because {name} is the hit of a check. Type the cause into 'reason'"
    if not many:
        return None
    place = "a file, a folder below the project root, or a session and a field, such as `S01-02 task[0]`"
    if not sp._is_text(about) or sp.posixpath.normpath(about.strip().replace("\\", "/")) == ".":
        return f"missing required key 'about', because {name} needs the place of its hits: {place}"
    form = IN_SESSION_RE.fullmatch(about.strip())
    if form and not (form[2] and _in_session(spec, *form.groups())):
        return f"'about' must name {place}, and `{about}` names nothing"
    return None


def _in_session(spec, name, field):
    """A session of version 2 has this field. Only a field of a task is looked up, because a check may name another place in words of its own."""
    import scaffold_plan as sp
    from plan_fields import _session_id, version_of
    for at, sprint in sp._located(spec, "sprints", "plan"):
        for below, session in sp._located(sprint, "sessions", at):
            if _session_id(sprint, session) == name and version_of(spec, session) == 2:
                place = sp._place_of(field, sp._place_of(below.removeprefix("plan."), ())) if field.startswith("task[") else None
                if place is None or sp._field_at(spec, place) is not None:
                    return True
                task = sp._field_at(spec, place[:6])  # without steps nobody read or typed the fields of this task yet
                return bool(task) and isinstance(task[0], dict) and not sp._rows(task[0], "steps")
    return False


def _of_project(config, errors):
    """(the ids of the checks of the config, its questions, the ids of its wrong entries). Each wrong entry gives one error."""
    from plan_project_checks import BLOCK, load_project_checks
    held, broken = load_project_checks(config), set()
    for field, message in held.errors:
        errors.append(f"config.{field}: {message}")
        number = re.search(r"\[(\d+)\]", field)
        entry = config[BLOCK][int(number[1])] if number else None
        broken |= {entry["id"]} if isinstance(entry, dict) and isinstance(entry.get("id"), str) else set()
    checks = {check["id"] for check in held.checks}
    return checks, held.questions, broken - checks - {question.id for question in held.questions}


def _lint_answers(spec, errors, site, config):
    """Each answer of version 2: a known question, a place that exists, and a question that somebody asked. A condition reads
    the whole spec, so nobody can say what is asked while the spec has another error."""
    import scaffold_plan as sp
    clean = not errors
    checks, added, broken = _of_project(config, errors)
    moments = {question.id: question.moment for question in (*plan_questions.QUESTIONS, *added)}
    known, rows = sp._question_ids() | moments.keys(), [row for row in _answers(spec) if sp._is_text(row[2].get("ask"))]
    hits = [row for row in rows if ":" in row[2]["ask"]]
    if hits:
        import plan_checks
        checks |= {check["id"] for check in plan_checks.CHECKS} | {*ELSEWHERE}
        broken -= checks  # a wrong entry can have the id of a check of the plugin
    for where, _base, answer in hits:
        name = answer["ask"].strip()
        if name.partition(":")[0] not in broken and (wrong := _wrong_dismissal(name, answer, spec, checks)):
            errors.append(f"{where}: {wrong}")
    rows = [row for row in rows if ":" not in row[2]["ask"] and (row[2]["ask"] in known or row[2]["ask"] not in broken)]
    # Without a project root no design file is read, so the questions about a design stay out of this test.
    judged = {row[2]["ask"] for row in rows if clean and row[2]["ask"] in moments and (site.root or moments[row[2]["ask"]] != "design")}
    asks, unsure = _asked(spec, judged, site.root, config) if judged else ([], set())
    judged -= unsure
    for where, base, answer in rows:
        name, about = answer["ask"], answer.get("about")
        if name not in known:
            errors.append(f"{where}: 'ask' must be the id of a question, one of {', '.join(sorted(known))}, or the id of a hit of a check, "
                          f"`<check>:<12 hexadecimal characters>`, got {sp._quoted(name)}")
        elif about == "" and name not in sp._question_ids():  # the schema does not know the questions of the config
            errors.append(f"{where}: missing required key 'about' (owed when `ask` names a question)")
        if name not in known or not sp._is_text(about):
            continue
        same, asked = _asks_for(asks, name, about, base)
        place = sp._place_of(about, base)
        if not asked and not (place is not None and sp._field_at(spec, place)) and sp._unit_text(about, site.root) is None:
            if sp._plan_changed(about, spec, config, site.root):
                continue  # the text went with the work of the plan, and the question about it went too
            errors.append(f"{where}: 'about' must be the path of a field, such as `steps[0].reads`, or a part of a file, such as "
                          f"`docs/guide.md ## Rows`, and `{about}` names nothing")
        elif name in judged and not same:
            errors.append(f"{where}: 'ask' answers {name}, which nobody asked, because its condition does not hold in this spec. Remove the answer")
        elif name in judged and not asked:
            errors.append(f"{where}: 'about' is {about}, and {name} is asked about {', '.join(dict.fromkeys(ask.about for ask in same))}")


def _plan_changed(about, spec, config, root):
    """A task of the plan that has started writes the file that an answer is about."""
    import scaffold_plan as sp
    from plan_fields import _walk
    from plan_source_rules import _begun
    form = sp.UNIT_RE.fullmatch(about.strip())
    tasks = list(_walk(spec, config, root)) if form and root else []
    return bool(tasks) and _begun(form["path"], tasks)


def is_wide(place):
    """The place holds whole tasks: the plan, a sprint, a session, or a list of them. Nearly each edit changes its text, so an answer about it holds
    until the words or the evidence of its question change."""
    return place is not None and (not place or place[0] == "sprints" and len(place) < 6 and (isinstance(place[-1], int) or place[-1] in ("sprints", "sessions", "tasks")))


def _without_answers(value):
    if isinstance(value, dict):
        return {key: _without_answers(below) for key, below in value.items() if key != "answers"}
    return [_without_answers(below) for below in value] if isinstance(value, list) else value


def store_answers(spec, folder, project_root=None, config=None):
    """Write one line per answer of a lint-clean spec into `{Abbrev}-answers.jsonl` in `folder`, and return its path.

    A line is an object with `at` (the place of the answer), `ask`, `about`, `question` (its words), `evidence` (what owes
    it), `answer`, `reason` and `hash`. `question` and `evidence` are empty for an id that only the schema holds. `hash` is
    the SHA-256 of the text that the answer is about: the value of a field, the object around an absent field, or a part of a
    file. It leaves the answers out. For a place that holds whole tasks it is the hash of `question` and `evidence`. The id of
    a hit holds the text already, so its line has the hash of an empty text.
    A spec without answers gets no new file and returns None, and an old file is emptied.
    """
    import scaffold_plan as sp
    root, lines = Path(project_root) if project_root else Path.cwd(), []
    rows, path = _answers(spec), Path(folder) / f"{spec['abbrev']}-answers.jsonl"
    if not rows and not path.exists():
        return None
    asks, _unsure = _asked(spec, {answer["ask"] for _where, _base, answer in rows}, root, config)
    for where, base, answer in rows:
        about = answer["about"]
        _same, ask = _asks_for(asks, answer["ask"], about, base)
        place = sp._place_of(about, base)
        field = sp._field_at(spec, place) if place is not None else None
        if ":" in answer["ask"]:  # the hit of a check
            text = ""
        elif is_wide(place):
            text = f"{ask.words}\n{ask.seen}" if ask else ""
        elif field:
            text = json.dumps(_without_answers(field[1] if field[0] is None else field[0]), ensure_ascii=False, sort_keys=True)
        else:
            text = sp._unit_text(about, root) or (ask.seen if ask else "")
        lines.append(json.dumps({
            "at": where, "ask": answer["ask"], "about": about, "question": ask.words if ask else "", "evidence": ask.seen if ask else "",
            "answer": answer["answer"], "reason": answer.get("reason", ""), "hash": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        }, ensure_ascii=False) + "\n")
    path.write_bytes("".join(lines).encode("utf-8"))
    return path
