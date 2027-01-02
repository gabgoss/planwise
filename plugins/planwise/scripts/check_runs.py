#!/usr/bin/env python3
"""Run the typed commands of a session in a copy of its repositories, never in the real ones, and say what they prove about the plan.

    check_runs.py --at lint --spec FILE --bodies-dir DIR [--session SXX-YY] [--config FILE] [--long]
    check_runs.py --at start --session SXX-YY [--plan DIR] [--config FILE] [--long]
    check_runs.py --at dispatch --task ID [--plan DIR] [--config FILE] [--long]

It prints a `LINT:` line for each finding, a `NOTE:` line for each thing that refuses nothing, for `start` and `dispatch` a line `CENSUS <name> = <value>` for
each value that a run gives, and last `runs session=S01-01 typed=<n> ran=<n> not_run=<n> passed=<n>`. Exit 0 is clean and 1 is a finding. Exit 2 means that it could
not read the plan, that a copy cannot be made, or that a real thing changed, and then it stored nothing. Without `--plan` it looks for the session below the plans folder of
the config, and more than one match is exit 2. One call takes 540 s at most, for all its sessions together, and the next call goes on with the rest. The finding `not-finished` names what the time left out. `--long` has no such limit.

* `run_session(spec, session, *, root=None, config=None, plan_dir=None, bodies_dir=None, at="lint", task=None, long=False, notes=None, began=None)`: the findings of a session, and
  an empty list when nothing is wrong. `spec` is the merged spec as `derive` left it. A session of version 1 runs nothing. At `lint` the run record stands in `bodies_dir`,
  and later in the session folder below `plan_dir`. At `lint` the sprints that stand in `plan_dir` only count as earlier work. A command whose files are unchanged does not run again, and one whose files nobody can list
  runs again behind each change of the tree. A claim or a fact without a typed `value` gets the
  printed one, and a run or a check without `minutes` gets its duration. `began` is the reading of `time.monotonic` at which the time of the call began. `RealChange` says that a real thing changed, and `CopyError` that a copy
  cannot be made or brought back. In both cases nothing is stored.
* `run_state(name, run)`: one state of `STATES`, the ordered list. `run` is the `_Session` of `run_jobs.py`. The copies are as they were made when a state starts.

| State | Finds |
|---|---|
| `today` | each command on the tree of today: `cannot-run`, `wrong-today`, `wrong-output`, `cut-list` and `not-finished` |
| `flags` | `wrong-flag`: a script call that the script would refuse, also for a command that does not run |
| `after` | `wrong-after`: a check, a search or a gate that fails on the tree that the fields order, so it would fail on correct work |
| `proof` | `bad-input`: a check that passes on its own bad input too, and a pattern, an `undo` or a `recompute` that gives a wrong result on its sample. `read-nothing`: an empty result of a check that read no file |
| `variants` | `fooled`: a check that other line ends, another place, the state of git, an empty list or a line break fools. `wrong-output`: a number fact whose command prints no 0 without a hit |
| `rows` | `wrong-rows`: a count that takes in lines which are no rows, a selector without a hit or with other names than the plan lists, and a part of `proves` in two places |
| `received` | `wrong-received`: a check, an `old`, an `after`, a `part` or an added text that does not fit the tree which the earlier tasks leave |
| `weak` | nothing. It keeps in `evidence` of the run record which weak copies of a correct sample a check still accepts |
| `writes` | `undeclared-write`: a file that a command wrote and that neither `outputs`, `takes` nor an effect names |

In the state `today` the facts and the claims come first, because the checks cite their values. Then come the dependencies, the gates of `repos`, the
runs of the steps in their order in one copy, the checks, and the tests of the repairs. A `work` check of a pending task has to fail there, and one of a finished task has to hold. An invariant has to hold
or to name in `exempt` the claim with the old findings, and a typed value has to match. The state of a command in the run record is `passed`, `failed: <why>`,
`over <n> s`, `waits for <task>` when an earlier task writes what it reads, `waits for this task` when nobody has written the code yet, or `not proven before the work`
when its own task writes the file and no command makes it. A check that waits keeps this state under `today`, and `received` says whether it holds behind the earlier tasks.

At `start` and `dispatch` only `today` and `writes` run. `start` takes each command, names the pinned ones, and names the commits since the build that touched an output of the
session. `dispatch` takes the checks of one task that waited or failed, its claims, and the facts that it cites. A value with `on_drift` is compared with the one of the fields
copy, never with the run record. `substitute` gives a `CENSUS` line, `halt` a finding when the value moved, and `pinned` the value of the copy.

`notes` gets a line for each thing that refuses nothing, `NOT RUN <field>: <command> (<reason>)` for each command that proves nothing yet, and the `CENSUS` lines.

This file is the one entry point. It also offers the calls of these files:

* `run_copies.py`: `open_copies` and `make_copy` copy the repositories into a scratch folder, `restore_copies` brings a copy back to its first state, and
  the end of `open_copies` removes it. `CopyError` says that a copy cannot be made.
* `run_commands.py`: `may_run` says why a command does not run, `syntax_only` and `unset_names` check the form of such a command, and
  `owes_minutes` says why it owes `minutes`. `arguments` names a wrong or a missing flag of a script call, and `judge` compares a result with `expect`.
* `run_programs.py`: `run_one` runs one command in a copy, and `run_native` answers a call of the `Grep` or the `Glob` tool.
* `run_trees.py`: `planned_copy` lays the tree that the fields of a task order over the copies, and `received_copy` the work of each earlier task.
* `run_proofs.py`: `prove` runs a check on its bad input, and `stand_in` writes a small file for an output that is absent.
* `run_variants.py`: `variants` runs a check on small variants of a correct sample, and `weaken` on weak copies of it.
* `run_rows.py`: `count_unit` compares a count with the rows of its table, and `match_set` lists the names that a selector hits.
* `run_records.py`: `read_files` lists what a command reads, `written_paths` what it wrote, `store` and `read_runs` keep the run record, whose keys its docstring names, and
  `RealChange` is the error above.

`run_jobs.py` holds the commands of a session, and `run_today.py` the states `today`, `flags` and `writes`.

It never runs a paid program, a program that reaches another machine, an install, a write outside the copies, or a command that an entry of
`permissions.deny` refuses.

What nobody can see here: a file that a command reads and that neither its text nor its error names, and a typed value of a wrong command.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import argparse
import os
import re
import time
from pathlib import Path

from run_commands import (
    judge,
    may_run,
    owes_minutes,
    syntax_only,
    unset_names,
)
from run_copies import CopyError, git, make_copy, open_copies, restore_copies
from run_flags import arguments
from run_jobs import _Session, seconds_left
from run_programs import SHORTEST, run_native, run_one
from run_proofs import _proof, prove, stand_in
from run_records import (
    RealChange,
    changed_things,
    commit_of,
    from_root,
    read_files,
    read_runs,
    real_things,
    store,
    tree_of,
    written_paths,
)
from run_rows import _rows_of, count_unit, match_set
from run_today import _flags, _today, _writes_of
from run_trees import _after, _received, planned_copy, received_copy
from run_variants import _variants, _weak, variants, weaken

__all__ = ["CopyError", "RealChange", "arguments", "count_unit", "judge", "make_copy", "match_set", "may_run", "open_copies", "owes_minutes", "planned_copy", "prove", "read_files", "read_runs", "received_copy", "restore_copies", "run_native", "run_one",
           "run_session", "run_state", "stand_in", "store", "syntax_only", "unset_names", "variants", "weaken", "written_paths"]

# ---- the states and the session

STATES = {"today": _today, "flags": _flags, "after": _after, "proof": _proof, "variants": _variants, "rows": _rows_of, "received": _received, "weak": _weak, "writes": _writes_of}
LATER = ("today", "writes")  # the states at the start of a session and at the dispatch of a task


def run_state(name, run):
    """Run one state over the copies as they were made."""
    if run.laid:
        restore_copies(run.copies)
        run.laid = ()
    STATES[name](run)


def run_session(spec, session, *, root=None, config=None, plan_dir=None, bodies_dir=None, at="lint", task=None, long=False, notes=None, began=None):
    """Run each typed command of a session, store what it printed, and return the findings."""
    from plan_fields import version_of
    from scaffold_plan import _found_config
    notes = [] if notes is None else notes
    if version_of(spec, session) != 2:
        return []
    root = Path(os.path.realpath(root or "."))
    run = _Session(spec, session, root=root, config=(_found_config(root) if config is None else config) or {}, long=long, notes=notes, began=began,
                   whole=_with_older(spec, plan_dir, notes) if at == "lint" else None)
    folder = bodies_dir if at == "lint" else _folder_of(plan_dir, run)
    repos, abbrev = run.repos or [root], f"{spec.get('abbrev')}{'-META' if spec.get('meta') else ''}"
    ways = {"bodies_dir": folder, "abbrev": str(spec.get("abbrev") or "")}
    data = read_runs(folder, abbrev, run.id) if folder else None
    before = real_things(run.repos, **ways)
    run.tree = tree_of(run.repos, **ways)
    run.load(data)
    commits = {from_root(repo, root): commit_of(repo) for repo in run.repos}
    if at != "lint":
        run.later(at, task, data)
        if data and isinstance(data.get("repositories"), dict):
            commits.update(data["repositories"])  # the commits of the build stay
        if at == "start":
            notes += _commits_since(run, commits)
    with open_copies(repos, root=root) as run.copies:
        for name in STATES if at == "lint" else LATER:
            run_state(name, run)
    notes += run.copies.notes
    if changed := changed_things(before, real_things(run.repos, **ways)):
        raise RealChange(changed)
    notes += [f"CENSUS {name} = {value}" for name, value in run.census.items()]
    if folder:
        rows = run.records() if at == "lint" else run.joined(data)
        store(run.id, rows, folder=folder, abbrev=abbrev, typed=len(rows) + len(run.late) if at == "lint" else None, repositories=commits, at=at)
    return run.findings


def _with_older(spec, plan_dir, notes):
    """The spec with each sprint, session, fact and item that only the fields copies of a built plan hold. The own ones stay the same objects."""
    from plan_copies import spec_from_copies
    from scaffold_plan import _rows
    try:
        old = spec_from_copies(plan_dir, notes=notes) if plan_dir and Path(plan_dir).is_dir() else None
    except (OSError, ValueError) as exc:
        notes.append(f"nobody compares this session with the older sprints of {plan_dir}: {exc}")
        return spec
    if not old:
        return spec

    def merged(own, other, key):
        """The rows of both, by number. An own row wins."""
        rows = [*own, *(row for row in other if not any(row.get(key) == one.get(key) for one in own))]
        return sorted(rows, key=lambda row: row[key]) if all(type(row.get(key)) is int for row in rows) else rows
    sprints = []
    for sprint in _rows(spec, "sprints"):
        same = next((one for one in _rows(old, "sprints") if one.get("number") == sprint.get("number")), {})
        sprints.append({**sprint, "sessions": merged(_rows(sprint, "sessions"), _rows(same, "sessions"), "number")})
    return {**spec, "sprints": merged(sprints, _rows(old, "sprints"), "number"), **{key: merged(_rows(spec, key), _rows(old, key), "id") for key in ("facts", "items")}}


def _folder_of(plan_dir, run):
    """The session folder of a built plan, which holds the run record, or None."""
    from plan_copies import session_places
    numbers = run.sprint.get("number"), run.session.get("number")
    return next(iter(session_places(plan_dir).get(numbers, ())), None) if plan_dir else None


def _commits_since(run, commits):
    """A line for each repository with a commit that touched an output of the session since the build."""
    from scaffold_plan import _file_key, _is_text, _rows
    lines = []
    paths = [run.root / _file_key(out["path"], up) for _where, up in run.tasks for out in _rows(up["task"], "outputs") if _is_text(out.get("path")) and "\0" not in out["path"]]
    for repo in run.repos:
        commit = commits.get(from_root(repo, run.root))
        own = [Path(os.path.abspath(path)) for path in paths]
        own = [path.relative_to(repo).as_posix() for path in own if path.is_relative_to(repo)]
        if not own or not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{7,64}", commit):
            continue
        told = git(repo, "log", "--format=%h %s", f"{commit}..HEAD", "--", *(f":(literal){path}" for path in own), fails=False)
        rows = ["nobody can list them, because git does not know the commit of the build"] if told is None else told.decode("utf-8", errors="replace").splitlines()
        if rows:
            lines.append(f"commits since the build {commit[:10]} that touched a write target of {run.id}: {'; '.join(rows)}")
    return lines


# ---- the command

class _Unread(Exception):
    """The command cannot read what it needs. The text says what."""


def _plan_folder(plans, abbrev, session):
    """The one plan below the plans folder that holds a session."""
    wanted = re.compile(rf"({re.escape(abbrev) if abbrev else '[A-Z][A-Z0-9]*(?:-META)?'})-{session}-")
    sprint, number = session[1:].split("-")
    found = []
    for above, below, _names in os.walk(plans):
        below[:] = sorted(name for name in below if name not in ("Outputs", "Plan-Build") and not name.startswith("."))
        place = Path(above)
        if re.match(rf"Session-{number}-", place.name) and re.match(rf"Sprint-{sprint}-", place.parent.name) and _holds(place, wanted):
            found.append(place.parent.parent)
    found = list(dict.fromkeys(found))
    if len(found) == 1:
        return found[0]
    subject = f"{abbrev}-{session}" if abbrev else session
    raise _Unread(f"{len(found)} plans below {plans} hold the session {subject}: {', '.join(path.as_posix() for path in found)}. Name one with --plan" if found
                  else f"no plan below {plans} holds the session {subject}. Name its folder with --plan")


def _holds(folder, wanted):
    return any(wanted.match(path.name) for path in folder.iterdir())


def _read_config(path):
    """(the config, the project root)."""
    import config_loader
    from plan_names import config_root, load_render_config
    path = path or config_loader.find_config_upward(Path.cwd())
    if path is None:
        return {}, Path.cwd()
    config = load_render_config(path)
    if config is None:
        raise _Unread(f"the config {path} cannot be read")
    return config, config_root(path) or Path.cwd()


def _of_lint(args, config, root, notes):
    """(the merged spec, the calls of `run_session`) from the spec and the bodies folder."""
    from plan_fields import _sessions, derive, load, version_of
    from scaffold_plan import load_spec
    spec, told = load_spec(args.spec)
    if told is None and not isinstance(spec, dict):
        told = f"{args.spec} holds no spec"
    if told:
        raise _Unread(told)
    spec, errors = load(spec, args.bodies_dir)
    errors += derive(spec, root, notes=notes, config=config) if not errors else []
    if errors:
        raise _Unread("the plan has faults that stand in front of each run: " + "; ".join(map(str, errors)))
    found = [(name, session) for _at, name, session in _sessions(spec) if args.session in (None, name)]
    if not found:
        raise _Unread(f"{args.spec} holds no session {args.session or 'with two numbers'}")
    return spec, [(name, session if version_of(spec, session) == 2 else None, args.bodies_dir, args.plan) for name, session in found]


def _of_plan(args, config, notes):
    """The same from the fields copies of a built plan."""
    from plan_copies import _half_of, spec_from_copies
    from plan_fields import _sessions
    task = re.fullmatch(r"([A-Z][A-Z0-9]*(?:-META)?)-(S\d{2,}-\d{2,})-\d{2,}", args.task) if args.task else None
    if args.task and not task:
        raise _Unread(f"{args.task!r} is no task id. Type it whole, as in ABC-S01-02-03")
    name, abbrev = task[2] if task else args.session, task[1] if task else None
    if task and args.session not in (None, name):
        raise _Unread(f"the task {args.task} does not stand in the session {args.session}")
    place = Path(args.plan) if args.plan else _plan_folder(config.get("_plans_dir") or Path("planwise/Plans"), abbrev, name)
    if not place.is_dir():
        raise _Unread(f"{place} is no folder")
    place = Path(_plan_folder(place, abbrev, name))
    spec = spec_from_copies(place, notes=notes)
    session = next((session for _at, own, session in _sessions(spec or {}) if own == name), None)
    return spec, [(name, session, None, _half_of(place))]


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run the typed commands of a session in a copy of its repositories.")
    parser.add_argument("--at", choices=("lint", "start", "dispatch"), required=True, help="the moment: before the build, at the start of the session, or before a task")
    parser.add_argument("--session", metavar="SXX-YY", help="the session. `lint` takes each one without it")
    parser.add_argument("--task", metavar="ID", help="with --at dispatch: the whole id of the task, as in ABC-S01-02-03")
    parser.add_argument("--plan", metavar="DIR", help="the folder of the built plan, when more than one fits. With --at lint: the plan whose older sprints count as earlier work")
    parser.add_argument("--spec", metavar="FILE", help="with --at lint: the shared spec")
    parser.add_argument("--bodies-dir", metavar="DIR", help="with --at lint: the folder with the fields files, which gets the run record")
    parser.add_argument("--config", metavar="FILE", help="the config of the project")
    parser.add_argument("--long", action="store_true", help="run without the limit of one call")
    args, began = parser.parse_args(argv), time.monotonic()
    if args.session and not re.fullmatch(r"S\d{2,}-\d{2,}", args.session):
        parser.error(f"{args.session!r} is no session. Type its two numbers, as in S01-02")
    if args.at == "lint" and not (args.spec and args.bodies_dir):
        parser.error("--at lint needs --spec and --bodies-dir")
    if args.at == "start" and not args.session:
        parser.error("--at start needs --session")
    if (args.at == "dispatch") != bool(args.task):
        parser.error("--at dispatch needs --task, and no other moment takes it")
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        config, root = _read_config(args.config)
        notes = []
        spec, calls = _of_lint(args, config, root, notes) if args.at == "lint" else _of_plan(args, config, notes)
        is_wrong = False
        for call in calls:
            is_over = call is not calls[0] and not args.long and seconds_left(began) < SHORTEST
            is_wrong = _called(args, spec, call, config, root, notes, began, is_over) or is_wrong
            notes = []
        return 1 if is_wrong else 0
    except (RealChange, CopyError, _Unread) as exc:
        print(f"check_runs: {exc}", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001  -- a broken plan can raise anything, and the caller needs one line
        print(f"check_runs: the plan cannot be read ({type(exc).__name__}: {' '.join(str(exc).split())})", file=sys.stderr)
    return 2


def _called(args, spec, call, config, root, notes, began, is_over):
    """Run one session and print its lines. Returns whether it has a finding. With `is_over` no command of it could run any more, so it does not start."""
    name, session, bodies, place = call
    counts, found = dict.fromkeys(("typed", "ran", "not_run", "passed"), 0), []
    if session is None:
        notes.append(f"{name} has no fields copy, so it is of version 1 and none of its commands runs")
    elif is_over:
        found = [{"check": "not-finished", "session": name, "field": "session", "message": f"the time of this call was over before this session began. Call the script again, or with `--session {name}`"}]
    else:
        found = run_session(spec, session, root=root, config=config, plan_dir=place, bodies_dir=bodies, at=args.at, task=args.task, long=args.long, notes=notes, began=began)
        folder = bodies or next(iter(_places(place, name)), None)
        data = read_runs(folder, f"{spec.get('abbrev')}{'-META' if spec.get('meta') else ''}", name) if folder else None
        counts.update((data or {}).get("counts") or {})
    for row in found:
        print(f"LINT: {row['check']} {row['session']} {row['field']}: {' '.join(row['message'].split())}")
    for note in notes:
        if not note.startswith("CENSUS "):
            print(f"NOTE: {' '.join(note.split())}")
    for note in notes:
        if note.startswith("CENSUS "):
            print(note)
    print(f"runs session={name} " + " ".join(f"{key}={counts[key]}" for key in ("typed", "ran", "not_run", "passed")))
    return bool(found)


def _places(plan_dir, name):
    from plan_copies import session_places
    sprint, session = map(int, name[1:].split("-"))
    return session_places(plan_dir).get((sprint, session), ())


if __name__ == "__main__":
    sys.exit(main())
