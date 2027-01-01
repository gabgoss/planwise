"""The value of each slot of the spawn prompt, for `spawn_prompt.py`, and the reader of the values that a run writes into the Recovery file.

`SLOTS` maps each name of a `{prompt:<name>}` of the skeleton to a function. It takes a `call` and returns the text, or "" when the task needs no such line, so
that the line goes. It raises `EmptySlot` when the task needs a value that nobody gave. A `call` has `job` (of `open_task`), `lists` (of `task_lists`), `recovery` (the path),
`recovered` (the text), `with_ids`, `dispatch` (a number or None), `dry_run`, `base_name`, `config` and `ask` (a lookup of a program in place of `ask_shell`, or None).

| Slot | Source |
|---|---|
| `task_id`, `task_file`, `project_root`, `output_dir`, `next_task`, `dispatched_with` | the arguments of the script and the session of the copy |
| `plugin_root` | the key `plugin_root` of the config, else the folder of this script, with the source beside it |
| `recovery_file`, `recovery` | `--with`: a sequential dispatch has the file. A blind task has neither slot |
| `base` | the line of the base commit in the Recovery file, for a task that compares with it |
| `census` | the lines CENSUS and CONSUMES of the Recovery file for each fact that the task cites and each own claim with `on_drift`, else the value of the fact |
| `pinned_blocks` | each rule that binds the task and that its task file does not hold |
| `write_list`, `read_list` | `task_lists`. A blind task gets the read list of `spawn_clauses.py` |
| `out_of_scope` | `untouched`, and the outputs of the tasks that `--with` names |
| each other name | `CLAUSES` of `spawn_clauses.py` |

* `recovery_values(text)`: a `Value(name, row, value)` for each name of a CENSUS or CONSUMES line under Key Findings. `row` is the id of the task of a claim, such as `S01-01-01`, or "".
  `value` is `PENDING` until the run writes one. The last line of a name counts. With `every=True` the list holds each value that a line ever gave a name.
* `fact_value(call, name, fact)`, `claim_value(call, task, name)`: the one reading of a value that moves, for the slot `census` and for an approval.
  A recorded value comes in front of a typed one. `task_call(call, task)` is the call for another task of the session.
* `blind_rows(call)`: the entries that a task must not see, from `blind_to`, the header of the task file and the BLIND lines of the Recovery file. `withheld_names(call)` is
  `{name of a fact or a claim: entry}` for them, with each fact that a withheld task makes.
* `base_values(text, name, root=None, names=())`: `{repository: commit or PENDING}` of the base lines with this name. A note behind a commit names a repository when it stands in `names`
  or when its folder below `root` holds one. Each other note, such as a date or a branch, belongs to the repository of the plan.

What it cannot see: a value that a later line of the Recovery file takes back in words, and the base commit that a script reads by itself.
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from dispatch_preflight import (
    _TASK_NUMBER_RE,
    _census_names,
    _recovery_declarations,
    _task_steps,
    blind_entries,
    header_field,
    recorded_value,
    section_lines,
)
from spawn_lists import outputs_of, read_text, write_text

PENDING = "pending"
Value = namedtuple("Value", "name row value")
# The reader of the preflight knows a name without a space. A claim can stand here with its task in front.
_VALUE_RE = re.compile(r"\s*(?:(?:[-*+]|\d+\.)\s+)?(?:\*\*)?`?(?:CENSUS|CONSUMES)\s+`?\{?(?:(S\d+-\d+-\d+)\s+)?([^\s=`{}]+)\}?`?\s*=([^\r\n]*)")
_ROW_RE = re.compile(r"\brow `?(S\d+-\d+-\d+) ")
_WAITS_RE = re.compile(r"\bpending\)\s*$")
_PINNED_RE = re.compile(r"\s*\(pinned\s+([^;()]+)")
_OWN_REPOSITORY = "the repository of this plan"
_COMMIT_RE = re.compile(r"\b[0-9a-f]{7,64}\b")

SEQUENTIAL = """## SEQUENTIAL DISPATCH — Recovery Handling
Read the Recovery file that the header names. Update it after each major Execution Step, not once at the end:
your own task row, a Change Log row, your Key Findings and the Files Modified entries of this task.
Write no row of another task and no coordination flag. Return a flag in your status block."""
PARALLEL = """## PARALLEL DISPATCH — Recovery Handling
Do NOT read, edit, or write the Recovery file during this task.
Return your completion as the structured status block defined in the prompt's Status Block section, in your FINAL message.
The orchestrator reconciles Recovery centrally after all parallel runners return."""


class EmptySlot(ValueError):
    """A slot that the task needs has no value. The text says what is absent."""


# ---------------------------------------------------------------- the Recovery file

def recovery_values(text, every=False):
    """The values of the CENSUS and CONSUMES lines. The module docstring describes them."""
    found = {}
    for line in section_lines(text, "Key Findings", level=2) or []:
        if not (match := _VALUE_RE.match(line)):
            continue
        row = match[1] or (noted[1] if (noted := _ROW_RE.search(match[3])) else "")
        value = recorded_value(match[3])
        if not value and (pinned := _PINNED_RE.match(match[3])):
            value = pinned[1].strip()
        if value or _WAITS_RE.search(match[3]):
            found[(match[2], row, value) if every else (match[2], row)] = Value(match[2], row, value or PENDING)
    return list(found.values())


def base_values(text, name, root=None, names=()):
    """The base commit of each repository. A line without a repository names the one of the plan."""
    found = {}
    for line in text.splitlines():
        match = re.match(rf"\s*(?:[-*+]\s+)?`?{re.escape(name)}`?\s*=([^\r\n]*)", line)
        if not match:
            continue
        given, _paren, note = match[1].partition("(")
        repository = re.split(r"[;)]", note)[0].replace("`", "").strip()
        commit = _COMMIT_RE.search(given)
        if commit or _WAITS_RE.search(match[1]):
            is_repository = repository in names or (root is not None and (root / repository / ".git").exists())
            repository = repository if commit is None or is_repository else _OWN_REPOSITORY
            found[repository or _OWN_REPOSITORY] = commit[0] if commit else PENDING
    return found


def _written(value, call, what, comes=True):
    """A value of the Recovery file. In a dry run a value that the run brings counts. `comes` says whether a command or a task gives one."""
    if value is None and not comes:
        raise EmptySlot(f"nothing gives a value for {what}: no field, no command, no task and no line of the Recovery file")
    if value is None and not call.dry_run:
        raise EmptySlot(f"the Recovery file has no line for {what}. Write its value there first")
    value = value or PENDING
    if value == PENDING and not call.dry_run:
        raise EmptySlot(f"the Recovery file still says `pending` for {what}. Run its command and write the value first")
    return value


# ---------------------------------------------------------------- the header

def blind_rows(call):
    """The entries that the task must not see. The module docstring names their sources."""
    from plan_fields import _plain
    from render_rows import printed_ids
    job, session = call.job, call.job.task_id.rpartition("-")[0]
    cells = [printed_ids(_plain(str(job.typed.get("blind_to") or ""), job.up), job.env.typed_plan), header_field(job.file.read_text(encoding="utf-8-sig"), "Blind To")[0],
             *_recovery_declarations(call.recovered, _TASK_NUMBER_RE.match(job.task_id))[0]]
    steps = _task_steps(job.folder, session)
    return list(dict.fromkeys(entry for cell in cells for entry in blind_entries(cell, session, steps)))


def is_blind(call):
    """The task must not see a task or a value."""
    return bool(blind_rows(call))


def _maker(fact):
    """The id of the task that makes a fact, without the word of a Meta plan, or "". A step or another word can stand behind it."""
    from scaffold_plan import TASK_ID_RE
    match = TASK_ID_RE.match(str(fact.get("made_by") or "").strip())
    return match[0].replace("-META-", "-") if match else ""


def withheld_names(call):
    """{the name of a fact or a claim: the entry that withholds it}. A withheld task withholds each fact that it makes."""
    from scaffold_plan import _rows
    found = {}
    for entry in blind_rows(call):
        if entry.kind == "named":
            found[entry.name] = entry.text
        for fact in _rows(call.job.env.typed_plan, "facts") if entry.kind == "task" else ():
            maker = _TASK_NUMBER_RE.match(_maker(fact))
            if maker and (int(maker[4]), maker[5].lower()) == entry.step and maker[0].rpartition("-")[0] == call.job.task_id.replace("-META-", "-").rpartition("-")[0]:
                found.setdefault(str(fact.get("id")), f"task {entry.text}")
    return found


def _sequential(call):
    return not call.with_ids and not is_blind(call)


def _plugin_root(call):
    from config_loader import find_config_upward
    named = call.config.get("plugin_root") if isinstance(call.config, dict) else None
    named = os.path.expanduser(named.strip()) if isinstance(named, str) else ""
    if named and Path(named).is_dir():
        if is_blind(call):
            return Path(named).as_posix()  # the blind check takes the path alone
        root = call.job.root.resolve()
        shown = Path(find_config_upward(root, stop_at=root)).relative_to(root).as_posix()
        return f"{Path(named).as_posix()}  (from {shown})"
    if is_blind(call):  # the blind check compares the line with the config
        raise EmptySlot("the key `plugin_root` of the config names no folder that exists. Correct it")
    return f"{Path(__file__).resolve().parent.parent.as_posix()}  (the folder of this script, because the config names no folder that exists)"


def _next_task(call):
    ids = list(call.job.ids)
    if is_blind(call):
        return str(int(call.job.task_id.rpartition("-")[2]) + 1)  # the number alone, because the blind check compares it
    behind = ids[ids.index(call.job.task_id) + 1:]
    return behind[0] if behind else "of a later session"


def _base(call):
    from plan_moving_rules import BASE_RE
    from render_checks import _base_of
    from render_prompt import _commands
    from scaffold_plan import _is_text, _rows
    text = call.job.file.read_text(encoding="utf-8-sig")
    needed = {_base_of(row["command"], call.job.up, row) for row in _commands(call.job.typed) if _is_text(row.get("command")) and BASE_RE.search(row["command"])}
    if not needed and not BASE_RE.search(text) and f"{{census:{call.base_name}}}" not in text:
        return ""
    known, shown = base_values(call.recovered, call.base_name, call.job.root, {*needed, *(str(row.get("path")) for row in _rows(call.job.up.get("config"), "repos"))}), []
    for name in sorted(needed or {"the session"}, key=lambda name: name != "the session"):
        own = name == "the session"
        value = _written(known.get(_OWN_REPOSITORY if own else name), call, f"{call.base_name}{'' if own else f' of {name}'}")
        shown.append(value if own else f"{value} in `{name}`")
    return ", ".join(shown)


# ---------------------------------------------------------------- the values that the task cites

def _cited_facts(call):
    """Each fact that a field of the task cites, also through another fact."""
    from scaffold_plan import _cited
    found, texts = {}, [json.dumps(call.job.typed, ensure_ascii=False)]
    while texts:
        for name in re.findall(r"(?<!\{)\{fact:\s*([^{}]+?)\s*\}", texts.pop()):
            row = _cited(f"fact:{name}", call.job.up, call.job.typed)
            if name not in found and row:
                found[name] = row
                texts.append(json.dumps(row, ensure_ascii=False))
    return found


def task_call(call, task):
    """The call of another task of the same session, as far as `_census` reads it."""
    job = call.job
    task_id, file = next(((name, file) for name, file in job.ids.items() if int(re.match(r"\d+", name.rpartition("-")[2])[0]) == task.get("number")), (job.task_id, job.file))
    return SimpleNamespace(**{**vars(call), "job": SimpleNamespace(**{**vars(job), "typed": task, "up": {**job.up, "task": task}, "task_id": task_id, "file": file})})


def fact_value(call, name, fact):
    """(the value of a fact or None, whether the Recovery file gives it). A typed value with `on_drift` is only the one of the scaffold."""
    from scaffold_plan import _has
    typed = fact.get("value")
    typed = None if typed in (None, "", []) or _has(fact, "on_drift") else ", ".join(map(str, typed)) if isinstance(typed, list) else str(typed)
    if typed is not None and not any(_has(fact, key) for key in ("made_by", "command")):
        return typed, False  # nothing moves it
    recorded = next((row.value for row in recovery_values(call.recovered) if row.name == name and not row.row), None)
    return (typed, False) if recorded is None else (recorded, True)


def claim_value(call, task, name):
    """(the recorded value of a claim of a task or None, whether a line without its task stands there and another task has a claim of this name)."""
    from scaffold_plan import _has, _is_text, _numbered_id, _rows
    place = re.sub(r"^.*?-(?=S\d)", "", _numbered_id({**call.job.up, "task": task}, task))
    rows = {row.row: row.value for row in recovery_values(call.recovered) if row.name == name}
    shared = any((claim["id"].strip() if _is_text(claim.get("id")) else f"K{k}") == name and (_has(claim, "on_drift") or claim.get("value") is None)
                 for other in _rows(call.job.env.typed_session, "tasks") if other is not task for k, claim in enumerate(_rows(other, "claims"), 1))
    return rows.get(place, None if shared else rows.get("")), shared and "" in rows


def _census(call):
    """`name=value` for each fact that moves and that the task cites, and for each own claim with `on_drift`. A step of the task makes its own facts."""
    from scaffold_plan import _has, _is_text, _numbered_id, _rows
    job, shown = call.job, []
    own, place = _numbered_id(job.up, job.typed), re.sub(r"^.*?-(?=S\d)", "", job.task_id)
    hidden = withheld_names(call)
    # A blind runner gets only the names that its task file shows.
    asked = set(_census_names(job.file.read_text(encoding="utf-8-sig"))) if is_blind(call) else None
    for name, fact in _cited_facts(call).items():
        if name in hidden or (asked is not None and name not in asked):
            continue
        if _has(fact, "outcomes") and not any(_has(fact, key) for key in ("made_by", "command", "value")):
            continue  # the task file shows the words of a closed list
        comes, known = any(_has(fact, key) for key in ("made_by", "command")), fact.get("value") not in (None, "", [])
        if (known and not comes and not _has(fact, "on_drift")) or _maker(fact) == own.replace("-META-", "-"):
            continue  # the task file shows a value that nothing moves
        value = fact_value(call, name, fact)[0]
        shown.append(f"{name}={' '.join(_written(value, call, f'the fact {name}', comes or known).split())}")
    for k, claim in enumerate(_rows(job.typed, "claims"), 1):
        if not _has(claim, "on_drift"):
            continue
        name = claim["id"].strip() if _is_text(claim.get("id")) else f"K{k}"
        if {name, f"{place} {name}"} & set(hidden) or (asked is not None and not {name, f"{place} {name}"} & asked):
            continue
        value, is_shared = claim_value(call, job.typed, name)
        about = f"the claim {place} {name}{f', and another task has a claim of this name, so its line needs the words `row {place} {name}`' if is_shared else ''}"
        shown.append(f"{name}={_written(value, call, about)}")
    return "; ".join(shown)


def _pinned_blocks(call):
    """The text of each rule that the task file does not hold, such as one that somebody added behind the build."""
    from render_rules import _body, _span, task_rules
    job, env = call.job, call.job.env
    held, shown = {line.strip() for line in job.file.read_text(encoding="utf-8-sig").splitlines()}, []
    for rule in task_rules(env.typed_plan, env.typed_sprint, env.typed_session, job.typed, job.root, env.config):
        name = f"{rule.path}{f' {rule.heading}' if rule.heading else ''}"
        lines = _body(job.root / Path(rule.path).expanduser())
        if lines is None or f"**Rule:** `{rule.path}`{f' {rule.heading}' if rule.heading else ''}" in held:
            continue
        shown.append(f"{name}: {chr(10).join(lines[slice(*_span(rule.heading, lines))] if rule.heading else lines)}")
    return "\n\n".join(shown)


def session_path(job):
    """The folder of the session from the project root with a closing slash."""
    return f"{job.folder.relative_to(job.root).as_posix() if job.folder.is_relative_to(job.root) else job.folder.as_posix()}/"


def _write_list(call):
    """The write list. The blind check compares it with the Output line, so a blind task gets a file of the session as that line spells it."""
    entries = call.lists["write"]
    return write_text([{**entry, "path": entry["path"].removeprefix(session_path(call.job))} for entry in entries] if is_blind(call) else entries)


def _out_of_scope(call):
    from plan_edges import paths_of
    from scaffold_plan import _file_key, _is_text, _rows
    kept = [f"`{_file_key(path, call.job.up)}{'/' if path.endswith(('/', chr(92))) else ''}`"
            for row in _rows(call.job.typed, "untouched") if _is_text(row.get("path")) for path in paths_of(row["path"], call.job.up)]
    theirs = [f"{write_text(entries)}, which {name} writes" for name in call.with_ids if (entries := outputs_of(call.job, call.job.ids[name]))]
    return "; ".join(filter(None, [", ".join(dict.fromkeys(kept)), *theirs])) or "every file that the write list does not name"


def _recovery(call):
    return "" if is_blind(call) else PARALLEL if call.with_ids else SEQUENTIAL


# ---------------------------------------------------------------- the slots

def _clause(name):
    """The function of `spawn_clauses.py` for a slot. A citation without a value leaves the slot empty."""
    def fill(call):
        from spawn_clauses import CLAUSES
        try:
            return CLAUSES[name](call)
        except (UnicodeError, EmptySlot):
            raise
        except ValueError as exc:
            raise EmptySlot(str(exc)) from exc
    return fill


SLOTS = {
    "task_id": lambda call: call.job.task_id,
    "task_file": lambda call: call.job.file.as_posix(),
    "plugin_root": _plugin_root,
    "project_root": lambda call: call.job.root.as_posix(),
    "output_dir": lambda call: (call.job.folder / "Outputs").as_posix(),
    "recovery_file": lambda call: call.recovery.as_posix() if _sequential(call) else "",
    "dispatched_with": lambda call: ", ".join(call.with_ids) or "none",
    "base": _base,
    "census": _census,
    "pinned_blocks": _pinned_blocks,
    "write_list": _write_list,
    "read_list": lambda call: _clause("read_list")(call) if is_blind(call) else read_text(call.lists["read"]),
    "out_of_scope": _out_of_scope,
    "next_task": _next_task,
    "recovery": _recovery,
    **{name: _clause(name) for name in ("environment", "first_dispatch", "long_runs", "ceiling", "write_by", "approval", "stop", "branches", "permitted", "blind")},
}
