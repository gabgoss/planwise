"""The reading list of a task file: the rows of `## Required Context`, their sizes and their roles.

`scaffold_render.py` puts the handlers of `TASK_READS` into the list of the task file, in front of its own ones,
and offers each name of this module again. This module imports nothing from `scaffold_render`.

* `t_context_rows` writes the rows that the planner of a version 1 plan typed.
* `t_reads` writes the pair `reads` of version 2 from the fields. `reading_rows(env)` gives its rows as `Row(path, part, word, bytes, tokens, role, purpose, priority)`:
  one for each `Reading` of `task_reads` in `plan_price_rules.py`: a file or part that a step reads, that a command names, that a check reads,
  from which a field takes a value, or that the task edits without a read. The addend `reads` of `price` counts the same rows.
  A row whose every use is a search, a run or a copy shows this word and costs no tokens. The other rows have the sizes that `price` counts. A part shows
  its lines of today, and none when an earlier task writes it. An output in another repository has a row with `BINDING SOURCE`.
* `t_helpers` writes the pair `helpers`: a row for each change of the kind `copy` and for each read with `use: run`.

What it cannot see: a file that a command names with a variable or a glob, a file that a script opens, and one that only a text names.
"""

import copy
import os
import posixpath
import re
import sys
from collections import namedtuple
from pathlib import Path
from weakref import WeakKeyDictionary

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from markdown_parser import split_row_cells
from read_limits import estimate_tokens
from render_rows import (
    H,
    M,
    consume,
    context_row,
    header_cells,
    output_entries,
    plan_text,
    printed_ids,
    read_pair,
    role_cell,
    role_column,
    role_for,
    role_key,
    session_dir,
    sub_line,
    table_row,
    table_run,
    task_id,
)
from render_rules import from_home
from render_tables import code
from token_saver_derived import _QUALIFIER_RE, _names_no_path, role_spellings
from token_saver_scan import _clean_file_cell, content_class_for, is_command_corpus
from token_saver_writeback import _fmt_k, _fmt_kib

ROW_CLASS = {"span": "span row", "command": "command-corpus row"}


def rc_kind(row):
    return row.get("kind", "path") if isinstance(row, dict) else None


def row_forms(example_rows):
    """Per typed kind, the template example row's purpose suffix and (for commands) its size tail.

    The template marks each typed example row by its class name in the purpose cell
    ("… — span row, …", "… — command-corpus row, …"); the text after the purpose
    placeholder is kept verbatim, so a rendered row reads in the template's own form.
    """
    forms = {}
    for kind, label in ROW_CLASS.items():
        row = next((r for r in example_rows if label in r), None)
        if row is None:
            forms[kind] = ("", None)
            continue
        suffix = re.search(r"\{why needed\}([^|]*?)\s*\|\s*$", row)
        tail = re.search(r"(\s+—\s+)(\{N\}[^|]*?)\s*\|", row)
        forms[kind] = (suffix.group(1) if suffix else "", tail.groups() if tail else None)
    return forms


def resolution_forms(body):
    """Per typed kind, the template's resolution-record form, split around its description.

    The task template's Required Context comment gives one record form per typed
    row class, each under a bullet naming the class (`span row`, `command-corpus
    row`) and each dated `{YYYY-MM-DD}:`. Returns {kind: (lead, tail)} where the
    description between them is replaced by the row's own span or command.
    """
    forms, bullet = {}, ""
    for ln in body.split("\n"):
        if ln.lstrip().startswith("- "):
            bullet = ln.lower()
        m = re.search(r"([A-Z][\w-]*(?: [a-z]+)*) \{YYYY-MM-DD\}:\s*(.*)$", ln)
        if not m:
            continue
        parts = re.match(r"^(.*?)(\s+\S+\s+\{N\}.*)$", m.group(2))
        kind = next((k for k, label in ROW_CLASS.items() if label in bullet), None)
        if kind and parts and kind not in forms:
            forms[kind] = (m.group(1) + " {YYYY-MM-DD}: ", parts.group(2))
    return forms


def row_cell(row):
    if rc_kind(row) == "command":
        return f"`{row['command']}`"
    if rc_kind(row) == "span":
        return f"`{row['path']}` {row['span']}"
    return f"`{row['path']}`"


def resolution_gaps(text, task):
    """Typed rows of `task` with no resolution record line in the rendered task text."""
    records = [ln for ln in text.split("\n") if not ln.startswith("|")]
    return [r for r in task["required_context"]
            if rc_kind(r) in ROW_CLASS and not any(row_cell(r) in ln for ln in records)]


# A bold mark: a `**` pair around a name, with no slash just inside it. Any other `**` is a glob.
_BOLD_PAIR_RE = re.compile(r"\*\*(?![/\\])([^*]+)(?<![/\\])\*\*")


def names_absent_file(path, env):
    """Whether a row's path names one file or folder that is not on disk.

    A command cell names its own output, `n/a` or `none` names nothing and a
    pattern names a set, so none of them is one absent file. A session
    `Outputs/` path is absent, as `role_for` reads it.
    """
    # The cell cleaner drops every `**`, so a glob one is kept as `*` before it runs.
    name = _clean_file_cell(_BOLD_PAIR_RE.sub(r"\1", path).replace("**", "*"))
    while m := _QUALIFIER_RE.search(name):
        name = name[:m.start()].rstrip("/")
    if _names_no_path(path) or is_command_corpus(path) or "*" in name or "?" in name:
        return False
    key = role_key(path, env.sprint, env.session, env.project_root)[0]
    return not os.path.exists(env.project_root / role_spellings(key, env.project_root)[-1])


def row_role(row, env):
    if rc_kind(row) == "command":
        return "READ"
    role = role_for(row["path"], env.task, env.sprint, env.session, env.project_root)
    return role_cell(role, estimated=role == "READ" and names_absent_file(row["path"], env))


def t_context_rows(lines, i, env):
    n = table_run(lines, i)
    role_at, header = role_column(lines, i), header_cells(lines, i)
    consume(env, lines, i, n, "metadata")
    forms = row_forms(lines[i:i + n])
    rows, records = [], []
    for r in env.task["required_context"]:
        kind = rc_kind(r)
        suffix, tail = forms.get(kind, ("", None))
        record = env.res_forms.get(kind)
        if kind in ROW_CLASS and record is None:
            suffix = ""  # the suffix points to a resolution record the template gives no form for
        elif record:
            vals = {"YYYY-MM-DD": M(env.vals["today"][1])}
            if kind == "command":
                vals.update({"N": M(r["lines"]), "B": M(r["bytes"])})
            records.append(sub_line(record[0], env, vals) + row_cell(r) + sub_line(record[1], env, vals))
        cell = row_cell(r)
        if kind == "command" and tail:
            cell += tail[0] + sub_line(tail[1], env, {"N": M(r["lines"]), "B": M(r["bytes"])})
        rows.append(context_row([r["priority"], cell, f"{r['kib']:.1f}", f"~{r['tokens_k']:.1f}K",
                                 f"{r['purpose']}{suffix}"], row_role(r, env), role_at, header))
    own = self_row(lines[i:i + n], env, role_at, header)
    if own:
        rows.append(own)
    if records:
        # Plain lines, not an HTML comment: a FILL marker nested in a comment would close it early.
        rows.append("")
        rows.extend(records)
    return (rows, n)


SELF_LABEL = "self row"
SELF_ROW_RENDERS = 6  # re-renders of one task file; the figure settles in two or three


def self_row(example_rows, env, role_at, header=None):
    """The task file's own Required Context row, or "" when the template gives no self row.

    The File cell is the task file's bare name, which the write-back resolves
    against the task file's own folder. The KiB and ~Tokens figures are a seed
    from `env.self_bytes`: the size of the previous render of this file. The
    build write-back replaces them with the measured figures. The Role is READ
    unless the task's `outputs` name this file.
    """
    example = next((r for r in example_rows if SELF_LABEL in r), None)
    if example is None:
        return ""
    purpose = [c for k, c in enumerate(split_row_cells(example)) if k != role_at][-1].strip()
    prios = [int(r["priority"]) for r in env.task["required_context"]
             if str(r["priority"]).isdigit()]
    own = next((o for o in (entry["path"] for entry in output_entries(env.task))
                if any(name.split("/")[-1] == env.self_name for name in role_spellings(
                    role_key(o, env.sprint, env.session, env.project_root)[0], env.project_root))),
               env.self_name)
    role = role_cell(role_for(own, env.task, env.sprint, env.session, env.project_root))
    size = env.self_bytes
    tokens = estimate_tokens(size, env.task["agent"].lower(), content_class_for(Path("x.md"))[1])
    env.self_k = float(_fmt_k(tokens)[1:-1])
    return context_row([max(prios, default=0) + 1, f"`{env.self_name}`", _fmt_kib(size),
                        _fmt_k(tokens), purpose], role, role_at, header)


# ---------------------------------------------------------------- the reading list of version 2

Row = namedtuple("Row", "path part word bytes tokens role purpose priority")
# The walk over the tasks of a plan, kept for one render. Each render has a record of its own.
_WALKS = WeakKeyDictionary()


class _Walk:
    """What the rules of the fields know about each task of a plan, for the tables of one render."""

    def __init__(self, plan, root, config):
        from plan_fields import _walk
        from plan_part_rules import PartFinder
        from plan_sizes import keep_sizes
        from scaffold_plan import _found_config
        self.plan, self.root = plan, Path(os.path.abspath(root))
        self.config = _found_config(self.root) if config is None else config
        self.tasks = list(_walk(plan, self.config, self.root))
        keep_sizes(self.tasks)
        self.finder = PartFinder(plan, self.root, self.tasks)

    def around(self, task):
        return next(up for kind, _where, up in self.tasks if kind == "task" and up["task"] is task)


def _walk_of(env):
    kept = _WALKS.get(env.rec)
    if kept is None or kept.plan is not env.typed_plan:
        kept = _WALKS[env.rec] = _Walk(env.typed_plan, env.project_root, env.config)
    return kept


def _writers_before(key, up):
    """The earlier tasks whose work the disk does not show yet and that write a file, or a file in a folder. A task that edits the files of a folder above
    writes each one with an ending of its output. Without such a task, one that writes into a folder above can bring a file that is not on the disk."""
    import scaffold_plan as sp
    path, ending = up["site"].root / key, posixpath.splitext(key)[1] or "none"
    acts = [act for act in up["before"].acts if not act.done and act.kind != "remove"]

    def edits(act):
        out = act.out or {}
        endings = list(sp._spec_strings(out.get("endings")))
        return out.get("action") == "edit" and sp._below(key, act.key) and (not endings or ending in endings or path.is_dir())

    sure = [act.task for act in acts if sp._below(act.key, key) is not None or edits(act)]
    return list(dict.fromkeys(sure or [act.task for act in acts if not path.exists() and sp._below(key, act.key) is not None]))


def _limit_note(key, row, up, env, config):
    """What a runner does with a file over a read limit: the mark, the ways to read it, and the choice of the task."""
    import scaffold_plan as sp
    from read_limits import config_cli_version, fired_read_gates, read_routes_advice
    from token_saver_scan import annotations_for
    (size, lines, tokens), priced = row
    version, notes = config_cli_version(config or {}), []
    gates = fired_read_gates(size, tokens, lines) if priced and lines else ()
    if gates:
        verdict = {"tokens": tokens, "bytes": size, "read_gates": gates}
        notes = [*annotations_for(verdict, str(env.task["agent"]).lower(), version), read_routes_advice(version, gates)]
    entry = next((entry for entry in sp._rows(up["task"], "over_limit") if sp._is_text(entry.get("what")) and entry["what"] != "task"
                  and sp._same_file(entry["what"], key, up)), None)
    if entry and gates:
        place = f"{task_id(env.spec, env.sprint, env.session, env.task)}, `over_limit`"
        choice, why = (plan_text(str(entry.get(name)), up["plan"], place, env.project_root, task=up["task"]) for name in ("choice", "why"))
        notes.append(f"Choice for this file: {choice}, because {why}")
    return " ".join(notes)


def reading_rows(env):
    """The rows of the reading list of the typed task, without the row of the task file itself. The files that the runner reads stand first."""
    from plan_price_rules import row_size, task_reads, words_of
    walk = _walk_of(env)
    up, found, agent = walk.around(env.typed_task), [], str(env.task["agent"]).lower()
    place = f"{task_id(env.spec, env.sprint, env.session, env.task)}, `reads`"

    def told(text):
        return plan_text(text, up["plan"], place, env.project_root, task=up["task"])

    for row in task_reads(up, walk.finder, told):
        key, words = row.key, words_of(row)
        size, lines, tokens = row_size(key, row.part, up, walk.tasks, walk.root, walk.config, agent)
        writers = [printed_ids(task, up["plan"]) for task in _writers_before(key, up)]
        path = _shown(key, up, env, walk.root) + ("/" if row.folder else "")
        role = role_for(path, env.task, env.sprint, env.session, env.project_root)
        late = bool(writers) or (role == "READ" and not re.search(r"[{*?]", key) and not (walk.root / key).exists())
        purpose = "; ".join([*dict.fromkeys(" ".join(said.split()) for _use, said in row.uses), *([f"written by {', '.join(writers)}"] if writers else [])])
        note = _limit_note(key, ((size, lines, tokens), not words), up, env, walk.config)
        first, last = row.lines or (0, 0)
        lines_of = (f"line {first}" if first == last else f"lines {first} to {last}") if first else ""
        found.append(Row(plan_text(path, up["plan"], "`reads`", env.project_root, task=up["task"]), ", ".join(filter(None, (row.part, lines_of))), ", ".join(words), size,
                         0 if words else tokens, role_cell(role, estimated=late), " ".join(filter(None, (purpose, note))), 2 if words else 1))
    return sorted(found, key=lambda row: row.priority)


def _shown(key, up, env, root):
    """A path from the project root. Without the plans folder of a config, a file of the session starts at the folder that the plan is written into."""
    from plan_fields import _from_root
    if env.plan_dir and up["folder"] is None and up["site"].folder is None and key.startswith(f"{session_dir(env.sprint, env.session)}/"):
        return f"{_from_root(env.plan_dir, root)}/{key}"
    return from_home(key)


def t_reads(lines, i, env):
    """One row for each file or part that the task uses, with its size when the task starts, and the row of the task file itself."""
    if env.version == 1:
        return None
    inner, count = read_pair(lines, i)
    at = next((k for k, line in enumerate(inner) if line.startswith("|")), None)
    if at is None:
        raise ValueError(f"the table Required Context: `{lines[i]}` of the template holds no table. Add the header row of the table to the pair")
    consume(env, lines, i, count, "derived")
    end, role_at, header, rows = at + table_run(inner, at), role_column(inner, at), header_cells(inner, at), reading_rows(env)
    body = [context_row([row.priority, " \u2014 ".join(filter(None, (code(row.path), ", ".join(filter(None, (row.part, row.word)))))), _fmt_kib(row.bytes),
                         _fmt_k(row.tokens), row.purpose], row.role, role_at, header) for row in rows]
    # The row of the task file takes its priority from the rows in front of it.
    shown = copy.copy(env)
    shown.task = {**env.task, "required_context": [{"priority": row.priority} for row in rows]}
    own = self_row(inner[at:end], shown, role_at, header)
    env.self_k = shown.self_k
    return [lines[i], *inner[:at + 2], *body, *([own] if own else []), *inner[end:], lines[i + count - 1]], count


# ---------------------------------------------------------------- the helpers

HELPER_HEADER = ("Helper", "Old place", "New place", "Kept members")


def t_helpers(lines, i, env):
    """One row for each function that the task copies and for each script that it runs."""
    if env.version == 1:
        return None
    import scaffold_plan as sp
    from plan_edges import paths_of
    walk = _walk_of(env)
    task, up, rows = env.typed_task, walk.around(env.typed_task), {}
    place = task_id(env.spec, env.sprint, env.session, env.task)

    def told(text, key):
        return " ".join(plan_text(str(text), up["plan"], f"{place}, `{key}`", env.project_root, task=task).split())

    for change in sp._rows(task, "changes"):
        if change.get("kind") == "copy":
            homes = [code(told(out["path"], "outputs")) for out in sp._home_outputs(change, task, up)]
            kept = [code(told(member, "keeps")) for member in sp._spec_strings(change.get("keeps"))]
            rows[code(told(change.get("new"), "new")), code(told(change.get("old"), "old")), ", ".join(homes) or "-", ", ".join(kept) or "-"] = None
    for step in sp._rows(task, "steps"):
        for read in sp._rows(step, "reads"):
            for path in paths_of(read["path"], up) if read.get("use") == "run" and sp._is_text(read.get("path")) else ():
                path = code(told(_shown(sp._file_key(path, up), up, env, walk.root), "reads"))
                rows[path, path, f"runs at its place: {told(read.get('for') or '-', 'reads')}", "-"] = None
    if not rows:
        return None
    inner, count = read_pair(lines, i)
    consume(env, lines, i, count, "derived")
    head = next((line for line in inner if line.startswith("**USED")), "**USED helpers** (will be invoked in this task):")
    table = [table_row("USED helpers", HELPER_HEADER, row) for row in (HELPER_HEADER, *rows)]
    return [lines[i], head, "", table[0], "|---" * len(HELPER_HEADER) + "|", *table[1:], lines[i + count - 1]], count


# The handlers of version 2, each with the opening comment of its pair.
TASK_READS = [H(r"<!-- from: reads -->", t_reads), H(r"<!-- from: helpers -->", t_helpers)]
