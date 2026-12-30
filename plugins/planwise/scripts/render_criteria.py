"""The criteria and the guardrails, printed with one text on every level of a plan.

`scaffold_render.py` puts each list of this module into the list of its document. This module imports nothing from `scaffold_render`.

* `criteria_lines(rows)` writes each criterion of a plan file. A row is a `Criterion(text, details)`: the text of the checkbox, and the entries
  below it, of which each one can have several lines.
* `exit_rows(env, sprint=None, session=None)` gives a `Criterion` for each exit criterion in the scope of a typed sprint or session, or of the
  plan without both. The text and the details of an item are the same for each scope. Another plan file prints them with
  `criteria_lines(exit_rows(env, env.typed_sprint))`.
* `closing_rows(env)` gives the `Criterion` of each exit criterion that the last session of the sprint of `env` tests: those of the sprint, and for
  the last sprint those of the whole plan too. `closing_commands(env)` gives (item id, the names around its task, the command) for each of their checks.
* An item is in the scope of a document when its `scope` lies inside of it, or when a task of the document performs or proves it. So a
  criterion of the plan stands in the Sprint Plan and the Orchestration of the task that proves it too. A guardrail binds each sprint inside of its
  scope, so it also stands in the Sprint Plan of a sprint without a task that covers it.
* `m_criteria` writes the pair `criteria` of the Master Plan: under the heading of each sprint the exit criteria with this scope, and under the
  heading of the project those of the whole plan, in front of the fixed items of the template.
* `s_items` writes the pairs `criteria` and `guardrails` of a Sprint Plan, `o_criteria` the pair `criteria` of an Orchestration, and
  `t_criteria` that of a task file. Its last item names the checks that the build adds.

Each handler returns None for a document of version 1, and `t_criteria` also for a task without `criteria`.
"""

import os
import re
import sys
from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace
from weakref import WeakKeyDictionary

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from render_checks import CHECK_SOURCES, _expected, _placed, rooted, typed_checks, up_of
from render_rows import (
    H,
    consume,
    item_text,
    plan_text,
    printed_ids,
    read_pair,
    session_id,
    task_id,
)
from render_steps import _indented, shown_command
from render_tables import _id_order, _owed, _source, code, filled_pair

Criterion = namedtuple("Criterion", "text details")
# What a task does for an item: the steps that perform it, or else those whose work the criteria prove, and [(id, criterion)] of the criteria.
Cover = namedtuple("Cover", "up steps criteria")
SPRINT_HEAD_RE = re.compile(r"### Sprint-\d+ Complete When:")
ADDED_RE = re.compile(r"(?:# |- )([^·\r\n]+?) · (?:runner|orchestrator) · ")
_FOUND = WeakKeyDictionary()  # {the record of one render: its covers}, because each plan file asks for the same ones


def criteria_lines(rows):
    """One checkbox for each criterion, with its details below it."""
    out = []
    for row in rows:
        out.append(f"- [ ] {row.text}")
        for detail in row.details:
            first, *rest = detail.split("\n")
            out += [f"  - {first}", *_indented(rest, "    ")]
    return out


# ---------------------------------------------------------------- who covers an item

def _covers_by_item(env):
    """{item id: [Cover]} over each task of version 2, in the order of the plan."""
    if env.rec in _FOUND:
        return _FOUND[env.rec]
    import scaffold_plan as sp
    from plan_cover_rules import _covers, _steps_of
    from plan_fields import _walk
    root, found = Path(os.path.abspath(env.project_root)), {}
    for kind, _where, up in _walk(env.typed_plan, env.config or sp._found_config(root), root):
        if kind != "task":
            continue
        task, own = up["task"], {}
        steps = {n: _covers(step) for n, step in enumerate(sp._rows(task, "steps"), 1)}
        for n, names in steps.items():
            for name in names:
                own.setdefault(name, Cover(up, [], []))
                own[name].steps.append(n)
        for row in sp._rows(task, "criteria"):
            proven = _steps_of(row, task, up)
            for name in _covers(row).union(*(steps.get(n, ()) for n in proven)):
                own.setdefault(name, Cover(up, [], [])).criteria.append((sp._criterion_id(row, task), row))
        for name, cover in own.items():
            if not cover.steps:
                cover.steps.extend(sorted(set().union(*(_steps_of(row, task, up) for _name, row in cover.criteria))))
            found.setdefault(name, []).append(cover)
    _FOUND[env.rec] = found
    return found


def _items(env, kind, place=(), from_above=False):
    """The items of a kind in the scope of a document, in the order of their ids. `place` holds the numbers of its sprint and its session.

    `from_above` adds each item whose own scope contains the document.
    """
    from scaffold_plan import _item_scope, _rows
    covers = _covers_by_item(env)

    def inside(item):
        scope = _item_scope(item) or ()
        if from_above and place[:len(scope)] == scope:
            return True
        numbers = [(up["sprint"].get("number"), up["session"].get("number")) for up, _steps, _criteria in covers.get(str(item.get("id")).strip(), ())]
        return any(one[:len(place)] == place for one in [scope, *numbers])

    return sorted((item for item in _rows(env.typed_plan, "items") if item.get("kind") == kind and inside(item)), key=_id_order)


def _name(env, up):
    from scaffold_plan import _numbered_id
    return printed_ids(_numbered_id(up, up["task"]), env.typed_plan)


def _told(env, up, place, text, command=False):
    return plan_text(str(text), env.typed_plan, place, env.project_root, command, up["task"])


def _around(env, up):
    """`env` for the task that `up` stands for, whose session can be another one."""
    return SimpleNamespace(**{**vars(env), "sprint": up["sprint"], "session": up["session"], "typed_task": up["task"]})


def _placed_command(check, up):
    """(the typed command of a check or None, its own folder and shell or those of its task)."""
    import scaffold_plan as sp
    command = check["command"] if sp._is_text(check.get("command")) else sp._claimed_command(check, up)
    return command, {key: row[key] for key in ("folder", "shell") for row in (up["task"], check) if sp._is_text(row.get(key))}


def _proofs(env, cover, in_cell=False):
    """An entry for each check that proves an item in one task: the strength, the task, the check, its command or its method, and what it must return.

    `in_cell`: the entry stands in a cell of a table, which holds no command of several lines, so the entry names the check with the command.
    """
    import scaffold_plan as sp
    from plan_output_rules import _check_ids
    task, out, around = cover.up["task"], [], _around(env, cover.up)
    for name, row in cover.criteria:
        head = f"{row.get('strength') or 'must'}: {_name(env, cover.up)} {name}"
        for number, check in zip(_check_ids(row, task), sp._rows(row, "checks"), strict=True):
            place = f"{_name(env, cover.up)}, check {number}"
            expect = [" ".join(_told(env, cover.up, f"{place}, `expect`", text).split()) for text in sp._spec_strings(check.get("expect"))]
            command, own = _placed_command(check, cover.up)
            if command:
                placed = "".join(f", in the {key} {code(value)}" for key, value in _placed(own, place, around))
                if re.search(r"(?<!\{)\{base\}(?!\})", command):
                    placed += f", with the base commit of {_name(env, cover.up).rpartition('-')[0]}"
                command = printed_ids(_told(env, cover.up, f"{place}, `command`", rooted(command, own, around), True), env.typed_plan).strip()
                front, back = f"{head}, check {number}: ", f"{placed} → expect {_expected(expect)}"
                out.append(f"{front}the command of check {number} in {_name(env, cover.up)}{back}" if in_cell and "\n" in command else shown_command(command, front, back))
            else:
                method = " ".join(_told(env, cover.up, f"{place}, `method`", check.get("method") or "").split()).removesuffix(".")
                out.append(f"{head}, check {number}: {method}. Expect {', '.join(expect)}")
    return out


def exit_rows(env, sprint=None, session=None):
    """The exit criteria in the scope of a typed sprint or session, or all of them, each with its proofs."""
    place = tuple(row["number"] for row in (sprint, session) if row)
    return [_exit_row(env, item) for item in _items(env, "exit criterion", place)]


def _of_whole_plan(env, item):
    """An item binds the whole plan. A scope that names no sprint of the plan drops no item."""
    from scaffold_plan import _item_scope
    scope = _item_scope(item) or ()
    return not scope or scope[0] not in {sprint["number"] for sprint in env.spec["sprints"]}


def _closing_items(env):
    own = _items(env, "exit criterion", (env.sprint["number"],))
    is_last = env.spec["sprints"][-1]["number"] == env.sprint["number"]
    return own + [item for item in _items(env, "exit criterion") if is_last and _of_whole_plan(env, item) and not any(item is one for one in own)]


def closing_rows(env):
    """The exit criteria that the last session of the sprint tests, each with its proofs."""
    return [_exit_row(env, item) for item in _closing_items(env)]


def closing_commands(env):
    """[(item id, the names around its task, a check with its command, its folder and its shell)] for the rows of `closing_rows`."""
    from scaffold_plan import _rows
    found = []
    for item in _closing_items(env):
        name = str(item["id"]).strip()
        for cover in _covers_by_item(env).get(name, ()):
            for check in (check for _criterion, row in cover.criteria for check in _rows(row, "checks")):
                command, own = _placed_command(check, cover.up)
                if command:
                    found.append((name, cover.up, {**own, "command": command}))
    return found


def _exit_row(env, item):
    covers = _covers_by_item(env).get(str(item.get("id")).strip(), [])
    proofs = [proof for cover in covers for proof in _proofs(env, cover)]
    owed = _owed(item, env.typed_plan, env.project_root)
    return Criterion(f"{item['id']}: {item_text(item['id'], env.typed_plan, env.project_root)}", proofs + ([owed] if owed else []) or ["No criterion of a task proves it"])


# ---------------------------------------------------------------- the three plan levels

def _written(lines, i, env, body):
    _inner, count = read_pair(lines, i)
    consume(env, lines, i, count, "derived")
    return [lines[i], *body, lines[i + count - 1]], count


def _or_none(rows, scope):
    return criteria_lines(rows) or [f"None: no exit criterion of the plan binds {scope}."]


def _fixed_items(block, env):
    """The items of the template that hold for each plan. The last session of the plan with a task owns them."""
    from scaffold_plan import _rows
    sessions = [(sprint["number"], session["number"], session_id(env.spec, sprint, session)) for sprint in env.spec["sprints"] for session in sprint["sessions"] if session["tasks"]]
    if not sessions:
        return []
    owner = max(sessions)[2]
    gates = any(_rows(session, "gates") for sprint in _rows(env.typed_plan, "sprints") for session in _rows(sprint, "sessions"))
    out = []
    for line in block:
        text, mark, _owner = line.partition(" — Owner: ")
        if gates and (row := re.fullmatch(r"- \[ \] \{(Every row of User-Action Gates[^,{}]*), or delete [^{}]*\}", text)):
            text = f"- [ ] {row[1]}"
        if mark and text.startswith("- [ ] ") and "{" not in text:
            out.append(f"{text}{mark}{owner}")
    return out


def m_criteria(lines, i, env):
    """The exit criteria of each sprint, and those of the whole plan with the fixed items."""
    if env.version == 1:
        return None
    from scaffold_plan import _item_scope
    inner, _count = read_pair(lines, i)
    heads = [k for k, line in enumerate(inner) if line.startswith("### ")]
    sprint_head = next((inner[k] for k in heads if SPRINT_HEAD_RE.match(inner[k])), f"### Sprint-{0} Complete When:")
    project = next((k for k in heads if not SPRINT_HEAD_RE.match(inner[k])), None)
    items, out = [(_item_scope(item) or (), item) for item in _items(env, "exit criterion")], []
    for sprint in env.spec["sprints"]:
        rows = [_exit_row(env, item) for scope, item in items if scope[:1] == (sprint["number"],)]
        out += [re.sub(r"Sprint-\d+", f"Sprint-{sprint['number']:02d}", sprint_head, count=1), *_or_none(rows, "this sprint alone"), ""]
    rows = [_exit_row(env, item) for _scope, item in items if _of_whole_plan(env, item)]
    out += [inner[project] if project is not None else "### Project Complete When:", *criteria_lines(rows), *_fixed_items(inner[project:] if project is not None else [], env)]
    return _written(lines, i, env, out)


def s_items(lines, i, env):
    """The exit criteria of the sprint, or its guardrails."""
    if env.version == 1:
        return None
    if "from: guardrails " in lines[i]:
        return _guardrails(lines, i, env)
    return _written(lines, i, env, _or_none(exit_rows(env, env.typed_sprint), "this sprint"))


def o_criteria(lines, i, env):
    """The exit criteria of the session."""
    if env.version == 1:
        return None
    return _written(lines, i, env, _or_none(exit_rows(env, env.typed_sprint, env.typed_session), "this session"))


def _guardrails(lines, i, env):
    """One row for each guardrail: the steps that keep it, and the criteria and checks that fail when it breaks."""
    root, rows = Path(os.path.abspath(env.project_root)), []
    for item in _items(env, "guardrail", (env.sprint["number"],), from_above=True):
        covers = _covers_by_item(env).get(str(item["id"]).strip(), [])
        steps = [f"{_name(env, cover.up)} step {n}" for cover in covers for n in cover.steps]
        gates = []
        for cover in covers:
            for name, row in cover.criteria:
                quoted = " ".join(_told(env, cover.up, f"{_name(env, cover.up)}, {name}", row.get("text")).split())
                proofs = [" ".join(proof.split()) for proof in _proofs(env, Cover(cover.up, [], [(name, row)]), in_cell=True)]
                gates.append(f"Success Criterion \"{quoted}\", {'; '.join(proofs)}")
        rows.append({"#": len(rows) + 1, "guardrail": f"{item['id']}: {item_text(item['id'], env.typed_plan, env.project_root)}", "source": _source(item, env.typed_plan, root),
                     "implementing step": ", ".join(steps) or "-", "failing gate": "; ".join(gates) or _owed(item, env.typed_plan, root) or "-"})
    return filled_pair("Guardrails", lines, i, env, rows)


# ---------------------------------------------------------------- the criteria of a task

def _task_row(env, up, row, steps):
    """The `Criterion` of a task: its items, its accepted outcomes, its checks, and what each covered item says."""
    import scaffold_plan as sp
    from plan_cover_rules import PROVEN, _covers, _steps_of
    from plan_output_rules import _check_ids
    from plan_resolve_rules import _is_command
    task, name = up["task"], sp._criterion_id(row, up["task"])
    place = f"{task_id(env.spec, env.sprint, env.session, env.task)}, {name}"

    def told(key, text, command=False):
        return " ".join(_told(env, up, f"{place}, `{key}`", text, command).split())

    items, details = [told("items", text) for text in sp._spec_strings(row.get("items"))], []
    if sp._is_text(row.get("items_from")):
        source = _told(env, up, f"{place}, `items_from`", rooted(row["items_from"], {}, env), True).strip() if _is_command(row["items_from"], up) else told("items_from", row["items_from"])
        items.append(shown_command(source, f"{'each other one' if items else 'each one'} of "))
    if items:
        details.append(f"Items: {'; '.join(items)}")
    if outcomes := [f"{code(told('outcomes', one['value']))}: {told('outcomes', one.get('then') or '-')}" for one in sp._rows(row, "outcomes") if sp._is_text(one.get("value"))]:
        details.append(f"Accepted outcomes: {'; '.join(outcomes)}")
    if checks := _check_ids(row, task):
        details.append(f"Check{'s' if len(checks) > 1 else ''}: {', '.join(checks)}")
    covered = _covers(row).union(*(steps.get(n, ()) for n in _steps_of(row, task, up)))
    details += [f"{item['kind'].capitalize()} {item['id']}: {item_text(item['id'], env.typed_plan, env.project_root)}"
                for item in sorted(sp._rows(env.typed_plan, "items"), key=_id_order) if item.get("kind") in PROVEN and str(item.get("id")).strip() in covered]
    if not sp._is_text(row.get("text")):
        raise ValueError(f"{place}, `text`: the criterion says nothing. Type what must be true")
    return Criterion(f"{name} ({row.get('strength') or 'must'}): {told('text', row['text'])}", details)


def added_checks(env, up):
    """The names of the checks that the build adds, as the Before and the After block show them."""
    rows = [row for source in CHECK_SOURCES if getattr(source, "__wrapped__", source) is not typed_checks for row in source(env, up)]
    found = [ADDED_RE.match(line) for row in rows for line in (row.after, row.before) if line]
    return list(dict.fromkeys(match[1] for match in found if match))


def t_criteria(lines, i, env):
    """The criteria of the task, and one last item for the checks that the build adds."""
    from plan_cover_rules import _covers
    from scaffold_plan import _rows
    criteria = [] if env.version == 1 else _rows(env.typed_task or {}, "criteria")
    if not criteria:
        return None
    up, steps = up_of(env), {n: _covers(step) for n, step in enumerate(_rows(env.typed_task, "steps"), 1)}
    rows = [_task_row(env, up, row, steps) for row in criteria]
    if added := added_checks(env, up):
        rows.append(Criterion(f"Each check that the build adds gives its expected result: {', '.join(added)}", []))
    return _written(lines, i, env, criteria_lines(rows))


# The handlers of version 2 for each document, each with the opening comment of its pair.
MASTER_CRITERIA = [H(r"<!-- from: criteria -->", m_criteria)]
SPRINT_CRITERIA = [H(r"<!-- from: criteria -->", s_items), H(r"<!-- from: guardrails -->", s_items)]
ORCH_CRITERIA = [H(r"<!-- from: criteria -->", o_criteria)]
TASK_CRITERIA = [H(r"<!-- from: criteria -->", t_criteria)]
