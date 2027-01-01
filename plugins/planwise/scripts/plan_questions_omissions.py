"""The questions about what a plan leaves out: fields, rules, moved facts, neighbors and descriptions. `plan_questions.py` holds the whole list.

A condition reads the typed fields, the files that stand today, the last fields copy of a session and the stored answers. `absent-fields` takes
its rows from the clauses of `SCHEMA_2` in `scaffold_plan.py`. `OWED_WHEN` holds the words of each condition and the part of it that code can test.

What nobody can see here: prose that says a thing in other words, a document that lists files without their endings, and a step whose text does
not say that it repeats.
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Callable
from functools import cache
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode = True

from plan_question_commands import command_of, commands_of, only_reads, stages
from plan_question_types import (
    FILE_NAME,
    REASON,
    Hit,
    Question,
    Subject,
    TaskAt,
    all_tasks,
    answers_to,
    blank,
    checks_of,
    criteria_of,
    design_files,
    files_in,
    hit_of,
    is_new,
    is_text,
    lacking,
    names_nobody,
    needs_reason,
    new_tasks,
    place_of,
    plain,
    read_table,
    rows_of,
    sample,
    steps_of,
    text_of,
    texts_of,
    within,
    words_of,
)
from plan_questions_spec import (
    NUMBER_WORDS,
    _design_parts,
    _parts_of,
    _quote,
    _statement,
)
from plan_questions_tasks import (
    _changes_of,
    _homes,
    _names_in,
    _outputs,
    _quoted,
    _short,
    _shown_step,
    _speaks_of,
    _strings,
    _uses,
)

_SPAN = re.compile(r"`([^`\n]+)`")


def _names(name: str, text: str) -> bool:
    """True when a text holds this id, name or path as a whole."""
    return bool(re.search(rf"(?<![\w.-]){re.escape(name)}(?![\w-]|\.\w)", text))


def _says_none(answer: str) -> bool:
    return bool(re.match(r"\W*none\b", answer, re.IGNORECASE))


def _session_of(task: TaskAt) -> str:
    return task.at.rpartition(".")[0]


def _is_code(path: str) -> bool:
    from scaffold_plan import path_kind

    return path_kind(path) == "code"


# --- Fields that are absent ---

_REPEATS = re.compile(
    r"\b(?:twice|thrice|again|repeat\w*|re-?runs?|re-?running|times|each|every|both|per|until|loops?|median|average|mean|samples?|arms?|several|many|flaky|stable)\b"
    r"|\b(?:\d+|two|three|four|five|six|seven|eight|nine|ten)\s+(?:\w+\s+)?(?:runs|launches|calls|rounds|tries|attempts)\b", re.IGNORECASE)
_LINE_ENDS = re.compile(r"\bline[ -]?(?:end|break)\w*|\bcrlf\b|\beol\b|carriage return|\bnewlines?\b|dos2unix|unix2dos|\bLF\b", re.IGNORECASE)
_PROVES = re.compile(r"\b(?:checks?|verif\w+|lints?|tests?|confirm\w*|prov(?:es?|ing))\b", re.IGNORECASE)
_JUDGES = re.compile(r"\b(?:judg\w+|review\w*|classif\w+|verdicts?|blind\w*|rat(?:e|es|ing)|grad(?:e|es|ing))\b", re.IGNORECASE)
_COMPARES = re.compile(r"\b(?:diff|cmp|comm|compare\w*|baseline|before|earlier|previous|unchanged|than|HEAD|same as)\b", re.IGNORECASE)
_DEFINES = re.compile(r"^\s*(?:(?:export|default|public|async)\s+)*(?:def|function|class|const|func|fn)\s+\w+", re.MULTILINE)
_ONE_NAME = re.compile(r"\W*[\w.-]+(?:\([^)\n]*\))?\W*")


def _runs_unseen(row: dict, _up: dict) -> bool:
    """True for a command that the build does not run, because it does more than read, or for a check without a command."""
    if not is_text(row.get("command")):
        return is_text(row.get("method"))
    parts = stages(row["command"])
    return not parts or not all(map(only_reads, parts))


def _all_texts(row) -> str:
    """Each text below an object, sentences included, without the answers."""
    if isinstance(row, dict):
        return "\n".join(_all_texts(value) for key, value in row.items() if key != "answers")
    return "\n".join(map(_all_texts, row)) if isinstance(row, list) else str(row)


def _unexplained_order(_row: dict, up: dict) -> bool:
    task, tasks = up["at"], [task for task, _new in all_tasks(up["spec"])]
    earlier = tasks[:tasks.index(task)]
    own = [*_uses(up["spec"], task), *(out["path"] for _at, out in _outputs(task))]
    return bool(earlier) and not any(_speaks_of(text, out["path"], other, task) for other in earlier for _at, out in _outputs(other) for text in own)


def _made_by_a_task(fact: dict, up: dict) -> bool:
    if fact.get("kind") == "handoff":
        return False
    values = fact.get("value") if isinstance(fact.get("value"), list) else [fact.get("value")]
    values = [value for value in values if is_text(value)]
    for task in new_tasks(up["spec"]):
        made = [out["path"] for _at, out in _outputs(task) if out.get("action") == "create"]
        texts = [*made, *(text_of(change, "new") for change in rows_of(task.row, "changes")), *(text_of(part, "name") for _at, out in _outputs(task) for part in rows_of(out, "holds"))]
        if any(_names(value, text) for value in values for text in texts) or any(_names(path, text_of(fact, "command")) for path in made):
            return True
    return False


def _checked_early(step: dict, up: dict) -> bool:
    checks = [check for _at, criterion in criteria_of(up["at"]) for check in rows_of(criterion, "checks")]
    commands = [command_of(up["at"], check) for check in checks]
    return bool(checks) and (bool(_PROVES.search(text_of(step, "text"))) or any(text_of(run, "command") in commands for run in rows_of(step, "runs")))


def _no_finding(item: dict, up: dict) -> bool:
    from scaffold_plan import _postponed_finding

    return item.get("kind") == "deferral" and not _postponed_finding(item, {"config": up["settings"]()})


def _always(_row: dict, _up: dict) -> bool:
    return True


# {(kind of object, key): (when the field is owed, the part of this that code can test)}
OWED_WHEN: dict[tuple[str, str], tuple[str, Callable[[dict, dict], bool]]] = {
    ("plan", "parallel_pairs"): ("two sprints run at the same time", lambda row, up: len(rows_of(row, "sprints")) > 1),
    ("plan", "dependencies"): ("this plan and another one touch one path, or this plan needs a state that the other one leaves", _always),
    ("item", "scope"): ("the item binds less than the whole plan", lambda row, up: row.get("kind") != "deliverable" and len(
        [session for sprint in rows_of(up["spec"], "sprints") for session in rows_of(sprint, "sessions")]) > 1),
    ("item", "finding"): ("the item postpones a finding", _no_finding),
    ("item", "forbids"): ("the item bars a command", lambda row, up: row.get("kind") in ("rule", "constraint", "guardrail") and bool(
        re.search(r"\b(?:never|not|only)\b", text_of(row, "statement") or _quote(row)[1], re.IGNORECASE))),
    ("fact", "made_by"): ("a task creates the value", _made_by_a_task),
    ("fact", "tool"): ("the build does not run the command and the answer can change with the version", _runs_unseen),
    ("sprint", "sources"): ("the sprint has an Execution Input", _always),
    ("input", "part"): ("the input takes less than the whole file", _always),
    ("session", "gates"): ("the session waits for the user", _always),
    ("task", "blind_to"): ("the task judges without a value that it must not see", lambda row, up: bool(row.get("verdicts")) or bool(
        _JUDGES.search(" ".join([text_of(row, "title"), *(text_of(step, "text") for step in rows_of(row, "steps"))])))),
    ("task", "depends_on"): ("an earlier task must come first, and no read, fact or output explains the order", _unexplained_order),
    ("output", "section"): ("the task may change only a part of the file", lambda row, up: row.get("action") == "edit" and not text_of(row, "path").endswith("/")),
    ("output", "line_ends"): ("the task converts the line ends on purpose", lambda row, up: row.get("action") != "delete" and bool(_LINE_ENDS.search(_all_texts(up["at"].row)))),
    ("step", "checks"): ("the step runs a check before the After block", _checked_early),
    ("run", "tool"): ("the build does not run the command and the answer can change with the version", _runs_unseen),
    ("run", "times"): ("the step expects to run the command more than once", lambda row, up: bool(_REPEATS.search(text_of(up["step"], "text")))),
    ("check", "tool"): ("the build does not run the check and the answer can change with the version", _runs_unseen),
    ("check", "reads"): ("the program reads a file that the command does not name", lambda row, up: is_text(row.get("command")) and _runs_unseen(row, up)),
    ("check", "base"): ("the check compares with a state other than the base commit of the session", lambda row, up: bool(
        _COMPARES.search(" ".join([text_of(row, "command"), text_of(row, "method"), text_of(up["criterion"], "text")])))),
    ("claim", "tool"): ("the build does not run the command and the answer can change with the version", _runs_unseen),
    ("change", "wired_at"): ("other files use the new name", lambda row, up: row.get("kind") not in ("remove", "shorten", "design") and bool(
        _DEFINES.search(text_of(row, "new")) or row.get("kind") not in ("change text", "change setting") and _ONE_NAME.fullmatch(text_of(row, "new")))),
}


def asked_fields() -> set[tuple[str, str]]:
    """(kind of object, key) of each field whose clause in the field rules holds this question."""
    from scaffold_plan import ASKED, SCHEMA_2

    return {(kind, key) for kind, keys in SCHEMA_2.items() for key, (_form, *clauses) in keys.items() if ASKED in clauses}


def _objects(row: dict, kind: str, at: str, up: dict):
    """(kind, path, object, the objects around it) of an object and of each one below it. A task is no part of its session here."""
    from scaffold_plan import SCHEMA_2

    up = {**up, kind: row}
    yield kind, at, row, up
    for key, (form, *_clauses) in SCHEMA_2[kind].items():
        below = re.search(r"[\[{](.+)[\]}]", form) if isinstance(form, str) else None
        word = below[1] if below else {"sprints": "sprint", "sessions": "session"}.get(key)
        if not word:
            continue
        name = f"{at}.{key}".lstrip(".") if below else f"{at}.{word}".lstrip(".")
        if isinstance(row.get(key), dict):
            yield from _objects(row[key], word, name, up)
        elif isinstance(row.get(key), list):
            for n, one in enumerate(row[key]):
                if isinstance(one, dict):
                    yield from _objects(one, word, f"{name}[{n}]", up)


def _absent(rows) -> dict[str, str]:
    """{the path of an absent field: when it is owed}, where the part of the condition that code can test holds."""
    asked, found = asked_fields(), {}
    for kind, at, row, up in rows:
        for own, key in asked:
            words, test = OWED_WHEN.get((own, key), ("only the author knows it", _always))
            if own == kind and row.get(key) in (None, "", [], {}) and test(row, up):
                found[f"{at}.{key}".lstrip(".")] = words
    return dict(sorted(found.items()))


def _build_folder(subject: Subject) -> str:
    """The folder with the spec, the bodies files and the stored answers of this plan, or an empty text."""
    from constants import PLAN_BUILD_DIRNAME

    config = subject.settings()
    folder = config.get("_plan_build_dir") or (Path(config["_plans_dir"]) / PLAN_BUILD_DIRNAME if config.get("_plans_dir") else None)
    return _from_here(Path(folder) / subject.spec["plan_name"]) if folder and is_text(subject.spec.get("plan_name")) else ""


def _from_here(path) -> str:
    try:
        return Path(os.path.relpath(path)).as_posix()
    except ValueError:  # The path stands on another drive.
        return Path(path).as_posix()


def _task_names(spec: dict, at: str) -> list:
    """The names of the sprint, the session and the task at a place such as `sprint[0].session[0].task[1]`, or none."""
    names, holder = [], spec
    for key, number in re.findall(r"(sprint|session|task)\[(\d+)\]", at):
        holder = rows_of(holder, f"{key}s")[int(number)]
        names.append(holder.get("name"))
    return names


def _stored_fields(subject: Subject, about: str, answer: str) -> set[str] | None:
    """The fields that this answer was given for, or None when no build stored it. `store_answers` writes the evidence of each answer."""
    folder = _build_folder(subject)
    found, own = None, _task_names(subject.spec, about)
    for line in (subject.text(f"{folder}/{subject.spec.get('abbrev')}-answers.jsonl") or "").split("\n") if folder else ():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("ask") == "absent-fields" and row.get("answer") == answer:
            holder = re.match(r"(sprint\[\d+\]\.session\[\d+\]\.task\[\d+\])\.", str(row.get("at")))
            place = place_of(str(row.get("about")), holder[1] if holder else "")
            # A task can stand at another place since then, so its names count when the line has them.
            if (row["names"] == own and holder and place == holder[1]) if row.get("names") and own else about in (row.get("about"), place):
                found = {field for new, field in re.findall(r"(?:^|; )(new: )?([\w.\[\]]+), when ", str(row.get("evidence"))) if not new}
    return found


def _absent_hit(subject: Subject, about: str, fields: dict[str, str]) -> Hit:
    """The hit about all absent fields of one holder. A field that joined the list after its answer was stored is marked as new until the
    answer changes, so a later build that stores the longer list does not settle it."""
    spec = subject.spec
    given = next((text for named, place, text in answers_to(spec, "absent-fields") if about in (named, place) and not blank(text)), "")
    stored = _stored_fields(subject, about, given) if given else None
    new = [field for field in fields if stored is not None and field not in stored and field not in given]

    def lacks(answer: str) -> list[str]:
        if not re.match(r"\W*none holds\b", answer, re.IGNORECASE):
            return ["each field whose condition holds, and then the answer `none holds` for the others"]
        return [f"an answer that also names {', '.join(f'`{field}`' for field in new)}, because the list has grown since `{answer}`"] if new else []

    listed = "; ".join(f"{'new: ' if field in new else ''}{field}, when {words}" for field, words in fields.items())
    return hit_of(spec, "absent-fields", about, {"field and condition": listed}, lacks)


def _absent_in_plan(subject: Subject) -> list[Hit]:
    spec = subject.spec
    fields = _absent(_objects(spec, "plan", "", {"spec": spec, "settings": subject.settings})) if is_new(spec) else {}
    return [_absent_hit(subject, "plan", fields)] if fields else []


def _absent_in_tasks(subject: Subject) -> list[Hit]:
    found = {task.at: _absent(_objects(task.row, "task", "", {"spec": subject.spec, "settings": subject.settings, "at": task})) for task in new_tasks(subject.spec)}
    return [_absent_hit(subject, at, fields) for at, fields in found.items() if fields]


# --- Rules and items ---

def _in_scope(item: dict, task: TaskAt) -> bool:
    """An item without a scope binds the session in front of its id, or else each task."""
    from plan_fields import SESSION_PREFIX_RE

    own = SESSION_PREFIX_RE.match(str(item.get("id")))
    scope = re.search(r"\bS?0*(\d+)(?:-0*(\d+))?$", text_of(item, "scope") or (own[1] if own else ""))
    numbers = task.id.rpartition("-S")[2].split("-")
    return not scope or all(own is None or own.zfill(2) == number for own, number in zip(scope.groups(), numbers, strict=False))


def _binds_lacks(tasks: list[TaskAt]) -> Callable[[str], list[str]]:
    def lacks(answer: str) -> list[str]:
        if re.match(r"\W*binds no step\b", answer, re.IGNORECASE):
            return [] if re.search(REASON, answer, re.IGNORECASE) else ["the reason, as `binds no step because ...`"]
        steps = {str(n) for task in tasks for n, _at, _step in steps_of(task)}
        ids = {f"C{n}" for task in tasks for n, _row in enumerate(criteria_of(task), 1)}
        ids |= {str(row["id"]) for task in tasks for _at, criterion in criteria_of(task) for row in (criterion, *rows_of(criterion, "checks")) if row.get("id")}
        problems = [] if set(re.findall(r"\bstep\s+(\d+)\b", answer, re.IGNORECASE)) & steps else ["a step of the task, as `step <n>`"]
        if not any(_names(own, answer) for own in ids):
            problems.append("the id of the check or the criterion that fails")
        return [f"{' and '.join(problems)}, or `binds no step because ...`"] if problems else []
    return lacks


def _rule_binds(subject: Subject) -> list[Hit]:
    from scaffold_plan import _repo_of, file_kinds

    spec, hits, sessions = subject.spec, [], {}
    items = [(f"items[{n}]", item) for n, item in enumerate(rows_of(spec, "items") if is_new(spec) else []) if item.get("kind") in ("constraint", "guardrail")]
    for task in new_tasks(spec):
        sessions.setdefault(_session_of(task), []).append(task)
    for at, tasks in sessions.items():
        a, b = map(int, re.findall(r"\d+", at))
        waits = rows_of(rows_of(rows_of(spec, "sprints")[a], "sessions")[b], "gates")
        kinds = {task.at: tuple(sorted({kind for _at, out in _outputs(task) for kind in file_kinds(out)})) for task in tasks}
        open_ = {}
        for task in tasks:
            proofs = [text for _at, criterion in criteria_of(task) for text in (*texts_of(criterion, "covers"), *_strings(rows_of(criterion, "checks")))]
            proofs += [text for gate in waits if gate.get("before") in (task.id, "session end") for text in (*_strings(gate), text_of(gate, "hands"))]
            around = {"site": SimpleNamespace(root=Path.cwd()), "config": subject.settings()} if _outputs(task) else {}
            for repo in {found[0]: found[1] for _at, out in _outputs(task) if (found := _repo_of(out["path"], around))}.values():
                own = [*proofs, *(text_of(gate, "command") for gate in rows_of(repo, "gates"))]
                for rule in texts_of(repo, "rules"):
                    if not any(_names(name, text) for name in (rule, Path(rule).name) for text in own):
                        open_.setdefault((rule, kinds[task.at]), (rule, []))[1].append(task)
            for about, item in items:
                if _in_scope(item, task) and not any(_names(str(item.get("id")), text) for text in proofs):
                    open_.setdefault((about, kinds[task.at]), (f"{item.get('id')}: {_statement(subject, item)}", []))[1].append(task)
        for (about, own), (rule, bound) in open_.items():
            alike = [task for task in tasks if kinds[task.at] == own]
            given = next((row["answer"] for task in alike for row in rows_of(task.row, "answers") if row.get("ask") == "rule-binds" and is_text(row.get("about"))
                          and about in (row["about"], place_of(row["about"])) and not blank(text_of(row, "answer"))), "")
            evidence = {"rule": rule, "tasks": f"for {', '.join(task.id for task in bound)}, which write {' and '.join(own) or 'nothing'}"}
            if about.startswith("items[") and re.search(r"\bread", rule, re.IGNORECASE):
                paths = [read["path"] for task in bound for step in rows_of(task.row, "steps") for read in rows_of(step, "reads") if is_text(read.get("path"))]
                evidence["reads"] = f"reads: {', '.join(dict.fromkeys(paths)) or 'none'}"
            hits.append(Hit(about, evidence, given, lacking=tuple(_binds_lacks(alike)(given) if given else ["the answer"])))
    return hits


_NUMBER = re.compile(rf"(?<![\w.-])\d+(?:[.,]\d+)*|\b(?:{'|'.join(NUMBER_WORDS)})\b", re.IGNORECASE)


def _numbers(text: str) -> list[str]:
    """The numbers of a text in digits. The number of an exit code, of a step or of a line is none."""
    text = re.sub(r"\b(?:exit(?:\s+code)?|steps?|tasks?|lines?|sections?)\s+\d+", " ", text, flags=re.IGNORECASE)
    return [NUMBER_WORDS.get(number.lower(), number.replace(",", "")) for number in _NUMBER.findall(text)]


def _whole_lacks(answer: str) -> list[str]:
    return [] if _says_none(answer) or "caller_actions" in answer else ["`none`, or the missing part and that it goes back in `caller_actions`"]


def _whole_item(subject: Subject) -> list[Hit]:
    spec, hits, tasks = subject.spec, [], new_tasks(subject.spec)
    for n, item in enumerate(rows_of(spec, "items") if is_new(spec) else []):
        own = item.get("id")
        steps = [(task, k, step) for task in tasks for k, _at, step in steps_of(task) if own in texts_of(step, "covers")]
        proofs = [(task, criterion) for task in tasks for _at, criterion in criteria_of(task) if own in texts_of(criterion, "covers")]
        proven = proofs or [(task, criterion) for task in tasks if task.id in texts_of(item, "tasks") or any(task == one for one, _k, _step in steps)
                            for _at, criterion in criteria_of(task) if not texts_of(criterion, "covers")]
        single = len(steps) == 1 or len(proofs) == 1
        if not single and not (item.get("kind") == "deliverable" and proven):
            continue
        statement = _statement(subject, item)
        listed = bool(re.search(r",(?!\d{3}(?!\d))|\band\b", statement, re.IGNORECASE)) or len(_numbers(statement)) > 1
        unnamed = []
        if item.get("kind") == "deliverable":
            said = [number for _task, criterion in proven for text in (text_of(criterion, "text"), *(text for check in rows_of(criterion, "checks") for text in texts_of(check, "expect")))
                    for number in _numbers(text)]
            unnamed = [number for number in dict.fromkeys(said) if number not in ("0", "1", *_numbers(statement))]
        if not (single and listed) and not unnamed:
            continue
        shown = []
        for task, k, step in steps:
            parts = [text_of(part, "name") for _at, out in _outputs(task) for part in rows_of(out, "holds") if re.match(rf"\s*step\s+{k}\b", text_of(part, "from"))]
            parts += [f"{change.get('kind')} {_short(text_of(change, 'new') or text_of(change, 'old'))}" for change in _changes_of(task, k, step)]
            checks = [command_of(task, check) or text_of(check, "method") for check in checks_of(task, step)]
            shown.append(f"{_shown_step(k, step)} Parts: {', '.join(parts) or 'none'}. Checks: {'; '.join(checks) or 'none'}.")
        for task, criterion in proven:
            checks = [command_of(task, check) or text_of(check, "method") for check in rows_of(criterion, "checks")]
            shown.append(f"criterion {criterion.get('id')}: {text_of(criterion, 'text')} Checks: {'; '.join(checks) or 'none'}.")
        shown += [f"The statement does not name the number {', '.join(unnamed)}, which the task proves."] if unnamed else []
        hits.append(hit_of(spec, "whole-item", f"items[{n}]", {"statement": statement, "parts and checks": _quoted(shown)}, _whole_lacks))
    return hits


# --- What moved since the last build ---

def _entries(subject: Subject, folder: str) -> list[str]:
    """The names in a folder, with the folders that only the invented files name."""
    inside = [path.removeprefix(f"{folder}/").partition("/")[0] for path in subject.files if path.startswith(f"{folder}/")]
    return sorted({*subject.names_in(folder), *inside})


def _copies(subject: Subject) -> dict[str, dict]:
    """{the path of a session of version 2: its last fields copy}. A session that no build wrote has none."""
    from plan_fields import read_copy
    from scaffold_plan import SESSION_FOLDER_RE, SPRINT_FOLDER_RE, _plan_folder

    folder = _plan_folder(subject.spec, subject.settings())
    if not folder:
        return {}

    def below(above, form, number):
        return next((f"{above}/{name}" for name in _entries(subject, above) if (found := form.match(name)) and int(found[1]) == number), "") if above else ""

    found, sessions = {}, dict.fromkeys(map(_session_of, new_tasks(subject.spec)))
    for at in sessions:
        a, b = map(int, re.findall(r"\d+", at))
        sprint = rows_of(subject.spec, "sprints")[a]
        place = below(below(_from_here(folder), SPRINT_FOLDER_RE, sprint.get("number")), SESSION_FOLDER_RE, rows_of(sprint, "sessions")[b].get("number"))
        name = next((name for name in _entries(subject, place) if re.fullmatch(r".*-S\d+-\d+-Fields\.json", name)), "") if place else ""
        try:
            copy = None if not name else json.loads(subject.files[f"{place}/{name}"]) if f"{place}/{name}" in subject.files else read_copy(place)
        except ValueError as error:
            raise OSError(f"the fields copy {place}/{name} is no JSON: {error}. Build the plan again") from error
        if isinstance(copy, dict):
            found[at] = copy
    return found


def _same(value, old) -> bool:
    """True for one value in two spellings: a number or its digits, and a list in any order."""
    return sorted(map(str, value)) == sorted(map(str, old)) if isinstance(value, list) and isinstance(old, list) else _value(value) == _value(old)


def _value(value) -> str:
    return ", ".join(map(str, value)) if isinstance(value, list) else str(value)


def _moved_facts(spec: dict, copy: dict) -> dict[str, dict[str, tuple[str, str]]]:
    """{the id of a fact: {the id of the moved fact behind it: (its old value, its new value)}}."""
    old = {row.get("id"): row.get("value") for row in rows_of(copy.get("plan") or {}, "facts") if row.get("value") is not None}
    moved = {row["id"]: {row["id"]: (_value(old[row["id"]]), _value(row["value"]))} for row in rows_of(spec, "facts")
             if row.get("id") in old and row.get("value") is not None and not _same(row["value"], old[row["id"]])}
    size = -1
    while moved and size != len(moved):  # a fact can cite a fact that moved
        size = len(moved)
        for row in rows_of(spec, "facts"):
            if row.get("id") not in moved and (behind := _cited(row, moved)):
                moved[row.get("id")] = behind
    return moved


def _cited(row: dict, moved: dict) -> dict[str, tuple[str, str]]:
    cited = re.findall(r"\{fact:([^{}]+)\}", json.dumps({key: value for key, value in row.items() if key != "answers"}, ensure_ascii=False))
    return {name: change for own in cited for name, change in moved.get(own, {}).items()}


# These keys of an item say who acts on it and where it comes from. A change there moves no conclusion.
_NO_STATE = ("because", "tasks", "source", "reason_from", "remedy_changes")


def _moved_items(subject: Subject, copies: dict[str, dict]) -> list[tuple[dict, str, str]]:
    """(item, what it was, what it is) for each item that is new, changed or answered since the last build."""
    from plan_fields import SESSION_PREFIX_RE

    found, known = [], {task.id.rpartition("-S")[2].rpartition("-")[0] for task in new_tasks(subject.spec) if _session_of(task) in copies}
    for item in rows_of(subject.spec, "items"):
        olds = [row for copy in copies.values() for row in rows_of(copy.get("plan") or {}, "items") if row.get("id") == item.get("id")]
        owner = SESSION_PREFIX_RE.match(str(item.get("id")))
        if not olds and not (owner and owner[1].removeprefix("S") not in known):
            found.append((item, "absent", _statement(subject, item)))
        for old in olds:
            keys = [key for key, value in item.items() if key not in _NO_STATE and value != old.get(key)]
            if keys:
                found.append((item, *("; ".join(f"{key} {_value(row.get(key, 'absent'))}" for key in keys) for row in (old, item))))
                break
    return found


_PAIR = re.compile(r"^<!-- from: (\S+) -->\r?\n.*?^<!-- /from: \1 -->\r?$", re.DOTALL | re.MULTILINE)  # the build writes this block again


def _paragraphs(subject: Subject) -> list[tuple[str, str]]:
    """(the path of a file and the first words of a paragraph, the paragraph) for each hand-written one in the plan, the design and the notes."""
    from scaffold_plan import _plan_folder

    folder, built = _build_folder(subject), _plan_folder(subject.spec, subject.settings())
    files = [(path, False) for path in design_files(subject.spec)] + [(f"{folder}/{name}", False) for name in _entries(subject, folder) if name.endswith(".md")]
    if built and not any("-bodies-" in path for path, _tables in files):  # no bodies file, so the prose stands in the plan itself
        files += [(f"{_from_here(built)}/{name}", True) for name in _entries(subject, _from_here(built)) if name.endswith(".md")]
    found = {}
    for path, tables in files:
        whole = subject.text(path) or ""
        for text in re.split(r"\n\s*\n", _PAIR.sub("", whole) if tables else whole):
            lines = [line.strip() for line in text.splitlines() if line.strip() and not re.match(r"\s*(?:#{1,6}\s|<!--.*-->\s*$)", line)]
            if lines and not (tables and all(line.startswith("|") for line in lines)):
                flat = " ".join(lines)
                first = re.match(r"\W*?([^\"\s][^\"]{0,80})(?=\s|\"|$)", flat)
                found.setdefault(f'{path} "{first[1].strip() if first else flat[:80]}"', flat)
    return list(found.items())


def _shares(subject: Subject, item: dict, text: str) -> bool:
    """True when a paragraph holds the id of an item, or a path or a name of its statement. The source of the item is no such paragraph."""
    statement, quote = _statement(subject, item), _quote(item)[1]
    if quote and within(words_of(quote), words_of(text)):
        return False
    names = [str(item.get("id")), *files_in(statement, subject), *(name for name in _names_in(statement) if re.search(r"[A-Za-z]\W*[\w]*[A-Za-z]", name))]
    return any(_names(name, text) for name in names)


def _fact_moved(subject: Subject) -> list[Hit]:
    spec = subject.spec
    if not is_new(spec) or not (rows_of(spec, "facts") or rows_of(spec, "items")) or not (copies := _copies(subject)):
        return []
    places: dict[str, dict[str, tuple[str, str]]] = {}
    for at, copy in copies.items():
        moved = _moved_facts(spec, copy)
        rows = [(f"items[{n}]", item) for n, item in enumerate(rows_of(spec, "items"))]
        rows += [(f"{task.at}.{key}[{n}]", row) for task in new_tasks(spec) if _session_of(task) == at for key in task.row if key != "answers" for n, row in enumerate(rows_of(task.row, key))]
        for about, row in rows if moved else ():
            if cited := _cited(row, moved):
                places.setdefault(about, {}).update(cited)
    if items := _moved_items(subject, copies):
        for about, text in _paragraphs(subject):
            for item, old, new in items:
                if _shares(subject, item, text):
                    places.setdefault(about, {})[str(item.get("id"))] = (old, new)
    return [hit_of(spec, "fact-moved", about, {"fact": ", ".join(facts), "old": " / ".join(old for old, _new in facts.values()),
                                               "new": " / ".join(new for _old, new in facts.values()), "places": about}, needs_reason) for about, facts in places.items()]


# --- The neighbor of a new part ---

_FUNCTION = re.compile(r"^(\s*)(?:(?:export|default|public|private|static|async)\s+)*(?:def|function\*?|func|fn)\s+(\w+)|^(\s*)(?:test|it)\(\s*[\"'`](.+?)[\"'`]")
_CLASS = re.compile(r"^(\s*)(?:(?:export|default|public|abstract)\s+)*class\s+(\w+)")


def _parts_in(text: str, path: str) -> list[SimpleNamespace]:
    """The functions and tests of a code file, or the headings and prompts of a text file: kind, name, first and last line, and shape."""
    from scaffold_plan import fenced_lines

    lines, found = text.splitlines(), []
    if _is_code(path):
        for n, line in enumerate(lines):
            if not (match := _FUNCTION.match(line)):
                continue
            left, name = len(match[1] or match[3] or ""), match[2] or match[4]
            above = next((other for other in reversed(lines[:n]) if other.strip() and len(other) - len(other.lstrip()) < left and (_CLASS.match(other) or _FUNCTION.match(other))), "") if left else ""
            if _FUNCTION.match(above) and not re.match(r"\s*(?:test|it|describe)\(", above):
                continue  # a function inside another one is a detail of it
            end = next((k for k in range(n + 1, len(lines)) if lines[k].strip() and len(lines[k]) - len(lines[k].lstrip()) <= left and lines[k].strip()[0] not in ")]}"), len(lines))
            while end > n + 1 and not lines[end - 1].strip():
                end -= 1
            owner = _CLASS.match(above)
            shape = f"a method of the class {owner[2]}" if owner else "a method of a class" if left else "a function outside a class"
            if match[4]:
                shape = "a test inside a block" if left else "a test outside a block"
            found.append(SimpleNamespace(kind="test" if match[4] or name.lower().startswith("test") else "function", name=name, first=n, last=end, shape=shape, level=0))
        if not found and re.fullmatch(r"\s*`?\w+(?:\(.*\))?`?\s*", text):  # the bare name of a new function
            name = re.search(r"\w+", text)[0]
            found.append(SimpleNamespace(kind="test" if name.lower().startswith("test") else "function", name=name, first=0, last=1, shape="", level=0))
        return found
    fenced = fenced_lines(lines)
    heads = [(n, len(match[1]), plain(match[2])) for n, line in enumerate(lines) if n not in fenced and (match := re.match(r"(#{2,6})\s+(.+?)\s*#*$", line))]
    for n, level, name in heads:
        end = next((other for other, below, _name in heads if other > n and below <= level), len(lines))
        found.append(SimpleNamespace(kind="heading", name=name, first=n, last=end, shape=f"a heading of level {level}", level=level))
    found += [SimpleNamespace(kind="prompt", name=_short(line), first=n, last=n + 1, shape="a prompt to the user", level=0) for n, line in enumerate(lines) if "AskUserQuestion" in line]
    return found


def _place_behind(text: str, after: str) -> int | None:
    """The number of the line behind which a new part goes. Behind a heading that is the end of its section."""
    after = after.strip()
    if after.startswith("#"):
        level, lines = len(after) - len(after.lstrip("#")), text.splitlines()
        start = next((n for n, line in enumerate(lines) if line.startswith("#") and words_of(line) == words_of(after)), None)
        if start is None:
            return None
        return next((n - 1 for n in range(start + 1, len(lines)) if re.match(rf"#{{1,{level}}}\s", lines[n])), len(lines))
    words = after.strip("\"'`")
    return text.count("\n", 0, text.find(words)) if words and words in text else None


def _tests_of(subject: Subject, index, path: str, name: str) -> list[str]:
    """The tests that read a file today, or those of them that name one of its parts."""
    from impact_search import _readers, is_test

    subject.looked.append(path)
    if path in subject.files:
        found = {file: text for file, text in subject.files.items() if file != path and is_test(file) and _names(Path(path).name, text)}
    else:
        own = index()
        found = {row.path: own.texts[row.path][0] for row in _readers(own, own.key(path), "edit", hows=("names", "imports"), paid=True) if is_test(row.path)}
    return sorted(file for file, text in found.items() if not name or _names(name, text))


def _like_neighbor(subject: Subject) -> list[Hit]:
    from impact_search import _Index, is_test
    from scaffold_plan import path_kind

    @cache
    def index():
        return _Index(Path.cwd())

    spec, groups = subject.spec, {}
    for task in new_tasks(spec):
        for k, change in enumerate(rows_of(task.row, "changes")):
            for path in _homes(task, change) if change.get("kind") == "add" and is_text(change.get("new")) else ():
                text = subject.text(path)
                there = _parts_in(text, path) if text else []
                for new in _parts_in(change["new"], path):
                    alike = [part for part in there if part.kind == new.kind]
                    if len(alike) > 1 and new.name not in [part.name for part in alike]:
                        at = _place_behind(text, text_of(change, "after"))
                        above = [part for part in alike if at is not None and part.first <= at] or alike
                        near = ([part for part in above if part.level == new.level] or above)[-1]
                        groups.setdefault((path, new.kind), []).append((f"{task.at}.changes[{k}]", task, new, near, [part.name for part in alike]))
        for at, out in _outputs(task):
            path, ending = Path(out["path"]), Path(out["path"]).suffix
            if out.get("action") not in ("create", "move") or not ending or path_kind(out["path"]) == "folder":
                continue
            siblings = [name for name in subject.names_in(path.parent.as_posix()) if Path(name).suffix == ending and name != path.name]
            if is_test(out["path"]):  # a helper beside the tests is another kind of file
                siblings = [name for name in siblings if is_test(name)]
            if len(siblings) > 1:
                near = (path.parent / siblings[-1]).as_posix()
                size = len((subject.text(near) or "").splitlines())
                part = SimpleNamespace(kind="file", name=near, first=0, last=size, shape=f"a file {ending}")
                groups.setdefault((path.parent.as_posix(), ending), []).append((at, task, SimpleNamespace(name=path.name, shape=part.shape), part, siblings))
    hits = []
    for (path, _kind), rows in groups.items():
        about, _task, new, near, known = rows[0]
        file = near.name if near.kind == "file" else path
        checks = " ".join(command.flat for _at, task, *_rest in rows for command in commands_of(task))
        named = " ".join([checks, *(out["path"] for _at, task, *_rest in rows for _place, out in _outputs(task)), *(text_of(case, "test") for _at, task, *_rest in rows
                          for change in rows_of(task.row, "changes") for case in rows_of(change, "cases"))])
        tests = _tests_of(subject, index, file, "" if near.kind == "file" else near.name)
        missing = [test for test in tests if test != file and not _names(Path(test).name, named.replace("/", " "))]
        shown = f"{near.last - near.first} lines, {near.shape}" + (f", and the checks {', '.join(missing[:8])}{' and more' if len(missing) > 8 else ''}, which the new part lacks" if missing else "")
        departs = bool(new.shape) and new.shape != near.shape and not (new.shape == "a method of a class" and near.shape.startswith("a method"))

        def lacks(answer: str, known=known, departs=departs) -> list[str]:
            if re.match(rf"\W*(?:none|follows none){REASON}", answer, re.IGNORECASE):
                return []
            if not any(within(words_of(name), words_of(answer)) for name in known):
                return ["the name of the part that the new one follows, or `none because ...`"]
            return ["why the new part departs from the form of the others, with `because`"] if departs and not re.search(r"\bbecause\W+\w", answer, re.IGNORECASE) else []

        given = [text for one, *_rest in rows for named_, place, text in answers_to(spec, "like-neighbor") if one in (named_, place) and not blank(text)]
        hits.append(hit_of(spec, "like-neighbor", about, {"part": f"`{near.name}`", "size and checks": shown, "new": f"new: {', '.join(row[2].name for row in rows)}"},
                           lacks, typed=given[0] if given else ""))
    return hits


# --- Where else a changed behavior stands ---

def _branches(subject: Subject) -> list[Hit]:
    from impact_search import is_test

    spec, hits, parts = subject.spec, [], None
    for task in new_tasks(spec):
        for k, change in enumerate(rows_of(task.row, "changes")):
            if change.get("kind") in ("rename", "move") or not any(_is_code(home) and not is_test(home) for home in _homes(task, change)):
                continue
            parts = _design_parts(subject) if parts is None else parts
            built = _parts_of(spec, TaskAt(task.at, task.id, {**task.row, "changes": [change]}), parts)
            if any(read_table(part.answers.get("cases", ""), ("Input", "From", "Result"))[0] for _design, part in built):
                continue
            cases = [(words_of(text_of(case, "given")), words_of(text_of(case, "result"))) for case in rows_of(change, "cases")]

            def has_case(part: str, cases=cases) -> bool:
                part = words_of(part)
                return not part or any(within(part, f"{given} {result}") or within(given, part) for given, result in cases)

            def lacks(answer: str, cases=cases, has_case=has_case) -> list[str]:
                if re.match(rf"\W*none{REASON}", answer, re.IGNORECASE):
                    return []
                named = [] if _says_none(answer) else [part.rpartition(": ")[2].strip(" .-") for part in re.split(r"[;\n]", answer)]
                named = [part.strip() for whole in named for part in whole.split(",") if not has_case(part)]
                return [f"a case in `changes[].cases` for `{part}`" for part in named] or ([] if cases else ["`changes[].cases`, or `none because ...`"])

            about = f"{task.at}.changes[{k}].cases"
            typed = "; ".join(text_of(case, "given") for case in rows_of(change, "cases"))
            given = any(about in (named, place) and not blank(text) for named, place, text in answers_to(spec, "branches"))
            hits.append(hit_of(spec, "branches", about, {"change": f"{change.get('kind')} in {', '.join(_homes(task, change))}"}, lacks, typed="" if given else typed))
    return hits


_UNDOES = re.compile(r"roll(?:s|ed|ing)?[ _-]?back|save[ _-]?point|transaction", re.IGNORECASE)


def _rollback(subject: Subject) -> list[Hit]:
    hits = []
    for task in new_tasks(subject.spec):
        texts = []
        for k, change in enumerate(rows_of(task.row, "changes")):
            if any(map(_is_code, _homes(task, change))):
                texts.append((f"changes[{k}]", text_of(change, "new")))
            texts += [(f"changes[{k}].cases[{n}]", " ".join(_strings(case))) for n, case in enumerate(rows_of(change, "cases"))]
        files = [path for _at, out in _outputs(task) for path in (out["path"], text_of(out, "moved_from")) if path and out.get("action") != "delete"]
        named = [command.flat for command in commands_of(task)] + [text_of(case, "test") for change in rows_of(task.row, "changes") for case in rows_of(change, "cases")]
        files += [file for text in named for file in FILE_NAME.findall(text)]
        texts += [(path, subject.text(path) or "") for path in dict.fromkeys(files) if not path.endswith("/") and _is_code(path)]
        found = [f"{found[0]} in {where}" for where, text in texts if (found := _UNDOES.search(text))]
        if found:
            hits.append(hit_of(subject.spec, "rollback", task.at, {"found": "; ".join(found)}, needs_reason))
    return hits


def described_in(answer: str) -> tuple[list[str], list[str]]:
    """(the patterns, the files) of an answer to `described-where`.

    A code span is one pattern or one file. Without a code span each part between commas, semicolons or line ends is one, and a part
    that names files gives these files. `impact_search.py` runs the patterns.
    """
    if names_nobody(answer) or re.match(r"\W*none\W*(?:because|since|as)\b", answer, re.IGNORECASE):
        return [], []
    spans = [span.strip() for span in _SPAN.findall(answer)]
    rest = _SPAN.sub(" ", answer)
    files = [file for text in (rest, *(span for span in spans if FILE_NAME.fullmatch(span))) for file in FILE_NAME.findall(text)]
    parts = spans or [re.sub(r"^\W*(?:patterns?|files?)\s*:\s*", "", part, flags=re.IGNORECASE).strip().rstrip(".") for part in re.split(r"[;\n]|,\s", rest) if not FILE_NAME.search(part)]
    return list(dict.fromkeys(part for part in parts if part.lower() not in ("", "none", "and") and not FILE_NAME.fullmatch(part))), list(dict.fromkeys(files))


def _covers(paths: list[str], file: str) -> bool:
    paths = [path.replace("\\", "/").removeprefix("./").rstrip("/") for path in paths]
    return any(path == "." or f"{file}/".startswith(f"{path}/") for path in paths)


def _settled(task: TaskAt, changes: list[dict]) -> list[str]:
    """The files that a task writes, and those that these changes leave as they are on purpose."""
    return [path for _at, out in _outputs(task) for path in (out["path"], text_of(out, "moved_from")) if path] + [
        row["path"] for change in changes for row in rows_of(change, "dismiss") if is_text(row.get("path"))]


def _described_where(subject: Subject) -> list[Hit]:
    from scaffold_plan import CHANGE_KINDS

    hits = []
    for task in new_tasks(subject.spec):
        for k, change in enumerate(rows_of(task.row, "changes")):
            if change.get("kind") not in CHANGE_KINDS or change["kind"] in ("add", "copy", "design"):
                continue
            settled = _settled(task, [change])

            def lacks(answer: str, settled=settled) -> list[str]:
                return [f"`{file}` in `outputs`, or in `dismiss` of the change" for file in described_in(answer)[1] if not _covers(settled, file)]

            shown = f"{change['kind']} `{_short(plain(text_of(change, 'old')))}`"
            hits.append(hit_of(subject.spec, "described-where", f"{task.at}.changes[{k}]", {"change": shown}, lacks))
    return hits


def _documents(subject: Subject, folders: list[str]) -> tuple[dict[str, str], Callable[[str], str]]:
    """({a text file: its text} of the repositories of these folders, the pattern that finds the name of a file).

    The plans, the backlog and the lessons are records of past work, so they list no files of today, and the build files of this plan name its own work.
    """
    from impact_search import _Index
    from scaffold_plan import path_kind

    if subject.files:
        return {path: text for path, text in subject.files.items() if path_kind(path) == "text"}, lambda path: rf"(?<![\w.-]){re.escape(Path(path).name)}(?![\w-]|\.\w)"
    config, index = subject.settings(), _Index(Path.cwd())
    subject.looked.append("the documents")
    records = [index.key(str(config[key])) for key in ("_plans_dir", "_backlog_dir", "_lessons_dir") if config.get(key)]
    names = {}
    for repository in dict.fromkeys(index.repository(folder) for folder in ("", *folders)):
        listed = index.files(repository) if repository else None
        names.update(dict.fromkeys(listed if listed is not None else index.walked(repository or index.root)))
    own = re.compile(rf"{re.escape(str(subject.spec.get('abbrev')))}-(?:build-spec\.json|(?:fields|bodies)-[^/]+|(?:answers|outcomes|value-changes)\.jsonl|build-manifest\.json)")
    mine = {name for name in names if own.fullmatch(name.rpartition("/")[2])}
    beside = {name.rpartition("/")[0] for name in mine} - {""}  # the bodies folder, where the spec can have any name
    wanted = [name for name in names if path_kind(name) == "text" and not _covers(records, name) and name not in mine and name.rpartition("/")[0] not in beside]
    index.listed["walked"] = list(names)  # `form` tells the files of these lists apart, and a folder without git has no list of its own
    return dict(index.texts_of(wanted)), index.form


def _roster(subject: Subject) -> list[Hit]:
    spec, asked = subject.spec, []
    for task in new_tasks(spec):
        folders: dict[str, str] = {}
        for at, out in _outputs(task):
            ends = [out["path"]] if out.get("action") in ("create", "delete", "move") and not out["path"].endswith("/") else []
            for path in (*ends, *([out["moved_from"]] if ends and is_text(out.get("moved_from")) else [])):
                folders.setdefault(Path(path).parent.as_posix(), at)
        for folder, at in folders.items():
            members = [name for name in subject.names_in(folder) if re.search(r"\w\.\w+$", name)]
            if len(members) > 1:
                asked.append((task, folder, at, members))
    if not asked:
        return []
    documents, form = _documents(subject, [folder for _task, folder, _at, _members in asked])
    words = {path: set(re.findall(r"\w[\w.-]*\w", text)) for path, text in documents.items()}
    written = [path for task in new_tasks(spec) for path in _settled(task, rows_of(task.row, "changes"))]
    hits: dict[str, tuple[list[str], list[str]]] = {}
    for _task, folder, at, members in asked:
        paths = {name: name if folder == "." else f"{folder}/{name}" for name in members}
        forms = cache(lambda name, paths=paths: re.compile(form(paths[name])))
        found = []
        for document, text in documents.items():
            named = [name for name in paths if name in words[document] and paths[name] != document] if not _covers(written, document) else []
            # Another folder can hold a file of the same name. So the document stands in this folder, or one of the names can only mean it.
            if len(named) > 1 and (Path(document).parent.as_posix() == folder or any(forms(name).search(text) for name in named)):
                found.append(document)
        if found:
            both = hits.setdefault(at, ([], []))
            both[0].append("the project" if folder == "." else f"{folder}/")
            both[1].extend(document for document in found if document not in both[1])
    return [hit_of(spec, "roster", at, {"folder": " and ".join(folders), "documents": ", ".join(found[:20]) + (f" and {len(found) - 20} more" if len(found) > 20 else "")}, needs_reason)
            for at, (folders, found) in hits.items()]


# --- The questions ---

def _ask(qid: str, condition: Callable[[Subject], list[Hit]], words: str, goes_to: str, owes: Subject, owes_not: Subject, who: str = "session author", moment: str = "tasks") -> Question:
    return Question(qid, moment, who, condition, words, goes_to, owes, owes_not, lacking)


def _task(path: str = "tools/load.py", action: str = "edit", **more) -> dict:
    return {"outputs": [{"path": path, "action": action}], **more}


_ABSENT_WORDS = "These fields are absent: {field and condition}. Type each one whose condition holds, or answer `none holds`."
_FULL_PLAN = Subject(spec={"spec_version": 2, "abbrev": "SHOP", "dependencies": [{"plan": "Harvest"}], "sprints": [{"number": 1, "sources": [
    {"path": "docs/guide.md", "part": "## Rows"}], "sessions": [{"number": 1, "gates": [{"id": "A1"}], "tasks": []}]}]}, config={})
_TWO_PARTS = {"id": "D1", "kind": "requirement", "statement": "Rename the flag and update its help text."}
_LIMIT = {"id": "F1", "kind": "value", "value": 5}
_BUILT = {f"plans/Shop/Sprint-{1:02d}-Rows/Session-{1:02d}-Rows/SHOP-S01-01-Fields.json": json.dumps({"plan": {"facts": [{**_LIMIT, "value": 3}]}})}
_TESTS = {"tests/test_rows.py": "class TestRows:\n    def test_one(self):\n        assert 1\n\n    def test_two(self):\n        assert 2\n"}
_ROSTER = {"tools/one.py": "x = 1\n", "tools/two.py": "x = 2\n", "docs/tools.md": "Use one.py, then two.py.\n"}


def _built_with(value: int) -> Subject:
    return sample({"steps": [{"text": "Keep {fact:F1} rows."}]}, config={"_plans_dir": "plans"}, files=_BUILT, plan_name="Shop", facts=[{**_LIMIT, "value": value}])


OMISSION_QUESTIONS: tuple[Question, ...] = (
    _ask(
        "absent-fields", _absent_in_plan, _ABSENT_WORDS, "the fields, or `plan.answers`",
        owes=sample(), owes_not=_FULL_PLAN, who="planner", moment="spec"),
    _ask(
        "absent-fields", _absent_in_tasks, _ABSENT_WORDS, "the fields, or `task.answers`",
        owes=sample({"steps": [{"text": "Time the export three times.", "runs": [{"command": "grep -c Rows docs/guide.md"}]}]}),
        owes_not=sample({"steps": [{"text": "Time the export three times.", "runs": [{"command": "grep -c Rows docs/guide.md", "times": 3}]}]})),
    _ask(
        "rule-binds", _rule_binds,
        "Which step does {rule} bind, and which check fails when it is broken? Which step or read departs from it, and why? Or write "
        "`binds no step because ...`.",
        "`criteria[].covers`, or `task.answers`",
        owes=sample(_task(), config={"repos": [{"path": ".", "rules": ["docs/style.md"]}]}),
        owes_not=sample(_task(), config={"repos": [{"path": "."}]})),
    _ask(
        "whole-item", _whole_item,
        "The item says: {statement}. The task does and measures: {parts and checks}. Which part of the item is missing, or `none`?",
        "`covers`, `holds` or `caller_actions`, or `task.answers`",
        owes=sample({"steps": [{"text": "Rename the flag.", "covers": ["D1"]}]}, items=[_TWO_PARTS]),
        owes_not=sample({"steps": [{"text": "Rename the flag.", "covers": ["D1"]}]}, items=[{**_TWO_PARTS, "statement": "Rename the flag."}])),
    _ask(
        "fact-moved", _fact_moved,
        "The value of {fact} was {old} and is {new}. Does the conclusion of {places} still hold?",
        "`task.answers`, one entry per place",
        owes=_built_with(5), owes_not=_built_with(3)),
    _ask(
        "like-neighbor", _like_neighbor,
        "The nearest part of this kind is {part}, with {size and checks}. Which part does the new one follow, and in what does it "
        "depart from it, and why?",
        "the criteria of the task, or `task.answers`",
        owes=sample(_task("tests/test_rows.py", changes=[{"kind": "add", "new": "def test_three():\n    assert 3\n"}]), files=_TESTS),
        owes_not=sample(_task("tests/test_rows.py", changes=[{"kind": "add", "new": "def rows():\n    return 3\n"}]), files=_TESTS)),
    _ask(
        "branches", _branches,
        "On which conditions does the new code refuse, skip, stop or return something else? What does it do with an input that none "
        "of them names?",
        "`changes[].cases`",
        owes=sample(_task(changes=[{"kind": "change text", "old": "rows = 3", "new": "rows = read()"}])),
        owes_not=sample(_task("docs/guide.md", changes=[{"kind": "change text", "old": "Three.", "new": "Four."}]))),
    _ask(
        "rollback", _rollback,
        "Which commit calls does the tested code make, and what undoes them?",
        "`changes[].cases`, or `task.answers`",
        owes=sample(_task("tests/test_rows.py", changes=[{"kind": "add", "new": "db.rollback()"}])),
        owes_not=sample(_task("tests/test_rows.py", changes=[{"kind": "add", "new": "db.close()"}]))),
    _ask(
        "described-where", _described_where,
        "In which other words do files describe the old state? Which manifest, schema, frontmatter field or help text describes it? "
        "Name patterns and files, or write `none`.",
        "`task.answers`, read by the impact search",
        owes=sample(_task(changes=[{"kind": "change setting", "old": "limit: 5", "new": "limit: 9"}])),
        owes_not=sample(_task(changes=[{"kind": "add", "new": "limit: 9"}]))),
    _ask(
        "roster", _roster,
        "These documents list the files of {folder}: {documents}. Change each one, or say why it stays.",
        "`changes` and `outputs`, or `changes[].dismiss`",
        owes=sample(_task("tools/three.py", "create"), files=_ROSTER),
        owes_not=sample(_task("tools/three.py", "create"), files={**_ROSTER, "docs/tools.md": "Use one.py.\n"})),
)
