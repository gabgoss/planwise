"""Which condition of a template mark holds for a document of a plan.

A template marks a block with `<!-- REQUIRED when: <condition> -->`. `render_blocks.py` asks which blocks a document of version 2 keeps,
and `plan_fields.py` offers `conditions` again.

* `CONDITIONS` maps the name of each condition to its test. A mark with another name is an error of the template.
* `conditions(session, task, spec=None, sprint=None, root=None, config=None, texts=())` gives the names of the conditions that hold. The objects are
  the typed ones behind `derive`. A task file gives its session and its task, an Orchestration and a Recovery file the session, a Sprint Plan only the
  sprint, and the Master Plan none of them. `texts` holds the body texts of a task file, because a body can name a rule.

A condition on the tasks holds when one task of the document has it. Four conditions look further:

* `outputs has sql` holds for a `.sql` output, and for an effect whose target is typed as `database: <name>: <table>, <table>`.
* `facts has drift` reads the claims and the cited facts of these tasks, and for the Master Plan each fact.
* `rules has any` holds only for a task file, and `mode is ...` only for a file of a session.
* `items has any` reads the whole plan, and `items has sprint` the sprint of the document.

`sql_outputs(scope)` gives (the names around the task, the output) for each `.sql` output of a `Scope`.
"""

import re
import sys
from collections import namedtuple

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

LONG_MINUTES = 5
# What a test reads: `tasks` holds (the names that the rules of the fields give their functions, the task) for each task of the document,
# `sessions` its sessions, and `task` is None outside of a task file.
Scope = namedtuple("Scope", "version plan sprint session task sessions tasks root config texts")


def _has(key):
    """A test for an entry in a list of a task."""
    return lambda scope: any(_rows(task, key) for _up, task in scope.tasks)


def _rows(obj, key):
    from scaffold_plan import _rows as rows
    return rows(obj or {}, key)


def _changes(*kinds):
    return lambda scope: any(change.get("kind") in kinds for _up, task in scope.tasks for change in _rows(task, "changes"))


def _outputs(scope):
    """(the names around the task, the output with its path as the plan prints it) for each output of the document."""
    from plan_fields import _plain
    from scaffold_plan import _is_text
    return [(up, {**out, "path": _plain(out["path"], up)}) for up, task in scope.tasks for out in _rows(task, "outputs") if _is_text(out.get("path"))]


def sql_outputs(scope):
    """The entries of `_outputs` that are a `.sql` file, or a folder with such files."""
    from scaffold_plan import _spec_strings
    return [(up, out) for up, out in _outputs(scope) if any(name.strip(" `").lower().endswith(".sql") for name in (out["path"], *_spec_strings(out.get("endings"))))]


def _writes_sql(scope):
    from plan_database_rules import database_of
    from plan_fields import _plain
    from scaffold_plan import _is_text
    return bool(sql_outputs(scope)) or any(database_of(_plain(effect["target"], up)) for up, task in scope.tasks for effect in _rows(task, "effects") if _is_text(effect.get("target")))


def _writes_code(scope):
    from scaffold_plan import file_kinds
    return any("code" in file_kinds(out) for _up, out in _outputs(scope))


def _paths(up):
    """The file keys of what a task writes. An output of version 1 is a text."""
    import scaffold_plan as sp
    from render_rules import _outputs as written
    outputs = up["task"].get("outputs")
    old = [sp.plain_path(sp._clean_file_cell(out)) for out in outputs if sp._is_text(out)] if isinstance(outputs, list) else []
    return {sp._file_key(path, up) for path in (*old, *(path for _out, path in written(up)))}


def _writes_shared(scope):
    from render_shared import (  # the rows below the heading follow the same rule
        _meet,
        writes_of,
    )
    mine = [(up["sprint"], write) for up, _task in scope.tasks for write in writes_of(up)]
    return bool(mine) and any(sprint is not up["sprint"] and _meet(write, other)
                              for up in _all_tasks(scope.plan, scope.root, scope.config) for other in writes_of(up) for sprint, write in mine)


def _all_tasks(plan, root, config, sprints=None, sessions=None):
    """The names around each task of a plan, or of these sprints or sessions."""
    from render_rules import _around
    return [_around(plan, sprint, session, task, root, config) for sprint in (_rows(plan, "sprints") if sprints is None else sprints)
            for session in (_rows(sprint, "sessions") if sessions is None else sessions) for task in _rows(session, "tasks")]


def _binds_sprint(scope):
    """An item is for this sprint: by its scope, by a task that it names, or by the file that it comes from."""
    import scaffold_plan as sp
    from plan_fields import PLACE_RE, _plain
    if not scope.sprint:
        return False
    number, up = scope.sprint.get("number"), {"plan": scope.plan}
    sources = [_plain(row["path"], up) for row in _rows(scope.sprint, "sources") if sp._is_text(row.get("path"))]
    for item in _rows(scope.plan, "items"):
        places = [PLACE_RE.fullmatch(name.strip()) for name in sp._spec_strings(item.get("tasks"))]
        source = item["source"].get("path") if isinstance(item.get("source"), dict) else None
        if ((sp._item_scope(item) or ())[:1] == (number,) or any(place and place[4] and int(place[2]) == number for place in places)
                or (sp._is_text(source) and any(sp._on_disk_same(scope.root, _plain(source, up), path) for path in sources))):
            return True
    return False


def _runs_long(scope):
    from plan_fields import _plain

    def minutes(value, up):
        if isinstance(value, dict):
            return any(_minutes_of(row, up) > LONG_MINUTES if key == "minutes" else minutes(row, up) for key, row in value.items())
        return isinstance(value, list) and any(minutes(row, up) for row in value)

    def _minutes_of(value, up):
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            return 0
        return max(map(float, re.findall(r"\d+(?:\.\d+)?", _plain(value, up))), default=0) if isinstance(value, str) else value
    return any(minutes(task, up) for up, task in scope.tasks)


def _cited(scope):
    """The facts that the tasks of the document cite, also through another fact."""
    from plan_edges import _facts_of
    return [row for up, task in scope.tasks for row in _facts_of(task, up).values()]


def _drifts(scope):
    from scaffold_plan import _has as has
    facts = _cited(scope) if scope.sprint or scope.session else _rows(scope.plan, "facts")
    return any(has(row, "on_drift") for row in (*facts, *(claim for _up, task in scope.tasks for claim in _rows(task, "claims"))))


def _made_earlier(scope):
    from plan_fields import PLACE_RE
    from scaffold_plan import is_int
    for up, task in scope.tasks:
        for row in _cited(scope._replace(tasks=[(up, task)])):
            maker = PLACE_RE.match(str(row.get("made_by") or "").strip())
            if maker and maker[4] and is_int(up["sprint"].get("number")) and int(maker[2]) < up["sprint"]["number"]:
                return True
    return False


def _has_rules(scope):
    if scope.task is None:
        return False
    from render_rules import other_repositories, task_items, task_rules
    around = scope.plan, scope.sprint or {}, scope.session or {}, scope.task, scope.root, scope.config
    return bool(other_repositories(*around) or task_rules(*around, texts=scope.texts) or task_items(*around, texts=scope.texts))


def _has_full_list(scope):
    from scaffold_plan import _has as has
    return any(has(row, "items_from") for _up, task in scope.tasks for row in _rows(task, "criteria"))


CONDITIONS = {
    "spec version is 1": lambda scope: scope.version == 1,
    "spec version is 2": lambda scope: scope.version == 2,
    "mode is DELEGATED": lambda scope: bool(scope.session) and scope.session.get("mode") == "DELEGATED",
    "mode is DIRECT": lambda scope: bool(scope.session) and scope.session.get("mode") == "DIRECT",
    "changes has any": _has("changes"),
    "effects has any": _has("effects"),
    "items has any": lambda scope: bool(_rows(scope.plan, "items")),
    "claims has any": _has("claims"),
    "gates has any": lambda scope: any(_rows(session, "gates") for session in scope.sessions),
    "rules has any": _has_rules,
    "items has sprint": _binds_sprint,
    "outputs has sql": _writes_sql,
    "outputs has code": _writes_code,
    "outputs has shared": _writes_shared,
    "changes has copy": _changes("copy"),
    "changes has move": _changes("move", "copy", "split", "merge", "shorten"),
    "criteria has full list": _has_full_list,
    "runs has long": _runs_long,
    "facts has drift": _drifts,
    "facts has earlier": _made_earlier,
}


def conditions(session, task, *, spec=None, sprint=None, root=None, config=None, texts=()):
    """The names of the conditions of `CONDITIONS` that hold for a document."""
    from plan_fields import version_of
    spec, root = spec or {}, root or "."
    sprints = [sprint] if sprint else [{}] if session else _rows(spec, "sprints")
    sessions = [session] if session else [row for one in sprints for row in _rows(one, "sessions")]
    tasks = [up for up in _all_tasks(spec, root, config, sprints, [session] if session else None) if task is None or up["task"] is task]
    scope = Scope(version_of(spec, session), spec, sprint, session, task, sessions, [(up, up["task"]) for up in tasks], root, config, texts)
    return {name for name, holds in CONDITIONS.items() if holds(scope)}
