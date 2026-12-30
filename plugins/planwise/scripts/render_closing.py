"""The Write-Set rows of the files that closing a session changes.

`s_writeset_rows` of `scaffold_render.py` prints these rows below the outputs of the tasks. They join no total.

* `closing_files(env, session)` names the files of one session as entries with `path`, `action` and what limits the write: the Orchestration, the
  Recovery file, the summary, the Sprint Plan, the Master Plan and the plans index. A project with a lessons folder adds its index. The last session
  of the plan adds each backlog item of `resolves` and the backlog index. Two sessions that close at the same time thus show the files that both change.
* `closing_rows(env, header)` prints them for each session of version 2, with `closeout {session id}` in the Task cell.

A path starts at the project root. Without a plan folder in `env` a file of the plan starts at that folder.
"""

import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from markdown_parser import CLOSING_TASK
from render_rows import (
    output_growth,
    output_text,
    role_cell,
    session_dir,
    session_id,
    sized_row,
    sprint_dir,
    typed_objects,
)
from token_saver_derived import writeset_figures
from token_saver_writeback import _fmt_k


def _spelled(path, env):
    """A path from the project root. Either of the two may stand there without the links of its path, so the resolved ones count when one of them leads out."""
    from plan_fields import _from_root
    path, root = Path(os.path.abspath(path)), Path(os.path.abspath(env.project_root))
    return _from_root(path, root) if path.is_relative_to(root) else _from_root(os.path.realpath(path), os.path.realpath(root))


def _closed_items(env, config):
    """The path of each backlog item that the plan closes. An item without a file has its id as the name of the file."""
    from parse_backlog import find_item_file
    from plan_cover_rules import NO_ITEM_RE
    from plan_resolve_rules import ITEM_RE
    from scaffold_plan import _spec_strings
    text = ", ".join(_spec_strings(env.typed_plan.get("resolves")))
    names = [] if NO_ITEM_RE.match(text) else dict.fromkeys(ITEM_RE.findall(text))
    folder = config.get("_backlog_dir")
    found = {name: find_item_file(name, config) if folder and config.get("_archive_dir") else None for name in names}
    return [_spelled(path or Path(folder or "Backlog") / f"{name}.md", env) if path or folder else f"{name}.md" for name, path in found.items()]


def closing_files(env, session):
    """The files that the close of `session` changes, as the entries that `output_text` prints."""
    from scaffold_plan import _found_config
    config = (env.config if isinstance(env.config, dict) else _found_config(env.project_root)) or {}
    abbrev, name, folder = env.spec["abbrev"], session_id(env.spec, env.sprint, session), session_dir(env.sprint, session)

    def of_plan(path):
        return _spelled(Path(env.plan_dir) / path, env) if env.plan_dir else path

    def index(key, **more):
        return [{"path": _spelled(config[key], env), "action": "edit", **more}] if config.get(key) else []

    files = [{"path": of_plan(f"{folder}/{name}-{kind}.md"), "action": "edit"} for kind in ("Orchestration", "Recovery")]
    files += [{"path": of_plan(f"{folder}/Outputs/{name}-Summary.md"), "action": "create"},
              {"path": of_plan(f"{sprint_dir(env.sprint)}/{abbrev}-S{env.sprint['number']:02d}-Sprint-Plan.md"), "action": "edit"},
              {"path": of_plan(f"{abbrev}-Master-Plan.md"), "action": "edit"}, *index("_plans_index"),
              *index("_lessons_index", when="the session writes a lesson")]
    last = max((sprint["number"], one["number"]) for sprint in env.spec["sprints"] for one in sprint["sessions"])
    if (env.sprint["number"], session["number"]) == last and (items := _closed_items(env, config)):
        files += [*({"path": path, "action": "edit"} for path in items), *index("_index_path")]
    return files


def closing_rows(env, header):
    """The printed rows of the closing files of each session of the sprint, in the columns of `header`."""
    if env.typed_plan is None:
        return []
    from plan_fields import version_of
    found = []
    for session in env.sprint["sessions"]:
        typed = typed_objects(env.typed_plan, env.sprint, session)[2]
        if typed is not None and version_of(env.typed_plan, typed) == 2:
            found += [(entry, CLOSING_TASK + session_id(env.spec, env.sprint, session)) for entry in closing_files(env, session)]
    root = Path(env.project_root)
    figures = writeset_figures([(entry["path"], name) for entry, name in found], env.task_texts, {}, root / sprint_dir(env.sprint), root)
    rows = []
    for (entry, name), (kib, tokens, source) in zip(found, figures, strict=True):
        role = role_cell("CREATE" if entry["action"] == "create" else "EDIT", estimated=source not in ("cited", "measured"))
        rows.append(sized_row(header, {"path": output_text(entry), "task": name, "role": role, "action": entry["action"], "section": "-",
                                       "growth": output_growth(entry) or "-", "kib": kib or "0.0", "~tokens": tokens or _fmt_k(0)}))
    return rows
