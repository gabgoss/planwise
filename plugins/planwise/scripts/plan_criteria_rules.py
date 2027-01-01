"""Test the criteria, the claims, the verdicts and the plan items of version 2. `scaffold_plan.py` offers these functions again.

* `_lint_criteria`, `_lint_check`, `_lint_members`, `_lint_endings`: the evidence of each criterion.
* `_lint_claims`, `_plan_document`: the evidence of each claim.
* `_lint_verdicts`, `_several_rows`: the part, the known answers and the second reader of a verdict.
* `_lint_items`, `_lint_dependencies`, `_lint_reason`: the plan items and what another plan must deliver.

The docstring of `plan_schema_2.py` states each rule under "Criteria", "Lists", "Endings", "Claims", "Verdicts", "Dependencies" and "Plan items".
"""

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import json
import posixpath
import re
from pathlib import Path

from plan_command_rules import EXPECT_RE, _item_scope
from plan_measured_rules import (
    CAP_RE,
    EXACT_RE,
    LIMIT_RE,
    NO_COUNT_RE,
    PLAN_LIST_RE,
    _is_path_word,
    _judges_nothing,
    _lint_executed,
    _lint_measured,
    _lint_records,
    _lint_source,
    _names_file,
    _own_evidence,
    _own_files,
)
from plan_names import _spec_strings
from plan_spec_base import (
    PLAN_MASTER_RE,
    TASK_ID_RE,
    _citations,
    _cited,
    _cites_zero,
    _claimed_command,
    _criterion_id,
    _gives_verdict,
    _has,
    _is_text,
    _is_texts,
    _judged,
    _located,
    _lost,
    _numbered_id,
    _path_fault,
    _quoted,
    _rows,
    _task_on_disk,
    path_kind,
)
from scaffold_render import DATE_RE, TASK_FILE_RE, is_int, is_outputs_path
from shell_scan import _is_powershell, _is_program


def _lint_criteria(task, where, errors, up):
    """The criteria of a version 2 task: the evidence of each check, the full lists and the accepted endings."""
    from plan_lint_rules import earlier_state, searched_texts, stored_values
    up = {**up, "task": task}
    for at, criterion in _located(task, "criteria", where):
        for spot, check in _located(criterion, "checks", at):
            _lint_check(check, spot, errors, up, criterion)
            searched_texts(check, spot, errors, up)
            earlier_state(check, spot, errors, {**up, "criterion": criterion})
        _lint_members(criterion, at, errors, up)
        _lint_endings(criterion, at, errors, up)
        if _is_text(criterion.get("static_because")) and len(criterion["static_because"].split()) < 2:
            errors.append(f"{at}: 'static_because' must say why nothing can run the output, such as \"No database stands on this machine\", got "
                          f"{_quoted(criterion['static_because'])}")
        if _is_all_absence(criterion, up):
            errors.append(f"{at}: each check expects `empty`, `not`, 0 or an upper limit, which an empty file and a wrong path meet too. Add a "
                          "check that something is present, such as `>= 1` or `has \"<text>\"`")
    # A criterion with the strength `report` refuses nothing, and before `derive` a check has no kind.
    checks = [(criterion, check) for criterion in _rows(task, "criteria") for check in _rows(criterion, "checks")]
    if _rows(task, "outputs") and checks and all(_has(check, "kind") for _criterion, check in checks) and not any(
            check["kind"] == "work" and criterion.get("strength") != "report" for criterion, check in checks):
        errors.append(f"{where}: each check of the task passes on the tree that the task receives, so its gates pass with no work done. Add a check "
                      "with `fails_on: today`, in a criterion that is no `report`")
    _lint_executed(task, where, errors, up)
    stored_values(task, where, errors, up)
    for at, change in _located(task, "changes", where):
        own = _own_evidence(change["keeps_from"], task, up) if _is_text(change.get("keeps_from")) else None
        if own:
            errors.append(f"{at}: 'keeps_from' names the work of the task itself, because {own}. Name a source outside the task, or "
                          f"`<path> <part> at <commit>`, got {_quoted(change['keeps_from'])}")


def _is_all_absence(criterion, up):
    """Each check of a criterion expects that something is absent or small, and none that something is there.

    `exit 0` beside `not` or a limit says that the program ran through. Beside an empty result, and alone with another code, it says no more.
    """
    def nothing(entry):
        form = re.fullmatch(r"[<>]?= (?:0+(?:\.0+)?|\{((?:fact|claim):[^{}]+)\})", entry)
        return entry == "empty" or bool(form and (not form[1] or _cites_zero(form[1], up, up["task"])))

    def absent(check):
        entries = [entry.strip() for entry in _spec_strings(check.get("expect"))]
        results = [entry for entry in entries if not re.fullmatch(r"exit \d+", entry)]
        small = [entry for entry in results if not nothing(entry)]
        return bool(results) and all(re.match(r"not\b|<=", entry) for entry in small) and not (small and "exit 0" in entries)

    checks = _rows(criterion, "checks")
    return bool(checks) and all(map(absent, checks))


def _lint_check(check, where, errors, up, criterion):
    """One check: the forms of `expect`, what it proves, the input on which it fails, and the source of its number."""
    task, site = up["task"], up["site"]
    expects = [entry.strip() for entry in check["expect"]] if _is_texts(check.get("expect")) else []
    typed = check["command"] if _is_text(check.get("command")) else None
    command = typed or _claimed_command(check, up)
    for entry in expects:
        if re.match(r"seen\b", entry):
            if typed or not _is_text(check.get("method")):
                errors.append(f"{where}: 'expect' holds `seen`, which only a check with a `method` and no `command` may use, got {_quoted(entry)}")
            elif not re.fullmatch(r'seen ".+"', entry, re.DOTALL):
                errors.append(f"{where}: 'expect' must read `seen \"<what must be seen>\"`, got {_quoted(entry)}")
        elif not EXPECT_RE.fullmatch(entry):
            errors.append(f"{where}: 'expect' must hold entries such as `exit 0`, `= 3`, `>= 1`, `<= 90`, `empty`, `has \"<text>\"`, "
                          "`not \"<text>\"`, `same as items`, `same as base`, `same as {fact:<id>}`, or `seen \"<text>\"` for a method, "
                          f"got {_quoted(entry)}")
    files = _own_files(task)
    if command and files and not _has(check, "proves") and not any(_names_file(command, path, up, above=True) for path, _new in files):
        errors.append(f"{where}: missing required key 'proves': the command names no output, so list the outputs or the parts that the "
                      f"result speaks about, for example [{_quoted(files[0][0])}]")
    if typed and _judges_nothing(typed, _is_powershell(check, task)):
        errors.append(f"{where}: 'command' reads nothing of the repository, so it only compares two typed values. Name the file or the "
                      f"program that gives the value, such as `test -s docs/guide.md`, got {_quoted(typed)}")
    cited = [form[1] for entry in expects if (form := re.fullmatch(r"(?:=|<=) \{((?:fact|claim):[^{}]+)\}", entry))]
    if check.get("fails_on") == "today" and (any(re.fullmatch(r"empty|(?:=|<=) 0+(?:\.0+)?", entry) for entry in expects)
                                             or any(_cites_zero(name, up, task) for name in cited)):
        reads = check["reads"] if _is_texts(check.get("reads")) else []
        texts = [command or "", *reads, *(check["proves"] if _is_texts(check.get("proves")) else [])]
        absent = next((path for path, new in files if new and any(_names_file(text, path, up) for text in texts)), None)
        absent = absent or next((path for path in reads if path.strip() != "none" and up["pending"]
                                 and not _path_fault(path, site.root or Path.cwd()) and _lost(path, up["before"], up)), None)
        if absent:
            errors.append(f"{where}: 'fails_on' is today, and {absent} does not exist before the work, so an empty result proves nothing about "
                          "the pattern. Give a sample with a hit, such as `TODO: name the rows`, and in 'fails_with' what the check then prints")
    _lint_source(check, where, errors, up, task, criterion)
    _lint_measured(check, where, errors, up, criterion)
    _lint_records(check, where, errors)
    limits = [entry for entry in expects if not re.fullmatch(r"exit \d+", entry)]
    if limits and all(re.match(r"[<>]=", entry) for entry in limits) and (
            _has(criterion, "items") or _has(criterion, "items_from") or _states_count(criterion.get("text"))):
        capped = _is_text(check.get("expect_from")) and CAP_RE.match(check["expect_from"].strip())
        if not all(entry == ">= 1" or (entry.startswith("<=") and capped) for entry in limits):
            errors.append(f"{where}: 'expect' holds only a limit, and the criterion names an exact number or a list. Type the number, such as "
                          f"`= 3`, or compare the members with `same as items`, got {_quoted(limits)}")


def _states_count(text):
    """A sentence gives an exact number. A limit, such as "at least 3" or "3 to 5", and a name, such as "step 3", are none."""
    text = LIMIT_RE.sub("Q", re.sub(r"`[^`]*`|\"[^\"]*\"", "Q", text)) if _is_text(text) else ""
    return any(not NO_COUNT_RE.search(text[:hit.start()]) for hit in EXACT_RE.finditer(text))


def _lint_members(criterion, where, errors, up):
    """The members that a criterion names in `items` or takes from `items_from`: their source and their comparison."""
    items = criterion["items"] if _is_texts(criterion.get("items")) else []
    source = criterion["items_from"].strip() if _is_text(criterion.get("items_from")) else None
    if source:
        own = _own_evidence(source, up["task"], up)
        cited = re.fullmatch(r"\{((?:fact|claim):[^{}]+)\}", source)
        fact = _cited(cited[1], up, up["task"]) if cited else None
        first = source.strip("`").split()[:1]
        named = first and (_is_path_word(first[0]) or _is_program(first[0]))
        if own:
            errors.append(f"{where}: 'items_from' names the work of the task itself, because {own}. Name a source outside the task, or "
                          f"`<path> <part> at <commit>`, such as `docs/guide.md ## Rows at base`, got {_quoted(source)}")
        elif cited and cited[1] not in _citations(up["plan"], up["task"]):
            errors.append(f"{where}: 'items_from' names {source}, which no fact or claim holds")
        elif (str(fact.get("from")).strip().startswith("assumption") if fact else not cited and (PLAN_LIST_RE.fullmatch(source) or not named)):
            errors.append(f"{where}: 'items_from' must name a file part or a command of the repository, or a fact with such a source, because a "
                          f"list that the plan made proves nothing; for example `git ls-files src`, got {_quoted(source)}")
    if not items and not source:
        return
    checks = _rows(criterion, "checks")
    methods = " ".join(check["method"] for check in checks if _is_text(check.get("method")))
    expects = [entry.strip() for check in checks for entry in _spec_strings(check.get("expect"))]
    if "same as items" in expects or re.search(r"\b(?:each|every|all)\b", methods, re.IGNORECASE):
        return
    seen = " \n ".join([methods, *expects, *(check["command"] for check in checks if _is_text(check.get("command")))])
    seen += seen.replace("\\", "")
    missing = [item for item in items if not re.search(rf"(?<!\w){re.escape(item.strip())}(?!\w)", seen)]
    if missing:
        errors.append(f"{where}: 'items' holds {', '.join(missing)}, which no check compares. Compare the whole list with `same as items`, or give "
                      "a check whose `method` visits each item")
    elif not items:
        errors.append(f"{where}: 'items_from' owes a check with `same as items`, whose command prints one member per line, or a check whose "
                      "`method` visits each member")


def _lint_endings(criterion, where, errors, up):
    """The accepted results of a criterion. `SCHEMA_2` holds the four causes for which it owes them."""
    values = _plain_words(criterion)
    if not values:
        return
    if len(set(values)) == 1:
        errors.append(f"{where}: 'outcomes' holds one value, {values[0]}, which allows no other ending. Add each result that the work can "
                      "correctly end with, such as `not applicable`")
    for verdict in _judged(criterion, up)[1]:
        errors.extend(f"{where}: 'outcomes' lacks {word}, a word of the verdict {verdict.get('name')}"
                      for word in _plain_words(_word_list(verdict, up)) if word not in values)


def _word_list(verdict, up):
    """The fact that lists the words of a verdict, or an empty object."""
    named = re.sub(r"^\{fact:(.+)\}$", r"\1", str(verdict.get("words")).strip())
    return _cited(f"fact:{named}", up, up["task"]) or {}


def _plain_words(obj):
    """The values of `outcomes`, without their exit codes."""
    return [re.sub(r":\s*exit \d+$", "", row["value"].strip()) for row in _rows(obj, "outcomes") if _is_text(row.get("value"))]


COMMIT_RE = re.compile(r"base|[0-9a-f]{7,40}|\{fact:[^{}]+\}")

PLAN_FILE_RE = re.compile(r"[A-Z][A-Z0-9]{1,5}(?:-META)?-S\d+(?:-\d+)?-(?:Sprint-Plan|Orchestration|Recovery)\.md")


def _plan_document(path, up):
    """What makes a path a document of a plan and no evidence, or None. A code file in a folder named Reviews is code."""
    text, config = posixpath.normpath(path.strip().replace("\\", "/")), up.get("config") or {}
    name, root = posixpath.basename(text), up["site"].root
    if is_outputs_path(text):
        return "a file below Outputs/"
    if re.fullmatch(r"[A-Z]{2,}-\d+", text):
        return "a backlog item"
    if PLAN_MASTER_RE.match(name) or PLAN_FILE_RE.fullmatch(name) or TASK_FILE_RE.search(name):
        return "a plan file"
    folders, code = text.split("/")[:-1], path_kind(text) == "code"
    for key, usual, what in (("_plans_dir", "Plans", "a plan file"), ("_backlog_dir", "Backlog", "a backlog item")):
        if config.get(key) and root:
            if not code and Path(posixpath.normpath((root / text).as_posix())).is_relative_to(config[key]):
                return what
        elif usual in folders and not code:
            return what
    return next((f"a file below {folder}/" for folder in ("Outputs", "Reviews") if folder in folders and not code), None)


def _lint_claims(task, where, errors, up):
    """The claims of a version 2 task: the evidence that each kind needs, and its form. `_keys` tested that it has some."""
    known = _citations(up["plan"], task)
    for at, claim in _located(task, "claims", where):
        kind, command, source = claim.get("kind"), claim.get("command"), claim.get("source")
        path = source.get("path") if isinstance(source, dict) else None
        if kind != "quote" and _is_text(path) and not _has(claim, "command") and not _has(claim, "unverified") and (what := _plan_document(path, up)):
            errors.append(f"{at}: 'source' names {path}, {what}, which only repeats the claim. Give a 'command' that tests it, the code file, or "
                          "'unverified' with the reason")
        if kind == "status" and _is_text(command) and _judges_nothing(command, _is_powershell(claim, task)):
            errors.append(f"{at}: 'command' reads neither the item, the plan nor the repository, so it cannot show a status, got {_quoted(command)}")
        if kind == "absence" and _is_text(claim.get("counted")):
            seen = re.match(r"\s*(?:(\d[\d,]*)|\{((?:fact|claim):[^{}]+)\})(?=\s|$)", claim["counted"])
            if not seen or (seen[1] and not int(seen[1].replace(",", ""))) or (
                    seen[2] and (seen[2] not in known or _cites_zero(seen[2], {**up, "task": task}, task))):
                errors.append(f"{at}: 'counted' must open with the number of members that the search saw, and 0 proves nothing, such as "
                              f"`12 files below src`, got {_quoted(claim['counted'])}")
        reason, commit, date = (claim.get(key) for key in ("unverified", "commit", "date"))
        if _is_text(reason) and len(reason.split()) < 2:
            errors.append(f"{at}: 'unverified' must say why nobody could test the claim, such as \"The host hides its log\", got {_quoted(reason)}")
        if _is_text(commit) and not COMMIT_RE.fullmatch(commit.strip()):
            errors.append(f"{at}: 'commit' must be the commit at which the source was read, 7 to 40 hex digits, `base` or a fact, got "
                          f"{_quoted(commit)}")
        if _is_text(date) and not DATE_RE.match(date.strip()):
            errors.append(f"{at}: 'date' must be YYYY-MM-DD, the day on which the source was read, got {_quoted(date)}")


def _several_rows(out, task):
    """A table of an output may have more than one row. Only `items of <criterion>` with one typed item gives one."""
    for entry in out["rows"] if _is_texts(out.get("rows")) else []:
        named = re.search(r"items of (\S+)$", entry.strip())
        criterion = next((c for c in _rows(task, "criteria") if named and _criterion_id(c, task) == named[1]), {})
        if not (isinstance(criterion.get("items"), list) and len(criterion["items"]) == 1):
            return True
    return False


def _lint_verdicts(task, where, errors, up):
    """The verdicts of a version 2 task: the part that holds each one, the known answers and the second reader."""
    up, own = {**up, "task": task}, _numbered_id(up, task)
    verdicts = _located(task, "verdicts", where)
    parts = [(at, out, part) for place, out in _located(task, "outputs", where) for at, part in _located(out, "holds", place)]
    names = {verdict["name"].strip() for _at, verdict in verdicts if _is_text(verdict.get("name"))}
    # A verdict and a part with different names belong together in the order in which they stand.
    alone = [row for row in parts if _gives_verdict(row[2]) and str(row[2].get("name")).strip() not in names]
    unheld = False
    for at, verdict in verdicts:
        name = str(verdict.get("name")).strip()
        held = [row for row in parts if str(row[2].get("name")).strip() == name] or alone[:1]
        if held and held[0] in alone:
            alone.remove(held[0])
        if not held:
            unheld = True
            errors.append(f"{at}: no output holds the verdict {name}, so nobody can read it. Add a part of the kind `status` to `holds` of an "
                          f"output, such as {json.dumps({'name': name, 'kind': 'status', 'from': 'step 1'}, ensure_ascii=False)}")
        table = any(part.get("kind") != "status" and any(p.get("kind") == "column" for p in _rows(out, "holds")) and _several_rows(out, task)
                    for _at, out, part in held)
        controls = _located(verdict, "controls", at)
        if (controls or table) and up["session"].get("mode") == "DIRECT":
            errors.append(f"{at}: a DIRECT session would read the known answers in `controls`, which {'a verdict table owes' if table else 'the runner never sees'}; "
                          "the planner sets `mode: DELEGATED` for this session")
        elif table and min(len({str(c.get(key)).strip() for _at, c in controls}) for key in ("item", "answer")) < 2:
            errors.append(f"{at}: a verdict table with more than one row owes two or more `controls`: items whose right answers are known and "
                          f"differ, such as {json.dumps([{'item': 'Rule 4', 'answer': 'PASS'}, {'item': 'Rule 9', 'answer': 'FAIL'}])}")
        words = _plain_words(_word_list(verdict, up))
        errors.extend(f"{spot}: 'answer' must be a word of the verdict {name}, one of {', '.join(words)}, got {_quoted(control['answer'])}"
                      for spot, control in controls if words and _is_text(control.get("answer")) and control["answer"].strip() not in words)
        if _is_text(verdict.get("second")):
            form = TASK_ID_RE.fullmatch(verdict["second"].strip())
            numbers = tuple(int(n) for n in form.groups()) if form else ()
            this = tuple(obj.get("number") for obj in (up["sprint"], up["session"], task))
            if not (form and all(is_int(n) for n in this) and numbers > this and _knows_task(numbers, up)):
                errors.append(f"{at}: 'second' must name a later task of the plan, which judges the same evidence again, got {_quoted(verdict['second'])}")
    if verdicts:
        errors.extend(f"{at}: the part {part.get('name')} gives a verdict, and no entry of `verdicts` describes it" for at, _out, part in alone)
    if unheld or any(part.get("kind") == "status" for _at, _out, part in parts):
        return
    lists = [*_rows(task, "criteria"), *(_word_list(verdict, up) for _at, verdict in verdicts)]
    sent = [form[0] for obj in lists for row in _rows(obj, "outcomes") if _is_text(row.get("then"))
            for form in TASK_ID_RE.finditer(row["then"]) if form[0] != own]
    if sent:
        errors.append(f"{where}: an outcome sends the work to {sent[0]}, and no output holds a part of the kind `status`, in which that task "
                      "reads the result")


def _knows_task(numbers, up):
    """The spec or the plan folder holds the task with these sprint, session and task numbers."""
    return _task_on_disk(up["site"].folder, numbers) or any(
        (sprint.get("number"), session.get("number"), task.get("number")) == numbers for sprint in _rows(up["plan"], "sprints")
        for session in _rows(sprint, "sessions") for task in _rows(session, "tasks"))


def _lint_items(spec, errors, site, notes):
    """The plan items: the ids, and the rules on each kind that need more than one key. `_keys` tested the owed keys."""
    seen, root = {}, site.root or Path.cwd()
    shown = {fact["id"] for fact in _rows(spec, "facts") if _is_text(fact.get("id")) and _is_text(fact.get("command"))}
    gates = {gate["id"] for sprint in _rows(spec, "sprints") for session in _rows(sprint, "sessions")
             for gate in _rows(session, "gates") if _is_text(gate.get("id"))}
    for at, item in _located(spec, "items", "plan"):
        name, when, kind = item.get("id"), item.get("owed_when"), item.get("kind")
        if _is_text(name) and seen.setdefault(name, at) != at:
            errors.append(f"{at}: 'id' is {name}, which {seen[name]} already holds")
        if _is_text(when):
            path = re.fullmatch(r"exists\s+(\S.*)", when.strip(), re.DOTALL)
            fault = _path_fault(path[1], root) if path else "this is prose"
            if fault:
                errors.append(f"{at}: 'owed_when' must be {{command, expect}} or `exists <path>`, and {fault}: "
                              f"{json.dumps(when, ensure_ascii=False)}")
        if _is_text(item.get("shown_by")) and item["shown_by"] not in shown:
            errors.append(f"{at}: 'shown_by' must name a fact with a `command` that shows the fault, got "
                          f"{json.dumps(item['shown_by'], ensure_ascii=False)}")
        if kind == "rule" and _is_text(item.get("check")) and not re.match(r"none because \S", item["check"]):
            errors.append(f"{at}: 'check' must be {{command, expect, fails_on, fails_with}} or `none because <reason>`, got "
                          f"{json.dumps(item['check'], ensure_ascii=False)}")
        if (kind == "question" and item.get("decider") == "user" and not _has(item, "answer")
                and not (_is_text(item.get("settled_by")) and item["settled_by"] in gates)):
            errors.append(f"{at}: nobody settles the question {name}. Its decider is the user, so type the 'answer', or add a "
                          "gate before the first task that uses it and name the gate in 'settled_by', got "
                          f"{json.dumps(item.get('settled_by'), ensure_ascii=False)}")
        if _has(item, "forbids"):
            if kind not in ("rule", "constraint", "guardrail"):
                errors.append(f"{at}: 'forbids' belongs to an item of the kind rule, constraint or guardrail, got the kind {_quoted(kind)}")
            if _item_scope(item) is None:
                errors.append(f"{at}: 'scope' must be `plan`, a sprint such as `S02` or a session such as `S02-02`, because `forbids` holds "
                              f"there, got {_quoted(item['scope'])}")
        if _is_text(item.get("reason_from")) and item["reason_from"].strip() != "own judgment":
            _lint_reason(item, at, errors, site, notes)


def _lint_dependencies(spec, errors, up, notes):
    """What another plan must deliver: a result that a command can meet, tasks that exist, and one state in each entry."""
    own = f"{spec.get('abbrev')}{'-META' if spec.get('meta') else ''}"
    for at, row in _located(spec, "dependencies", "plan"):
        for entry in row["expect"] if _is_texts(row.get("expect")) else []:
            if not EXPECT_RE.fullmatch(entry.strip()):
                errors.append(f"{at}: 'expect' must hold entries such as `exit 0`, `>= 1`, `empty` or `has \"<text>\"`, which the output of "
                              f"'command' can meet, got {_quoted(entry)}")
        for name in row["tasks"] if _is_texts(row.get("tasks")) else []:
            form = TASK_ID_RE.fullmatch(name.strip())
            if not form or name.strip().rpartition("-S")[0] != own or not _knows_task(tuple(map(int, form.groups())), up):
                errors.append(f"{at}: 'tasks' names {name}, which is no task of this plan")
        needs = re.sub(r"`[^`]*`|\"[^\"]*\"", "Q", row["needs"]) if _is_text(row.get("needs")) else ""
        if notes is not None and re.search(r",\s|\band\b", needs, re.IGNORECASE):
            notes.append(f"{at}: 'needs' may join two states: {_quoted(row['needs'])}. Write one entry for each state, with a 'command' of its own")


def _lint_reason(item, where, errors, site, notes):
    """Look for the quoted words of `reason_from` in the named file, and note them beside the reason."""
    form = re.fullmatch(r'([^\s"][^"]*?)\s+"(.*\S.*)"', item["reason_from"].strip(), re.DOTALL)
    if not form or _path_fault(form[1], site.root or Path.cwd()):
        errors.append(f"{where}: 'reason_from' must be a path with quoted words, or `own judgment`, got "
                      f"{json.dumps(item['reason_from'], ensure_ascii=False)}")
        return
    if not site.root:
        return
    path, words = form[1], json.dumps(form[2], ensure_ascii=False)
    if not (site.root / path).is_file():
        errors.append(f"{where}: 'reason_from' names {path}, which is no file")
    # The words may run over a line end of the file, so each run of white space counts as one space.
    elif " ".join(form[2].split()) not in " ".join((site.root / path).read_text(encoding="utf-8", errors="replace").split()):
        errors.append(f"{where}: 'reason_from' quotes words that {path} does not hold: {words}")
    elif notes is not None and _is_text(item.get("reason")):
        notes.append(f"{where}: the reason {json.dumps(item['reason'], ensure_ascii=False)} rests on these words of {path}: {words}")
