#!/usr/bin/env python3
"""Print the whole spawn prompt of a task from its fields copy.

    spawn_prompt.py --task FILE --project-root DIR --recovery FILE --with IDS [--dispatch K] [--out FILE] [--dry-run] [--lists]

The skeleton stands in the Orchestration beside the task file. Its clauses are fixed text, and `SLOTS` of `spawn_slots.py` names the source of each slot
`{prompt:<name>}`. The run writes some of the values into the Recovery file.

* `--with` holds the ids of the other tasks that start in the same message, with commas between them, or the word `none`. It decides the text on the Recovery file.
* `--dispatch K` prints the prompt of the planned dispatch K of a task with `stops`.
* `--out FILE` writes the prompt to a file as UTF-8 and prints nothing.
* `--dry-run` prints no prompt. It tells whether each slot has a source, and a value that is `pending` in the Recovery file counts.
* `--recovery` takes only the Recovery file of the session of the task, because the ids of two sessions can be equal.
* A task with `runs_in` has no runner. Its text is the first lines of the sheet for the person who runs it, with the lines of the slot `approval`.
* A skeleton without the slot `approval` gets its lines in front of its first section, so an older Orchestration starts no step that nobody approved.
* `--lists` prints what the runner may write and read as JSON, by `task_lists` of `spawn_lists.py`, and no prompt.
* A skeleton that lacks a numbered constraint of `templates/orchestration.md` gives no prompt, because `dispatch_preflight.py prompt --task` refuses one without it.
  The message holds one line `MISSING <constraint>` for each, and the text to put into the Orchestration. An older wording counts as absent.
* When the `**Output:**` line of the task file and the fields copy name different paths, no prompt and no list is printed, and the message names both.
* A blind task gets no prompt while an entry has no value to look for, by `unresolved` of `spawn_clauses.py`.

A line whose slot stays empty goes, and so do the notes of the skeleton to the person who fills it, a ceiling notice without a value, and the resume clause.

| Exit | Meaning |
|---|---|
| 0 | the prompt is printed |
| 1 | a slot has no value, and one line `EMPTY <slot>: <reason>` on stderr names each one, a constraint is absent, or an option is wrong |
| 2 | the session has no fields copy of version 2, or a file cannot be read. The orchestrator then writes the prompt by hand |

On 1 and 2 nothing reaches stdout, and the file of `--out` stays as it was.

* `task_lists`, `open_task`: the functions of `spawn_lists.py`.
* `prompt_text(call, skeleton)`: `(text, [(slot, reason)])` for the lines of a skeleton.

What it cannot see: whether the tasks of `--with` really start together, and whether a value of the Recovery file is still true.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from atomic_replace import write_text_atomic
from dispatch_preflight import _orchestration, skeleton_fence
from prompt_compare import (
    _ORCHESTRATION_TEMPLATE,
    _with_constraints,
    canonical_items,
)
from spawn_clauses import closed
from spawn_lists import LostPart, TwoLists, in_auto_run, open_task, task_lists
from spawn_slots import SLOTS, EmptySlot, blind_rows, is_blind
from typed_targets import _BROKEN

_SLOT_RE = re.compile(r"\{prompt:([^{}]*)\}")
# A note to the person who fills the skeleton stands behind two spaces at the end of a line. The one of the scratch prefix binds the runner.
_NOTE_RE = re.compile(r"  \([^\r\n]*\)$")
_BASE_RE = re.compile(r"([\w-]+)=\{prompt:base\}")
_CEILING = "## Operational Ceiling Notice"
# The lines that the build writes in place of the slot `environment`, for the whole session. The prompt gets those of its task.
_ENVIRONMENT_RE = re.compile(r"(Environment|Interpreter|Tools): {2,}\S")


class WrongOption(ValueError):
    """An option holds a value that no call can have."""


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(1, f"{self.prog}: error: {message}\n")


# ---------------------------------------------------------------- the text

def prompt_text(call, skeleton):
    """The prompt, and each slot without a value with its reason."""
    values, empty, out = {}, {}, []

    def value(name):
        if name not in values:
            values[name] = ""
            try:
                if name not in SLOTS:
                    raise EmptySlot("no field gives a value for this name. The skeleton of the Orchestration is not the one of this plugin")
                text = SLOTS[name](call)
                if reason := closed(call, name, text):
                    raise EmptySlot(reason)
                values[name] = text
            except (EmptySlot, LostPart) as exc:
                empty[name] = str(exc)
        return values[name]

    if is_blind(call):
        value("blind")  # an entry that nobody can resolve stops the prompt, also when the skeleton has no such slot
    if call.job.typed.get("runs_in"):
        texts = [value("environment"), value("approval")]  # a person runs this task, so the text opens the sheet of that person
        return "\n\n".join(filter(None, texts)) + "\n", list(empty.items())
    has_approval, section = any("{prompt:approval}" in line for line in skeleton), ""
    for line in skeleton:
        if line.startswith("Resume clause ("):
            break
        if line.startswith("## ") and not has_approval:
            has_approval = True
            out += [value("approval"), ""]
        section = line if line.startswith("## ") else section
        if section.startswith(_CEILING) and (not value("ceiling") or line.startswith("Filler line")):
            continue
        if built := _ENVIRONMENT_RE.match(line):
            if built[1] != "Environment":
                continue
            line = "{prompt:environment}"
        names = _SLOT_RE.findall(line)
        filled = [value(name) for name in names]
        if not all(filled):
            continue
        if names and not line.startswith("Scratch prefix:"):
            line = _NOTE_RE.sub("", line)
        out.append(_SLOT_RE.sub(lambda match: values[match[1]], line))
        if line.startswith("Dispatched with:") and call.dispatch:
            out.append(f"Dispatch:         {call.dispatch}")
    kept = [line for k, line in enumerate(out) if line.strip() or (k and out[k - 1].strip())]
    return "\n".join(kept).strip("\n") + "\n", list(empty.items())


def lost_constraints(skeleton):
    """The lines of each numbered constraint of the template that a skeleton lacks, with the heading when it has no constraints at all."""
    whole = _with_constraints(skeleton, skeleton_fence(_ORCHESTRATION_TEMPLATE.read_text(encoding="utf-8-sig")) or [])
    start = next((k for k, line in enumerate(skeleton) if whole[k] != line), len(skeleton))
    return whole[start:start + len(whole) - len(skeleton)]


# ---------------------------------------------------------------- the call

def _with_ids(text, job):
    """The other tasks of the message, each one once. The name of a Meta plan can stand with or without its word."""
    names = [name.strip() for name in text.split(",") if name.strip()]
    if not names:
        raise EmptySlot("--with holds no id. Name the tasks that start in the same message, or `none`")
    if [name.lower() for name in names] == ["none"]:
        return []
    known, found = {name.replace("-META-", "-"): name for name in job.ids}, []
    for name in names:
        own = known.get(name.replace("-META-", "-"))
        if own is None:
            raise WrongOption(f"--with: {name} is no task of this session. Its tasks: {', '.join(job.ids)}, or the word none alone")
        if own == job.task_id:
            raise WrongOption(f"--with: {name} is the task of this prompt. Name the other tasks only")
        found.append(own)
    return list(dict.fromkeys(found))


def _dispatch(number, job):
    from scaffold_plan import _rows, is_int
    steps = len(_rows(job.typed, "steps"))
    last = len({stop["after_step"] for stop in _rows(job.typed, "stops") if is_int(stop.get("after_step")) and 1 <= stop["after_step"] < steps}) + 1
    if number is not None and not 1 <= number <= last:
        raise WrongOption(f"--dispatch: this task has {last} planned dispatch{'es' if last > 1 else ''}, got {number}")
    return number


def _call(args):
    """(the call that each slot reads, the lines of the skeleton)."""
    from scaffold_plan import _found_config
    task, root = Path(args.task), Path(os.path.abspath(args.project_root))
    if not task.is_absolute() and not task.is_file() and (root / task).is_file():
        task = root / task
    job = open_task(task, root)
    recovery, config = Path(os.path.abspath(args.recovery)), _found_config(root)
    own = job.folder / f"{job.task_id.rpartition('-')[0]}-Recovery.md"
    if recovery.resolve() != own.resolve():
        raise WrongOption(f"--recovery: {recovery} is not the Recovery file of the session of {job.task_id}. Name {own}")
    call = SimpleNamespace(job=job, recovery=recovery, recovered=recovery.read_text(encoding="utf-8-sig"), config=config, dry_run=args.dry_run,
                           with_ids=_with_ids(args.with_ids or "", job), dispatch=_dispatch(args.dispatch, job), base_name="", lists=None, ask=getattr(args, "ask", None))
    if call.with_ids and is_blind(call):
        raise WrongOption(f"--with: {job.task_id} is blind to {', '.join(entry.text for entry in blind_rows(call))}, so it runs alone. Dispatch it with none")
    alone = not call.with_ids and not is_blind(call)
    call.lists = task_lists(job, recovery=recovery if alone else None, auto_run=in_auto_run(job, config))
    if args.lists:
        return call, []
    file = _orchestration(job.folder, job.task_id.rpartition("-")[0])
    if file is None:
        raise ValueError(f"{job.folder}: no Orchestration of this session stands here")
    skeleton = skeleton_fence(file.read_text(encoding="utf-8-sig"))
    if skeleton is None:
        raise ValueError(f"{file}: this Orchestration holds no `## Spawn-Prompt Skeleton`, so no runner gets a prompt from it")
    if not any(line.startswith("## ") or "{prompt:approval}" in line for line in skeleton):
        raise ValueError(f"{file}: the `## Spawn-Prompt Skeleton` of this Orchestration holds no section, so a prompt from it has no place for an approval")
    call.base_name = next((match[1] for line in skeleton if (match := _BASE_RE.search(line))), "BASE")
    return call, skeleton


def _parser():
    parser = _Parser(prog="spawn_prompt.py", description="Print the whole spawn prompt of a task from its fields copy.")
    parser.add_argument("--task", required=True, help="the task file")
    parser.add_argument("--project-root", required=True, help="the root of the project")
    parser.add_argument("--recovery", required=True, help="the Recovery file of the session")
    parser.add_argument("--with", dest="with_ids", metavar="IDS", help="the ids of the tasks that start in the same message, or none. A prompt needs it")
    parser.add_argument("--dispatch", type=int, metavar="K", help="the number of a planned dispatch")
    parser.add_argument("--out", type=Path, help="write the prompt to this file")
    parser.add_argument("--dry-run", action="store_true", help="only say which slot has no source")
    parser.add_argument("--lists", action="store_true", help="print what the runner may write and read as JSON")
    return parser


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")
    try:
        args = _parser().parse_args(argv)
    except SystemExit as stop:
        if not stop.code:
            raise
        return stop.code
    try:
        call, skeleton = _call(args)
        if not args.lists and not call.job.typed.get("runs_in") and (lost := lost_constraints(skeleton)):
            for number, name in canonical_items(["## HARD CONSTRAINTS", *lost]):
                print(f"MISSING {number}. {name}", file=sys.stderr)
            print(f"error: the `## Spawn-Prompt Skeleton` of {_orchestration(call.job.folder, call.job.task_id.rpartition('-')[0])} lacks these constraints of the template. "
                  "Put the next lines behind its last constraint, and take out an older line with the same number:", *lost, sep="\n", file=sys.stderr)
            return 1
        text, empty = (json.dumps(call.lists, ensure_ascii=False) + "\n", []) if args.lists else prompt_text(call, skeleton)
        if empty:
            for name, reason in empty:
                print(f"EMPTY {name}: {reason}", file=sys.stderr)
            return 1
        if args.dry_run and not args.lists:
            text = f"dry run: each slot of {call.job.task_id} has a source\n"
        elif args.out:
            write_text_atomic(args.out, text)
            return 0
    except EmptySlot as exc:
        print(f"EMPTY recovery: {exc}", file=sys.stderr)
        return 1
    except LostPart as exc:
        print(f"EMPTY read_list: {exc}", file=sys.stderr)
        return 1
    except TwoLists as exc:
        print(f"EMPTY write_list: {exc}", file=sys.stderr)
        return 1
    except WrongOption as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except _BROKEN as exc:
        print(f"error: {args.task}: a field of this task has a value of a wrong type: {type(exc).__name__}: {exc}. Build the plan again", file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
