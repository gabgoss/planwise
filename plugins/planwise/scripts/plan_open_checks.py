"""The checks of `plan_checks.py` on what another open plan writes, and on an estimate whose sums do not add up. Both are errors.

* plan-overlap: this plan and an open plan of the plans index write one path, or one of them writes what the other one reads. An open plan is a row
  whose status is neither COMPLETE nor CLOSED. An entry of `dependencies` that names the other plan settles it, in this plan or in the other one. The
  targets of a session with a fields copy are its typed outputs and reads, by `write_targets` of `typed_targets.py`. A session without one gives only the
  paths of its Output lines. A bare name there is a file at the project root when it stands there or when this plan names the same file at the root. It
  is a report of the session when it holds the id of a session, when its name ends in a word such as `Findings`, or beside a folder that says where it
  goes. A finished task of either plan is left out: its row in the Recovery file or the status of its session says COMPLETE. A task that runs counts.
  The message holds an entry to paste.
* estimate-sums: each MISMATCH and each UNREAD line of `reconcile` of `estimate_reconcile.py`, for both versions, and a plan in which it reads no session.
  One line is left out: a task file of version 1 whose Required Context has no row or no column for the size of the file itself. Such a file
  states no figure, so no sum is wrong.

`plan.notes` receives the plans that `plan-overlap` compared with the number of their unfinished tasks, each row of the index that it could not read, and the number of sessions that
`estimate-sums` read.

What it cannot see: a plan that no row of the index names, what a task of version 1 reads, a file that a text names only in words, a part of a file that only
one of two plans changes when one of them has version 1, and a drift below the limit of `reconcile`.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import json
import os
import re
import shlex
from collections import namedtuple
from pathlib import Path

from constants import CLOSED_STATUSES
from lint_verification_gates import SEVERITY_ERROR
from plan_texts import SAMPLE_FOLDER, TEXT_MOMENTS, sample

# What one task shares with others. `writes` and `reads` hold the targets of `typed_targets.py`.
Task = namedtuple("Task", "id writes reads where session row")
# An open plan of the index. `master` is the path of its Master Plan from the project root.
Other = namedtuple("Other", "abbrev names folder master")

SESSION_RE = re.compile(r"(?:^|/)Sprint-(\d+)-[^/]*/Session-(\d+)-[^/]*(?:/|$)")
TASK_FILE_RE = re.compile(r"(.+-S\d+-\d+-(\d+))-[^/]+\.md")
TASK_ID_RE = re.compile(r"-S(\d+)-(\d+)-(\d+)(?!\d)")
UNKNOWN_RE = re.compile(r"[{}*?<>$]")
LINE_RE = re.compile(r"(MISMATCH|UNREAD) (\S+) (.+?\.md)(?::(\d+))? (\S[^\r\n]*)")
# A bare name that a session gives its own report, such as `ABC-S01-01-Findings.md` or `Report.md`.
REPORT_RE = re.compile(r".*(?<![A-Za-z0-9])S\d+-\d+(?!\d).*|(?:.*[-_ .])?(?:findings?|reports?|summary|analysis|results?|review|audit|census|evidence|notes)\.\w+", re.IGNORECASE)
# The reasons of `reconcile` for a task file that states no size of its own.
NO_SELF_ROW = ("no Required Context row names this task file", "no File or KiB column in the Required Context table")


def _count(number, word):
    return f"{number} {word}{'' if number == 1 else 's'}"


# ---- plan-overlap

def _finished(folder, notes):
    """A test for the number of a task: the Recovery file of its session folder says that the task or the whole session ended."""
    from plan_drift_checks import session_status
    from plan_fields import _hashable
    from scaffold_plan import _recovery_statuses
    try:
        rows = _recovery_statuses(folder)
        ended = any(session_status(path.read_text(encoding="utf-8", errors="replace")) in CLOSED_STATUSES for path in sorted(folder.glob("*-Recovery.md"))[:1])
    except OSError as exc:
        notes.append(f"plan-overlap counts each task of {folder.name} as unfinished, because its Recovery file cannot be read: {type(exc).__name__}: {exc}")
        return lambda number: False
    return lambda number: ended or rows.get(_hashable(number)) in CLOSED_STATUSES


def _typed_task(folder, up, name, where="", session=""):
    """The typed targets of a task in a session folder. The task file need not exist, because its name says which task it is."""
    import scaffold_plan as sp
    from plan_edges import paths_of
    from render_rows import is_outputs_path
    from typed_targets import Entry, Take, write_targets
    writes = write_targets("", task_file=folder / f"{name}-Task.md") or set()
    texts = [read["path"] for step in sp._rows(up["task"], "steps") for read in sp._rows(step, "reads") if sp._is_text(read.get("path"))]
    texts += [path for criterion in sp._rows(up["task"], "criteria") for check in sp._rows(criterion, "checks")
              if sp._is_texts(check.get("reads")) for path in check["reads"] if path.strip() != "none"]
    reads = set()
    for text in texts:
        for path in paths_of(text, up):
            if not is_outputs_path(os.path.normpath(path).replace("\\", "/")) and not UNKNOWN_RE.search(path):  # the reports of a session are its own
                reads.add(Entry(sp._file_key(path, up) + ("/" if path.endswith(("/", "\\")) else "")))
    return Task(name, {target for target in writes if not isinstance(target, Take)}, reads, where, session, up["task"])


def _at_root(text, names):
    """The names of `names`, files of this plan at the project root, that the Output line of an old task gives as files at the root."""
    from typed_targets import (
        _CODE_SPAN_RE,
        _output_value,
        declares_no_output,
        normalise_path,
        write_targets,
    )
    if not names or declares_no_output(text):
        return set()
    placed = write_targets(text, keep_locators=True) or set()
    if any(path.endswith("Outputs/") for path in placed) or placed != (write_targets(text) or set()):
        return set()  # a folder in the line says where its bare names go
    values = _output_value(text) or []
    told = [span.split()[0] for value in values for span in _CODE_SPAN_RE.findall(value) if span.strip()]
    told += [part.strip(" .*") for value in values for part in re.split(r"[,;]|\band\b", _CODE_SPAN_RE.sub(" ", value))]
    return {name for name in map(normalise_path, told) if name in names and not REPORT_RE.fullmatch(name)}


def _old_task(root, folder, name, text, names=frozenset()):
    """The targets of a task file of version 1. A path that stands below the project root is known from there, and another one may lack its front."""
    from typed_targets import Entry, write_targets
    writes = {Entry(path) for path in _at_root(text, names)}
    for path in write_targets(text) or ():
        if UNKNOWN_RE.search(path) or path.rstrip("/").rpartition("/")[2] == "Outputs":
            continue
        if path.startswith("Outputs/") or ("/" not in path and not (root / path).exists()):
            continue  # a report of the session, or a new file at the root that this plan does not name
        full = Path(os.path.normpath(root / os.path.expanduser(path)))
        if full.exists() or "/" not in path:
            path = full.relative_to(root).as_posix() + "/" * path.endswith("/") if full.is_relative_to(root) else full.as_posix()
            writes.add(Entry(path))
        else:
            writes.add(path)
    return Task(name, writes, set(), "", "", {})


def _tasks_of(root, folder, notes, names):
    """(the unfinished tasks of a plan folder, the values of its `dependencies[].plan`). `names` holds the files at the project root that this plan writes or reads."""
    import scaffold_plan as sp
    from plan_fields import copies_of, read_copy, version_of
    tasks, named = [], []
    for place in sorted(folder.glob("Sprint-*/Session-*")):
        if not place.is_dir() or not SESSION_RE.search(place.relative_to(folder).as_posix()):
            continue
        finished = _finished(place, notes)
        try:
            copy = read_copy(place) if copies_of(place) else None
            if copy and version_of(copy["plan"], copy["session"]) == 2:
                named += [row["plan"] for row in sp._rows(copy["plan"], "dependencies") if sp._is_text(row.get("plan"))]
                up = {**copy, "config": None, "site": sp.Site(root, None, [])}
                found = [_typed_task(place, {**up, "task": task}, sp._numbered_id(up, task)) for task in sp._rows(copy["session"], "tasks") if not finished(task.get("number"))]
                tasks += found
                continue
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            notes.append(f"plan-overlap read the Output lines of {place.relative_to(root).as_posix() if place.is_relative_to(root) else place}, because its fields copy "
                         f"cannot be used: {type(exc).__name__}: {exc}")
        for file in sorted(place.glob("*.md")):
            if (form := TASK_FILE_RE.fullmatch(file.name)) and not finished(int(form[2])):
                try:
                    tasks.append(_old_task(root, place, form[1], file.read_text(encoding="utf-8-sig"), names))
                except (OSError, UnicodeDecodeError) as exc:
                    notes.append(f"plan-overlap left out {file.name}, which cannot be read: {exc}")
    return tasks, named


def _open_plans(plan):
    """(the open plans of the index less this one, the names of this one). `plan.notes` says why there is no other plan."""
    from parse_plans import master_plan_path_for, parse_index_table
    config = plan.config or {}
    plans, index = config.get("_plans_dir"), config.get("_plans_index")
    mine = {" ".join(str(plan.spec.get("plan_name") or "").split()).casefold(), plan.tree.folder.name.casefold() if plan.tree.folder else ""} - {""}
    if not plans or not index:
        plan.notes.append("plan-overlap compared the plan with no other one, because the project has no config that names its plans folder")
        return [], mine
    try:
        table = parse_index_table(Path(index).read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError) as exc:
        plan.notes.append(f"plan-overlap compared the plan with no other one, because the plans index {index} cannot be read: {type(exc).__name__}")
        return [], mine
    if table.unparsed:
        lines = ", ".join(str(row.line_number) for row in table.unparsed)
        plan.notes.append(f"plan-overlap could not read these lines of the plans index: {lines}")
    own, found = str(plan.spec.get("abbrev")).casefold(), {}
    for row in table.rows:
        folder = Path(os.path.normpath(Path(plans) / row.path))
        parts = [part for part in row.path.split("/") if part]
        names = {"/".join(parts).casefold(), *(part.casefold() for part in parts[:1]), " ".join(row.name.split()).casefold()} - {""}
        if row.abbrev.casefold() == own or folder == plan.tree.folder:
            mine |= names
            continue
        if row.status_token in CLOSED_STATUSES:
            continue
        if not folder.is_dir():
            plan.notes.append(f"plan-overlap left out {row.abbrev}, because its folder {row.path} does not exist")
            continue
        master = Path(os.path.normpath(master_plan_path_for(Path(plans), row.path, row.abbrev)))
        master = master.relative_to(plan.root) if master.is_relative_to(plan.root) else master
        found.setdefault(folder, Other(row.abbrev, names, folder, master.as_posix()))
    return list(found.values()), mine


def _names(text, abbrev, names=frozenset()):
    """A value of `dependencies[].plan` names a plan: by its abbreviation, or by its name or folder as a whole."""
    whole = " ".join(text.replace("\\", "/").split()).strip("`/").casefold()
    # In another case the abbreviation can be a common word, such as `run` or `core`, so only the whole text counts then.
    return whole == abbrev.casefold() or bool(re.search(rf"(?<![\w-]){re.escape(abbrev)}(?!\w|-(?!S\d|META\b))", text)) or any(whole == name or whole.endswith(f"/{name}") for name in names)


def entry_for(other, path, task):
    """The entry of `dependencies` that settles a hit: the other plan is complete before this one starts."""
    # `.* COMPLETE` without a word boundary: Git Bash finds no `\b` behind an emoji.
    return json.dumps({"plan": other.abbrev, "artifact": path, "needs": f"{path} as {task} leaves it, with the plan {other.abbrev} complete",
                       "command": f"grep -cE '^[*][*]Status:[*][*].* COMPLETE' {shlex.quote(other.master)}", "expect": ["= 1"]}, ensure_ascii=False)


def _shown(target):
    return target if isinstance(target, str) else str(target)


def _field_of(task, path):
    """The path of the typed field that holds a path of the task."""
    import scaffold_plan as sp
    from typed_targets import normalise_path
    bare = path.rstrip("/")
    rows = [(f"outputs[{k}].path", out.get("path")) for k, out in enumerate(sp._rows(task.row, "outputs"))]
    rows += [(f"steps[{n}].reads[{k}].path", read.get("path")) for n, step in enumerate(sp._rows(task.row, "steps")) for k, read in enumerate(sp._rows(step, "reads"))]
    spot = next((spot for spot, value in rows if sp._is_text(value) and normalise_path(value).rstrip("/") == bare), "")
    return f"{task.where}.{spot}" if spot else task.where


def _plan_overlap(plan):
    import scaffold_plan as sp
    from typed_targets import shared_writes
    others, own_names = _open_plans(plan)
    if not others:
        return
    folders = {session.id: plan.disk.folder / session.folder for session in plan.sessions}
    # A plan in memory holds fresh Recovery files, so the state of its tasks comes from the plan folder on the disk.
    there = {} if plan.tree.folder else {plan.session_of(up): up["folder"] for _where, up, _task in plan.tasks if up.get("folder")}
    finished = {name: _finished(there.get(name, folder), plan.notes) for name, folder in folders.items()}
    own = [_typed_task(folders[plan.session_of(up)], {**up, "site": sp.Site(plan.root, None, [])}, plan.task_id(up), where.rsplit(".", 1)[-1], plan.session_of(up))
           for where, up, task in plan.tasks if not finished[plan.session_of(up)](task.get("number"))]
    settled = [row["plan"] for row in sp._rows(plan.spec, "dependencies") if sp._is_text(row.get("plan"))]
    mine = str(plan.spec.get("abbrev"))
    names = {target.path for task in own for target in (*task.writes, *task.reads) if "/" not in getattr(target, "path", "/")}
    compared = []
    for other in others:
        theirs, named = _tasks_of(plan.root, other.folder, plan.notes, names)
        compared.append(f"{other.abbrev} ({_count(len(theirs), 'task')})")
        if any(_names(text, other.abbrev, other.names) for text in settled) or any(_names(text, mine, own_names) for text in named):
            continue
        for task in own:
            hits = {}
            for one in theirs:
                for told, first, second in (("both plans write it", task.writes, one.writes), ("this plan writes it and the other one reads it", task.writes, one.reads),
                                            ("this plan reads it and the other one writes it", task.reads, one.writes)):
                    # A path of an old task can lack its front, so `farm/Makefile` would meet each `Makefile`. A file at the root meets only another one there.
                    top = {target for target in first if "/" not in getattr(target, "path", "/")}
                    for target in {*shared_writes(first - top, second), *shared_writes(top, {target for target in second if not isinstance(target, str)})}:
                        hits.setdefault(_shown(target), []).append((told, one.id))
            for path, rows in sorted(hits.items()):
                told = "; ".join(f"{word} ({', '.join(dict.fromkeys(name for kind, name in rows if kind == word))})" for word in dict.fromkeys(kind for kind, _name in rows))
                bare = path.split(" (section: ")[0]
                yield plan.finding(f"{task.id} and the open plan {other.abbrev} share {path}: {told}. Add this entry to `dependencies` of the plan when {other.abbrev} has to end first, "
                                   f"or take the path out of one of the plans: {entry_for(other, bare, rows[0][1])}", command=path, field=_field_of(task, bare), session=task.session,
                                   **plan.place(task.session, bare))
    plan.notes.append(f"plan-overlap compared the plan with {_count(len(compared), 'open plan')} of the index: {', '.join(compared)}")


# ---- estimate-sums

def _cell(line):
    """The first cell of a table row that names something, else the label of the line."""
    from markdown_parser import split_row_cells
    cells = split_row_cells(line) if line.lstrip().startswith("|") else [line.split(":")[0]]
    return next((cell.strip(" `*") for cell in cells if re.search(r"[^\W\d_]", cell)), "")


def _begun(plan, line):
    """A task that this row of a write set names has begun, so the size of its file on the disk is no plan any more."""
    from plan_checks import SESSION_FILE_RE
    from plan_fields import _hashable
    from scaffold_plan import _recovery_statuses
    folders = plan._once("session folders", lambda: {(int(at[2]), int(at[3])): plan.disk.folder / at[1] for name in plan.tree.names if (at := SESSION_FILE_RE.fullmatch(name))})
    for sprint, session, number in TASK_ID_RE.findall(line):
        folder = folders.get((int(sprint), int(session)))
        if folder and (_finished(folder, plan.notes)(int(number)) or _recovery_statuses(folder).get(_hashable(int(number)), "PENDING") != "PENDING"):
            return True
    return False


def _estimate_sums(plan):
    from estimate_reconcile import PlanReadError, reconcile
    try:
        report = reconcile(plan.disk.folder, plan.root)
    except PlanReadError as exc:
        yield plan.finding(f"the sums of the estimates cannot be checked: {exc}")
        return
    skipped = begun = 0
    if not report.sessions:
        yield plan.finding("no session of the plan has a `*-Orchestration.md`, so nobody compared a sum of its estimates. Build the plan again, or name the folder that "
                           "holds the `Sprint-NN-*` folders")
    for line in (*report.mismatches, *report.unread):
        form = LINE_RE.fullmatch(line)
        if not form:
            yield plan.finding(line)
            continue
        kind, level, name, number, told = form.groups()
        place = SESSION_RE.search(name)
        session = "S{:02d}-{:02d}".format(*map(int, place.groups())) if place else ""
        if kind == "UNREAD" and level == "task-self" and told in NO_SELF_ROW and session in plan.old:
            skipped += 1
            continue
        number = int(number or 1)
        lines = plan.tree.text(name).split("\n") if name in plan.tree.names else []
        cell = _cell(lines[number - 1]) if 0 < number <= len(lines) else ""
        if level.startswith("writeset") and 0 < number <= len(lines) and _begun(plan, lines[number - 1]):
            begun += 1
            continue
        if kind == "MISMATCH":
            declared, expected = re.match(r"declared (.+?) expected (.+?) \(", told).groups()
            message = f"{level}: the cell {cell} says {declared}, and the rows give {expected}" if level != "task-self" else (
                f"{level}: the row of the file itself says {declared}, and the file has {expected}")
        else:
            message = f"{level}: {told}, so nobody can add it up. Write a figure such as `~12K` there"
        yield plan.finding(f"{message}. To compute the figures again, build the plan again. For a plan that no build wrote, run `token_saver.py --scan --write-estimates`",
                           file=plan.tree.shown(name), line=number, field=f"{level} {cell}".strip(), session=session)
    left = f". {_count(skipped, 'task file')} of version 1 without a row for its own size left out" if skipped else ""
    left += f". {_count(begun, 'figure')} of the write set left out, because the task that writes the file has begun" if begun else ""
    plan.notes.append(f"estimate-sums read {_count(report.sessions, 'session')}{left}")


# ---- the samples

_FILES = {
    "planwise/config.yaml": "project:\n  name: \"Farm\"\n  plans_dir: Plans\n",
    "planwise/Plans/00-Index-Plans.md": "# Plans\n\n| Abbrev | Name | Status | Created | Last Updated | Path |\n|---|---|---|---|---|---|\n| BRN | Barn | IN_PROGRESS | 2020-01-01 | 2020-01-01 | Barn/ |\n",
    f"planwise/Plans/Barn/{SAMPLE_FOLDER}/BRN-S01-01-01-Sonnet-Beams.md": "# Task\n\n**Output:** `scripts/a.py`\n"}
_EDITS = {"outputs": [{"path": "scripts/a.py", "action": "edit", "adds_bytes": 40}]}


def _priced(total):
    """A plan of version 1 with one session of two tasks. `total` is the figure of its total line."""
    def task(number, price):
        name = f"ABC-S01-01-0{number}-Sonnet-One.md"
        return {f"{SAMPLE_FOLDER}/{name}": (f"# Task: One\n\n**Task ID:** ABC-S01-01-0{number}\n**Estimated Tokens:** ~{price}K\n\n## Required Context\n\n| File | KiB | ~Tokens | Role |\n|---|---|---|---|\n"
                                            f"| `docs/rows.md` | 9.0 | ~{price - 20}K | READ |\n\n**Context subtotal:** ~{price - 20}K (reads) + ~20K (work) = **~{price}K total**\n")}

    rows = "| # | Task | Est. Tokens |\n|---|---|---|\n| 1 | One | ~100K |\n| 2 | One | ~140K |\n"
    return {"tree": {
        **task(1, 100), **task(2, 140),
        f"{SAMPLE_FOLDER}/ABC-S01-01-Orchestration.md": f"# Session\n\n## Session Task List\n\n{rows}\n**Total Estimated:** ~{total}K\n",
        f"{SAMPLE_FOLDER.partition('/')[0]}/ABC-S01-Sprint-Plan.md": (f"# Sprint\n\n**Estimated Tokens:** ~{total}K\n\n## Sessions\n\n| # | Session | Est. Tokens |\n|---|---|---|\n| 1 | ABC-S01-01 | ~{total}K |\n\n"
                                                 f"## Session Details\n\n### ABC-S01-01: One\n\n{rows}")}}


CHECKS = (
    {"id": "plan-overlap", "versions": (2,), "moments": TEXT_MOMENTS, "severity": SEVERITY_ERROR, "run": _plan_overlap,
     "bad": {**sample(_EDITS), "files": _FILES},
     "good": {**sample(_EDITS, dependencies=[{"plan": "BRN", "artifact": "scripts/a.py", "needs": "The roof is done.", "command": "test -f scripts/a.py", "expect": ["exit 0"]}]), "files": _FILES}},
    {"id": "estimate-sums", "versions": (1, 2), "moments": ("build", "review"), "severity": SEVERITY_ERROR, "run": _estimate_sums, "bad": _priced(210), "good": _priced(240)},
)
