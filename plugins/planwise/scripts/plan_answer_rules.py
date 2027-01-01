#!/usr/bin/env python3
"""Test and store the entries of `plan.answers` and `task.answers` of version 2, and test the design files. `scaffold_plan.py` offers these functions again.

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
* `_lint_design(...)`: the design files of the plan, by the rules under "Design" in the docstring of `plan_schema_2.py`. `_lint_empty` tests a sprint and a session without work.
* `_place_of(text, base)`, `_field_at(spec, place)`, `_unit_text(...)`: the place, the value and the text that an answer is about.

What it cannot see: whether a check still reports the hit of an id. `settle` of `plan_settle.py` names an entry that closes nothing.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import contextlib
import hashlib
import json
import os
import re
from pathlib import Path

import plan_questions
from markdown_parser import fenced_lines, split_row_cells
from plan_schema_2 import SCHEMA_2
from plan_spec_base import (
    TEXT_ENDINGS,
    _is_text,
    _is_texts,
    _path_fault,
    _plan_tasks,
    _quoted,
    _rows,
)
from scaffold_render import is_int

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


def _lint_empty(spec, errors, version):
    """A sprint without a session and a session without a task, unless a deferral names it in `owed_to`."""
    owed = {item.get("owed_to") for item in _rows(spec, "items") if item.get("kind") == "deferral" and _is_text(item.get("owed_to"))}

    def test(obj, key, at, *numbers):
        if obj.get(key) != [] or not all(is_int(n) for n in numbers):
            return
        name = "S" + "-".join(f"{n:02d}" for n in numbers)
        if not owed & {name, f"{spec.get('abbrev')}-{name}", f"{spec.get('abbrev')}-META-{name}"}:
            errors.append(f"{at}: '{key}' is empty, and no deferral names {name} in `owed_to`")

    for si, sprint in enumerate(spec["sprints"]):
        if not isinstance(sprint, dict):
            continue
        if version == 2:
            test(sprint, "sessions", f"sprint[{si}]", sprint.get("number"))
        for ei, session in enumerate(sprint["sessions"] if isinstance(sprint.get("sessions"), list) else []):
            if isinstance(session, dict) and session.get("spec_version", version) == 2:
                test(session, "tasks", f"sprint[{si}].session[{ei}]", sprint.get("number"), session.get("number"))


# ---- the design of version 2, and the answers to its questions

NO_DESIGN_RE = re.compile(r"none because [^\s{<].*", re.DOTALL)
# The text behind `wins:` says that no rule wins over another one.
_BOTH_RULES = r"(?:them|these|those|(?:the|these|those)\s+(?:(?:two|three)\s+)?rules?|(?:the\s+)?(?:two|both))"
_CLASHES = r"(?:wins?|clash(?:es)?|conflicts?|appl(?:y|ies)|stands?)"
NO_WINNER_RE = re.compile(
    rf"\W*(?:(?:there\s+(?:is|are)\s+)?(?:none|nobody|nothing|neither|n/?a|not\s+applicable|no\s+(?:rules?|one|winners?|conflicts?|clash(?:es)?|need))"
    rf"(?:\s+(?:of|between|among)\s+{_BOTH_RULES})?(?:\s+(?:rule\s+)?{_CLASHES}(?:\s+(?:over\s+)?(?:another|the\s+others?|any\s+other|each\s+other)(?:\s+(?:one|rule))?)?)?"
    rf"|(?:they|{_BOTH_RULES})\s+(?:do\s+not|don't|never|cannot)\s+(?:clash|conflict))"
    r"(?:\W*|\W*(?:[,.;:]|\sbecause\b).*)", re.IGNORECASE | re.DOTALL)
WINS_RE = re.compile(r"\s*(?:[-*+]\s+)?(?:\*\*)?wins(?:\*\*)?\s*:(?:\*\*)?\s*(.*)", re.IGNORECASE)


@contextlib.contextmanager
def _work_folder(folder):
    """Work in this folder for a while, because `plan_questions` reads each path from the working folder."""
    before = os.getcwd()
    os.chdir(folder)
    try:
        yield
    finally:
        os.chdir(before)


def _flat(text):
    return " ".join(text.split())


def _heading_words(text):
    return text.strip().strip("#").strip().strip("`*").strip()


def _lint_design(spec, errors, site, design_parts, config=None):
    """The design files of the plan: each open question, each line that no item cites, and on demand each part that
    nothing names. Without a project root no file is read. `_keys` tested the form of the value."""
    design, root = spec.get("design"), site.root or Path.cwd()
    if _is_text(design) and re.match(r"\s*none\b", design, re.IGNORECASE):
        if not NO_DESIGN_RE.fullmatch(design.strip()):
            errors.append(f"plan.design: name the design files, or write `none because <reason>`, got {_quoted(design)}")
        return
    files = [design] if _is_text(design) else design if _is_texts(design) else []
    faults = [f"plan.design: {fault}: {_quoted(path)}. Name one design file per entry, or write `none because <reason>`"
              for path in files if (fault := _path_fault(path, root))]
    if site.root:
        faults = faults or [f"plan.design: {path} is no file" for path in files if not (root / path).is_file()]
    errors += faults
    if faults or not files or not site.root:
        return
    try:
        with _work_folder(root):
            asks = plan_questions.missing_answers(files, config)
            designs = [plan_questions.read_design(path) for path in files]
    except plan_questions.DesignError as error:
        errors += [f"plan.design: {fault}" for fault in error.errors]
        return
    except (OSError, UnicodeDecodeError) as error:
        errors.append(f"plan.design: a design file or the config cannot be read: {_flat(str(error))}")
        return
    errors += [f"plan.design: {ask.line()}" for ask in asks]
    sources = [(item["source"]["path"], item["source"]["part"]) for item in _rows(spec, "items") if isinstance(item.get("source"), dict)
               and _is_text(item["source"].get("path")) and _is_text(item["source"].get("part"))]
    # A change names a part by its heading alone, or behind the path of the design file.
    named_by = [name for task in _plan_tasks(spec) for change in _rows(task, "changes") if _is_text(change.get("design"))
                for file, _mark, heading in [change["design"].strip().partition("#")]
                for name in (("", _heading_words(change["design"])), (file.strip(), _heading_words(heading)))]
    names = [part.name for one in designs for part in one.parts]
    for one in designs:
        text = _flat((root / one.path).read_text(encoding="utf-8-sig"))
        parts = [part for path, part in sources if _on_disk_same(root, path, one.path)]
        # Words that stand in more than one place of the file do not say which line they cite.
        quotes = [words for part in parts if not part.lstrip().startswith("#")
                  and text.count(words := _flat(part).removeprefix('"').removesuffix('"')) == 1]
        for name in ("binding-rules", "open-choice"):
            errors += [f"plan.design: {one.path}: no item cites this line of `{name}`: {line}. Add an item whose `source.path` is the file "
                       "and whose `source.part` quotes words that stand in this line only"
                       + (". When no rule wins, write `none because <reason>` behind `wins:`" if WINS_RE.fullmatch(line) else "")
                       for line in _answer_lines(one.answers.get(name, "")) if not any(words in line for words in quotes)]
        if design_parts:
            named = {_heading_words(part) for path, part in sources if part.lstrip().startswith("#") and _is_design(root, one, path)}
            # A name that two parts bear says of neither one that a task builds it.
            named |= {heading for path, heading in named_by if (_is_design(root, one, path) if path else names.count(heading) == 1)}
            errors += [f"plan.design: {one.path}#{part.name}: no item names this part in `source.part` and no change names it in `design`, "
                       "so no task builds it. Name it by its path and its heading" for part in one.parts
                       if part.name not in named and not any(words in _flat(part.text) for words in quotes)]


def _is_design(root, design, path):
    """A path names a design file, or the design to which this file holds the answers."""
    return _on_disk_same(root, path, design.path) or bool(design.answers_for) and any(
        _on_disk_same(folder, path, design.answers_for, root) for folder in (root, (root / design.path).parent))


def _on_disk_same(folder, path, other, root=None):
    """True when `path`, from the project root, and `other`, from `folder`, name one file."""
    return os.path.normcase(os.path.abspath(Path(root or folder) / path)) == os.path.normcase(os.path.abspath(Path(folder) / other))


def _answer_lines(answer):
    """The lines of an answer that hold a rule, a winner or an open choice, each on one line."""
    lines = re.sub(r"<!--.*?-->", "", answer, flags=re.DOTALL).splitlines()
    found, table, wins, fenced = [], [], None, fenced_lines(lines)
    for k, line in enumerate(lines):
        starts = WINS_RE.fullmatch(line) if k not in fenced else None
        # A bar alone makes no table: its first row has the line of dashes below it.
        opens = "|" in line and k + 1 < len(lines) and re.fullmatch(r"[\s|:-]*-[\s|:-]*", lines[k + 1])
        table = [*table, line] if "|" in line and k not in fenced and not starts and (table or opens) else []
        if starts:
            wins = None
            if not NO_WINNER_RE.fullmatch(starts[1]):
                found.append(_flat(line))
                wins = len(found) - 1
        elif table or not line.strip() or k in fenced:
            wins = None
        elif wins is not None:
            found[wins] = _flat(f"{found[wins]} {line}")
        if len(table) > 2 and {_heading_words(cell).lower() for cell in split_row_cells(table[0])} & {"limits", "choice"}:
            found.append(_flat(line))
    return found


# The first word of a field path that names the object around an answer: the length of the place of that object.
AROUND = {"plan": 0, "sprint": 2, "session": 4, "task": 6}
LISTS = {"sprint": "sprints", "session": "sessions", "task": "tasks"}
UNIT_RE = re.compile(r'(?P<path>[^\s#"\[\]]+)(?:\s*#+\s*(?P<heading>\S.*)|\s+"(?P<words>.*\S.*)")?', re.DOTALL)


def _place_of(about, base):
    """The place of a field path in the spec, as a tuple of keys and indexes, or None when the text is no path. The place of the
    plan itself is the empty tuple.

    A path starts at the object that holds the answer, whose place is `base`, or at the plan as in an error of the lint.
    """
    if not re.fullmatch(r"\w+(?:\[\d+\])?(?:\.\w+(?:\[\d+\])?)*", about):
        return None
    steps = [int(number) if number else word for word, number in re.findall(r"([A-Za-z_]\w*)|\[(\d+)\]", about)]
    if not steps:
        return None
    indexed = steps[1:] and isinstance(steps[1], int)
    if steps[0] in AROUND and not indexed:
        size = AROUND[steps.pop(0)]
        if size > len(base):
            return None
        base = base[:size]
        if not steps:
            return base
    elif steps[0] in ("sprint", "sprints"):
        base = ()
    if len(base) < 6:
        steps = [LISTS.get(step, step) if isinstance(below, int) else step for step, below in zip(steps, [*steps[1:], None], strict=True)]
    return (*base, *steps)


def _field_at(spec, place):
    """(value, the nearest object around it) of a place in a version 2 spec, or None when the place names no field.

    The value of a field that is absent is None, and its key must stand in the schema.
    """
    kind, value, holder = "plan", spec, spec
    for step in place:
        if isinstance(step, int):
            if not isinstance(value, list) or step >= len(value):
                return None
            value = value[step]
        else:
            form = SCHEMA_2.get(kind, {}).get(step, (None,))[0]
            if value is None and kind:  # an absent object still has the fields of its kind
                value = {}
            if not isinstance(value, dict) or (step not in value and step not in SCHEMA_2.get(kind, {})):
                return None
            value = value.get(step)
            below = re.search(r"([\[{])(.+)[\]}]", form) if isinstance(form, str) else None
            kind = below[2] if below else {"sprints": "sprint", "sessions": "session", "tasks": "task"}.get(step) if form is None else None
            if value is None and below and below[1] == "[":
                kind = None
        holder = value if isinstance(value, dict) else holder
    return value, holder


def _unit_text(about, root):
    """The text of a file, of one of its sections or of the paragraph around quoted words, or None when `about` names none.

    Without a project root nobody can look, so each text that has the form of a unit gives an empty text.
    """
    form = UNIT_RE.fullmatch(about.strip())
    if not form:
        return None
    path, heading, words = form["path"], form["heading"], form["words"]
    if not root:
        return "" if heading or words or "/" in path or Path(path).suffix.lower() in TEXT_ENDINGS else None
    if not (root / path).is_file():
        return None
    text = (root / path).read_text(encoding="utf-8-sig", errors="replace")
    if words:
        return next((part for part in re.split(r"\n\s*\n", text) if _flat(words) in _flat(part)), None)
    if not heading:
        return text
    lines, level, found = text.splitlines(), 0, []
    fenced = fenced_lines(lines)
    for k, line in enumerate(lines):
        title = re.match(r"(#{1,6})\s+(.*)", line) if k not in fenced else None
        if title and level and len(title[1]) <= level:
            break
        if title and not level and _heading_words(title[2].split("<!--")[0]) == _heading_words(heading):
            level = len(title[1])
        if level:
            found.append(line)
    return "\n".join(found) if found else None
