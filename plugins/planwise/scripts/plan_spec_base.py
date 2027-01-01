"""What every rule on a build spec reads: the small forms, the conditions of the schema, and the files, steps and facts of a plan.

* `_is_text`, `_is_texts`, `_has`, `_rows`, `_located`: read one value or one list of a spec that may hold anything.
* `When` and the constants `_IF_...`: a condition under which a key is owed, with the words that an error prints. `SCHEMA_2` of `plan_schema_2.py` uses them.
* `path_kind`, `file_kinds`, `_home_outputs`, `_split_paths`: the written files of a task.
* `Site`, `Act`, `_plan_folder`, `_file_key`, `_state`, `_lost`, `_path_fault`: the place of a plan on the disk, and what each earlier task did to a file.
* `_citations`, `_cited`, `_fact_ids`, `_quoted`: what a text cites.

The module imports no other module of the spec lint, so each of them can read it.
"""

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import json
import os
import posixpath
import re
from collections import namedtuple
from pathlib import Path

from constants import PLAN_BUILD_DIRNAME
from parse_plans import (
    EXEC_DIR_PREFIX,
    META_DIR_PREFIX,
    normalize_status,
    parse_index_table,
)
from plan_names import _spec_strings, fit_name
from scaffold_render import is_int, is_number, is_outputs_path
from token_saver_scan import unresolved_reason

AGENTS = ("Opus", "Sonnet", "Haiku")
MODES = ("DIRECT", "DELEGATED")
NAME_RE = re.compile(r"^[A-Z][A-Za-z0-9]*$")
ABBREV_RE = re.compile(r"^[A-Z][A-Z0-9]{1,5}$")
# The names that make a folder a plan folder. `file_kind` matches any `-Master-Plan.md` ending.
PLAN_MASTER_RE = re.compile(r"^(?:Meta-)?[A-Z][A-Z0-9]{1,5}(?:-META)?-Master-Plan\.md$")


def _is_text(value):
    return isinstance(value, str) and bool(value.strip())


def _is_texts(value):
    return isinstance(value, list) and all(_is_text(v) for v in value)


# A condition that the spec decides: the words an error prints behind "owed when", and the test. The test
# gets the object and `up`, which maps each kind of object around it, and "config", to its value.
When = namedtuple("When", "text test")


def _has(obj, key):
    """True when a key holds a value. An empty list or object counts as absent."""
    return obj.get(key) not in (None, [], {})


def _rows(obj, key):
    """The objects of a list; a value of another type gives none, because `_keys` reports it."""
    value = obj.get(key)
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _place(row, rows):
    return next((k for k, other in enumerate(rows, 1) if other is row), 0)


def _is(key, *words):
    return When(f"`{key}` is {' or '.join(words)}", lambda o, up: o.get(key) in words)


def _is_not(key, *words):
    return When(f"`{key}` is not {' or '.join(words)}", lambda o, up: _has(o, key) and o[key] not in words)


def _costs_none(effect):
    """The expected cost of an effect is the word none."""
    return str(effect.get("cost_expected")).strip().lower() == "none" and effect.get("cost_expected") is not None


def _given(key):
    return When(f"`{key}` is given", lambda o, up: _has(o, key))


def _absent(key):
    return When(f"`{key}` is absent", lambda o, up: not _has(o, key))


def _both(*parts):
    return When(" and ".join(p.text for p in parts), lambda o, up: all(p.test(o, up) for p in parts))


TEXT_ENDINGS = {".md", ".txt", ".rst", ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml", ".toml", ".ini",
                ".cfg", ".xml", ".log"}
MEDIA_ENDINGS = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".pdf"}


def path_kind(path):
    """The type of a written path: folder, text, media or code. A file with an unknown ending or none is code."""
    ending = Path(path).suffix.lower()
    return ("folder" if path.endswith("/") else "text" if ending in TEXT_ENDINGS
            else "media" if ending in MEDIA_ENDINGS else "code")


def file_kinds(output):
    """The types that an output writes: the kind of its file, or for a folder the kind of each of its `endings`."""
    path, endings = output.get("path"), output.get("endings")
    if not _is_text(path):
        return set()
    if path_kind(path) != "folder":
        return {path_kind(path)}
    return {path_kind("file" if e == "none" else f"file{e}") for e in endings} if _is_texts(endings) else set()


def _plan_tasks(plan):
    return [t for sp in _rows(plan, "sprints") for se in _rows(sp, "sessions") for t in _rows(se, "tasks")]


def _twins(path, up):
    """The outputs of every other task that name this path. An `Outputs/` path is a file of its own session."""
    own = _is_text(path) and is_outputs_path(path)
    return [out for task in (_rows(up["session"], "tasks") if own else _plan_tasks(up["plan"])) if task is not up["task"]
            for out in _rows(task, "outputs") if out.get("path") == path]


def _outputs_named(names, task, up=None):
    """The outputs that these names of `home` mean: by the path, by the old path of a move or by a part of a split, or by its end."""
    def spelled(path):
        return posixpath.normpath(_plain_text(path, up or {}).replace("\\", "/"))
    outputs = [(out, {spelled(p) for p in (out["path"], out.get("moved_from"), *_split_paths(out)) if _is_text(p)})
               for out in _rows(task, "outputs") if _is_text(out.get("path"))]
    whole, wanted = set().union(*(own for _out, own in outputs)), [spelled(name) for name in names if _is_text(name)]
    return [out for out, own in outputs if any(
        name in own or (name not in whole and any(f"/{path}".endswith(f"/{name}") for path in own)) for name in wanted)]


def _home_outputs(change, task, up=None):
    """The outputs in which a change is made. A task with one output needs no `home`."""
    outputs = [out for out in _rows(task, "outputs") if isinstance(out.get("path"), str)]
    if len(outputs) == 1:
        return outputs
    return _outputs_named(change["home"] if isinstance(change.get("home"), list) else [], task, up)


def _is_code(out):
    return isinstance(out.get("path"), str) and path_kind(out["path"]) == "code"


def _owes_change(out):
    """An output that some change explains: an edited, deleted or moved one, or a new code file, unless a command writes it."""
    return not _has(out, "made_by") and (out.get("action") in ("edit", "delete", "move") or _is_code(out))


def _step_named(step, up):
    """A field names a step by its number or in the words "step <n>"."""
    task, n = up["task"], _place(step, _rows(up["task"], "steps"))
    typed = [row.get(key) for name, key in (("changes", "step"), ("effects", "step"), ("stops", "after_step"),
                                            ("takes", "freed_in")) for row in _rows(task, name)]
    return n in typed or any(re.search(rf"\bstep {n}\b", s) for s in _spec_strings(task, skip="text"))


def _criterion_refs(task):
    """The criterion and check ids, such as C2 or C2.1, that the fields of a task name."""
    outputs, changes = _rows(task, "outputs"), _rows(task, "changes")
    values = [[s.get("checks") for s in _rows(task, "steps")], [out.get("rows") for out in outputs],
              [row.get("criterion") for row in changes + [p for out in outputs for p in _rows(out, "holds")]],
              [case.get("test") for change in changes for case in _rows(change, "cases")]]
    return {ref for text in _spec_strings(values) for ref in re.findall(r"\bC\d+(?:\.\d+)?\b", text)}


def _criterion_id(criterion, task):
    return str(criterion["id"]) if _has(criterion, "id") else f"C{_place(criterion, _rows(task, 'criteria'))}"


def _check_named(check, up):
    criterion = up["criterion"]
    return f"{_criterion_id(criterion, up['task'])}.{_place(check, _rows(criterion, 'checks'))}" in _criterion_refs(up["task"])


def _check_steps(check, up):
    """{number: step} of the steps that run a check, by its own id or by the id of its criterion."""
    task, name = up["task"], _criterion_id(up["criterion"], up["task"])
    ids = {name, f"{check.get('id')}" if _has(check, "id") else f"{name}.{_place(check, _rows(up['criterion'], 'checks'))}"}
    return {k: step for k, step in enumerate(_rows(task, "steps"), 1) if ids & set(_spec_strings(step.get("checks")))}


def _once(check, up):
    """The check runs in a step whose effect is paid, live or run once."""
    return any(e.get("kind") in RUN_KINDS and is_int(e.get("step")) and e["step"] in _check_steps(check, up)
               for e in _rows(up["task"], "effects"))


def _repeated(check, up):
    """The result needs several runs, or a run of the step of the check has `times` above 1."""
    counts = [check.get("repeats")] + [run.get("times") for step in _check_steps(check, up).values() for run in _rows(step, "runs")]
    return any(is_int(n) and n > 1 for n in counts)


def _typed_count(obj, up):
    found = [re.match(r"\s*[<>]?=\s*(-?\d+(?:\.\d+)?)", s) for s in _spec_strings(obj.get("expect"))]
    return any(float(number[1]) != 0 for number in found if number)


def _cited(name, up, task):
    """The fact or the claim behind a citation such as `fact:rows` or `claim:K1`, or None."""
    kind, _colon, key = name.partition(":")
    rows = _rows(up.get("plan") or {}, "facts") if kind == "fact" else _rows(task, "claims")
    return next((row for k, row in enumerate(rows, 1)
                 if (row["id"] if _is_text(row.get("id")) else f"K{k}" if kind == "claim" else None) == key), None)


def _cites_zero(name, up, task):
    """The fact or the claim behind a citation holds a typed 0, such as `0` or `0 files`."""
    value = (_cited(name, up, task) or {}).get("value")
    return not isinstance(value, bool) and bool(re.match(r"\s*0+(?:\.0+)?(?!\S)", str(value)))


def _claimed_command(check, up):
    """The command of the first claim that `expect` cites and that has one, or None."""
    names = [name for s in _spec_strings(check.get("expect")) for name in re.findall(r"\{(claim:[^{}]+)\}", s)]
    claims = [_cited(name, up, up.get("task") or {}) or {} for name in names]
    return next((claim["command"] for claim in claims if _is_text(claim.get("command"))), None)


def _judged(criterion, up):
    """(True when a criterion judges a verdict, the verdicts that it judges). A part or `proves` names them, or the task has one criterion."""
    task = up["task"]
    alone, name = len(_rows(task, "criteria")) == 1, _criterion_id(criterion, task)
    parts = [part for out in _rows(task, "outputs") for part in _rows(out, "holds") if alone or part.get("criterion") == name]
    named = {str(part.get("name")).strip() for part in parts}
    proved = " ".join(s for check in _rows(criterion, "checks") for s in _spec_strings(check.get("proves")))
    verdicts = [row for row in _rows(task, "verdicts") if _is_text(row.get("name")) and (
        alone or row["name"].strip() in named or re.search(rf"(?<!\w){re.escape(row['name'].strip())}(?!\w)", proved))]
    return bool(verdicts) or any(_gives_verdict(part) for part in parts), verdicts


def _no_single_reader(change, up):
    """No single step reads each file in which the change is made."""
    paths = [out["path"] for out in _home_outputs(change, up["task"], up)]
    reads = [[str(r.get("path")) for r in _rows(step, "reads")] for step in _rows(up["task"], "steps")]
    return sum(all(any(_same_file(read, path, up) for read in names) for path in paths) for names in reads) != 1


def _starts_paid_program(task, up):
    """A step or a check of the task starts a program of `repos[].paid`, by the same rule as the test of its effects."""
    from plan_output_rules import _paid_programs
    rows = [run for step in _rows(task, "steps") for run in _rows(step, "runs")] + [check for crit in _rows(task, "criteria") for check in _rows(crit, "checks")]
    return any(_is_text(row.get("command")) and _paid_programs(row["command"], row, up.get("config"), {**up, "task": task}) for row in rows)


def _postponed_finding(item, up):
    """A deferral that names a finding, or whose source lies below `Reviews/` or the backlog folder."""
    source = item.get("source")
    folders = Path(str(source.get("path"))).parts[:-1] if isinstance(source, dict) else ()
    backlog = (up.get("config") or {}).get("backlog_dir") or "Backlog"
    return item.get("kind") == "deferral" and (_has(item, "finding") or bool({"Reviews", Path(str(backlog)).name} & set(folders)))


def _plain_text(text, up):
    """A text with each fact that holds one text or number in place of its citation."""
    def value(match):
        given = (_cited(f"fact:{match[1]}", up, {}) or {}).get("value")
        return str(given) if isinstance(given, str) or is_number(given) else match[0]
    return re.sub(r"(?<!\{)\{fact:([^{}]+)\}(?!\})", value, text)


def _gives_verdict(part):
    return part.get("kind") == "status" or (part.get("kind") == "column" and part.get("name") in
                                            ("Verdict", "Result", "Class", "Route", "Disposition"))


def _states_verdict(task, up):
    return any(_gives_verdict(part) for out in _rows(task, "outputs") for part in _rows(out, "holds"))


ALWAYS = "always"
# The condition needs a measurement, a run record, another file or a reading of the text. `_keys` cannot decide it.
UNTESTED = "untested"
# A `_lint_` function of version 2 tests the condition, and its error holds an example.
LINTED = "linted"
ASKED = "asked:absent-fields"

ITEM_KINDS = ("requirement", "deliverable", "decision", "rule", "constraint", "guardrail", "exit criterion",
              "hypothesis", "risk", "question", "flag", "deferral")
FACT_KINDS = ("name", "value", "pattern", "set", "words", "measured", "handoff", "text")
CHANGE_KINDS = ("add", "copy", "rename", "remove", "move", "split", "merge", "shorten", "repair", "change text",
                "change signature", "change setting", "change member list", "design")
RUN_KINDS = ("paid", "live", "run once")
FROM_RE = re.compile(r'requirement: ".+"|convention: \S+ \S.*|assumption', re.DOTALL)

_IF_STEP_NAMED = When("another field names the step", _step_named)
_IF_CRITERIA = When("the task has more than one criterion", lambda o, up: len(_rows(up["task"], "criteria")) > 1)
_IF_COUNT = When("`expect` holds a typed number other than 0", _typed_count)
_IF_ONCE = When("the step of the check is paid, live or run once", _once)
_IF_REPEATED = When("the check or its step runs more than once", _repeated)
_IF_WRITTEN = _is("action", "create", "edit")
_IF_FOLDER = _both(When("`path` is a folder", lambda o, up: str(o.get("path", "")).endswith("/")), _IF_WRITTEN)
_IF_NEW_CODE = _both(_is("kind", "add"), When("`home` holds a code file", lambda o, up: any(
    _is_code(out) for out in _home_outputs(o, up["task"], up))))
_IF_NO_RULE = When("the item is no `rule` whose `check` has a command", lambda o, up: not (
    o.get("kind") == "rule" and isinstance(o.get("check"), dict) and _has(o["check"], "command")))
_IF_FINDING = When("the item postpones a finding", _postponed_finding)
_IF_OPEN = _is("kind", "hypothesis", "question", "risk")
_IF_APPROVED = _is("kind", *RUN_KINDS, "outside write")
_IF_CAPPED = _both(_given("cost_expected"), When("`cost_expected` is not none", lambda o, up: not _costs_none(o)))
_IF_UNDONE = _is("kind", "hook", "settings", "delete")
_IF_NO_CLAIM = When("no claim in `expect` gives a command", lambda o, up: _claimed_command(o, up) is None)
_IF_READ_AT = _both(_absent("command"), _absent("unverified"))
_IF_SOURCE_ONLY = _both(_absent("command"), _given("source"))

# What the rules of version 2 know of the files: the project root, or None; the folder that the build writes the plan
# into, or None; and `acts`, each action of the tasks read so far on a path, in the order of the tasks. `_state` reads
# the last action on a path from it. `up["before"]` is the site before the task that a rule tests, and `up["pending"]`
# says that this task has not started, so the disk may answer for it.
Site = namedtuple("Site", "root folder acts")
# One action: its kind; the `_file_key` of the path; the id of the task; the output of version 2 behind it, or None; for
# the new path of a move the old path and the number of actions before the task; and whether the task is COMPLETE, so
# that the disk shows its work. The kinds are `create`, `bring` (the new path of a move, or a part of a split), `split`
# (the file that is split), `write` (an edit), `name` (an output of version 1, which says not what the task does with the
# file) and `remove` (a delete, or the old path of a move).
Act = namedtuple("Act", "kind key task out source done", defaults=(None, None, False))
SPRINT_FOLDER_RE = re.compile(r"Sprint-(\d+)-")
SESSION_FOLDER_RE = re.compile(r"Session-(\d+)-")
NUMBERED_TASK_RE = re.compile(r".+-S\d+-\d+-(\d+)-.+\.md$")
TASK_ID_RE = re.compile(r"[A-Z][A-Z0-9]+(?:-META)?-S(\d+)-(\d+)-(\d+)\b")


def _plan_folder(spec, config):
    """The folder below the plans folder that the build writes this spec into, or None without a config."""
    plans = (config or {}).get("_plans_dir")
    if not plans or not isinstance(spec, dict) or not _is_text(spec.get("plan_name")):
        return None
    folder = Path(plans) / spec["plan_name"]
    if spec.get("meta"):
        return folder / f"{META_DIR_PREFIX}{spec.get('abbrev')}"
    half = folder / f"{EXEC_DIR_PREFIX}{spec.get('abbrev')}"
    return half if half.is_dir() else folder


def _other_plan(spec, config):
    """The name of a plan other than this one that holds its abbreviation, or None.

    The plans index and the plan folders both count. A row or a folder belongs to this plan when a folder of
    its path has the plan's name, so its two halves and its registered stub are its own.
    """
    plans, abbrev = (config or {}).get("_plans_dir"), spec["abbrev"]
    if not plans:
        return None
    import plan_preflight
    plans, paths = Path(plans), []
    try:
        if abbrev in plan_preflight.index_abbreviations(config, plan_preflight.index_shapes(config).get("plans", "absent")):
            table = parse_index_table(Path(config["_plans_index"]).read_text(encoding="utf-8-sig"))
            paths = [Path(row.path) for row in table.rows if row.abbrev == abbrev]
    except plan_preflight.Unavailable:
        pass  # no generated index, so the folders decide alone
    if abbrev in plan_preflight.folder_abbreviations(plans):
        for path in sorted([*plans.rglob("*Master-Plan.md"), *plans.rglob(f"{META_DIR_PREFIX}*")]):
            folder = path if path.is_dir() else path.parent
            pattern = plan_preflight.META_FOLDER_RE if path.is_dir() else plan_preflight.MASTER_PLAN_RE
            held, folder = pattern.match(path.name), folder.relative_to(plans)
            if held and held[1] == abbrev and PLAN_BUILD_DIRNAME not in folder.parts:
                paths.append(folder)
    for path in paths:
        if spec["plan_name"] not in path.parts:
            names = [part for part in path.parts if not part.startswith((META_DIR_PREFIX, EXEC_DIR_PREFIX))]
            return (names or path.parts or (str(plans),))[-1]
    return None


def _on_disk(folder, pattern, wanted=()):
    """{number: path} of the entries of a folder whose name matches; no folder gives none.

    A renamed sprint leaves its old folder behind. Of two entries with one number the one whose name is in `wanted` counts, else the last one.
    """
    if not folder or not folder.is_dir():
        return {}
    return {int(m[1]): path for path in sorted(folder.iterdir(), key=lambda path: (path.name in wanted, path)) if (m := pattern.match(path.name))}


def _folder_name(word, obj, config):
    """The folder that a build gives a sprint or a session, with the name as the caps of the config cut it."""
    from config_loader import get_plan_names_config
    head = f"{word}-{obj['number']:02d}-"
    return head + fit_name(str(obj.get("name")), max(get_plan_names_config(config or {})["folder_max"] - len(head), 1))


def _folder_names(word, objects, config):
    return {_folder_name(word, obj, config) for obj in objects if isinstance(obj, dict) and is_int(obj.get("number"))} if isinstance(objects, list) else set()


def _recovery_statuses(folder):
    """{task number: status word} from the Recovery file of a session folder; no file gives none."""
    from dispatch_preflight import step_statuses
    path = next(iter(sorted(folder.glob("*-Recovery.md"))), None) if folder else None
    if not path:
        return {}
    rows = step_statuses(path.read_text(encoding="utf-8", errors="replace"))
    return {number: normalize_status(cell.upper()) for (number, letter), cell in rows.items() if not letter}


def _numbered_id(up, task):
    numbers = [obj.get("number") for obj in (up["sprint"], up["session"], task)]
    a, b, c = (f"{n:02d}" if is_int(n) else str(n) for n in numbers)
    return f"{up['plan'].get('abbrev')}{'-META' if up['plan'].get('meta') else ''}-S{a}-{b}-{c}"


def _file_key(path, up):
    """One spelling for each file: relative to the project root, with a session's own `Outputs/` below its folder."""
    root, plan, text = up["site"].root, up["site"].folder, path.replace("\\", "/")
    if is_outputs_path(posixpath.normpath(text)):
        # The folder that the build writes into. After a rename the disk still holds the old one.
        named = "/".join(_folder_name(word, obj, up.get("config")) if is_int(obj.get("number")) else word
                         for word, obj in (("Sprint", up["sprint"]), ("Session", up["session"])))
        text = f"{((plan or Path()) / named).as_posix()}/{text}"
    if re.match(r"~(?:/|$)", text):  # the home folder of another user stays as typed, because nobody can look it up
        text = os.path.expanduser("~").replace("\\", "/") + text[1:]
    if root and Path(text).is_absolute() and Path(text).is_relative_to(os.path.abspath(root)):
        text = Path(text).relative_to(os.path.abspath(root)).as_posix()
    return posixpath.normpath(text)


def _below(key, folder):
    """The rest of a path behind a folder above it, with its slash; "" for the folder itself, and None elsewhere."""
    return key[len(folder):] if f"{key}/".startswith(f"{folder}/") else None


def _state(site, key, disk, end=None):
    """(word, action) for a path after the first `end` actions, or after all of them.

    The words: `there`; `removed` by a task; `absent`, when neither the disk nor a task holds it; and `open`, when
    nobody can tell. With `there` the action is the first one that made the file since its last removal, else the first
    one that wrote it, else None. `disk` says that the disk shows the tree before the plan.

    An action on the path itself decides, and so does the removal of a folder above it. Any other action on a folder
    above, and an output of version 1, say only that the file may be there. A folder that moved brings the files that it
    held. A file that a task wrote below the path shows that this folder is there.
    """
    made = wrote = None
    there = maybe = False
    for act in reversed(site.acts[:end]):
        rest = _below(key, act.key)
        if rest is None:
            there = there or (act.kind != "remove" and _below(act.key, key) is not None)
        elif act.kind == "remove":
            return ("there" if there else "open" if maybe else "removed"), made or wrote
        elif act.kind == "name":
            maybe = True
        elif not rest:
            there = True
            made, wrote = (act, wrote) if act.kind in ("create", "bring") else (made, act)
        elif act.source and _state(site, act.source[0] + rest, disk, act.source[1])[0] == "there":
            there, made = True, act
        else:
            maybe = True
    if not there and disk and site.root and "{" not in key and not re.match(r"~[^/]*/", key):
        there = (site.root / key).exists()
        maybe = maybe or there
    else:
        maybe = True
    return ("there" if there else "open" if maybe else "absent"), made or wrote


def _replaced(site, key):
    """True when the disk of today does not show the size of a file, because a task removed, made or split it since."""
    return any(not act.done and ((rest == "" and act.kind not in ("write", "name")) or (rest and (act.kind == "remove" or act.source)))
               for act in site.acts if (rest := _below(key, act.key)) is not None)


def _lost(path, site, up):
    """What keeps a file from being there, in words that take the file as object, or None. Without a project root only
    the tasks can tell."""
    return {"absent": "neither the disk nor an earlier task holds", "removed": "an earlier task removed"}.get(
        _state(site, _file_key(path, up), True)[0])


def _path_fault(path, root):
    """Why a value is not one path, or None."""
    if re.search(r"[*?]|\{[^{}]*,[^{}]*\}", path):
        return "this is a glob"
    parts = re.split(r"\s*[,;\n]\s*|\s+(?:and|or|&|\+)\s+", path)
    if len(parts) > 1 and all(re.search(r"[/\\]", p) or Path(p).suffix for p in parts) and not (root / path).exists():
        return "this is more than one path"
    reason = prose_reason(path, root)
    return f"this is prose ({reason})" if reason else None


def _quoted(value):
    return json.dumps(value, ensure_ascii=False)


def _same_file(one, other, up):
    """Two spellings of one file. A field may name a file by the end of its path, unless a file has this short name itself."""
    a, b = (posixpath.normpath(p.replace("\\", "/")) for p in (one, other))
    if a == b or _file_key(one, up) == _file_key(other, up):
        return True
    short, long = sorted((a, b), key=len)
    if not f"/{long}".endswith(f"/{short}"):
        return False
    if is_outputs_path(short):  # the folder of its session stands in front
        return True
    site, key = up["site"], _file_key(short, up)
    return not (any(act.key == key for act in site.acts) or (site.root and "{" not in key and (site.root / key).exists())
                or any(_is_text(out.get("path")) and _file_key(out["path"], up) == key for out in _rows(up.get("task") or {}, "outputs")))


def _fact_ids(plan, task, *kinds):
    """The ids of the facts of these kinds, or of each kind. A version 1 plan holds only the facts of its new sessions, and
    without any of them each id counts that the task cites."""
    if plan.get("spec_version") != 2 and "facts" not in plan:
        return {name for text in _spec_strings(task or {}, skip=None) for name in re.findall(r"\{fact:([^{}]+)\}", text)}
    return {fact["id"] for fact in _rows(plan, "facts") if _is_text(fact.get("id")) and (not kinds or fact.get("kind") in kinds)}


def _citations(plan, task=None):
    """The text between the braces of each citation that a field may hold: `fact:<id>`, `claim:<id>`, `plugin_root`."""
    facts = _fact_ids(plan, task)
    claims = [claim["id"] if _is_text(claim.get("id")) else f"K{k}" for k, claim in enumerate(_rows(task or {}, "claims"), 1)]
    return {"plugin_root", "fact:own_ids", *(f"fact:{i}" for i in facts), *(f"claim:{i}" for i in claims)}


def _step_of(part):
    """(step number, text behind the colon) of the `from` of a part, or None."""
    form = re.fullmatch(r"step (\d+)(?::\s*(\S.*))?", str(part.get("from")).strip(), re.DOTALL)
    return (int(form[1]), form[2]) if form else None


def _located(obj, key, where):
    """(where, object) for each object of a list, with its place in the list."""
    rows = obj.get(key)
    return [(f"{where}.{key}[{k}]", row) for k, row in enumerate(rows if isinstance(rows, list) else []) if isinstance(row, dict)]


def _split_paths(out):
    """The parts of a split file. A name without a folder stands beside the file that it replaces."""
    folder = posixpath.dirname(out["path"].replace("\\", "/"))
    return [posixpath.normpath(p.replace("\\", "/") if re.search(r"[/\\]", p) else posixpath.join(folder, p))
            for p in (out["split"] if _is_texts(out.get("split")) else [])]


LINE_PART_RE = re.compile(r"(?:lines?\s*|:)?L?\d+(?:\s*(?:-|\u2013|to|,|and)\s*L?\d+)*", re.IGNORECASE)


def _writing_steps(out, task, up):
    """The numbers of the steps that write an output: by its changes, else by the reads, else by its parts."""
    steps = _rows(task, "steps")
    changed = {c.get("step") for c in _rows(task, "changes")
               if is_int(c.get("step")) and any(o is out for o in _home_outputs(c, task, up))}
    reading = {k for k, step in enumerate(steps, 1) if any(
        _is_text(r.get("path")) and _same_file(r["path"], out["path"], up) for r in _rows(step, "reads"))}
    parts = {source[0] for part in _rows(out, "holds") if (source := _step_of(part))}
    return changed or reading or parts or ({1} if len(steps) == 1 else set())


def _repository(path):
    """The nearest folder at or above a path that holds `.git`, or None."""
    return next((folder for folder in (path, *path.parents) if (folder / ".git").exists()), None)


def _outside(path, up):
    """A file path lies in another repository than the plan. Without a project root the text decides."""
    root, text = up["site"].root, posixpath.normpath(path.replace("\\", "/"))
    if text.startswith("{") or is_outputs_path(text):
        return False
    absolute = text.startswith(("/", "~")) or bool(re.match(r"[A-Za-z]:", text))
    if not root or text.startswith("~"):
        return absolute or text.startswith("../")
    full = Path(posixpath.normpath((root / text).as_posix()))
    own, other = _repository(root), _repository(full)
    return other != own or (own is None and not full.is_relative_to(root))


# What a word of a source or a command can be separated by.
WORD_BREAK_RE = re.compile(r"[\s\"'`;|&<>(),=]+")


def _words_of(text):
    return [word for word in WORD_BREAK_RE.split(text) if word]


def _task_on_disk(folder, numbers):
    """The plan folder holds the sprint, the session or the task with these numbers. A renamed sprint can have two folders, and each one counts."""
    found = [folder]
    for pattern, number in zip((SPRINT_FOLDER_RE, SESSION_FOLDER_RE, NUMBERED_TASK_RE), numbers, strict=False):
        found = [path for one in found if one and one.is_dir() for path in one.iterdir() if (m := pattern.match(path.name)) and int(m[1]) == number]
    return bool(found)


def prose_reason(path, root):
    """Why a path cell is prose, or None when it reads as a path (the prose rule in the docstring of `plan_schema_1.py`).

    Only a value of two or more whitespace-separated words can be prose. Such a
    value is prose when it has no path separator and no extension, or when
    `unresolved_reason` classes it as not a path. A one-word value is always a
    path: `Makefile`, `src/orchard/` and `src/output_writer.py` all pass.
    """
    if len(path.split()) < 2:
        return None
    if not re.search(r"[/\\]", path) and not Path(path).suffix:
        return "words with no path separator and no extension"
    reason = unresolved_reason(path, root)
    return reason if reason.startswith("not a path") else None
