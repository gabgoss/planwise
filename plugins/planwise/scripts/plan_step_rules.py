"""Test the order of the work in a version 2 plan: the life of a file, the facts, the gates and the steps. `scaffold_plan.py` offers these functions again.

* `_lint_held`, `_lint_doubled`: the write targets of a task against the earlier tasks and the disk.
* `_lint_facts`, `_lint_words`: the facts of the kinds words, handoff and pattern.
* `_lint_gates`, `gate_id_fault`: the user gates of a session, and the id of a gate.
* `_lint_steps`, `_guarded`: what each step reads and what it does when it fails.
* `_repeats_name`: a title that only repeats the task name.

The docstring of `plan_schema_2.py` states each rule under "Write targets", "Facts", "Gates", "Steps" and "Titles".
"""

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import json
import posixpath
import re
from pathlib import Path

from plan_life_rules import _lint_untouched
from plan_measured_rules import _lint_source
from plan_names import _spec_strings
from plan_spec_base import (
    LINE_PART_RE,
    NUMBERED_TASK_RE,
    TASK_ID_RE,
    Act,
    _below,
    _file_key,
    _gives_verdict,
    _has,
    _is_text,
    _is_texts,
    _located,
    _lost,
    _numbered_id,
    _on_disk,
    _outside,
    _path_fault,
    _plan_tasks,
    _quoted,
    _rows,
    _same_file,
    _split_paths,
    _state,
    _step_of,
    _task_on_disk,
    _writing_steps,
    path_kind,
)
from scaffold_render import is_int, is_outputs_path


def _lint_held(task, where, errors, up, status):
    """Test the write targets of a version 2 task against the earlier tasks and the disk, then record its actions.

    The disk is the tree before the plan runs only for a task whose `status` is PENDING, so a task that has
    started is not measured against it.
    """
    site, name, pending = up["site"], _numbered_id(up, task), status == "PENDING"

    def usable(value):
        return _is_text(value) and not _path_fault(value, site.root or Path.cwd())

    kept = [(at, row) for at, row in _located(task, "untouched", where) if usable(row.get("path"))]
    for at, row in kept:
        if pending and (reason := _lost(row["path"], site, up)):
            errors.append(f"{at}: 'path' is {row['path']}, which {reason}")
    targets = [(at, out, _file_key(out["path"], up)) for at, out in _located(task, "outputs", where) if usable(out.get("path"))]
    moves = {at: (_file_key(out["moved_from"], up), key) for at, out, key in targets
             if out.get("action") == "move" and usable(out.get("moved_from"))}
    _lint_untouched(kept, targets, moves, errors, up)
    doubled = _lint_doubled(targets, errors, up)

    def nowhere(path):
        """Why the task finds no such file, or None. A move of the same task brings a file to its new place."""
        reason, key = _lost(path, site, up) if pending else None, _file_key(path, up)
        brought = reason and any(_state(site, old + rest, True)[0] in ("there", "open")
                                 for old, new in moves.values() if (rest := _below(key, new)) is not None)
        return None if brought else reason

    for at, out, _key in targets:
        if out.get("action") in ("edit", "delete") and at not in doubled and (reason := nowhere(out["path"])):
            errors.append(f"{at}: '{out['action']}' of {out['path']}, which {reason}")
        if at in moves and at not in doubled and (reason := nowhere(out["moved_from"])):
            errors.append(f"{at}: 'moved_from' is {out['moved_from']}, which {reason}")
    # The outputs of a task have no order, so what it removes leaves before its new files arrive.
    start, done = len(site.acts), status == "COMPLETE"
    for at, out, key in targets:
        if out.get("action") == "delete" or at in moves:
            site.acts.append(Act("remove", moves[at][0] if at in moves else key, name, done=done))
    arrived = []

    def held(path, key):
        """The words behind "which exists" when a file stands where a new one arrives, else None."""
        word, act = _state(site, key, pending)
        if word != "there" or (path_kind(path) == "folder" and not (act and act.kind == "bring")):
            return None
        return f", because {act.task} writes it" if act else ""

    for at, out, key in targets:
        path, action = out["path"], out.get("action")
        if action == "delete":
            continue
        if action == "create" and at not in doubled:
            _word, act = _state(site, key, pending)
            if act and act.kind == "create":
                errors.append(f"{at}: {act.task} already creates {path}, so {name} must take the action 'edit'")
            elif (writer := held(path, key)) is not None:
                errors.append(f"{at}: 'create' of {path}, which exists{writer}; take the action 'edit'")
        # A new name that differs in case only is the same file on some disks.
        if at in moves and pending and at not in doubled and moves[at][0].lower() != key.lower() and (writer := held(path, key)) is not None:
            errors.append(f"{at}: 'move' to {path}, which exists{writer}; the move would replace that file, so give the new file another name, "
                          "or delete the old one in an earlier task")
        parts = {_file_key(p, up): p for p in _split_paths(out)}
        for part, typed in parts.items():
            if pending and part != key and at not in doubled and (writer := held(typed, part)) is not None:
                errors.append(f"{at}: 'split' names {typed}, which exists{writer}; give the part a name that no file has")
        kind = "create" if action == "create" else "bring" if action == "move" else "split" if parts else "write"
        arrived.append(Act(kind, key, name, out, (moves[at][0], start) if at in moves else None, done))
        arrived += [Act("bring", part, name, out, None, done) for part in parts if part != key]
    site.acts.extend(arrived)


def _lint_doubled(targets, errors, up):
    """Refuse a file that two outputs of one task name, and an edit below a folder that the task removes. Return the
    places of the refused entries.

    Two entries may share a path when each has a `section` of its own. A move may leave a path that a new file takes.
    """
    refused = set()

    def section(out):
        return out["section"].strip() if _is_text(out.get("section")) else None

    def spot(at):
        return at.rsplit(".", 1)[-1]

    for k, (at, out, key) in enumerate(targets):
        first = next((a for a, other, same in targets[:k] if same == key and (
            None in (section(out), section(other)) or section(out) == section(other))), None)
        if first:
            refused.add(at)
            errors.append(f"{at}: 'path' is {out['path']}, which {spot(first)} names too. Keep one entry with one action for the "
                          "file, or give each entry a `section` of its own")
    moves = [(at, out, _file_key(out["moved_from"], up)) for at, out, _key in targets
             if out.get("action") == "move" and _is_text(out.get("moved_from"))]
    for k, (at, out, old) in enumerate(moves):
        first = next((a for a, other, key in targets if key == old and other.get("action") in ("edit", "delete")), None)
        first = first or next((a for a, _other, same in moves[:k] if same == old), None)
        if first:
            refused.add(first)
            errors.append(f"{at}: 'moved_from' is {out['moved_from']}, which {spot(first)} names too. The move takes the whole file "
                          "away, so keep one of the two entries")
    removed = [(at, out["path"], key) for at, out, key in targets if out.get("action") == "delete"]
    removed += [(at, out["moved_from"], old) for at, out, old in moves]
    for at, out, key in targets:
        above = next(((a, folder) for a, folder, old in removed if _below(key, old)), None)
        if above and out.get("action") == "edit":
            refused.add(at)
            errors.append(f"{at}: 'path' is {out['path']}, which lies below {above[1]}, and {spot(above[0])} removes that folder. Name the "
                          "file at its new place, take the action 'create' for a new file, or drop one of the two entries")
    return refused


def _repeats_name(title, name):
    """The title is the task name, or opens with the name and a dash or a colon; case and spaces do not count."""
    # A hyphen inside a word, as in "Load config-driven rules", is part of the title and no dash.
    words = r"\s*".join(map(re.escape, "".join(str(name).split())))
    return bool(re.match(rf"\s*{words}(?:[\s.]*$|\s*[:\u2013\u2014]|\s+-|-\s)", str(title), re.IGNORECASE))


def _lint_facts(spec, errors, site):
    """The facts of a version 2 plan of the kinds words, handoff and pattern. `_keys` tested the owed keys."""
    writes = {}
    named = [verdict.get("words") for task in _plan_tasks(spec) for verdict in _rows(task, "verdicts")]
    judged = {re.sub(r"^\{fact:(.+)\}$", r"\1", name.strip()) for name in named if _is_text(name)}
    for sprint in _rows(spec, "sprints"):
        for session in _rows(sprint, "sessions"):
            for task in _rows(session, "tasks"):
                paths = [o.get("path") for o in _rows(task, "outputs") if o.get("action") != "delete"]
                numbers = (sprint.get("number"), session.get("number"), task.get("number"))
                if all(is_int(n) for n in numbers):
                    writes[numbers] = [p for p in paths if _is_text(p)]
    for at, fact in _located(spec, "facts", "plan"):
        if fact.get("kind") == "pattern":
            for key in ("matches", "matches_not"):
                if _is_text(fact.get(key)) and len(fact[key].splitlines()) != 1:
                    errors.append(f"{at}: '{key}' must be one line, got {json.dumps(fact[key], ensure_ascii=False)}")
        if fact.get("kind") == "words":
            _lint_words(fact, at, errors, _is_text(fact.get("id")) and fact["id"] in judged)
        counted = fact.get("counted")
        if fact.get("kind") != "handoff" or not _is_text(counted):
            continue
        quoted = json.dumps(counted, ensure_ascii=False)
        form = re.match(r"(number|text|list):\s*(.*)", counted, re.DOTALL)
        if not form or not form[2].strip():
            errors.append(f"{at}: 'counted' must open with number:, text: or list: and say what it counts, got {quoted}")
        elif form[1] == "number" and sum(bool(p.strip()) for p in form[2].split(",")) < 3:
            errors.append(f"{at}: 'counted' must name the set, the tree or build, and the unit behind number:, "
                          f"with a comma between them, got {quoted}")
        elif form[1] == "list" and _is_text(fact.get("made_by")) and _is_text(fact.get("command")):
            named = TASK_ID_RE.match(fact["made_by"])
            numbers = tuple(int(n) for n in named.groups()) if named else None
            if numbers in writes:
                if not any(path in fact["command"] for path in writes[numbers]):
                    errors.append(f"{at}: 'command' must read a file that {named[0]} writes, because no status block "
                                  f"holds a list, got {json.dumps(fact['command'], ensure_ascii=False)}")
            elif not named or not _task_on_disk(site.folder, numbers):
                errors.append(f"{at}: 'made_by' names no task of this plan, got {json.dumps(fact['made_by'], ensure_ascii=False)}")


# The words that the list of a verdict owes, and those that a list with exit codes owes.
BAD_OUTCOMES = ("FAIL", "BLOCKED", "UNCERTAIN", "PARTIAL")
BAD_CALLS = ("crash", "wrong call")


def _lint_words(fact, where, errors, judged):
    """The closed list of a fact of the kind words. A verdict uses the list when `judged` is true."""
    values = [row["value"].strip() for row in _rows(fact, "outcomes") if _is_text(row.get("value"))]
    if not values:
        return  # `_keys` reported the absent list
    codes = []
    for value in values:
        form = re.fullmatch(r"([^:]*[^:\s]): exit (\d+)", value)
        if not form and re.search(r":|\bexit\s+\d", value):
            errors.append(f"{where}: 'outcomes' must hold a word, or `<word>: exit <n>`, got {json.dumps(value, ensure_ascii=False)}")
            return
        codes.append((form[1], int(form[2])) if form else (value, None))
    words = {word for word, _code in codes}
    errors.extend(f"{where}: 'outcomes' lacks {word}, which each verdict owes" for word in BAD_OUTCOMES if judged and word not in words)
    if all(code is None for _word, code in codes):
        return
    errors.extend(f"{where}: 'outcomes' lacks {word}, which each list with exit codes owes" for word in BAD_CALLS if word not in words)
    holder = {}
    for word, code in codes:
        if code is None:
            errors.append(f"{where}: 'outcomes' gives an exit code to some words and none to {word}")
        elif code in holder:
            errors.append(f"{where}: 'outcomes' gives exit {code} to {holder[code]} and to {word}")
        else:
            holder[code] = word


GATE_ID_RE = re.compile(r"(?=[^0-9]*[0-9])[A-Za-z][A-Za-z0-9_-]*")


def gate_id_fault(name, up):
    """Why rows that do not speak of a gate would hold its id, or "" for a right id.

    A row of the Recovery file that names a gate stops the task behind it. So the id of a gate in front of an effect is no plain word, and an id with a digit stands in no name of the plan. A gate stands in front of
    an effect that names it, and of each effect that needs an approval in its task and in a later one. Another id without a digit is free, such as the two of a Discovery plan. `up` holds the plan, the sprint and the session."""
    from spawn_approval import _is_like, _needs_approval
    tasks = _rows(up["session"], "tasks")
    before = {str(gate.get("before")).strip() for gate in _rows(up["session"], "gates") if str(gate.get("id")).strip() == name}
    at = next((k for k, task in enumerate(tasks) if _numbered_id(up, task) in before), len(tasks))
    opens = any(str(effect.get("approval") or "").strip() == name or (k >= at and _needs_approval(effect)) for k, task in enumerate(tasks) for effect in _rows(task, "effects"))
    if not opens and not re.search(r"[0-9]", name):
        return ""
    fix = "Rename the gate, also in each `approval` and `settled_by` that names it"
    if opens and not GATE_ID_RE.fullmatch(name):
        return f"the id of a gate in front of an effect begins with a letter, holds at least one digit, and else only letters, digits, `-` and `_`, such as `G1`. {fix}"
    rows = [({**up, "sprint": sprint, "session": session}, session) for sprint in _rows(up["plan"], "sprints") for session in _rows(sprint, "sessions")]
    named = [up["plan"].get("abbrev"), up["plan"].get("plan_name"), *(repo.get("path") for repo in _rows(up.get("config") or {}, "repos")), *(sprint.get("name") for sprint in _rows(up["plan"], "sprints"))]
    named += [text for around, session in rows for text in (session.get("name"), *(text for task in _rows(session, "tasks") for text in (task.get("name"), task.get("title"), _numbered_id(around, task))))]
    held = next((text for text in named if _is_text(text) and _is_like(text, name)), None)
    return f"the name {_quoted(held)} of the plan holds this id as a word, so a row about it would read as an answer of the user. {fix}, to an id such as `{name}-go7`" if held else ""


def _lint_gates(session, where, errors, up):
    """The user gates of one version 2 session: what each one blocks, and the answers it takes.

    The rules count a typed `no answer` neither as a yes nor as a no. After them the lint adds this outcome to
    each list of outcomes that lacks it.
    """
    ids = [_numbered_id(up, task) for task in _rows(session, "tasks")]
    ids += [_numbered_id(up, {"number": number}) for number in _on_disk(up["folder"], NUMBERED_TASK_RE)]
    outputs = [path.replace("\\", "/") for task in _rows(session, "tasks") for out in _rows(task, "outputs") if out.get("action") != "delete"
               for path in _spec_strings([out.get("path"), out.get("split")])]

    def names_output(text):
        """A path in the text is an output of the session, stands in an output folder, or is the end of either path."""
        named = [word.lstrip("`'\"([<").rstrip("`'\")]>,;:.") for word in text.replace("\\", "/").split()]
        return any(f"/{path}".endswith(f"/{word}") or f"/{word}".endswith(f"/{path}") or (path.endswith("/") and f"/{path}" in f"/{word}")
                   for word in named if "/" in word or "." in word for path in outputs)

    def takes_back(answer):
        """The action is a task of the session, or a command between backticks. One word in backticks is a name."""
        then = str(answer.get("then"))
        return any(re.search(rf"(?<![\w-]){re.escape(i)}(?!\d)", then) for i in ids) or bool(re.search(r"`[^`\s]+\s[^`]+`", then))

    for at, gate in _located(session, "gates", where):
        before, hands = gate.get("before"), gate.get("hands")
        if _is_text(gate.get("id")) and (fault := gate_id_fault(gate["id"].strip(), {**up, "session": session})):
            errors.append(f"{at}: 'id' is {_quoted(gate['id'])}, and {fault}")
        if _is_text(before) and before not in ("session end", *ids):
            errors.append(f"{at}: 'before' must be a task id of this session or `session end`, got {json.dumps(before, ensure_ascii=False)}")
        answers = []
        for spot, answer in _located(gate, "outcomes", at):
            if str(answer.get("value")).strip() != "no answer":
                answers.append(answer)
            elif answer.get("allows") == "yes":
                errors.append(f"{spot}: 'no answer' always has `allows: no`, because silence allows nothing")
        lacking = [word for word in ("yes", "no") if all(a.get("allows") != word for a in answers)] if _has(gate, "outcomes") else []
        errors.extend(f"{at}: 'outcomes' lacks a typed answer with `allows: {word}`" for word in lacking)
        if (before == "session end" and _is_text(hands) and names_output(hands) and _has(gate, "outcomes") and "no" not in lacking
                and not any(a.get("allows") == "no" and takes_back(a) for a in answers)):
            errors.append(f"{at}: 'outcomes' lacks an answer with `allows: no` that takes the work back; its 'then' names a "
                          "task of this session, or a command between backticks")
        if _has(gate, "outcomes") and isinstance(gate["outcomes"], list) and len(answers) == len(_rows(gate, "outcomes")):
            gate["outcomes"].append({"value": "no answer", "allows": "no", "then": "stop, and ask again"})


def _guarded(path, up):
    """Why the host may deny a write of this path, or None."""
    if is_outputs_path(path):
        return None
    key = _file_key(path, up)
    if "/.claude/" in f"/{key}":
        return "lies below .claude/"
    if re.fullmatch(r"(?:\.claude|settings(?:\.local)?)\.json", posixpath.basename(key)):
        return "is a settings file"
    return "lies in another repository" if _outside(path, up) else None


def _lint_steps(task, where, errors, up):
    """What each step of a version 2 task reads, and what it does when it fails."""
    site, own = up["site"], [out for out in _rows(task, "outputs") if _is_text(out.get("path"))]
    root, steps = site.root or Path.cwd(), _rows(task, "steps")

    def fault_of(path):
        return "this names a line number, which moves" if re.search(r":\d+(?:-\d+)?$|#L\d", path) else _path_fault(path, root)

    verdicts = {str(row.get("name")).strip() for row in _rows(task, "verdicts")}
    judging = {source[0] for out in own for part in _rows(out, "holds")
               if (_gives_verdict(part) or str(part.get("name")).strip() in verdicts) and (source := _step_of(part))}
    if verdicts and not judging and len(steps) == 1:
        judging = {1}
    writes = {}
    for out in own:
        reason = _guarded(out["path"], up)
        for number in _writing_steps(out, task, up) if reason else ():
            writes.setdefault(number, (out["path"], reason))
    acting = [effect.get("step") for effect in _rows(task, "effects")]
    writers = {}
    for act in site.acts:
        if act.out is not None:
            writers.setdefault(act.key, []).append((act.task, act.out))

    for n, (at, step) in enumerate(_located(task, "steps", where), 1):
        if is_int(step.get("number")) and step["number"] != n:
            errors.append(f"{at}: 'number' is {step['number']} and must be {n}, the place of the step in the list")
        if n in writes:
            path, reason = writes[n]
            if _is_text(step.get("if_fails")):
                if not re.search(r"\b(?:den(?:y|ied|ies|ial)|refus\w+)\b", step["if_fails"], re.IGNORECASE):
                    errors.append(f"{at}: 'if_fails' must say who writes {path} when the write is denied, because the file {reason}; "
                                  "for example `When the write is denied, hand the text to the user`")
            elif not (_has(step, "runs") or _has(step, "checks") or n in acting):
                errors.append(f"{at}: missing required key 'if_fails': the step writes {path}, which {reason}; for example "
                              "`When the write is denied, hand the text to the user`")
        for spot, read in _located(step, "reads", at):
            path, part = read.get("path"), read.get("part")
            fault = fault_of(path) if _is_text(path) else None
            if fault:
                errors.append(f"{spot}: 'path' must be one file or folder, such as docs/guide.md, and {fault}: {_quoted(path)}")
            if _is_text(part) and LINE_PART_RE.fullmatch(part.strip()):
                errors.append(f"{spot}: 'part' must be a heading, a symbol or quoted words, such as ## Ledger, because a line "
                              f"number moves, got {_quoted(part)}")
            elif _is_text(part) and len(re.findall(r"(?:^|[,;]\s*|\band\s+)#{1,6}\s", part)) > 1:
                errors.append(f"{spot}: 'part' must be one part; give each further part an entry of its own, got {_quoted(part)}")
            if not _is_text(path) or fault:
                continue
            earlier = [(name, out) for name, out in writers.get(_file_key(path, up), []) if not any(o is out for o in own)]
            # A folder has no part, and a read with a `use` takes no text into the context.
            if not _has(read, "part") and not _has(read, "use") and path_kind(path) != "folder":
                why = "the step gives a verdict" if n in judging else f"{earlier[0][0]} writes {path}" if earlier else None
                if why:
                    errors.append(f"{spot}: missing required key 'part': {why}, so name the heading, the symbol or quoted words, "
                                  "for example `## Ledger`")
            for name, out in earlier if _is_text(part) and not _has(read, "only_if") else ():
                given = [str(p.get("name")).strip() for p in _rows(out, "holds") if _gives_verdict(p)]
                verdict = next((v for v in given if re.search(rf"(?<!\w){re.escape(v)}(?!\w)", part)), None)
                if verdict:
                    errors.append(f"{spot}: missing required key 'only_if': {name} gives the verdict {verdict}, so list the values "
                                  "with which the task goes on, for example [\"PASS\"]")
                    break
        for spot, run in _located(step, "runs", at):
            _lint_source(run, spot, errors, up, task)
    for at, out in _located(task, "outputs", where):
        path = out.get("path")
        if out.get("action") == "edit" and _is_text(path) and not any(
                _is_text(r.get("path")) and (_same_file(r["path"], path, up) or (path.endswith("/") and f"/{path}" in f"/{r['path']}"))
                for step in steps for r in _rows(step, "reads")):
            errors.append(f"{at}: no step reads {path}, which the task edits. Add it to `reads` of the step that edits it, because "
                          f"a command that names the path is no read; for example {{\"path\": {_quoted(path)}, \"for\": \"The old text\"}}")
    for at, criterion in _located(task, "criteria", where):
        for spot, check in _located(criterion, "checks", at):
            for path in check["reads"] if _is_texts(check.get("reads")) else []:
                fault = fault_of(path) if path.strip() != "none" else None
                if fault:
                    errors.append(f"{spot}: 'reads' must hold one file or folder in each entry, such as docs/guide.md, and {fault}: "
                                  f"{_quoted(path)}")
