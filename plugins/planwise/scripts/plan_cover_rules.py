#!/usr/bin/env python3
"""Compare the items, the callers and the outcomes of a merged spec with the tasks that act on them.

* item_cover, a rule of `resolve`: each task that an item names performs it in a step or proves it in a criterion. `uncovered` finds the
  faults, and the check `item-cover` of `plan_checks.py` calls it on a built plan. A constraint, a guardrail, an exit criterion and a
  hypothesis need a criterion, a rule needs a step and a criterion, and each other kind needs a step. The step of a deliverable writes an
  output of the task. A criterion also covers the items of the steps whose changes and parts it proves. A `must` criterion counts only with
  a check that the runner runs. `writes: <folder>` stands for each task that writes there.
* served, a rule of `resolve`: an item of the plan names each task, in `tasks` or in `settled_by`. Tasks with the same items give a line in `notes`.
* callers, a rule of `resolve`: each file in `wired_at` is an output of the task that the entry names, or of its own task. A file that already
  uses the new name passes. A comment and the definition of the name are no use of it. An entry of a `design` without a task is judged like
  any other one, unless a later plan stands in front.
* outcomes, a rule of `resolve`: each `then` of a gate, a fact and a criterion opens with a task id, `this task` or `stop`. The task of
  another id comes later than the one that decides, and it takes the outcome up: it reads a file of that task, cites a fact that the task
  makes, covers an item that hangs on it, or names the outcome in `only_if` or `when`. A task that reads the verdict of an earlier task
  has `only_if`. A criterion names in `outcomes` each ending that its own steps show: `fail_status`, `only_if`, the `when` of its output,
  and an answer of a gate that refuses its effect.
* resolved_items, a rule of `derive`: `resolves` of a plan names each backlog item that a plan item has as its source and that a task
  acts on. The source is the file of the backlog item, or the index of the backlog with the id in `part`. A task acts on a plan item that
  names it in `tasks`, or that one of its steps or criteria covers. On a `hypothesis`, a `question` or a `risk` a task only rests, and a
  `deferral` leaves the work undone, so these close nothing. A file in the archive is closed already.

  A typed list that differs needs `<list> because <reason>`. The reason stays in the text, and it names no backlog item, because each
  reader takes the ids from the whole text.

The lint of `scaffold_plan.py` refuses a part of this too: a missing `outcomes`, a word of a verdict that a criterion leaves out, and a read
that names a verdict without `only_if`. The rules add no second error there.

What it cannot see: a plan item whose source is a report that speaks of a backlog item; whether a step that covers an item does what the item
says; a name in a docstring, which reads as a call; a file that no earlier task has made, which the rule on paths reports; a task of another plan or of version 1 behind a `then`; and an ending that only the text of a step tells.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import json
import posixpath
import re
from collections import namedtuple

from plan_fields import CITATION_RE, _each, _plain, version_of

RESTS_ON = ("hypothesis", "question", "risk", "deferral")
NO_ITEM_RE = re.compile(r"\s*(?:none|n/a)\b", re.IGNORECASE)


def resolved_items(spec, _config, _root, tasks, _last, errors, _notes):
    """The backlog items that the plan closes, as a text of their ids. A plan of version 1 keeps its list."""
    import scaffold_plan as sp
    from markdown_parser import normalize_id
    from plan_resolve_rules import ITEM_RE
    if version_of(spec) == 1:
        return
    covered = {name for kind, _where, up in tasks if kind == "task" for key in ("steps", "criteria") for row in sp._rows(up["task"], key)
               for name in sp._spec_strings(row.get("covers"))}
    found = {}
    for item in sp._rows(spec, "items"):
        if item.get("kind") in RESTS_ON or not (sp._has(item, "tasks") or (sp._is_text(item.get("id")) and item["id"] in covered)):
            continue
        source = item["source"] if isinstance(item.get("source"), dict) else {}
        path = _plain(source["path"], {"plan": spec}).replace("\\", "/") if sp._is_text(source.get("path")) else ""
        base = posixpath.basename(path)
        named = ITEM_RE.match(base)
        names = [named[0]] if named else ITEM_RE.findall(str(source.get("part"))) if re.search(r"backlog", base, re.IGNORECASE) else []
        for name in names if "Archive" not in path.split("/") else ():
            found.setdefault(normalize_id(name), name)
    typed, computed = spec.get("resolves"), ", ".join(found.values())
    if not sp._has(spec, "resolves"):
        if computed:
            spec["resolves"] = computed
        return
    text = ", ".join(sp._spec_strings(typed))
    listed, _because, reason = re.sub(r"\s+", " ", text).partition(" because")
    own = {} if NO_ITEM_RE.match(listed) else {normalize_id(name) for name in ITEM_RE.findall(listed)}
    if set(own) == set(found):
        return
    if not reason.strip():
        errors.append(f"plan: 'resolves' is {listed}, and the build computes {computed or 'none'} from the sources of `items`. Remove the typed list, or give its reason: "
                      f"`{listed} because <reason>`")
    elif ITEM_RE.search(reason):
        errors.append(f"plan: the reason in 'resolves' names {ITEM_RE.search(reason)[0]}, and a reader would take it for an item that the plan closes. The list is {listed}, and the "
                      f"build computes {computed or 'none'}. Give the reason without an id")


# ---- each item with its tasks

PROVEN = ("constraint", "guardrail", "exit criterion", "hypothesis")  # the kinds that need a criterion and no step
# `place` is the path of the task in the spec, `up` the objects around it, and `item` the id.
Gap = namedtuple("Gap", "place up item message")


def _acting(entry, tasks):
    """The tasks of the walk that an entry of `items[].tasks` stands for, or None when a task of version 1 writes into the folder."""
    import scaffold_plan as sp
    folder = re.fullmatch(r"writes:\s*(\S.*)", entry.strip(), re.DOTALL)
    rows = [(where, up) for kind, where, up in tasks if kind == "task"]
    if not folder:
        return [(where, up) for where, up in rows if sp._numbered_id(up, up["task"]) == entry.strip()]
    found = []
    for where, up in rows:
        name, key = sp._numbered_id(up, up["task"]), sp._file_key(_plain(folder[1], up), up)
        if any(act.task == name and (key == "." or sp._below(act.key, key) is not None) for act in up["site"].acts):
            found.append((where, up))
    if not found and rows:
        up = rows[-1][1]
        key = sp._file_key(_plain(folder[1], up), up)
        if any(act.kind == "name" and sp._below(act.key, key) is not None for act in up["site"].acts):
            return None
    return found


def _steps_of(criterion, task, up):
    """The numbers of the steps whose changes and parts a criterion proves."""
    import scaffold_plan as sp
    from plan_change_rules import _change_steps
    name, alone = sp._criterion_id(criterion, task), len(sp._rows(task, "criteria")) == 1
    found = set()
    for change in sp._rows(task, "changes"):
        if alone or str(change.get("criterion")).strip() == name:
            found |= _change_steps(change, task, up)
    for part in (part for out in sp._rows(task, "outputs") for part in sp._rows(out, "holds")):
        if (alone or str(part.get("criterion")).strip() == name) and (source := sp._step_of(part)):
            found.add(source[0])
    return found


def _covers(row):
    from scaffold_plan import _spec_strings
    return {name.strip() for name in _spec_strings(row.get("covers"))}


def _lacking(item, task, up):
    """What a task lacks for one of its items, or None."""
    import scaffold_plan as sp
    from plan_output_rules import _written_by
    name, kind = item["id"].strip(), item.get("kind")
    steps = {n for n, step in enumerate(sp._rows(task, "steps"), 1) if name in _covers(step)}
    if kind not in PROVEN:
        if not steps:
            return f"no step of this task covers {name}, a {kind}. Add {name} to `covers` of the step that performs it"
        writing = {n for out in sp._rows(task, "outputs") if sp._is_text(out.get("path")) for _part, numbers in _written_by(out, task, up) for n in numbers}
        if kind == "deliverable" and not steps & writing:
            told = " and ".join(map(str, sorted(steps)))
            return (f"step {told} covers {name}, a deliverable, and writes no output of the task. Add {name} to `covers` of the step that writes the "
                    "file, or name the step in `from` of a part or in `step` of a change")
        if kind != "rule":
            return None
    proofs = [(sp._criterion_id(row, task), row) for row in sp._rows(task, "criteria") if name in _covers(row) or steps & _steps_of(row, task, up)]
    if not proofs:
        return f"no criterion of this task covers {name}, a{'n' if kind[0] in 'aeiou' else ''} {kind}. Add {name} to `covers` of the criterion that proves it"
    if all(row.get("strength") != "report" and not any(check.get("owner") != "orchestrator" for check in sp._rows(row, "checks")) for _name, row in proofs):
        return f"{' and '.join(own for own, _row in proofs)} covers {name}, a {kind}, and this task runs none of its checks. Add a check with the owner `runner`"
    return None


def uncovered(spec, tasks):
    """A `Gap` for each task that neither performs nor proves an item that names it, in the order of the items."""
    import scaffold_plan as sp
    for _at, item in sp._located(spec, "items", "plan"):
        if not (sp._is_text(item.get("id")) and sp._is_text(item.get("kind"))):
            continue  # the lint asks for both
        seen = set()
        for entry in sp._spec_strings(item.get("tasks")):
            for where, up in _acting(entry, tasks) or ():
                if where not in seen:
                    seen.add(where)
                    if message := _lacking(item, up["task"], up):
                        yield Gap(where, up, item["id"].strip(), f"{message}, or remove the task from `tasks` of the item")


def item_cover(spec, _config, _root, tasks, errors, _notes):
    """Each task performs and proves the items that name it, and a folder of `writes:` has a writer."""
    import scaffold_plan as sp
    errors.extend(f"{gap.place}: {gap.message}" for gap in uncovered(spec, tasks))
    for at, item in sp._located(spec, "items", "plan"):
        for entry in sp._spec_strings(item.get("tasks")):
            if re.match(r"\s*writes:", entry) and _acting(entry, tasks) == []:
                errors.append(f"{at}: 'tasks' holds {entry}, and no task of the plan writes there, so nobody acts on the item. Name a folder that a task writes into, or a task id")


def _shown(up):
    from scaffold_plan import _numbered_id
    title = " ".join(str(up["task"].get("title") or up["task"].get("name")).split())
    return f"{_numbered_id(up, up['task'])} ({title})"


def served(spec, _config, _root, tasks, errors, notes):
    """An item names each task. Two tasks with exactly the same items may be one task."""
    import scaffold_plan as sp
    items = {}
    for at, item in sp._located(spec, "items", "plan"):
        for entry in (*sp._spec_strings(item.get("tasks")), *sp._spec_strings(item.get("settled_by"))):
            for where, _up in _acting(entry, tasks) or ():
                items.setdefault(where, {})[str(item.get("id") or at).strip()] = None
    alike = {}
    for where, up in ((where, up) for kind, where, up in tasks if kind == "task" and sp.is_int(up["task"].get("number"))):
        if where in items:
            alike.setdefault(frozenset(items[where]), []).append((where, up))
        else:
            errors.append(f"{where}: no item of the plan names {_shown(up)}. Name the task in `tasks` of the item that it serves, or drop the task")
    for rows in alike.values():
        if len(rows) > 1:
            notes.append(f"{' and '.join(_shown(up) for _where, up in rows)} serve exactly the same items: {', '.join(items[rows[0][0]])}. Check whether they are one task")


# ---- each new name with the task that adds its call

# A sign can mean something else: `//` divides in Python, and `--` ends the options of a command.
HASH_RE = re.compile(r"(?:^|\s)#.*")
COMMENT_RE = re.compile(r"(?:^|\s)(?:#|//|/\*).*|^\s*(?:--|\*/?)(?:\s.*|$)")


def _new_names(change, up):
    """The names that a change brings, without the module or the class in front of them."""
    from plan_change_rules import NAME_RE, _new_functions
    text = _plain(str(change.get("new") or ""), up).strip().strip("`")
    form = NAME_RE.match(text)
    first = [form[1]] if form and re.match(r"\s*(?:$|[(:={])", text[form.end():]) else []
    return list(dict.fromkeys(name.rpartition(".")[2] for name in (*first, *_new_functions(text)) if name.rpartition(".")[2]))


def _uses(file, names):
    """A file holds one of the names in another place than a comment and its own definition."""
    from plan_part_rules import _tiers, text_lines
    from scaffold_plan import path_kind
    lines = (text_lines(file) if file.is_file() else None) or []
    if path_kind(file.name) == "code":
        comment = HASH_RE if file.suffix in (".py", ".pyi", ".sh") else COMMENT_RE
        lines = [comment.sub("", line) for line in lines]
    for name in names:
        whole = re.compile(rf"(?<![\w-]){re.escape(name)}(?![\w-])")
        if any(whole.search(line) and not any(re.match(form, line) for form in _tiers(name)[0]) for line in lines):
            return True
    return False


def callers(spec, _config, root, tasks, errors, _notes):
    """Somebody changes each file that shall call a new name, or the file calls it already."""
    import scaffold_plan as sp
    from plan_fields import _wires_a_file, caller_of
    from plan_part_rules import PartFinder
    if not root or not tasks:
        return
    finder, written = PartFinder(spec, root, tasks), {}
    for act in finder.acts:
        if act.kind != "remove":
            written.setdefault(act.task, set()).update([act.key, *([act.source[0]] if act.source else [])])  # a moved file has two names

    def writes(task, key):
        return any(sp._below(key, own) is not None for own in written.get(task, ()))

    for where, up in ((where, up) for kind, where, up in tasks if kind == "task" and up["pending"]):
        own = sp._numbered_id(up, up["task"])

        def there(path, up=up):
            return any(sp._state(up[when], sp._file_key(path, up), True)[0] in ("there", "open") for when in ("before", "site"))

        for at, change in sp._located(up["task"], "changes", where):
            for entry in change["wired_at"] if sp._is_texts(change.get("wired_at")) else []:
                caller = caller_of(_plain(entry, up), there)
                if not _wires_a_file(caller, change.get("kind") == "design"):
                    continue
                task = caller.task or own
                key = sp._file_key(caller.path, finder.tasks.get(task, up))
                # The rule on receivers looks up a task that this plan lacks, and the one on paths a file that nobody has.
                if (task not in finder.tasks and task not in written) or key.startswith("{") or not there(key) or writes(task, key):
                    continue
                names, today = _new_names(change, up), finder.history(caller.path, up)[0]
                if names and today and _uses(root / today, names):
                    continue
                others = [name for name in written if writes(name, key)]
                errors.append(f"{at}: 'wired_at' names {caller.path}, and {task} does not write this file, so nobody adds the call of {', '.join(names) or 'the new name'} there. " + (
                    f"{' and '.join(others)} writes it: put this id in front of the entry" if others else
                    "Add the file to the outputs of the task, or put the id of the task that adds the call in front of the entry"))


# ---- each outcome with the task that takes it up

# What decides: the ids of its tasks, its own id, the objects around the first task, the files that carry the result, and the words of a verdict.
Decider = namedtuple("Decider", "tasks name up files words")
NOT_DONE_RE = re.compile(r"\b(?:not|no|none|without|absent|missing|skip\w*|unchanged|block\w*|n/a)\b", re.IGNORECASE)
ENDINGS = {"PARTIAL": re.compile(r"\bpartial", re.IGNORECASE), "go on": re.compile(rf"\b(?:go(?:es)? on|went on|partial\w*|fail\w*)\b|{NOT_DONE_RE.pattern}", re.IGNORECASE),
           "only_if": re.compile(rf"\b(?:halt\w*|stop\w*)\b|{NOT_DONE_RE.pattern}", re.IGNORECASE)}


def _number(name):
    """The place of a task in the plan, from its id."""
    from plan_fields import PLACE_RE
    form = PLACE_RE.fullmatch(name)
    return tuple(int(n) for n in form.groups()[1:]) if form and form[4] else None


def _deciders(spec, tasks):
    """(where, outcomes object, Decider) of each criterion, each list of words and each gate that a task which has not started can still decide."""
    import scaffold_plan as sp
    rows = [(where, up, sp._numbered_id(up, up["task"])) for kind, where, up in tasks if kind == "task"]

    def files(up):
        return {sp._file_key(_plain(path, up), up) for path, _new in sp._own_files(up["task"])}

    used = {}
    for where, up, name in rows:
        for verdict in sp._rows(up["task"], "verdicts"):
            used.setdefault(id(sp._word_list(verdict, up)), []).append((up, name))
        for at, criterion in sp._located(up["task"], "criteria", where) if up["pending"] else ():
            yield at, criterion, Decider([name], None, up, files(up), [])
    for at, fact in sp._located(spec, "facts", "plan"):
        by = used.get(id(fact), [])
        if fact.get("kind") == "words" and (not by or any(up["pending"] for up, _name in by)):
            keys = set().union(*(files(up) for up, _name in by))
            yield at, fact, Decider([name for _up, name in by], None, by[0][0] if by else None, keys, sp._plain_words(fact) if by else [])
    for sprint_at, sprint in _each(spec, "sprints"):
        for session_at, session in _each(sprint, "sessions"):
            inside = [(up, name) for _where, up, name in rows if up["session"] is session]
            for at, gate in sp._located(session, "gates", f"{sprint_at}.{session_at}") if any(up["pending"] for up, _name in inside) else ():
                up = inside[0][0]
                keys = {sp._file_key(word, up) for word in sp._words_of(_plain(str(gate.get("hands")), up)) if sp._is_path_word(word)}
                before = str(gate.get("before")).strip()
                yield at, gate, Decider([before if _number(before) else inside[-1][1]], str(gate.get("id")), up, keys, [])


def _takes_up(task, up, value, decider, spec):
    """(a task takes an outcome up, the reads of the verdict whose `only_if` leaves the value out)."""
    import scaffold_plan as sp
    reads = [read for step in sp._rows(task, "steps") for read in sp._rows(step, "reads") if sp._is_text(read.get("path"))]
    reads += [{"path": path} for criterion in sp._rows(task, "criteria") for check in sp._rows(criterion, "checks") for path in sp._spec_strings(check.get("reads"))]
    mine = [read for read in reads if any(sp._below(key, own) is not None or sp._below(own, key) is not None
                                          for key in [sp._file_key(_plain(read["path"], up), up)] for own in decider.files)]
    closed = [read["only_if"] for read in mine if sp._is_texts(read.get("only_if")) and read["only_if"]]
    if value in decider.words and closed and not any(value in [word.strip("`\"' ") for word in words] for words in closed):
        return False, closed
    names = [*decider.tasks, *([decider.name] if decider.name else [])]
    covered = {name for key in ("steps", "criteria") for row in sp._rows(task, key) for name in _covers(row)}
    items = [item for item in sp._rows(spec, "items") if str(item.get("id")).strip() in covered]
    hangs = any(str(item.get("settled_by")).strip() in names or set(sp._spec_strings(item.get("tasks"))) & set(names) or (
        isinstance(item.get("source"), dict) and sp._file_key(_plain(str(item["source"].get("path")), up), up) in decider.files) for item in items)
    given = [sp._cited(f"fact:{name}", up, task) or {} for text in sp._spec_strings(task) for kind, name in CITATION_RE.findall(text) if kind == "fact"]
    cites = any(str(fact.get("made_by")).split(" ")[0] in names for fact in given)
    named = any(value in sp._spec_strings(read.get("only_if")) for read in reads) or any(
        any(sp._names_part(str(out["when"]), word) for word in (value, *names)) for out in sp._rows(task, "outputs") if sp._has(out, "when"))
    approved = decider.name and any(effect.get("approval") == decider.name for effect in sp._rows(task, "effects"))
    return bool(mine or hangs or cites or named or approved), []


def outcomes(spec, _config, _root, tasks, errors, _notes):
    """Each outcome has somebody who acts on it, and each ending that the fields show stands in the outcomes of its criterion."""
    import scaffold_plan as sp
    from plan_resolve_rules import WHO_ACTS_RE
    around = {sp._numbered_id(up, up["task"]): up for kind, _where, up in tasks if kind == "task"}
    for at, obj, decider in _deciders(spec, tasks):
        for spot, row in sp._located(obj, "outcomes", at):
            if not (sp._is_text(row.get("then")) and sp._is_text(row.get("value"))):
                continue
            opens = WHO_ACTS_RE.match(row["then"].strip())
            if not opens:
                if not decider.words:  # the rule on verdicts tests a list that a verdict uses
                    errors.append(f"{spot}: 'then' must open with a task id, `this task` or `stop`, such as `stop, and ask the user`, got "
                                  f"{json.dumps(row['then'], ensure_ascii=False)}")
                continue
            name, value = opens[0], re.sub(r":\s*exit \d+$", "", row["value"].strip())
            up = around.get(name)
            if up is None or not decider.tasks or name in decider.tasks:
                continue
            places = [_number(own) for own in decider.tasks]
            if None in places:
                continue  # the lint asks for the number that is missing
            if all(_number(name) < place for place in places):
                errors.append(f"{spot}: 'then' names {name}, which runs before {decider.tasks[0]}{f' behind the gate {decider.name}' if decider.name else ''}, so it cannot act on this outcome. "
                              "Name a later task, `this task` or `stop`")
                continue
            held, closed = _takes_up(up["task"], up, value, decider, spec) if up["pending"] else (True, [])
            if closed:
                errors.append(f"{spot}: 'then' sends {value} to {name}, and `only_if` of its read lists {', '.join(word for words in closed for word in words)}, so the task halts on "
                              f"{value}. Add {value} to `only_if`, or name another task")
            elif not held:
                source = f"the gate {decider.name}" if decider.name else decider.tasks[0]
                errors.append(f"{spot}: 'then' sends {value} to {name}, and nothing in this task takes the outcome up. Give it a read of a file of {source} with `only_if`, or "
                              "an item in `covers` that hangs on it")
    _open_reads(tasks, around, errors)
    for kind, where, up in tasks:
        if kind == "task" and up["pending"]:
            _endings(where, up, around, errors)


def _open_reads(tasks, around, errors):
    """Each read of the verdict of an earlier task says with which values the task goes on."""
    import scaffold_plan as sp
    from plan_output_rules import _refused
    from plan_resolve_rules import _reads_verdict
    for kind, where, up in tasks:
        if kind != "task" or not up["pending"]:
            continue
        reads = {spot: read for at, step in sp._located(up["task"], "steps", where) for spot, read in sp._located(step, "reads", at)}
        if not reads:
            continue
        known, told, before = None, set(), {act.task for act in up["before"].acts}
        for name, other in around.items():
            for verdict in sp._rows(other["task"], "verdicts") if name in before else ():
                found = []
                if sp._is_text(verdict.get("name")):
                    _reads_verdict(verdict, name, other, where, up, found)
                for spot in [error.partition(": ")[0] for error in found]:
                    read = reads.get(spot)
                    if read is None or spot in told or sp._has(read, "only_if") or (sp._has(read, "use") and not sp._has(read, "part")):
                        continue
                    told.add(spot)
                    known = _refused(sp._lint_steps, where, up) if known is None else known
                    if not any(error.startswith(f"{spot}:") for error in known):
                        words = sp._plain_words(sp._word_list(verdict, other))
                        errors.append(f"{spot}: this read shows the verdict {verdict['name'].strip()} of {name}, and it has no 'only_if', so the task starts after each verdict. "
                                      f"List the values with which it goes on, from {', '.join(words) or 'the words of the verdict'}")


def _endings(where, up, around, errors):
    """Each ending of the steps of a criterion stands in its `outcomes`."""
    import scaffold_plan as sp
    task = up["task"]
    steps, answered = sp._rows(task, "steps"), {str(row.get("about")) for row in sp._rows(task, "answers") if row.get("ask") == "endings"}
    gates = {str(gate.get("id")): gate for gate in sp._rows(up["session"], "gates")}

    def whole(read):
        """The values are all words of the verdicts in this file, so no verdict halts the step."""
        key = sp._file_key(_plain(str(read.get("path")), up), up)
        writers = [around[act.task] for act in up["before"].acts if act.key == key and act.task in around]
        words = {word for other in writers for verdict in sp._rows(other["task"], "verdicts") for word in sp._plain_words(sp._word_list(verdict, other))}
        return bool(words) and words <= {word.strip().strip("`\"'") for word in read["only_if"]}

    for number, (at, criterion) in enumerate(sp._located(task, "criteria", where)):
        own, name = sorted(n for n in _steps_of(criterion, task, up) if 1 <= n <= len(steps)), sp._criterion_id(criterion, task)
        rows, alone = sp._rows(criterion, "outcomes"), len(sp._rows(task, "criteria")) == 1
        texts = [f"{row.get('value')} {row.get('then')}" for row in rows]
        found = []
        for n in own:
            status = steps[n - 1].get("fail_status")
            if status in ("PARTIAL", "go on") and rows and not any(ENDINGS[status].search(text) for text in texts):
                found.append(f"step {n} may end with {status}")
            limits = [read["only_if"] for read in sp._rows(steps[n - 1], "reads") if sp._is_texts(read.get("only_if")) and read["only_if"] and not whole(read)]
            if limits and not any(ENDINGS["only_if"].search(text) for text in texts) and not any(f"criteria[{number}]" in about for about in answered):
                found.append(f"step {n} halts on each value but {', '.join(limits[0])}")
            for effect in sp._rows(task, "effects"):
                gate = gates.get(str(effect.get("approval"))) if effect.get("step") == n else None
                refusing = [str(row.get("value")).strip() for row in sp._rows(gate or {}, "outcomes") if row.get("allows") == "no" and row.get("value") != "no answer"]
                if refusing and rows and not any(NOT_DONE_RE.search(text) or any(sp._names_part(text, value) for value in refusing) for text in texts):
                    found.append(f"the answer {refusing[0]} of the gate {effect['approval']} stops step {n}")
        for out in sp._rows(task, "outputs"):
            mine = alone or any(str(row.get("criterion")).strip() == name for row in (*sp._rows(out, "holds"), *(
                change for change in sp._rows(task, "changes") if any(home is out for home in sp._home_outputs(change, task, up)))))
            if mine and sp._is_text(out.get("when")) and rows:
                words = {word for word in re.findall(r"[^\W\d_]{4,}", out["when"].lower()) if word not in ("when", "with", "from", "that", "this", "file")}
                if not any(NOT_DONE_RE.search(text) or words & set(re.findall(r"[^\W\d_]{4,}", text.lower())) for text in texts):
                    found.append(f"{out['path']} is written only when {re.sub(r'^(?:only )?when ', '', out['when'])}")
        errors.extend(f"{at}: {told}, and no entry of 'outcomes' names this ending. Add one, such as {{\"value\": \"blocked\", \"then\": \"stop, and report it\"}}" for told in found)
