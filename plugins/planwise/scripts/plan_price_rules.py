#!/usr/bin/env python3
"""The addends of a task estimate, which `price` of `plan_fields.py` returns with their sum and with the number of assumed figures in them.

`ADDENDS` lists them in their order. Each one takes the task behind its walk and returns tokens:

* reads: what the runner takes into its context, each row once. A row is a file or one part of it in `steps[].reads`, a file that a check
  with a `method` opens, and the task file. A list fact in a path gives one row for each member. A row that every step only searches, runs or copies costs nothing. A part costs its own lines
  in the file of today, by `part_span` of `plan_part_rules.py`, and the whole file when nobody finds it. A file has the size that the tasks before this one give it.
  A folder costs the number of its files times their mean size. Its number stands in the fact that `names_from`
  of the output names, or that the path cites. Without a number there the files on the disk count. An output that edits the files of such a
  folder costs the same without a row, because its runner opens each file.
* rules: each rule file below `.claude/rules/` whose `paths` match a file that the runner opens, an output or the task file, once. A read that
  only searches, runs or copies opens no file, and neither does a deleted output or one that a command writes. A rule without `paths` belongs
  to the start cost of a session.
* output: the growth of each output. A cut and a file that a command writes cost nothing.
* work: the calls of the task, by the figures of `WORK_COSTS`.

Bytes become tokens by the ratio of the agent and of the file type. The task file has its size on the disk. Before the first build it has the
size of the template without its comments, plus the fields of the task.

What it cannot see: a file that a step names only in its text, the size of a picture, and the rules of a folder in another project.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import json
import posixpath
import re

from plan_edges import paths_of
from plan_fields import CITATION_RE, _plain, _spread
from plan_sizes import _all_files, _growth, _read_size


def _tokens(size, path, agent):
    from read_limits import content_class_for_path, estimate_tokens
    return estimate_tokens(size, agent, content_class_for_path(path))


def _task_file_bytes(spec, up, task):
    import scaffold_plan as sp
    folder = up["folder"]
    found = sorted(folder.glob(f"{sp._numbered_id(up, task)}-*.md")) if folder and folder.is_dir() else []
    if found:
        return found[0].stat().st_size
    template = (sp.DEFAULT_TEMPLATES / "task-file.md").read_text(encoding="utf-8")
    fields = json.dumps({key: value for key, value in task.items() if key != "because"}, ensure_ascii=False, default=str)
    return len(re.sub(r"<!--.*?-->", "", template, flags=re.DOTALL).encode("utf-8")) + len(fields.encode("utf-8"))


def _number_of(fact):
    """The number of files that a fact lists, or None."""
    from scaffold_plan import is_int
    value = (fact or {}).get("value")
    form = re.search(r"(?<![\w.-])\d+(?![\w.-])", value) if isinstance(value, str) else None
    return len(value) if isinstance(value, list) else value if is_int(value) else int(form[0]) if form else None


def _picked(folder, endings, fact, up, root, config, agent):
    """The tokens of the files that a query picks from a folder."""
    import scaffold_plan as sp
    key = sp._file_key(folder, up)
    names = [name for name in _all_files(up, root, config) if (key == "." or sp._below(name, key)) and sp.path_kind(name) != "media" and (root / name).is_file()
             and (not endings or posixpath.splitext(name)[1] in endings or ("none" in endings and not posixpath.splitext(name)[1]))]
    number = _number_of(fact)
    whole = sum(_tokens((root / name).stat().st_size, name, agent) for name in names)
    return whole if number is None else round(number * whole / len(names)) if names else 0


def _given_reads(task):
    """Each read of a step, and each file that a check with a `method` opens."""
    import scaffold_plan as sp
    given = [read for step in sp._rows(task, "steps") for read in sp._rows(step, "reads") if sp._is_text(read.get("path"))]
    return given + [{"path": path} for criterion in sp._rows(task, "criteria") for check in sp._rows(criterion, "checks") if sp._is_text(check.get("method"))
                    for path in sp._spec_strings(check.get("reads")) if path.strip() not in ("", "none")]


def _reads(_spec, up, task, tasks, root, config, agent):
    import scaffold_plan as sp
    rows, folders = {}, {}
    for out in sp._rows(task, "outputs"):
        if sp._is_text(out.get("path")) and sp._is_text(out.get("names_from")):
            folders[sp._file_key(_plain(out["path"], up), up)] = out
    for read in _given_reads(task):
        for path in paths_of(read["path"], up):
            rows.setdefault((sp._file_key(path, up), " ".join(str(read.get("part") or "").split())), []).append(read)
    seen = {key for key, _part in rows}
    for key, out in folders.items():
        if key not in seen and out.get("action") == "edit":
            rows[key, ""] = [{"path": out["path"]}]
    total = 0
    for (key, part), reads in rows.items():
        if all(sp._has(read, "use") for read in reads):
            continue
        cited = [sp._cited(f"{kind}:{name}", up, task) for kind, name in CITATION_RE.findall(key) if kind == "fact"]
        if cited:  # the names are known when the task runs
            total += _picked(posixpath.dirname(key.partition("{")[0]) or ".", (), cited[0], up, root, config, agent)
        elif key in folders or (root / key).is_dir():
            out = folders.get(key, {})
            fact = sp._cited(f"fact:{out['names_from'].strip()}", up, task) if out else None
            total += _picked(key, list(sp._spec_strings(out.get("endings"))), fact, up, root, config, agent)
        elif sp.path_kind(key) != "media":
            total += _tokens(_read_size({"path": key, "part": part}, up, task, tasks, root, config)[0], key, agent)
    return total


def _task_file(spec, up, task, _tasks, _root, _config, agent):
    return _tokens(_task_file_bytes(spec, up, task), "task.md", agent)


def _output(_spec, up, task, tasks, root, config, agent):
    import scaffold_plan as sp
    total = 0
    for out in sp._rows(task, "outputs"):
        if sp._is_text(out.get("path")) and not sp._has(out, "made_by") and out.get("action") != "delete":
            grown = _growth(out, up, task, tasks, root, config)
            total += _tokens(max(grown[0], 0) if grown else 0, out["path"], agent)
    return total


def _files_below(key, endings, up, root, config):
    """The files of a folder. An ending of an output stands for a file that the task will write there."""
    import scaffold_plan as sp
    if endings:
        return [f"{key}/file{'' if ending == 'none' else ending}" for ending in endings]
    return [name for name in _all_files(up, root, config) if key == "." or sp._below(name, key)]


def _rules(spec, up, task, _tasks, root, config, _agent):
    import scaffold_plan as sp
    from read_limits import estimate_tokens
    from scoped_rules import load_rule_scopes
    scopes = load_rule_scopes(root)
    if not scopes:
        return 0
    outputs = [out for out in sp._rows(task, "outputs") if sp._is_text(out.get("path")) and out.get("action") != "delete" and not sp._has(out, "made_by")]
    paths = [(path, ()) for read in _given_reads(task) if not sp._has(read, "use") for path in paths_of(read["path"], up)]
    paths += [(path, tuple(sp._spec_strings(out.get("endings")))) for out in outputs for path in (out["path"], *sp._split_paths(out))]
    names = {posixpath.join(posixpath.dirname(posixpath.dirname(sp._file_key("Outputs/x", up))), f"{sp._numbered_id(up, task)}-{task.get('agent')}-{task.get('name')}.md")}
    for path, endings in paths:
        key = sp._file_key(_plain(path, up), up)
        names.update(_files_below(key, endings, up, root, config) if endings or path.endswith(("/", "\\")) or (root / key).is_dir() else [key])
    return sum(estimate_tokens(len(scope.path.read_text(encoding="utf-8").encode("utf-8"))) for scope in scopes if any(map(scope.matches, names)))


# The tokens of one piece of work, by its kind, and the basis of the figure: the date and the recorded runs behind it, or `assumed`.
WORK_COSTS = {
    "repair": (3_000, "assumed"),  # a check on code fails once: its output, one more look at the code, and the edit
    "retry": (500, "assumed"),  # a further try that a step may take: the command and a short answer, as few tries happen
    "read": (1_500, "assumed"),  # a second look at a changed file: the lines around the change
    "step": (1_000, "assumed"),  # one step: one call with its answer, and the words around it
    "run": (500, "assumed"),  # a further run of a command or a check: the call and a short output
    "item": (200, "assumed"),  # an entry in `items` of a criterion: one line of evidence
}
RETRIES = {"DIRECT": 3, "DELEGATED": 1}


def _on_code(check, task, up):
    """A command tests code: it names a code file of the task in `command` or `proves`, or it names no output and the task writes code."""
    import scaffold_plan as sp
    outputs = [out for out in sp._rows(task, "outputs") if sp._is_text(out.get("path")) and out.get("action") != "delete" and not sp._has(out, "made_by")]
    said = _spread("\n".join([str(check.get("command")), *sp._spec_strings(check.get("proves"))]), up).replace("\\", "/")
    named = [out for out in outputs if posixpath.normpath(_plain(out["path"], up).replace("\\", "/")) in said]
    return sp._is_text(check.get("command")) and any("code" in sp.file_kinds(out) for out in named or outputs)


def work_counts(up, task):
    """{kind of `WORK_COSTS`: how often a task needs it}."""
    import scaffold_plan as sp

    def above_one(value):
        return max(value - 1, 0) if sp.is_int(value) else 0

    steps, criteria = sp._rows(task, "steps"), sp._rows(task, "criteria")
    checks = [check for criterion in criteria for check in sp._rows(criterion, "checks")]
    mode = up["session"].get("mode")
    tries = RETRIES.get(mode if isinstance(mode, str) else None, RETRIES["DIRECT"])  # `to_core` reads an absent mode as DIRECT too
    return {"repair": sum(_on_code(check, task, up) for check in checks),
            "retry": sum(max(step["retries"], 0) if sp.is_int(step.get("retries")) else tries if step.get("runs") or step.get("checks") else 0 for step in steps),
            "read": sum(out.get("action") in ("edit", "move") and not sp._has(out, "made_by") for out in sp._rows(task, "outputs")),
            "step": len(steps),
            "run": sum(above_one(run.get("times")) for step in steps for run in sp._rows(step, "runs")) + sum(above_one(check.get("repeats")) for check in checks),
            "item": sum(len(criterion["items"]) for criterion in criteria if isinstance(criterion.get("items"), list))}


def _work(_spec, up, task, _tasks, _root, _config, _agent):
    return sum(number * WORK_COSTS[kind][0] for kind, number in work_counts(up, task).items())


# The addends in their order: the name, and the functions whose tokens it holds.
ADDENDS = (("reads", (_reads, _task_file)), ("rules", (_rules,)), ("output", (_output,)), ("work", (_work,)))


def estimate(spec, tasks, task, root, config):
    """{"addends": {name: tokens}, "total", "assumed"} of a task of the walk, or None for another task. `assumed` counts the figures without a recorded run."""
    up = next((up for kind, _at, up in tasks if kind == "task" and up["task"] is task), None)
    if up is None:
        return None
    agent = str(task.get("agent")).lower()
    found = {name: sum(part(spec, up, task, tasks, root, config, agent) for part in parts) for name, parts in ADDENDS}
    return {"addends": found, "total": sum(found.values()), "assumed": sum(number > 0 and WORK_COSTS[kind][1] == "assumed" for kind, number in work_counts(up, task).items())}
