"""Who reads which file of a session: the orchestrator, or a task.

`scaffold_render.py` puts the handlers of `ORCH_READERS` into the list of the Orchestration. This module imports `scaffold_render` nowhere.

* `session_readers(env)` returns `{"orchestrator": [Read, ...], <task id>: [Read, ...]}` for the session of `env`, and no rendered text.
  A script without a render makes `env` with `session_env(plan, sprint, session, root, ...)` from the typed objects.
* A `Read` has the `path` from the project root with `/`, the `part` and its (first, last) `lines` of today or None, `folder` for a path that a field
  spells as a folder, `use`, `kind`, `name` and `task`. `use` is None for a file that the reader takes into its context, and else a word such as
  `run`, `search`, `measure` or `write`. `kind` and `name` give the reason: a `step`, a `check` with its id, a `gate`, a `rule` with its path,
  a `claim`, a `change`, a `verdict`, a `criterion`, an `output`, an `acceptance` step, or a file of the `plan`. A check with the owner `orchestrator` has the
  kind `own check` in the list of the orchestrator, and a command that it runs behind a layer, before the commit or for an exit criterion `rule check`, `sweep` or `exit`. `task` is the id of the task that gives the reason, or "" for a gate and for a file that the close changes.
* The orchestrator has the files of the plan that it reads or closes, each output that it accepts, what a verdict is recomputed from, the documents of a gate,
  the files and folders of each check with the owner `orchestrator`, of the rules, the sweeps and the exit criteria, and every read of a task that runs in the main session.
* A task has the rows of its reading list, the files that its generated checks name, its outputs, and each file that a pasted rule orders it to open.
* `runner_only(readers, root)` gives the paths that a runner takes into its context and that the orchestrator needs in no way. A path does not
  count when the orchestrator reads a file in it, or searches a folder that holds it.
* `in_force(env)` gives the constraints and the guardrails that bind the session.
* `o_required_context`, `o_boundary` write the pairs `reads` and `boundary` of the Orchestration. Both return None for version 1.

What it cannot see: a file that a command names with a variable, one that a script opens, and a rule that orders a read without the path of the file.
"""

import os
import posixpath
import re
import sys
from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from markdown_parser import fenced_lines, split_row_cells
from render_acceptance import (
    ACCEPTANCE_SOURCES,
    _kept,
    _task_env,
    control_steps,
    output_steps,
    session_commands,
    verdict_steps,
)
from render_checks import _PLAN_ROOT, CHECK_SOURCES, typed_checks, up_of
from render_closing import closing_files
from render_reads import _walk_of
from render_rows import (
    CODE_SPAN_RE,
    LINK_RE,
    H,
    Rec,
    consume,
    context_row,
    header_cells,
    item_text,
    read_pair,
    sprint_dir,
    sub_line,
    table_run,
    task_filename,
    task_id,
    typed_objects,
    with_outputs,
)
from render_rules import (
    _body,
    _span,
    body_of,
    from_home,
    task_rules,
)
from render_tables import _id_order, _joined, code

Read = namedtuple("Read", "path part lines folder use kind name task")
ORCHESTRATOR = "orchestrator"
KINDS = ("check", "claim", "change", "verdict", "step")
OWNER_RE = re.compile(r"(?:# |- )([^·\r\n]+?) · (runner|orchestrator) · ")
# A sentence orders a read with one of these verbs, unless a negation stands in front of the verb.
ORDER_RE = re.compile(r"\b(?:read|re-read|open|consult|follow|load|study|see)\b", re.IGNORECASE)
NEGATED_RE = re.compile(r"(?:\b(?:not|never|nobody|cannot|without)\b|n't\b)(?:\W+\w+){0,2}\W*$", re.IGNORECASE)
SENTENCE_RE = re.compile(r"(?<!e\.g\.)(?<!i\.e\.)(?<=[.!?])\s+(?=[A-Z`\[*\"(])")
ITEM_RE = re.compile(r"\s*(?:[-*+]|\d+[.)])\s+")
WORD_RE = re.compile(r"[^\s`\"'<>()\[\],;]*(?:[/\\][^\s`\"'<>()\[\],;]+|\w\.\w+)")


class _Said(str):
    """The purpose of a read that a step names, which no other reason of `task_reads` is."""


def session_env(plan, sprint, session, root, *, config=None, bodies=None, plan_dir=None):
    """What `session_readers` takes, for a script that renders nothing. `plan` is the merged spec behind `derive`, with its typed `sprint` and `session`."""
    from plan_fields import edges, to_core
    root, shared = Path(os.path.abspath(root)), {}  # one search of the repository serves both calls
    core = with_outputs(to_core(plan, root, shared=shared), plan, root)
    own = next(row for row in core["sprints"] if row["number"] == sprint["number"])
    around = next(row for row in own["sessions"] if row["number"] == session["number"])
    return SimpleNamespace(tmpl="orchestration", rec=Rec(), spec=core, item=around, vals={}, sprint=own, session=around, task=None, project_root=root, config=config,
                           bodies=bodies or {}, changes=None, plan_dir=str(Path(plan_dir).resolve()) if plan_dir else None, version=2,
                           typed_plan=plan, typed_sprint=sprint, typed_session=session, typed_task=None, edges=edges(plan, root=root, shared=shared))


def _task_of(env):
    return task_id(env.spec, env.sprint, env.session, env.task) if env.task else ""


# ---------------------------------------------------------------- the paths

def _key(path, up, env):
    """The one spelling of a path. Without the plans folder of a config, a file of the plan starts at the folder that the plan is written into."""
    from plan_fields import _from_root
    from scaffold_plan import _file_key
    inner, home = path.removeprefix(f"{_PLAN_ROOT}/"), up["site"].folder  # a generated command writes a file of the plan below the plan root of the run
    key = _file_key(inner, up)
    is_below = inner != path or up["folder"] is None and home is None and key.startswith(f"{sprint_dir(env.sprint)}/")
    home = env.plan_dir or home
    return f"{_from_root(home, _walk_of(env).root)}/{key}" if is_below and home else key


def _place(path, root):
    """The full path of the file, or of the folder in front of the first wildcard or citation, for a comparison."""
    path = path.replace("\\", "/")
    if cut := re.search(r"[*?\[{]", path):
        path = path[:cut.start()].rpartition("/")[0] or "." if not path.startswith("{plugin_root}") else path
    return os.path.normcase(os.path.normpath(os.path.join(root, os.path.expanduser(path)))).replace("\\", "/").rstrip("/")


def runner_only(readers, root):
    """The paths that a task takes into its context and that no read of the orchestrator touches, each one once."""
    def touches(one, other):
        return f"{one}/".startswith(f"{other}/") or f"{other}/".startswith(f"{one}/")

    needed, found = {_place(read.path, root) for read in readers[ORCHESTRATOR]}, {}
    for reader, reads in readers.items():
        for read in reads if reader != ORCHESTRATOR else ():
            own = _place(read.path, root)
            if read.use is None and not any(touches(own, other) for other in needed):
                found.setdefault(own, f"{read.path.rstrip('/')}/" if read.folder else read.path)
    return list(found.values())


# ---------------------------------------------------------------- what a command reads

def _searched(row, up):
    """Each folder and file that a command searches, also one that it names with a wildcard, with a dot or not at all."""
    from plan_named_files import LOOSE_RE, _given, _path_operands
    from plan_output_rules import GLOB_RE, _folder, _parts
    from plan_price_rules import _joined as joined
    from plan_search_words import _searches
    parts, base, found = _parts(row["command"], up, row), _folder(row, up), []
    given = _given(parts)
    for part in parts:
        folder = joined(base, part.folder) if base or part.folder != "/" else "/"
        for text, sure in _path_operands(part, given):
            if (sure or GLOB_RE.search(text) and "/" in text) and not LOOSE_RE.search(text) and not re.match(r"/dev/|\w+://|-$", text):
                found.append(joined(folder, text))
    for search in _searches(row, up, base):
        found += [str(file) for file in search.files or ()]
    return list(dict.fromkeys(found))


def _of_command(command, up, env, name, *, row=None, kind="check"):
    """The reads of one command. For the orchestrator they hold each place that it searches."""
    from plan_price_rules import _command_files
    row = {**(row or {}), "command": command}
    found = {_key(path, up, env): "run" for path in _command_files(row, up)}
    for path in _searched(row, up) if kind != "check" else ():
        found.setdefault(_key(path, up, env), "search")
    return [Read(path, "", None, (_walk_of(env).root / path).is_dir(), use, kind, name, _task_of(env)) for path, use in found.items()]


# ---------------------------------------------------------------- what a pasted rule orders

def _blocks(lines):
    """(text, whether a lead-in with a colon orders the read) of each paragraph, list item and table row of a rule."""
    fenced, blocks, item = fenced_lines(lines), [], False
    for k, line in enumerate(lines):
        line = re.sub(r"^\s*(?:>\s?)+", "", line)
        if k in fenced or not line.strip():
            blocks.append(None)
        elif re.match(r"#{1,6}\s|\|", line) or ITEM_RE.match(line) or not blocks or blocks[-1] is None:
            item = ITEM_RE.match(line) is not None
            blocks.append((line.strip(), item))
        else:
            blocks[-1] = (f"{blocks[-1][0]} {line.strip()}", item)
    lead = False
    for text, is_item in filter(None, blocks):
        yield text, lead and is_item
        if not is_item:
            lead = text.rstrip("*_ ").endswith(":") and _orders(text)


def _orders(sentence):
    return any(not NEGATED_RE.search(sentence[:m.start()]) for m in ORDER_RE.finditer(sentence))


def _named(sentence):
    """(path, whether it is the target of a link) of each path that a sentence names."""
    for m in LINK_RE.finditer(sentence):
        yield m[2].strip("<>"), True
    rest = LINK_RE.sub("](", sentence)
    for m in CODE_SPAN_RE.finditer(rest):
        words = m[0].strip("`").split()
        yield from ((word, False) for word in words[:1])
    for m in WORD_RE.finditer(CODE_SPAN_RE.sub(" ", rest)):
        yield m[0], False


def ordered_files(lines, file, root):
    """The files and folders on the disk that the lines of the rule `file` order somebody to open, from the project root."""
    from plan_fields import _from_root, repository_of
    found, homes = {}, [Path(root), *filter(None, [repository_of(file)]), file.parent]
    for block, ordered in _blocks(lines):
        for sentence in SENTENCE_RE.split(block):
            if not ordered and not _orders(sentence):
                continue
            for name, link in _named(sentence):
                name = re.sub(r"(?<=\w):\d+(?:-\d+)?$", "", name.partition("#")[0].strip().rstrip(".,;:")).replace("\\", "/")
                if not name.strip("./") or len(name) > 500 or re.search(r"\w{2,}://|[*?{}|]", name):
                    continue
                for home in homes[-1:] if link else homes:
                    full = Path(os.path.abspath(home / os.path.expanduser(name)))
                    if full.exists() and full != Path(os.path.abspath(file)):
                        found.setdefault(_from_root(full, root), full.is_dir())
                        break
    return found


def _of_rules(env, up):
    """The files that the pasted rules of a task order it to open, and each rule file that nobody could paste."""
    body, walk, reads = body_of(env), _walk_of(env), []
    for rule in task_rules(env.typed_plan, env.typed_sprint, env.typed_session, env.typed_task, walk.root, walk.config, [*body["fills"].values(), *body["sections"].values()]):
        file = walk.root / os.path.expanduser(rule.path)
        lines = _body(file)
        found = {rule.path: False} if lines is None else ordered_files(lines[slice(*_span(rule.heading, lines))] if rule.heading else lines, file, walk.root)
        reads += [Read(_key(path, up, env), "", None, folder, None, "rule", rule.path, _task_of(env)) for path, folder in found.items()]
    return reads


# ---------------------------------------------------------------- the reads of a task

def _reason(said):
    """(kind, name) of a purpose that `task_reads` gives."""
    from plan_price_rules import BINDING
    if isinstance(said, _Said):
        return "step", str(said)
    word, _blank, rest = said.partition(" ")
    if word in KINDS:
        return word, rest.partition(":")[0]
    return ("output", "") if said == BINDING or said.startswith("the files that the task edits") else ("criterion", said.partition(":")[0])


def _of_task(env, up):
    """(the reads of a task, the ids of its checks that the orchestrator runs with what these checks read)."""
    from plan_output_rules import _check_ids
    from plan_price_rules import task_reads
    from scaffold_plan import _claimed_command, _is_text, _rows
    task, reads, own = up["task"], [], []
    checks = {str(name): check for criterion in _rows(task, "criteria") for name, check in zip(_check_ids(criterion, task), _rows(criterion, "checks"), strict=True)}
    theirs = {name for name, check in checks.items() if check.get("owner") == ORCHESTRATOR}
    for row in task_reads(up, _walk_of(env).finder, _Said):
        for use, said in row.uses:
            kind, name = _reason(said)
            read = Read(_key(row.key, up, env), row.part, row.lines, row.folder or (_walk_of(env).root / row.key).is_dir(), use, kind, name, _task_of(env))
            reads.append(read)
            if kind == "check" and name in theirs:
                own.append(read._replace(kind="own check"))
    for name, check in checks.items():
        command = check["command"] if _is_text(check.get("command")) else _claimed_command(check, up)
        if name in theirs and command:
            own += _of_command(command, up, env, name, row=check, kind="own check")
    # The sources that build a command from other fields. The typed checks are in the list above.
    for source in CHECK_SOURCES:
        for row in source(env, up_of(env)) if getattr(source, "__wrapped__", source) is not typed_checks else ():
            if row.command and (told := OWNER_RE.match(row.after or row.before or "")):
                theirs_too = told[2] == ORCHESTRATOR
                (own if theirs_too else reads).extend(_of_command(row.command, up, env, told[1], kind="own check" if theirs_too else "check"))
    return [*reads, *_of_rules(env, up)], own


def _outputs(env, up, use, kind):
    from plan_fields import _plain
    from scaffold_plan import _is_text, _rows, _split_paths
    return [Read(_key(_plain(path, up).strip(), up, env), "", None, path.endswith(("/", "\\")), use, kind, "", _task_of(env))
            for out in _rows(up["task"], "outputs") if _is_text(out.get("path")) and out.get("action") != "delete" for path in (out["path"], *_split_paths(out))]


# ---------------------------------------------------------------- the reads of the orchestrator

def _from_texts(text, up, env, kind, name):
    """The files that a rule of a verdict or a text of a gate names. The work of the task is done when the orchestrator reads them."""
    from plan_price_rules import files_of
    from scaffold_plan import _is_text
    after = {**up, "before": up["site"]}
    return [Read(_key(path, after, env), part, None, path.endswith("/"), use, kind, name, _task_of(env)) for path, part, use in files_of(text, after, _walk_of(env).finder)] if _is_text(text) else []


def _accepted(env, up):
    """What the acceptance steps of a task make the orchestrator open. A source of another script names its files in code spans."""
    from scaffold_plan import _rows
    reads = _outputs(env, up, "measure", "acceptance")
    for verdict in _rows(up["task"], "verdicts"):
        reads += _from_texts(verdict.get("recompute"), up, env, "acceptance", str(verdict.get("name")))
    for source in ACCEPTANCE_SOURCES:
        if source not in (verdict_steps, control_steps, output_steps):
            for step in source(env, up_of(env)):
                for m in CODE_SPAN_RE.finditer(str(step)):
                    span, after = m[0].strip("`").strip(), {**up, "before": up["site"]}
                    reads += [*_from_texts(span, up, env, "acceptance", ""), *_of_command(span, after, env, "", kind="acceptance")]
    return reads


def session_readers(env):
    """{reader: [Read]} for the orchestrator and for each task of the session of `env`. The module docstring says what a `Read` holds."""
    return _kept(env, ("readers", env.sprint["number"], env.session["number"]), lambda: _session_readers(env))


def _session_readers(env):
    from scaffold_plan import _rows
    walk, tasks, orchestrator, folder, up = _walk_of(env), {}, [], None, None
    for task in env.session["tasks"]:
        typed = typed_objects(env.typed_plan, env.sprint, env.session, task)[3]
        own, up = _task_env(env, task, typed), walk.around(typed)
        folder = posixpath.dirname(posixpath.dirname(_key("Outputs/x", up, env)))
        file = Read(f"{folder}/{task_filename(env.spec, env.sprint, env.session, task)}", "", None, False, None, "plan", "", _task_of(own))
        reads, checked = _of_task(own, up)
        tasks[task_id(env.spec, env.sprint, env.session, task)] = [file, *reads, *_outputs(own, up, "write", "output")]
        orchestrator += [file, *checked, *_accepted(own, up)]
        if env.session["mode"] != "DELEGATED" or task.get("runs_in"):
            orchestrator += reads
    if up:
        orchestrator[:0] = [Read(_key(entry["path"], up, env), "", None, False, None, "plan", "", "") for entry in closing_files(env, env.session)]
        for gate in _rows(env.typed_session, "gates"):
            orchestrator += _from_texts(gate.get("hands"), up, env, "gate", str(gate.get("id")))
        for kind, name, around, row in session_commands(env):
            spot = SimpleNamespace(**{**vars(env), "sprint": around["sprint"], "session": around["session"]})
            orchestrator += _of_command(row["command"], around, spot, name, row=row, kind=kind)
    return {ORCHESTRATOR: list(dict.fromkeys(orchestrator)), **{name: list(dict.fromkeys(reads)) for name, reads in tasks.items()}}


# ---------------------------------------------------------------- the pairs of the Orchestration

def in_force(env):
    """The constraints and the guardrails whose scope holds the session, or that one of its tasks performs or proves."""
    from plan_fields import SESSION_PREFIX_RE
    from render_criteria import _covers_by_item
    from scaffold_plan import _has, _item_scope, _rows
    place, covers = (env.sprint["number"], env.session["number"]), _covers_by_item(env)

    def binds(item):
        name = str(item.get("id")).strip()
        scope = _item_scope(item)
        if not _has(item, "scope") and (own := SESSION_PREFIX_RE.match(name)):
            scope = tuple(map(int, re.findall(r"\d+", own[0])))[:2]  # an item of a fields file belongs to its session
        return scope is None or scope == place[:len(scope)] or any(
            (cover.up["sprint"].get("number"), cover.up["session"].get("number")) == place for cover in covers.get(name, ()))

    return sorted((item for item in _rows(env.typed_plan, "items") if item.get("kind") in ("constraint", "guardrail") and binds(item)), key=_id_order)


def _shown(path, folder=False):
    return code(" ".join(f"{from_home(path).rstrip('/')}{'/' if folder else ''}".split()))


REASONS = {"acceptance": "the acceptance of {task}", "gate": "gate {name}", "own check": "check {name} of {task}",
           "rule check": "the check of the rule {name}", "sweep": "the `sweep` of the config entry {name}", "exit": "the exit criterion {name}"}


def _own_files(env):
    """{the full path: (the shown path, [each reason])} for the files outside the plan that a generated step, a check or a gate makes the orchestrator open."""
    found, root = {}, _walk_of(env).root
    for read in session_readers(env)[ORCHESTRATOR]:
        if read.kind in REASONS:
            reasons = found.setdefault(_place(read.path, root) if not re.search(r"[*?\[{]", read.path) else read.path, (_shown(read.path, read.folder), {}))[1]
            reasons[REASONS[read.kind].format(name=read.name, task=read.task)] = None
    return {key: (path, list(reasons)) for key, (path, reasons) in found.items()}


def o_required_context(lines, i, env):
    """The files of the plan that the orchestrator reads, and the files that its steps, its checks and its gates name.

    The rule of `lint_plan_strategy.py` lets the File cells of a DELEGATED session name plan files only, so there one row holds the other files.
    """
    if env.version == 1:
        return None
    from lint_plan_strategy import plan_file_cell
    inner, count = read_pair(lines, i)
    at = next((k for k, line in enumerate(inner) if line.startswith("|")), None)
    if at is None:
        raise ValueError(f"the table Required Context Files: `{lines[i]}` of the template holds no table. Add the header row of the table to the pair")
    consume(env, lines, i, count, "derived")
    end, header = at + table_run(inner, at), header_cells(inner, at)
    rows = [(1, code(task_filename(env.spec, env.sprint, env.session, task)), f"Task {task['number']:02d}") for task in env.session["tasks"]]
    fixed = [split_row_cells(sub_line(line, env)) for line in inner[at + 2:end]]
    fixed = [cells for cells in fixed if len(cells) > 1 and plan_file_cell(cells[1], set())[0]]
    last = max((int(cells[0]) for cells in fixed if cells[0].strip().isdecimal()), default=1) + 1
    files = _own_files(env)
    if env.session["mode"] == "DELEGATED":
        told = "; ".join(f"{path}: {_joined(reasons)}" for path, reasons in files.values())
        others = [(last, "The files that the task files of this session name", told)] if files else []
    else:
        others = [(last, path, f"Named by {_joined(reasons)}") for path, reasons in files.values()]
    body = [context_row(cells, "", None, header) for cells in (*rows, *fixed, *others)]
    return [lines[i], *inner[:at + 2], *body, *inner[end:], lines[i + count - 1]], count


def o_boundary(lines, i, env):
    """The constraints in force, and who reads which file."""
    if env.version == 1 or env.session["mode"] != "DELEGATED":
        return None
    inner, count = read_pair(lines, i)
    consume(env, lines, i, count, "derived")
    items = in_force(env)
    main = [f"{task['number']:02d}" for task in env.session["tasks"] if task.get("runs_in")]
    banned = [_shown(path, path.endswith("/")) for path in runner_only(session_readers(env), _walk_of(env).root)]
    own = f", and the Required Context of the main-session task{'s' if len(main) > 1 else ''} {_joined(main)}, which it runs itself" if main else ""
    texts = {"**Orchestrator reads:**": f"the files of `## Required Context Files`{own}",
             "**Orchestrator NEVER reads:**": ", ".join(banned) or "no file is in this list, because the orchestrator needs each file that a runner reads"}
    force = [f"**Constraints in force:**{'' if items else ' none'}", *(f"- {item['id']} ({item['kind']}): {item_text(item['id'], env.typed_plan, env.project_root)}" for item in items)]
    body = [next((f"{label} {text}" for label, text in texts.items() if line.startswith(label)), None) or sub_line(line, env) for line in inner]
    return [lines[i], *force, "", *body, lines[i + count - 1]], count


# The handlers of version 2, each with the opening comment of its pair.
ORCH_READERS = [H(r"<!-- from: reads -->", o_required_context), H(r"<!-- from: boundary -->", o_boundary)]
