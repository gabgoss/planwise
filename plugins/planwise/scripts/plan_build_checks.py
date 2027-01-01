#!/usr/bin/env python3
"""Run the checks of `plan_checks.py` in `lint` and `build`, and keep a plan of version 2 from being ready while a warning is open.

`cmd_lint` of `plan_owed.py` and `cmd_build` and `run_chain` of `plan_build.py` call these functions. A plan without a session of version 2 runs no check.

* `open_warnings(spec, found, ran, *, sessions, bodies_dir, notes)`: the open warnings, by `settle` of `plan_settle.py`. This module holds no rule on
  how a warning closes. `spec` is the merged spec, and `found`, `ran` and `sessions` belong to one call of `run_checks`.
* `lint_checks(args, state, core, skeleton, docs)`: `(errors, warnings, notes)` at the moment `lint`, over the plan in memory with its bodies.
  `errors` holds (the session or "", the text), and `warnings` the text of each open one. A session that lacks a field stays in the plan but is
  not in the call. A finding that rests on one is left out with a note: it is about the shared spec, names such a session, or is a crash.
* `refused(args, state, files)`: runs the checks of the moment `lint` over the tree that the build is about to write. It prints each error as a
  `LINT:` line and returns True for one. It touches no outcomes file, so a refused build closes nothing. It puts the merged spec of the command into
  `args.merged` for the gate. `add-sessions` gives the whole plan as `files`, each document with its bodies. The checks then read the plan as it will be, by
  `_ahead`, and an error of another session refuses nothing.
* `gates_of(args)`: the names of the gates of a build, with `checks` behind `dependencies` when the spec holds a session of version 2.
* `gate_figures(args, files)`: the gate `estimates`. Beside a sprint folder that an earlier build left, the write-back would add up no total of the sprint.
  So the write-back runs a second time, over a copy of the plan without the files of that build, and each changed file goes back to `--out`.
* `gate_checks(args)`: that gate. It runs the checks of the moment `build` over the written files, for `add-sessions` over the named sessions:
      gate=checks status=<ok|finding> files=<n> error=<n> warning=<n> left_out=<n>
  A file or a folder that an earlier build wrote and the last one did not is no part of the plan, so no check reads it. Under `add-sessions` the
  plan documents hold the rows and the blocks that the command only prints, because `_ahead` lays them over the files in memory. Their figures are
  those that the write-back of the next build gives them.
  `warning` counts the open ones, and `left_out` the sessions of version 1. An error and an open warning are findings, and `run_chain` then sets the plan to
  PLANNING. The detail lines hold the errors, the open warnings and the notes. The limit of the detail lines counts a finding as one.
* `mark_not_ready(out, files)` and `print_gates(gates, count)`: `plan_build.py` offers both again.

`lint` and `build` print an open warning as `plan_checks.py` does. An entry of `answers` with this id as `ask` dismisses it:
      OPEN: <id> <file>:<line>: <message>

`lint` leaves out a finding on a line that still holds a `FILL` marker, because it reports the marker already. A build refuses such a plan.
`render_command` of `plan_build.py` puts the spec into `args.loaded_spec`, so a command reads the file once.

What it cannot see: a finding that rests on a missing field and names no session. No warning of the search for changed names and pinned values
(`impact_search.py`) is here, because neither command runs that search, so `ran` never holds `ledger-pin`.
This module imports the other scripts only inside its functions, because they import it.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import contextlib
import io
import os
import re
import tempfile
from pathlib import Path

ROW = "checks"
SPRINT_RE = re.compile(r"Sprint-(\d+)-[^/]*")


# ---------------------------------------------------------------- the findings

def _name(spec):
    """The first part of the name of the outcomes file. The two halves of a plan have sessions with the same numbers."""
    from plan_build import is_meta
    return spec.get("abbrev") and f"{spec['abbrev']}{'-META' if is_meta(spec) else ''}"


def open_warnings(spec, found, ran, *, sessions, bodies_dir, notes):
    from plan_settle import answers_of, settle
    return settle(found, answers_of(spec), ran=ran, sessions=sessions, bodies_dir=bodies_dir, abbrev=_name(spec), notes=notes)


def _root(args):
    from scaffold_plan import config_root
    return config_root(args.config) or Path.cwd()


def _shown(row, first):
    """The text that `plan_checks.py` prints for a finding."""
    from plan_checks import _show
    with contextlib.redirect_stdout(io.StringIO()) as out:
        _show(row, first)
    return out.getvalue().rstrip("\n")


def _place(row):
    return f"{row['file']}:{row['line']}" if row["file"] else ""


def _error(row):
    return _shown(row, " ".join(filter(None, (row["check"], row["session"], _place(row), row["field"]))))


def _open(row):
    return _shown(row, " ".join(filter(None, ("OPEN:", row["id"], _place(row)))))


def _errors(found):
    from lint_verification_gates import SEVERITY_ERROR
    return [row for row in found if row["severity"] == SEVERITY_ERROR]


def _written(found, files):
    """The findings, less those on a line that still waits for a body. The author hears of the marker itself."""
    def waits(row):
        lines = files.get(row["file"], "").split("\n") if row["file"].endswith(".md") else []
        return 0 < row["line"] <= len(lines) and "<!-- FILL: " in lines[row["line"] - 1]
    return [row for row in found if not waits(row)]


# ---------------------------------------------------------------- before the write

def _without_rests(found, gone, abbrev):
    """(the findings that no missing field causes, the number of the others)."""
    from plan_owed import _names
    kept = [row for row in found if row["session"] and row["session"] not in gone and not _names(row["message"], gone, abbrev)]
    return kept, len(found) - len(kept)


def _placed(found, files, args, fields):
    """The findings with the path of each plan file from the project root, as a build prints it and as an entry of `answers` names it."""
    import plan_build as pb
    from plan_checks import Tree
    from plan_copies import _spelled
    from plan_typed_build import read_place
    from scaffold_plan import _found_config, _plan_folder
    root = Path(os.path.abspath(_root(args)))
    folder = read_place(pb.manifest_path(args.spec, fields)) or _plan_folder(fields, _found_config(root))
    if folder is None:
        return found
    tree = Tree({}, root)
    tree.folder = _spelled(root / folder)
    return [{**row, "file": tree.shown(row["file"])} if row["file"] in files else row for row in found]


def lint_checks(args, state, core, skeleton, docs):
    import plan_build as pb
    from plan_checks import PlanError, run_checks
    from plan_owed import PLAN, typed_sessions
    from plan_typed_build import field_copies
    from scaffold_plan import config_root, sprint_writeback
    gone, new = set(state.get("gone", ())), typed_sessions(state)
    chosen = {args.session} if args.session not in (None, PLAN) else new
    if not (chosen := (chosen & new) - gone):
        return [], [], []
    fields, notes, ran = state["fields"], [], {}
    files = {**skeleton, **field_copies(fields, core, config_root(args.config))}
    files = sprint_writeback(pb.apply_bodies(files, docs, args.templates)[0], core["abbrev"])[0]
    if pb.is_meta(fields):
        files = pb.meta_tree(files, core["abbrev"], True)
    sessions = sorted(chosen) if gone or args.session not in (None, PLAN) else None
    try:
        found = run_checks(files, project_root=_root(args), bodies_dir=args.bodies_dir, sessions=sessions, at="lint", notes=notes, ran=ran)
        found = _written(found, files)
    except PlanError as exc:
        return [("", f"the checks cannot read this plan: {exc}")], [], notes
    if args.session == PLAN:
        found, sessions = [row for row in found if not row["session"]], []
    if gone:
        found, rest = _without_rests(found, gone, core["abbrev"])
        ran = {}  # a check can compare sessions, so its silence proves nothing without all of them, and no older hit closes
        if rest and args.session is None:
            notes.append(f"{rest} finding(s) of the checks that may rest on the missing fields of {', '.join(sorted(gone))} are left out. "
                         "Each one that still holds prints when the fields stand there")
        elif rest:
            notes.append(f"{rest} finding(s) of the checks that may rest on fields of {', '.join(sorted(gone))} are left out, because this call did not read them. "
                         "`lint` without `--session` prints each one that holds")
    found = _placed(found, files, args, fields)
    left = open_warnings(fields, found, ran, sessions=sessions, bodies_dir=args.bodies_dir, notes=notes)
    return [(row["session"], _error(row)) for row in _errors(found)], [_open(row) for row in left], notes


def refused(args, state, files):
    from plan_build import refuse_errors
    from plan_checks import PlanError, run_checks
    if not state.get("fields"):
        return False
    args.merged, named = state["fields"], getattr(args, "sessions", None)  # `add-sessions` alone has these
    try:
        if named:
            args.whole = files
            tree, there, _more = _in_force(args)
            files = _ahead(tree, files)
        found = run_checks(files, project_root=_root(args), bodies_dir=args.bodies_dir, sessions=named, at="lint")
        errors = [_error(row) for row in _errors(_of_built(found, files, there.union(named)) if named else found)]
    except PlanError as exc:
        errors = [f"the checks cannot read this plan: {exc}"]
    if errors:
        refuse_errors(errors, "check", "correct the field or the text that each line names, then re-run this command.")
    return bool(errors)


# ---------------------------------------------------------------- behind the write

def _of_built(found, files, there):
    """The findings of `add-sessions`, less those on a line that waits for its body and those of a session that no call built yet. `there` holds the built ones."""
    return [row for row in _written(found, files) if not row["session"] or row["session"] in there]


def gates_of(args):
    from plan_build import GATES
    from plan_typed_build import is_typed
    at = GATES.index("dependencies") + 1
    return (*GATES[:at], ROW, *GATES[at:]) if is_typed(args.loaded_spec) else GATES


def _session_at(name):
    """(the session folder of a plan file, the id of the session), or None for a file above the sessions."""
    from plan_checks import SESSION_FILE_RE, _id
    return (at[1], _id((int(at[2]), int(at[3])))) if (at := SESSION_FILE_RE.fullmatch(name)) else None


def _in_force(args):
    """({the path of each file below `--out` that belongs to the plan: its text}, the ids of the sessions there, whether another file stands there).

    The manifest names the files of the plan and those that an earlier build left. A folder without a file of the plan counts only when the spec
    has its number and no folder of the plan has it, such as a sprint that the author added by hand.
    """
    from plan_build import manifest_path, read_manifest, read_stale
    from plan_checks import PlanError
    from plan_fields import _sessions
    path, out, alike = manifest_path(args.spec, args.loaded_spec), Path(args.out), os.path.normcase  # Windows keeps the old case of a renamed folder
    listed = {alike(name) for name in read_manifest(path)}
    stale = {alike(name) for name in read_stale(path)} - listed
    planned = {name for _at, name, _session in _sessions(args.loaded_spec)}
    names = sorted((Path(above) / name).relative_to(out).as_posix() for above, _below, files in os.walk(out) for name in files)
    own = [name for name in names if alike(name) in listed]
    sprints, folders = {name.split("/")[0]: at[1] for name in own if (at := SPRINT_RE.match(name))}, dict(filter(None, map(_session_at, own)))

    old_set = re.compile(r"([A-Z][A-Z0-9]{1,5})-(?:META-)?(?:S\d{2,}-|Master-Plan)")  # a new abbreviation leaves the files of the old one, and no manifest lists them

    def counts(name):
        top, at = SPRINT_RE.match(name), _session_at(name)
        if alike(name) in stale or (alike(name) not in listed and (held := old_set.match(name.rpartition("/")[2])) and held[1] != args.loaded_spec["abbrev"]):
            return False
        if top and top[0] not in sprints and int(top[1]) in map(int, sprints.values()):
            return False
        return not at or at[0] in folders or (at[1] in planned and at[1] not in folders.values())

    tree = {}
    for name in filter(counts, names):
        try:
            tree[name] = (out / name).read_bytes().decode("utf-8-sig", errors="strict" if alike(name) in listed else "replace")
        except (OSError, UnicodeDecodeError) as exc:
            if alike(name) in listed:
                raise PlanError(f"{name} cannot be read: {exc}") from exc
    return tree, {at[1] for at in map(_session_at, names) if at}, len(tree) < len(names)


def _ahead(tree, whole):
    """The plan as it will be: the files on the disk, each plan document and each fields copy as the command renders it, and each session that is not built yet.

    The copy of a built session holds the shared spec of the last build, which knows no item and no fact of the new session.
    """
    built = {at[0] for at in map(_session_at, tree) if at}
    return {**tree, **{name: text for name, text in whole.items() if name in tree and name.endswith("-Fields.json")
                       or not (at := _session_at(name)) or at[0] not in built}}


def _figured(args, tree, files):
    """`tree` with the figures that the write-back of the estimates gives it in a folder of its own. `files` names the task files."""
    from plan_build import gate_estimates
    with tempfile.TemporaryDirectory(prefix="planwise-plan-", ignore_cleanup_errors=True) as held:
        folder = Path(held).resolve() / Path(args.out).name
        for name, text in tree.items():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_bytes(text.encode("utf-8"))
        gate_estimates(folder, args.config, files)  # its report is that of the gate, less the lines that need the place of the plan
        return {name: (folder / name).read_bytes().decode("utf-8") for name in tree}


def gate_figures(args, files):
    from plan_build import gate_estimates
    result = gate_estimates(args.out, args.config, files)
    tree, _there, more = _in_force(args) if ROW in gates_of(args) else ({}, (), False)
    for name, text in _figured(args, tree, files).items() if more else ():
        if text != tree[name]:
            (Path(args.out) / name).write_bytes(text.encode("utf-8"))
    return result


def gate_checks(args):
    from plan_checks import Tree, run_checks
    from plan_fields import _sessions
    root, notes, ran = _root(args), [], {}
    tree, there, more = _in_force(args)
    named = getattr(args, "sessions", None)
    planned = {name for _at, name, _session in _sessions(args.loaded_spec)}
    held = sorted(there.intersection(named or planned))
    sessions = None if len(held) == len(there) else held  # the folder of a dropped session stays on the disk, and none of its hits is closed
    typed = {_session_at(name)[1] for name in tree if name.endswith("-Fields.json") and _session_at(name)}
    files = tree if more else args.out
    if named:
        files = _ahead(tree, args.whole)
        files = _figured(args, files, files)
    found = run_checks(files, project_root=root, bodies_dir=args.bodies_dir, sessions=sessions, at="build", notes=notes, ran=ran)
    if files is not args.out:  # a tree in memory has no place in the project
        shown = Tree(args.out, root).shown
        found = [{**row, "file": shown(row["file"]) if row["file"] in files else row["file"]} for row in (_of_built(found, files, there) if named else found)]
    left = open_warnings(args.merged, found, ran, sessions=sessions, bodies_dir=args.bodies_dir, notes=notes)
    errors = _errors(found)
    details = [*(f"ERROR {_error(row)}" for row in errors), *map(_open, left), *(f"NOTE: {note}" for note in notes)]
    return ("finding" if errors or left else "ok"), f"error={len(errors)} warning={len(left)} left_out={len(planned & there - typed)}", details


def mark_not_ready(out, files):
    """Set the status of each Master Plan this run wrote to PARTIAL_STATUS. Every other byte stays."""
    from plan_build import doc_id, partial_status
    texts = {rel: (Path(out) / rel).read_bytes().decode("utf-8") for rel in files if doc_id(rel) == "MASTER"}
    for rel, text in partial_status(texts).items():
        if text != texts[rel]:
            (Path(out) / rel).write_bytes(text.encode("utf-8"))


def print_gates(gates, count):
    """One line per gate, then at most DETAIL_LIMIT detail entries each."""
    from plan_build import DETAIL_LIMIT
    for name, status, figures, details in gates:
        print(f"gate={name} status={status} files={count} {figures}")
        for line in details[:DETAIL_LIMIT]:
            print("  " + (line.replace("\n", "\n  ") if name == ROW else line))
        if len(details) > DETAIL_LIMIT:
            print(f"  +{len(details) - DETAIL_LIMIT} more")
