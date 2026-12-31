"""The checks of `plan_checks.py` on an answer that a text gives to a task that judges without it.

`blind-values` reports an error for two kinds of tasks:

* A task with `blind_to`. The function `blind_findings` of `dispatch_preflight.py`, which a run uses too, reads its task file, the files of its Required
  Context and the named entries. The rule `blind_reads` of `plan_conflict_rules.py` names the field of each read, claim, check and run that opens a
  withheld file. The check itself compares the withheld facts with the texts, the claims and the cited facts of the task.
  A withheld fact is one that `blind_to` names as `census:<name>` or `consumes:<name>`, or one that a withheld task makes.
* A task with a `paid` or `live` step. The check reads each output of the plan that a command of the step hands to the measured agent, once it stands on
  the disk, and the typed texts that a pending task writes into it. The statement of a hypothesis, the `fails_with` of a check, an answer of `controls` or a verdict
  word gives the answer away. The last three count from the task of the step and from each task that reads one of its outputs. A decision that names the
  file as an arm of the experiment allows them.

Functions:

* `withheld_facts(plan, up)`: {id: the fact} of the facts that a task must not see.
* `handed_files(plan, where, up)`: [(path from the project root, field, command)] for the outputs that the commands of its paid and live steps name.
* `answers_to(plan, up)`: [(what the text is, the text)] that the measured agent of a task must not read.

A single plain word such as `lost` counts only between code marks or quotes, or beside another word of its list, because a sentence can hold it by chance.
A number under three digits and a text such as `exit 1` do not count.

What it cannot see: an entry of `blind_to` that the run cannot resolve yet, because its value is not recorded; the prompt in the command itself; a file that a
program picks when it runs; a file that no task of the plan writes; and an answer in other words.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import os
import posixpath
import re

from lint_verification_gates import SEVERITY_ERROR
from plan_texts import folded, sample

# The lines of `blind_findings` that hold a withheld value or path. The others name an entry or a file that nobody can read yet.
FINDING_RE = re.compile(r"(withheld|holds|conflict): (.+)")
HELD_RE = re.compile(r"(.+):(\d+) \((.+)\)")
NAMED_RE = re.compile(r"\{?(?:census|consumes)\s*:\s*<?([^<>{}\s,;]+)>?\}?", re.IGNORECASE)
ARM_RE = re.compile(r"(?<![\w-])(?:arms?|variants?|treatments?|conditions?|control group)(?![\w-])", re.IGNORECASE)
# A result that any text can hold: an exit code, a bare number or one of the fixed words.
COMMON_RE = re.compile(r"(?:an?\s+)?(?:exit(?:\s+code)?\b.*|error|errors|failure|a failure|none|nothing|no output|[\W\d]*)", re.IGNORECASE | re.DOTALL)
NO_TEXT = {"blind_to", "agent", "because", "id", "number", "path", "kind"}
LARGEST = 1_000_000


def _is_plain(word):
    """One common word in lower case, which a sentence can hold by chance."""
    return re.fullmatch(r"[a-z]+", word) is not None


def _holds(value, text):
    """Whether a text gives a value away."""
    from dispatch_preflight import _short_number, _whole_token
    value, text = folded(value).rstrip("."), folded(text)
    if not value or _short_number(value):
        return False
    if _is_plain(value):
        return re.search(rf"[`\"'\u201c\u2018]{value}[`\"'\u201d\u2019]", text) is not None
    return _whole_token(value, text)


# ---- a task with `blind_to`

def _is_blind(task):
    text = task.get("blind_to")
    return isinstance(text, str) and any(entry.strip(" `.").lower() not in ("", "-", "none") for entry in re.split("[,;]", text))


def withheld_facts(plan, up):
    from plan_conflict_rules import _withheld
    from scaffold_plan import _is_text, _rows
    task, own = up["task"], plan.session_of(up)
    named = set(NAMED_RE.findall(task["blind_to"]))
    named |= {f"{own}.{name}" for name in named}
    makers = _withheld(up, {plan.task_id(other): other for _where, other, _task in plan.tasks})[0]
    return {fact["id"]: fact for fact in _rows(plan.spec, "facts") if _is_text(fact.get("id")) and (
        fact["id"] in named or (_is_text(fact.get("made_by")) and fact["made_by"].split()[0] in makers))}


def _strings(value, at):
    """(field, text) for each text and each number of a claim below an object of the task."""
    if isinstance(value, dict):
        for key, below in value.items():
            if key not in NO_TEXT:
                yield from _strings(below, f"{at}.{key}")
    elif isinstance(value, list):
        for k, below in enumerate(value):
            yield from _strings(below, f"{at}[{k}]")
    elif isinstance(value, str) or (at.endswith(".value") and isinstance(value, (int, float)) and not isinstance(value, bool)):
        yield at, str(value)


def _value_of(fact):
    value = fact.get("value")
    return str(value).strip() if isinstance(value, (str, int, float)) and not isinstance(value, bool) else ""


def _shown_values(plan, up, where):
    """(field, text, message) for each text of a task that holds a withheld fact or its value."""
    from plan_checks import short
    from scaffold_plan import _is_text, _rows
    hidden = withheld_facts(plan, up)
    if not hidden:
        return
    values = {name: value for name, fact in hidden.items() if (value := _value_of(fact))}
    facts = {fact["id"]: fact for fact in _rows(plan.spec, "facts") if _is_text(fact.get("id"))}
    for field, text in _strings(up["task"], short(where)):
        cited = re.findall(r"(?<!\{)\{fact:([^{}]+)\}(?!\})", text)
        name = next((name for name in cited if name in hidden), None)
        if name:
            yield field, text, f"the text cites the fact {name}, and `blind_to` of the task withholds it. Take the citation out"
            continue
        other = next(((one, name) for one in cited for name, value in values.items() if _value_of(facts.get(one) or {}) == value and not _is_small(value)), None)
        if other:
            yield field, text, f"the text cites the fact {other[0]}, which has the value of the fact {other[1]}, and `blind_to` withholds that one. Cite another fact, or take the citation out"
            continue
        name = next((name for name, value in values.items() if _holds(value, text) or (field.endswith(".value") and text == value and not _is_small(value))), None)
        if name:
            yield field, text, f"the text holds the value of the fact {name}, and `blind_to` of the task withholds it. Take the value out"


def _is_small(value):
    from dispatch_preflight import _short_number
    return _short_number(value)


def _blind(plan, where, up, opened):
    """The findings about one task that must not see something."""
    from dispatch_preflight import blind_findings
    session, name = plan.session_of(up), plan.task_id(up)
    for field, text, message in _shown_values(plan, up, where):
        yield plan.finding(f"{name}: {message}", command=text, field=field, session=session, **plan.place(session, text))
    told = []
    for place, message in opened:
        if place.startswith(f"{where}."):
            field = re.match(r": '(\w+)'", message)
            told.append(message)
            path = re.search(r"' opens (.+?), and 'blind_to'", message)
            yield plan.finding(f"{name}{message}", field=f"{place.removeprefix(where.rpartition('.')[0] + '.')}{f'.{field[1]}' if field else ''}", session=session,
                               **plan.place(session, path[1] if path else up["task"].get("name")))
    file = _file_of(plan, session, up["task"].get("number"))
    if not file:
        return
    lines = plan.tree.text(file).split("\n")
    recovery = next((one for one in plan.tree.names if posixpath.dirname(one) == posixpath.dirname(file) and one.endswith("-Recovery.md")), None) if plan.at == "dispatch" else None
    try:
        # The function takes the folder above the one of this path for the project root, and opens no such file.
        report = blind_findings(plan.disk.folder / file, plan.disk.folder / recovery if recovery else None, config=plan.root / "planwise" / "config.yaml")
    except (OSError, ValueError) as exc:
        yield plan.finding(f"{name}: nobody can tell what this task sees: {exc}", file=plan.tree.shown(file), session=session)
        return
    for row in filter(None, map(FINDING_RE.fullmatch, report)):
        spot = HELD_RE.fullmatch(row[2]) if row[1] == "holds" else None
        if spot:
            own = plan.disk.name(plan.root / spot[1])
            path, line = plan.disk.shown(plan.root / spot[1]) if own else spot[1], int(spot[2])
            text = lines[line - 1].strip() if own == file and line <= len(lines) else ""
            yield plan.finding(f"{name}: the line holds the result of {spot[3]}, and `blind_to` of the task withholds it. Take the line out, or give the task another file", command=text,
                               file=path, line=line, session=session)
            continue
        path = row[2].rpartition(" (")[0]
        if row[1] == "withheld" and any(path.split()[0] in one for one in told if path.split()):
            continue  # the field of the read has the same finding already
        line = next((k for k, text in enumerate(lines, 1) if path and path.split()[0] in text.replace("`", "") and text.startswith("|")), 1) if row[1] == "withheld" else 1
        remedy = "Take the row out of what the task reads" if row[1] == "withheld" else "Take it out of the task, or out of `blind_to`"
        yield plan.finding(f"{name}: the task shows {row[2]}, and its `blind_to` withholds it. {remedy}", command=lines[line - 1].strip() if line > 1 else "",
                           file=plan.tree.shown(file), line=line, session=session)


def _file_of(plan, session, number):
    from plan_checks import TASK_FILE_RE
    folder = next((own.folder for own in plan.sessions if own.id == session), None)
    return next((name for name in plan.tree.names if posixpath.dirname(name) == folder and (found := TASK_FILE_RE.fullmatch(posixpath.basename(name))) and int(found[1]) == number), None)


# ---- a measured agent

def _outputs(plan):
    """[(path from the project root, the task, the output)] of the whole plan."""
    from scaffold_plan import _file_key, _is_text, _rows
    return plan._once("outputs with their tasks", lambda: [(_file_key(out["path"], up).rstrip("/"), up, out) for _where, up, task in plan.tasks
                                                          for out in _rows(task, "outputs") if _is_text(out.get("path"))])


def handed_files(plan, where, up):
    from plan_checks import short
    from plan_fields import _spread
    from plan_output_rules import _folder
    from plan_spend_checks import _spends
    from scaffold_plan import _file_key, _in_folder, _is_text, _located
    outputs, found = _outputs(plan), {}
    spends = _spends(up["task"])
    for n, (step_at, step) in enumerate(_located(up["task"], "steps", short(where)), 1):
        for run_at, run in _located(step, "runs", step_at) if n in spends else ():
            if not _is_text(run.get("command")):
                continue
            # A file behind a redirect or an option for the output receives the answer.
            text = re.sub(r"(?:\d?>>?|\btee\s+(?:-a\s+)?|(?<!\S)(?:-o|--out(?:put)?(?:-\w+)?)[ =])\s*[\"']?[^\s\"'|;&)]+", " ", _spread(run["command"], up).replace("\\", "/"))
            folders = [_folder(run, up)]
            for typed in re.findall(r"(?:^|[;&(]\s*)cd\s+[\"']?([^\s\"';&|)]+)", text):
                folders.append(_in_folder(folders[-1], typed))
            words = {word.rstrip(".,:") for word in re.findall(r"[^\s\"'`$()<>|;&=,@]+", text)}
            for word in words:
                for folder in folders:
                    key = _file_key(_in_folder(folder, word), up).rstrip("/")
                    if key in (".", ""):
                        continue
                    for path, _maker, _out in outputs:
                        if key == path or key.startswith(f"{path}/") or ("/" in word and path.startswith(f"{key}/")):
                            found.setdefault(key if key.startswith(f"{path}/") else path, (f"{run_at}.command", run["command"]))
    return [(path, *place) for path, place in sorted(found.items())]


def _words_of(plan, task):
    """[(fact, its words)] of the verdicts of a task."""
    from scaffold_plan import _plain_words, _rows
    names = {str(row.get("words")).strip("{} ").removeprefix("fact:") for row in _rows(task, "verdicts")}
    return [(fact["id"], _plain_words(fact)) for fact in _rows(plan.spec, "facts") if isinstance(fact.get("id"), str) and (
        fact["id"] in names or fact["id"].partition(".")[2] in names - {""})]


def _judges(plan, up):
    """The task itself, and each task that reads one of its outputs."""
    from scaffold_plan import _file_key, _is_text, _rows
    own = {path for path, maker, _out in _outputs(plan) if maker["task"] is up["task"]}

    def reads(other):
        return {_file_key(read["path"], other).rstrip("/") for step in _rows(other["task"], "steps") for read in _rows(step, "reads") if _is_text(read.get("path"))}
    return [other for _where, other, _task in plan.tasks if other["task"] is up["task"] or own & reads(other)]


def answers_to(plan, up):
    from scaffold_plan import _is_text, _rows
    found = []
    for item in _rows(plan.spec, "items"):
        if item.get("kind") == "hypothesis":
            source = item.get("source") if isinstance(item.get("source"), dict) else {}
            text = item.get("statement") or (source.get("part") if not str(source.get("part")).startswith("#") else None)
            if _is_text(text):
                found.append((f"the statement of the hypothesis {item.get('id')}", text.strip().strip('"')))
    for judge in _judges(plan, up):
        name, task = plan.task_id(judge), judge["task"]
        checks = [check for criterion in _rows(task, "criteria") for check in _rows(criterion, "checks")]
        found += [(f"`fails_with` of a check of {name}", check["fails_with"]) for check in checks
                  if _is_text(check.get("fails_with")) and not COMMON_RE.fullmatch(check["fails_with"].strip()) and len(check["fails_with"].split()) > 1]
        found += [(f"the right answer of `{control.get('item')}` in `controls` of {name}", control["answer"]) for verdict in _rows(task, "verdicts")
                  for control in _rows(verdict, "controls") if _is_text(control.get("answer"))]
    return list(dict.fromkeys(found))


def _is_arm(plan, path):
    """A decision names the file as an arm of the experiment."""
    from scaffold_plan import _is_text, _rows
    name = re.compile(rf"(?<![\w-])(?:[\w./-]*/)?{re.escape(posixpath.basename(path))}(?![\w-]|\.\w)")
    for item in _rows(plan.spec, "items"):
        text = " ".join(item[key] for key in ("statement", "reason") if _is_text(item.get(key))) if item.get("kind") == "decision" else ""
        for found in name.finditer(text.replace("\\", "/")):
            typed = found[0].removeprefix("./")
            if ARM_RE.search(text) and (path == typed or path.endswith(f"/{typed}")):
                return True
    return False


def _handed_texts(plan, path):
    """[(file, first line, text)]: the file on the disk, and what the changes of a pending task write into it."""
    from plan_fields import _plain
    from plan_value_checks import file_bytes
    from scaffold_plan import _file_key, _home_outputs, _is_text, _rows
    found, (data, why) = [], file_bytes(plan.root / os.path.expanduser(path))
    if data is not None and len(data) > LARGEST:
        why = f"it is larger than {LARGEST:,} bytes"
    elif data is not None:
        try:
            found.append((path, data.decode("utf-8-sig").replace("\r\n", "\n")))
        except UnicodeDecodeError as exc:
            why = type(exc).__name__
    if why:
        plan.incomplete(f"{path}, which a command hands to the measured agent, was not read: {why}")
    for _where, up, task in plan.tasks:
        for change in _rows(task, "changes") if up["pending"] else ():
            if _is_text(change.get("new")) and any(_is_text(out.get("path")) and _file_key(out["path"], up) == path for out in _home_outputs(change, task, up)):
                found.append(("", _plain(change["new"], up)))
    return found


def _given_away(text, answers, words):
    """(offset, what, the text) of the first answer that a text holds. Whole phrases compare without their case and their line breaks."""
    for what, answer in answers:
        flat = folded(answer).rstrip(".")
        if " " in flat:
            spelled = r"\s+".join(map(re.escape, flat.split()))
            hit = re.search(rf"(?<!\w){spelled}(?!\w)", text, re.IGNORECASE)
            if hit:
                yield hit.start(), what, flat
        elif _holds(flat, text):
            yield max(text.find(flat), 0), what, flat
    for name, listed in words:
        spots = {word: hit.start() for word in listed if word and (hit := re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", text))}
        for word, at in spots.items():
            if len(spots) > 1 or _holds(word, text):
                yield at, f"a verdict word of the fact {name}", word
                break


def _measured(plan, where, up):
    """The findings about what the paid and live steps of one task hand to an agent."""
    handed = handed_files(plan, where, up)
    if not handed:
        return
    answers, words = answers_to(plan, up), [pair for judge in _judges(plan, up) for pair in _words_of(plan, judge["task"])]
    session, name = plan.session_of(up), plan.task_id(up)
    for path, field, command in handed:
        if _is_arm(plan, path):
            continue
        told = set()
        for file, text in _handed_texts(plan, path):
            for at, what, answer in _given_away(text, answers, words):
                if (what, answer) in told:
                    continue
                told.add((what, answer))
                place = {"file": file, "line": text.count("\n", 0, at) + 1} if file else plan.place(session, command)
                yield plan.finding(f"{name}: its command hands {path} to the measured agent, and that file holds {what}: {answer}. The agent then knows what the run looks for. "
                                   "Take the words out, or add a decision that names the file as an arm of the experiment", command=command, field=field, session=session, **place)


# ---- the list

def _blind_values(plan):
    from plan_conflict_rules import blind_reads
    pending = [(where, up) for where, up, _task in plan.tasks if up["pending"]]
    opened = []
    if any(_is_blind(up["task"]) for _where, up in pending):
        errors = []
        blind_reads(plan.spec, plan.config, plan.root, plan.walk, errors, [])
        # An error opens with the path of its field.
        opened = [(found[1], error[found.end(1):]) for error in errors if (found := re.match(r"(\S+?)(?=: )", error)) and "' opens " in error]
    for where, up in pending:
        if _is_blind(up["task"]):
            yield from _blind(plan, where, up, opened)
        yield from _measured(plan, where, up)


_RATED = {"outputs": [{"path": "docs/verdicts.md", "action": "create"}], "steps": [{"text": "Rate each row."}]}


def _judge(path):
    return {"blind_to": "01", "outputs": [{"path": "docs/second.md", "action": "create"}],
            "steps": [{"text": "Rate each row again.", "reads": [{"path": path, "for": "The rows"}]}]}


CHECKS = ({"id": "blind-values", "versions": (2,), "moments": ("lint", "build", "review", "dispatch"), "severity": SEVERITY_ERROR, "run": _blind_values,
           "bad": sample(_RATED, _judge("docs/verdicts.md")), "good": sample(_RATED, _judge("docs/rows.md"))},)
