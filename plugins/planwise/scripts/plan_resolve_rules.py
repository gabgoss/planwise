#!/usr/bin/env python3
"""Refuse the entries of a merged spec that contradict each other: the rules behind `resolve` of `plan_fields.py`.

`RULES` lists the rules in their order:

* ids: a fact, an item, a gate and a claim never share an id. The items, facts and gates are those of the whole plan, and
  a claim belongs to its task. Each cited id and step number names one entry of the right kind.
* repositories: an output in another repository than the plan needs an entry of the config key `repos` for that
  repository. An entry for a folder of another repository above it does not count.
* paths: each path that a field names stands on disk, or in the outputs of its task or of an earlier one. A path that git
  ignores or that lies in a temp folder is refused, except in a `scratch` folder of the task. When git ignores the whole
  planwise folder, the files below it are no such paths. A task that has started is not tested, because the disk shows its
  own work. An `only_if` value is a word that the earlier task can write.
* renamed: the outputs of a renamed session stand in the folder with its new name.
* verdicts: each word of a verdict has a `then` that opens with a task id, `this task` or `stop`. An outcome that names another
  task needs a command in `recompute`, or a later task in `second` that does not read the first verdict. The lint tests the words
  that each list owes, the owed keys of a verdict, and that `second` is a later task.
* agents: a task that writes into a repository has at least the model of `min_agent` in the `repos` entry of that repository.
  A task that has started keeps its model.
* receivers: each backlog item, plan, sprint and task that `resolves`, `owed_to` or a `then` names exists and is open. A task that
  `wired_at` names exists, and a `design` may name one of a later plan. A
  decomposed item in `resolves` brings its open sub-items into the list. When all tasks that decide an outcome have started, its
  `then` may name a complete task.

Eleven other modules hold the rest of the list. `plan_part_rules.py` looks each heading, quote and symbol up,
and compares a read with what an earlier task promises. `plan_source_rules.py` compares a typed statement with its source. `plan_cover_rules.py` compares the
outcomes, the items and the callers of a new name with the tasks that act on them. `plan_output_rules.py` looks at the outputs and the commands of each task, with the rules
`writers`, `evidence`, `code_proofs`, `effects` and `readers`, and `plan_named_files.py` at the files that a command reads. `plan_limit_rules.py` counts the turns of each task
and compares the size of its files and of its work with their limits. `plan_mode_rules.py` compares the mode of each session with the computed one.
`plan_order_rules.py` looks at the order: the answers of the gates, the commits of a session, `depends_on` and its cycles, the use of a value before
a task makes it, and work that rests on something open. `plan_conflict_rules.py` compares the fields of one task, the makers of one deliverable, and
the scope of a check. `plan_database_rules.py` asks for a claim on the live columns of each table that a task writes. `plan_review_rules.py` puts the code review in front of each paid or destructive step.

What it cannot see: a path that holds a name which only the run knows; the order of tasks that run at the same time, because an
earlier task is one that stands earlier in the spec; a rule file whose name a step writes without a folder; a second judge whose
command prints the first verdict; and a plan that a `then` names by its name.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import json
import os
import re
import tempfile
from collections import namedtuple
from pathlib import Path

from constants import CLOSED_STATUSES
from plan_conflict_rules import (
    blind_reads,
    shared_deliverables,
    tree_checks,
    untouched_outputs,
)
from plan_cover_rules import callers, item_cover, outcomes, served
from plan_database_rules import live_schema
from plan_fields import (
    CITATION_RE,
    CITES,
    PLACE_RE,
    STEP_RE,
    _each,
    _files,
    _from_root,
    _git,
    _hashable,
    _objects,
    _plain,
    _wires_a_file,
    caller_of,
    repository_of,
    starts_of,
    version_of,
)
from plan_limit_rules import limits, turns
from plan_mode_rules import blind_tasks, modes
from plan_named_files import named_files
from plan_order_rules import (
    assumptions,
    dependencies,
    gate_answers,
    made_values,
    own_commits,
    read_by,
)
from plan_output_rules import (
    code_proofs,
    effects,
    evidence,
    readers,
    writers,
)
from plan_part_rules import parts, promises
from plan_review_rules import destructive_order, reviews
from plan_source_rules import quoted_statements

# The words that stand in place of an id, and the form that names a folder in place of the tasks.
NO_ID = {("gate", "before"): r"session end", ("step", "checks"): r"lint", ("item", "tasks"): r"writes:\s*\S.*"}
# The key that says what an entry is, for the note behind a cited number.
TITLE_KEYS = {"item": "statement", "task": "title", "step": "text", "criterion": "text"}
TEMP_RE = re.compile(r"(?:/private)?/(?:var/)?tmp(?:/|$)|\$\{?(?:env:)?(?:TMPDIR|TEMP|TMP)\b|%(?:TEMP|TMP)%|"
                     r"(?:\$\{?(?:env:)?LOCALAPPDATA\}?|%LOCALAPPDATA%)/Temp(?:/|$)", re.IGNORECASE)
# A path to a Markdown file with its folder. A glob and a name in angle brackets are none.
MARKDOWN_PATH_RE = re.compile(r"(?<![\w.~:{}*<>/\\-])(?:[\w.~:{}-]+[/\\])+[\w.-]+\.md\b")
# The words that stand in a sentence and in no command.
SENTENCE_RE = re.compile(r"(?<![\w./-])(?:the|an|each|every|of|that|which|and|its|when|is|are|from|by|with|once|again)(?![\w/-])", re.IGNORECASE)
# The programs that a command can start with plain words behind them, as in `make rows`. None of them is a verb that opens a sentence.
TOOLS = {"ant", "awk", "bazel", "bun", "bundle", "cargo", "cmake", "composer", "deno", "diff", "docker", "dotnet", "git",
         "go", "gradle", "grep", "java", "jq", "just", "kubectl", "make", "mvn", "node", "nox", "npm", "npx", "perl", "php",
         "pip", "pnpm", "podman", "poetry", "psql", "pwsh", "py", "pytest", "python", "python3", "rake", "rg", "ruby",
         "ruff", "sqlite3", "tox", "uv", "wc", "yarn"}

WHO_ACTS_RE = re.compile(r"(?:this task|stop|[A-Z][A-Z0-9]+(?:-META)?-S\d+-\d+-\d+)(?![\w-])")
ITEM_RE = re.compile(r"(?<![\w-])(?:BB|BLI)-\d+(?![\w])")
# What a `then` can name: a backlog item, or a sprint, a session or a task of any plan.
RECEIVER_RE = re.compile(rf"{ITEM_RE.pattern}|(?<![\w-])[A-Z][A-Z0-9]+(?:-META)?-S\d{{2,}}(?:-\d+){{0,2}}(?![\w-])")


def _ids(spec, _config, _root, tasks, errors, notes):
    """One entry for each id, and one entry of the right kind behind each cited id and step number."""
    import scaffold_plan as sp
    objects = list(_objects(spec, "plan", "plan"))
    shared = {}
    for where, kind, obj, _up in objects:
        if kind in ("fact", "item", "gate") and sp._is_text(obj.get("id")):
            shared.setdefault(obj["id"], []).append((kind, where, obj))

    def report(name, entries):
        if len(entries) > 1:
            told = " and ".join(f"the {kind} at {where}" for kind, where, _obj in entries)
            errors.append(f"{entries[-1][1]}: 'id' is {name}, and {len(entries)} entries hold this id: {told}. Give each entry an id of its own")

    for name, entries in shared.items():
        report(name, entries)
    local = {}
    for where, kind, obj, up in objects:
        if kind != "task":
            continue
        own = {}
        for k, (at, claim) in enumerate(sp._located(obj, "claims", where), 1):
            own.setdefault(claim["id"] if sp._is_text(claim.get("id")) else f"K{k}", []).append(("claim", at, claim))
        for at, criterion in sp._located(obj, "criteria", where):
            name = sp._criterion_id(criterion, obj)
            own.setdefault(name, []).append(("criterion", at, criterion))
            for k, (spot, check) in enumerate(sp._located(criterion, "checks", at), 1):
                own.setdefault(check["id"] if sp._is_text(check.get("id")) else f"{name}.{k}", []).append(("check", spot, check))
        for name, entries in own.items():
            typed = [entry for entry in entries if sp._is_text(entry[2].get("id"))]
            report(name, [*(shared.get(name, []) if any(entry[0] == "claim" for entry in typed) else []), *typed] if typed else [])
        own.update((k, [("step", at, step)]) for k, (at, step) in enumerate(sp._located(obj, "steps", where), 1))
        local[id(obj)] = own

    folder = tasks[0][2]["site"].folder if tasks else None

    def note(where, key, name, kind, obj):
        title = obj.get(TITLE_KEYS.get(kind)) if isinstance(obj, dict) else None
        if kind == "item" and not title and isinstance(obj.get("source"), dict):
            title = obj["source"].get("part")
        if sp._is_text(title):
            title = " ".join(title.split())
            line = f"{where}: '{key}' names the {kind} {name}: {title if len(title) <= 100 else title[:97] + '...'}"
            if line not in notes:
                notes.append(line)

    def cite(where, key, name, kinds, up):
        """Test one cited id or step number against the kinds that its key may name."""
        entries = [*shared.get(name, []), *local.get(id(up.get("task")), {}).get(name, [])]
        entries += [(found[0], None, found[1])] if isinstance(name, str) and (found := _place(name, spec, folder)) else []
        right = next((entry for entry in entries if entry[0] in kinds), None)
        wanted = " or ".join(kinds)
        if right:
            note(where, key, name, right[0], right[2])
        elif entries:
            errors.append(f"{where}: '{key}' names {name}, which is a {entries[0][0]}, and it must name {'an' if wanted[0] in 'aeiou' else 'a'} {wanted}")
        else:
            errors.append(f"{where}: '{key}' names {name}, and no {wanted} has this {'number' if kinds == ('step',) else 'id'}")
        return right

    for where, kind, obj, up in objects:
        for key, value in obj.items():
            for text in value if isinstance(value, list) else [value]:
                for what, name in CITATION_RE.findall(text) if isinstance(text, str) else ():
                    if (what, name) != ("fact", "own_ids"):
                        cite(where, key, name, (what,), up)
        for key, kinds in CITES.get(kind, {}).items():
            for value in obj[key] if isinstance(obj.get(key), list) else [obj.get(key)]:
                if kinds == ("step",):
                    form = STEP_RE.match(str(value)) if value is not None else None
                    if form and version_of(spec, up.get("session")) == 2:
                        cite(where, key, int(form[1]), kinds, up)
                    continue
                if not sp._is_text(value) or CITATION_RE.fullmatch(value.strip()):
                    continue  # the lint tests the form, and the loop above tested a citation
                name = value.strip()
                if re.fullmatch(NO_ID.get((kind, key), r"(?!)"), name, re.DOTALL):
                    continue
                step = re.fullmatch(r"(\S+)\s+step\s+(\d+)", name) if key == "made_by" else None
                found = cite(where, key, step[1] if step else name, kinds, up)
                if step and found and isinstance(found[2], dict) and id(found[2]) in local:
                    cite(where, key, int(step[2]), ("step",), {"task": found[2]})


def _repositories(_spec, config, root, tasks, errors, _notes):
    """An output in another repository than the plan has a `repos` entry that lies in the same repository."""
    import scaffold_plan as sp
    if not root:
        return
    own = repository_of((config or {}).get("_plans_dir") or root)
    for kind, where, up in tasks:
        for at, out in sp._located(up["task"], "outputs", where) if kind == "task" else ():
            for key in ("path", "moved_from"):
                path = _plain(out[key], up) if sp._is_text(out.get(key)) else ""
                if not path or "{" in path or sp.is_outputs_path(path):
                    continue
                held = repository_of(os.path.join(root, os.path.expanduser(path)))
                if held is None or held == own:
                    continue
                entry = sp._repo_of(path, up)
                if entry and repository_of(os.path.join(root, os.path.expanduser(entry[1]["path"]))) == held:
                    continue
                name = _from_root(held, root)
                errors.append(f"{at}: '{key}' is {path}, which lies in another repository than the plan, and no entry of the config key `repos` "
                              f"matches it. Add this entry to `repos`: {{\"path\": {json.dumps(name, ensure_ascii=False)}}}")


def _nearest(key, files):
    """The path with the same file name that shares the longest start with this one, or None."""
    name = os.path.basename(key)
    same = [path for path in files if os.path.basename(path) == name and path != key]
    return min(same, key=lambda path: (-len(os.path.commonprefix([path.split("/"), key.split("/")])), path.count("/"), path), default=None)


def _in_temp(path, root):
    """A path lies in a temp folder. A project that itself stands in one is no temp folder."""
    if TEMP_RE.match(path.replace("\\", "/")):
        return True
    if re.search(r"[${%]", path):
        return False
    full, above = (Path(os.path.realpath(p)) for p in (os.path.join(root, os.path.expanduser(path)), tempfile.gettempdir()))
    return full.is_relative_to(above) and not full.is_relative_to(os.path.realpath(root))


def _named_paths(where, up, root):
    """(where, key, text, the kind of the text) for each field of a task that names a file.

    The kinds: `path` for a whole path, `part` for a path with a symbol or a part behind it, `wire` for an entry of `wired_at`,
    and `design` for one of a change of the kind `design`.
    """
    import scaffold_plan as sp
    task = up["task"]
    rules = {rule.partition("#")[0].strip().replace("\\", "/") for entry in sp._rows(up["config"] or {}, "repos")
             for rule in (entry["rules"] if sp._is_texts(entry.get("rules")) else [])}
    for at, step in sp._located(task, "steps", where):
        for spot, read in sp._located(step, "reads", at):
            yield spot, "path", read.get("path"), "path"
        for match in MARKDOWN_PATH_RE.finditer(step["text"]) if sp._is_text(step.get("text")) else ():
            name = match[0].replace("\\", "/")
            if "/.claude/rules/" in f"/{name}" or name in rules:
                yield at, "text", name, "path"
    for at, criterion in sp._located(task, "criteria", where):
        for spot, check in sp._located(criterion, "checks", at):
            for key, kind in (("reads", "path"), ("proves", "part")):
                for value in check[key] if sp._is_texts(check.get(key)) else []:
                    if value.strip() != "none":
                        yield spot, key, value, kind
    for at, claim in sp._located(task, "claims", where):
        if isinstance(claim.get("source"), dict):
            yield f"{at}.source", "path", claim["source"].get("path"), "path"
    for at, change in sp._located(task, "changes", where):
        for value in change["home"] if sp._is_texts(change.get("home")) else []:
            yield at, "home", value, "path"
        for value in change["wired_at"] if sp._is_texts(change.get("wired_at")) else []:
            yield at, "wired_at", value, "design" if change.get("kind") == "design" else "wire"
        for spot, row in sp._located(change, "dismiss", at):
            yield spot, "path", row.get("path"), "path"


def _paths(spec, config, root, tasks, errors, notes):
    """Each named file stands on disk or in the outputs of the task or of an earlier one, and git and the system keep it."""
    import scaffold_plan as sp
    if not root:
        return
    wirers = {sp._numbered_id(up, up["task"]): up for kind, _where, up in tasks if kind == "task"}
    missing, kept, endings = [], [], sp.TEXT_ENDINGS | sp.MEDIA_ENDINGS | sp.EXECUTED

    def there(path, up):
        return any(sp._state(up[when], sp._file_key(path, up), True)[0] in ("there", "open") for when in ("before", "site"))

    def output(path, kind, up):
        """The path of the output that a text names. Only what a check proves may be the end of a path, because `derive` expands the others."""
        own = [_plain(out["path"], up) for out in sp._rows(up.get("task") or {}, "outputs") if sp._is_text(out.get("path"))]
        return next((o for o in own if (sp._same_file(path, o, up) if kind == "part" else sp._file_key(path, up) == sp._file_key(o, up))), None)

    def test(where, key, text, kind, up):
        """Sort one named path into the missing ones and those that exist."""
        text = _plain(text.strip(), up)
        scratch = [sp._file_key(_plain(take["name"], up), up) for take in sp._rows(up.get("task") or {}, "takes")
                   if take.get("kind") == "scratch" and sp._is_text(take.get("name"))]
        writer, path = None, text

        def known(start):
            return bool(output(start, kind, up)) or there(start, up)

        if kind in ("wire", "design"):
            caller = caller_of(text, known)
            if not _wires_a_file(caller, kind == "design"):
                return
            writer, path = caller.task, caller.path
            if writer in wirers and sp.is_outputs_path(path):
                path = sp._file_key(path, wirers[writer])  # `Outputs/` is that of the session of the task that wires
        elif kind == "part":
            starts = [start for start, _rest in starts_of(text)] or [text]
            path = next((start for start in starts if known(start)), starts[-1])
            if path == starts[-1] and not (re.search(r"[/\\]", path) or Path(path).suffix.lower() in endings):
                return  # a named part of an output
        spelled = sp._file_key(output(path, kind, up) or path, up)
        if any(sp._below(spelled, folder) is not None for folder in scratch):
            return
        if _in_temp(spelled, root):
            errors.append(f"{where}: '{key}' names {path}, which lies in a temp folder, so another run does not find it. Name a file of the "
                          "repository, or take the folder as `scratch`")
        elif output(path, kind, up) or there(path, up):
            kept.append((where, key, path, spelled))
        else:
            missing.append((where, key, path, spelled, writer, up))

    start = None
    for number, (kind, where, up) in enumerate(tasks):
        if kind == "sprint":
            behind = [other for word, _where, other in tasks[number + 1:] if word == "task" and other["sprint"] is up["sprint"]]
            start = start or up
            for at, row in sp._located(up["sprint"], "sources", where) if any(o["pending"] for o in behind) or not behind else ():
                if sp._is_text(row.get("path")):
                    test(at, "path", row["path"], "path", up)
        elif up["pending"]:
            for at, key, text, form in _named_paths(where, up, root):
                if sp._is_text(text):
                    test(at, key, text, form, up)
            _only_if(where, up, tasks, errors)
    acts = tasks[-1][2]["site"].acts if tasks else []
    for at, item in sp._located(spec, "items", "plan") if start else ():
        path = item["source"].get("path") if isinstance(item.get("source"), dict) else None
        # A task that is complete may have moved or deleted the file since.
        if sp._is_text(path) and not any(act.done and act.kind == "remove" and sp._below(sp._file_key(path, start), act.key) is not None for act in acts):
            test(f"{at}.source", "path", path, "path", start)

    files = {}
    for where, key, path, spelled, writer, up in missing:
        by = [act for act in acts if act.kind != "remove" and sp._below(spelled, act.key) is not None]
        if writer and any(act.task == writer for act in by):
            continue
        by = [act for act in acts[len(up["site"].acts):] if any(act is other for other in by)]
        if not files:
            files = {**dict.fromkeys(_files(config, root)), **{act.key: act.task for act in acts if act.kind != "remove"}}
        removed = sp._state(up["site"], spelled, True)[0] == "removed"
        reason = "a task removes it before" if removed else "neither the disk nor an output of this or an earlier task holds it"
        nearest = _nearest(spelled, files)
        hint = f"The later task {by[0].task} writes it" if by else "No file has this name" if nearest is None else (
            f"The nearest file of that name is {nearest}" + (f", which {files[nearest]} writes" if files[nearest] else ""))
        errors.append(f"{where}: '{key}' names {path}, and {reason}. {hint}")
    _ignored(kept, config, root, errors, notes)


def _ignored(kept, config, root, errors, notes):
    """Refuse each path that git ignores in the repository that holds it."""
    home, groups = (config or {}).get("_planwise_root"), {}
    named = [("", "", str(home), str(home))] if home else []
    for row in [*named, *kept]:
        full = os.path.abspath(os.path.join(root, os.path.expanduser(row[3])))
        held = repository_of(full) if "{" not in row[3] else None
        if held and Path(full) != held:
            folder = row[2].endswith(("/", "\\")) or os.path.isdir(full)
            groups.setdefault(held, []).append((Path(full).relative_to(held).as_posix() + ("/" if folder else ""), full, row))
    for held, rows in groups.items():
        hits = _git(held, "check-ignore", "-z", "--stdin", text="".join(f"{name}\0" for name, _full, _row in rows))
        if hits is None:
            notes.append(f"git did not run in {held.as_posix()}, so nobody knows which of the named files it ignores")
            continue
        hits, whole = set(hits), next((full for name, full, row in rows if row[1] == "" and name in hits), None)
        for name, full, (where, key, path, _spelled) in rows:
            if name in hits and key and not (whole and Path(full).is_relative_to(whole)):
                errors.append(f"{where}: '{key}' names {path}, which git ignores, so another checkout does not hold it. Name a file that git "
                              "keeps, or take its folder as `scratch`")


def _only_if(where, up, tasks, errors):
    """Each `only_if` value is a word of the verdict that an earlier task writes into the part that the step reads."""
    import scaffold_plan as sp
    by_id = {sp._numbered_id(other, other["task"]): other["task"] for kind, _where, other in tasks if kind == "task"}

    def named(name, part):
        return sp._is_text(name) and re.search(rf"(?<!\w){re.escape(name.strip())}(?!\w)", part)

    for at, step in sp._located(up["task"], "steps", where):
        for spot, read in sp._located(step, "reads", at):
            path, part, values = read.get("path"), read.get("part"), read.get("only_if")
            if not (sp._is_text(path) and sp._is_text(part) and sp._is_texts(values)):
                continue
            words, writers, key = [], [], sp._file_key(_plain(path, up), up)
            for act in up["before"].acts:
                task = by_id.get(act.task) if act.out and act.key == key else None
                if not task:
                    continue
                verdicts = [row for row in sp._rows(task, "verdicts") if named(row.get("name"), part)]
                if not verdicts and len(sp._rows(task, "verdicts")) == 1 and any(
                        sp._gives_verdict(p) and named(p.get("name"), part) for p in sp._rows(act.out, "holds")):
                    verdicts = sp._rows(task, "verdicts")
                found = [word for row in verdicts for word in sp._plain_words(sp._word_list(row, {**up, "task": task}))]
                words, writers = [*words, *found], [*writers, *([act.task] if found else [])]
            for value in values if words else ():
                if value.strip().strip("`\"'") not in words:
                    errors.append(f"{spot}: 'only_if' holds {json.dumps(value, ensure_ascii=False)}, which {writers[0]} cannot write. Its words are "
                                  f"{', '.join(dict.fromkeys(words))}")


def _is_command(text, up):
    """A text is a command and no sentence: it opens with a known tool, or it holds a path, a flag, an operator or a file name."""
    import scaffold_plan as sp
    text = _plain(text.strip(), up)
    text = text[1:-1] if len(text) > 2 and text[0] == text[-1] == "`" and "`" not in text[1:-1] else text
    program = sp._program(text, sp._is_powershell({}, up["task"]))
    bare = re.sub(r"'[^']*'|\"[^\"]*\"", "x", text)
    if not program or not sp._is_program(program) or SENTENCE_RE.search(bare):
        return False
    return program in TOOLS or bool(re.search(r"[/\\=|<>$]|(?:^|\s)-\w|\w\.\w", bare) or re.search(r"\w[_-]\w", program))


def _verdicts(spec, _config, _root, tasks, errors, _notes):
    """Each word of a verdict says who acts, and one that sends work to another task can be tested by a command or by a second judge."""
    import scaffold_plan as sp
    places = {id(fact): at for at, fact in sp._located(spec, "facts", "plan")}
    around = {sp._numbered_id(up, up["task"]): (where, up) for kind, where, up in tasks if kind == "task"}
    seen = set()
    for own, (where, up) in around.items():
        for at, verdict in sp._located(up["task"], "verdicts", where):
            words = sp._word_list(verdict, up)
            for spot, row in sp._located(words, "outcomes", places.get(id(words), at)):
                if sp._is_text(row.get("then")) and not WHO_ACTS_RE.match(row["then"].strip()) and spot not in seen:
                    seen.add(spot)
                    errors.append(f"{spot}: 'then' must open with a task id, `this task` or `stop`, such as `stop, and ask the user`, because a "
                                  f"verdict uses this list, got {json.dumps(row['then'], ensure_ascii=False)}")
            lists = [words, *(row for row in sp._rows(up["task"], "criteria") if any(v is verdict for v in sp._judged(row, up)[1]))]
            sent = next((form[0] for obj in lists for row in sp._rows(obj, "outcomes") if sp._is_text(row.get("then"))
                         for form in sp.TASK_ID_RE.finditer(row["then"]) if form[0] != own), None)
            second = verdict["second"].strip() if sp._is_text(verdict.get("second")) else None
            if sent and not second and sp._is_text(verdict.get("recompute")) and not _is_command(verdict["recompute"], up):
                errors.append(f"{at}: an outcome sends the work to {sent}, so somebody must be able to test this verdict. Write a command in "
                              "'recompute', or name in 'second' a later task that judges the same evidence and does not read this verdict")
            if second in around:
                _reads_verdict(verdict, own, up, *around[second], errors)


def _reads_verdict(verdict, own, up, where, other, errors):
    """Refuse each read of the second judge that shows it the first verdict."""
    import scaffold_plan as sp
    name = str(verdict.get("name")).strip()

    def names(text, wanted):
        """A text names a part, and not only to leave it out."""
        return any(not re.search(r"\b(?:without|except|but not|not)\b[^,;.]*$", text[:form.start()])
                   for form in re.finditer(rf"(?<![\w-]){re.escape(wanted)}(?![\w-])", text))

    held = []
    for out in sp._rows(up["task"], "outputs"):
        parts, heading = sp._rows(out, "holds"), None
        for part in parts if sp._is_text(out.get("path")) else []:
            title = str(part.get("name")).strip()
            heading = title if title.startswith("#") else heading
            if title == name or sp._gives_verdict(part):
                held.append((sp._file_key(_plain(out["path"], up), up), heading, title))
    # The lint asks for a part of the verdict. When none has its name, any part that gives a verdict can be the one.
    held = [row for row in held if row[2] == name] or held
    columns = [column.strip() for column in verdict["evidence"]] if sp._is_texts(verdict.get("evidence")) else []
    for at, step in sp._located(other["task"], "steps", where):
        for spot, read in sp._located(step, "reads", at):
            part, path = str(read.get("part") or "").strip(), read.get("path")
            key = sp._file_key(_plain(path, other), other) if sp._is_text(path) else None
            if any(key == file and (not part or names(part, name) or names(part, title) or (
                    heading and names(part, heading) and not any(names(part.replace(heading, ""), column) for column in columns))) for file, heading, title in held):
                errors.append(f"{spot}: this read shows the verdict {name} of {own}, and the task judges the same evidence as its second judge. "
                              "Name in 'part' only the evidence")


def _agents(_spec, _config, root, tasks, errors, _notes):
    """No task has a lower model than the `min_agent` of a repository that it writes into. A task that has started keeps its model."""
    import scaffold_plan as sp
    order = tuple(reversed(sp.AGENTS))
    for kind, where, up in tasks:
        agent = up["task"].get("agent") if kind == "task" else None
        if agent not in order or not up["pending"]:
            continue
        refused = set()
        for out in sp._rows(up["task"], "outputs"):
            for path in (_plain(out[key], up) for key in ("path", "moved_from") if sp._is_text(out.get(key))):
                key = sp._file_key(path, up)
                place, entry = sp._repo_of(key, up) or (None, {})
                lowest = entry.get("min_agent")
                if key.startswith("{") or lowest not in order or order.index(agent) >= order.index(lowest) or place in refused:
                    continue
                if root and repository_of(os.path.join(root, os.path.expanduser(key))) != repository_of(os.path.join(root, os.path.expanduser(entry["path"]))):
                    continue  # the rule on repositories asks for an entry of its own
                refused.add(place)
                errors.append(f"{where}: 'agent' is {agent}, and the task writes {path}. The entry of `repos` for {entry['path']} asks for "
                              f"{lowest} or higher in 'min_agent'")


def _names_of_today(spec, config):
    """The names of all sprint and session folders that a build of this spec writes into."""
    import scaffold_plan as sp
    sprints = sp._rows(spec, "sprints")
    return sp._folder_names("Sprint", sprints, config).union(*(sp._folder_names("Session", sp._rows(sprint, "sessions"), config) for sprint in sprints))


def moved_outputs(spec, config, _root, _tasks, errors, _notes):
    """The outputs of a renamed session stand in the folder that has its new name. Else each later task would read them as absent."""
    import scaffold_plan as sp
    from plan_fields import _each
    plan = sp._plan_folder(spec, config)
    if not plan or not plan.is_dir():
        return
    for at, sprint in _each(spec, "sprints"):
        for spot, session in _each(sprint, "sessions"):
            if not (sp.is_int(sprint.get("number")) and sp.is_int(session.get("number"))):
                continue
            today = plan / sp._folder_name("Sprint", sprint, config) / sp._folder_name("Session", session, config)
            for old in sorted(plan.glob(f"Sprint-{sprint['number']:02d}-*/Session-{session['number']:02d}-*/Outputs")):
                names = [path.relative_to(old).as_posix() for path in sorted(old.rglob("*")) if path.is_file() and path.name != ".gitkeep"]
                left = [name for name in names if not (today / "Outputs" / name).exists()] if old.parent != today else []
                if left:
                    errors.append(f"{at}.{spot}: {len(left)} output(s) of this session, such as {left[0]}, stand in {old.relative_to(plan).as_posix()}/, and the session has the folder "
                                  f"{today.relative_to(plan).as_posix()}/ now. Move them into its Outputs/ folder, so that a later task finds them")


def _place(text, spec, folder):
    """(kind, object or None) of the task, session or sprint of this plan that an id names, or None."""
    import scaffold_plan as sp
    abbrev = f"{spec.get('abbrev')}{'-META' if spec.get('meta') else ''}"
    form = PLACE_RE.fullmatch(text if text.startswith(f"{abbrev}-") else f"{abbrev}-{text}")
    if not form or form[1] != abbrev or (form[4] and not text.startswith(abbrev)):
        return None
    numbers = [int(n) for n in form.groups()[1:] if n]
    rows, found = sp._rows(spec, "sprints"), None
    for number, below in zip(numbers, ("sessions", "tasks", "steps"), strict=False):
        found = next((row for row in rows if row.get("number") == number), None)
        if found is None:
            break
        rows = sp._rows(found, below)
    return (("sprint", "session", "task")[len(numbers) - 1], found) if found is not None or sp._task_on_disk(folder, numbers) else None


def _is_complete(numbers, found, folder, wanted=()):
    """The Recovery files show each task of a sprint, a session or a task as complete, and the spec plans no other one there.

    `wanted` holds the folder names of the plan of today, because a renamed sprint leaves its old Recovery files behind.
    """
    import scaffold_plan as sp
    sessions = sp._on_disk(sp._on_disk(folder, sp.SPRINT_FOLDER_RE, wanted).get(numbers[0]), sp.SESSION_FOLDER_RE, wanted)
    planned = {_hashable(row.get("number")): row for row in ([found] if len(numbers) == 2 and found else sp._rows(found or {}, "sessions") if len(numbers) == 1 else [])}
    wanted = {numbers[1]} if len(numbers) > 1 else {*sessions, *planned}
    for number in wanted:
        statuses = sp._recovery_statuses(sessions.get(number))
        rows = [numbers[2]] if len(numbers) > 2 else [*statuses, *(_hashable(row.get("number")) for row in sp._rows(planned.get(number, {}), "tasks"))]
        if not rows or any(statuses.get(row) not in CLOSED_STATUSES for row in rows):
            return False
    return bool(wanted)


# Why nobody can send work to a receiver: the reason, and whether it is missing or complete.
Fault = namedtuple("Fault", "reason missing")


class _Receivers:
    """Look up the backlog items, plans, sprints, sessions and tasks that receive work."""

    def __init__(self, spec, config, folder, notes):
        self.spec, self.config, self.folder, self.notes = spec, dict(config or {}), folder, notes
        self.abbrev = f"{spec.get('abbrev')}{'-META' if spec.get('meta') else ''}"
        if self.config.get("_backlog_dir"):
            self.config.setdefault("_archive_dir", Path(self.config["_backlog_dir"]) / "Archive")

    def item(self, name):
        """(the status of a backlog item, the fault that refuses it), each one or None."""
        from parse_backlog import find_item_file
        from parse_plans import normalize_status
        from score_backlog import read_item_for_report
        if not self.config.get("_backlog_dir"):
            self._note(f"nobody looked up {name}, because the config names no backlog folder")
            return None, None
        path = find_item_file(name, self.config)
        if path is None:
            return None, Fault(f"no file of the backlog folder {Path(self.config['_backlog_dir']).as_posix()} belongs to it", True)
        status = normalize_status(str(read_item_for_report(path).get("status") or "").upper())
        if status is None:
            self._note(f"nobody knows whether {name} is open, because {path.name} states no status")
        return status, Fault(f"it has the status {status}", False) if status in CLOSED_STATUSES else None

    def place(self, name):
        """The fault of a sprint, a session or a task, or None."""
        import scaffold_plan as sp
        form = PLACE_RE.fullmatch(name if PLACE_RE.fullmatch(name) else f"{self.abbrev}-{name}")
        if not form:
            return None  # the lint reports the wrong form of the abbreviation
        numbers = [int(n) for n in form.groups()[1:] if n]
        kind, found, folder, wanted = ("sprint", "session", "task")[len(numbers) - 1], None, self.folder, ()
        if form[1] == self.abbrev:
            place = _place(name, self.spec, folder)
            if place is None:
                return Fault(f"the plan has no such {kind}", True)
            found, wanted = place[1], _names_of_today(self.spec, self.config)
        elif self.config.get("_plans_dir"):
            files, statuses = self._plans(form[1])
            if not files:
                return None if statuses else Fault(f"no plan has the abbreviation {form[1]}", True)
            # The two halves of a plan share the abbreviation, and each one has a first sprint.
            own = [path.parent for path in files if path.name == f"{form[1]}-Master-Plan.md"]
            folder = next((path for path in own if sp._task_on_disk(path, numbers)), None)
            if folder is None:
                return Fault(f"the plan {form[1]} has no such {kind}", True)
        else:
            self._note(f"nobody looked up {name}, because the config names no plans folder")
            return None
        if not _is_complete(numbers, found, folder, wanted):
            return None
        return Fault("it is complete" if kind == "task" else "each of its tasks is complete", False)

    def plan(self, name):
        """The fault of a plan, or None."""
        if name in (self.spec.get("plan_name"), self.spec.get("abbrev"), self.abbrev):
            return None
        if not self.config.get("_plans_dir"):
            self._note(f"nobody looked up {name}, because the config names no plans folder")
            return None
        files, statuses = self._plans(name)
        if not files and not statuses and not (re.fullmatch(r"\w[\w.-]*", name) and (Path(self.config["_plans_dir"]) / name).is_dir()):
            return Fault("no plan, no sprint of this plan and no backlog item has this name", True)
        return Fault(f"it has the status {statuses[0]}", False) if statuses and all(status in CLOSED_STATUSES for status in statuses) else None

    def _plans(self, name):
        """(the Master Plans, the statuses of these and of the rows in the plans index) of a plan by its name or its abbreviation."""
        from constants import PLAN_BUILD_DIRNAME
        from parse_plans import parse_index_table, read_master_plan_fields
        from plan_preflight import MASTER_PLAN_RE
        plans, files, statuses = Path(self.config["_plans_dir"]), [], []
        for path in sorted(plans.rglob("*Master-Plan.md")) if plans.is_dir() else ():
            held, parts = MASTER_PLAN_RE.match(path.name), path.parent.relative_to(plans).parts
            if held and PLAN_BUILD_DIRNAME not in parts and (name in parts or name in (held[1], path.name.partition("-Master-Plan")[0])):
                files.append(path)
                statuses.append(read_master_plan_fields(path).status_token)
        index = self.config.get("_plans_index")
        if not files and index and Path(index).is_file():  # a registered plan can stand in the index alone
            rows = parse_index_table(Path(index).read_text(encoding="utf-8-sig")).rows
            statuses += [row.status_token for row in rows if name == row.abbrev or name in Path(row.path).parts]
        return files, statuses

    def _note(self, line):
        if line not in self.notes:
            self.notes.append(line)

    def test(self, where, key, name, fault, errors):
        """Add the error for one name, with what to do about it."""
        if fault:
            errors.append(f"{where}: '{key}' names {name}, and {fault.reason}. " + (
                "Remove it" if key == "resolves" else "Name a task of the plan, or write `none, <reason>`" if key == "wired_at" else "Name an open plan, sprint or backlog item" if key == "owed_to" else "Name an open task, or `stop`"))


def _receivers(spec, config, _root, tasks, errors, notes):
    """The backlog item, the plan or the task that `resolves`, `owed_to` or a `then` names exists and is open, and the task in `wired_at` exists."""
    import scaffold_plan as sp
    look = _Receivers(spec, config, tasks[0][2]["site"].folder if tasks else None, notes)
    _resolved(spec, look, errors)
    for at, item in sp._located(spec, "items", "plan"):
        if not sp._is_text(item.get("owed_to")):
            continue
        text = item["owed_to"].strip()
        name = re.split(r"[\s:,;()]", text, maxsplit=1)[0]
        if item_id := ITEM_RE.match(name):
            name = item_id[0]
            fault = look.item(name)[1]
        elif PLACE_RE.fullmatch(name) or re.fullmatch(r"S\d+(?:-\d+)?", name):
            fault = look.place(name)
        else:
            fault = look.plan(name)
        look.test(at, "owed_to", name or text, fault, errors)
    for where, up in ((where, up) for kind, where, up in tasks if kind == "task" and up["pending"]):
        for at, change in sp._located(up["task"], "changes", where):
            for caller in [caller_of(_plain(entry, up)) for entry in change["wired_at"]] if sp._is_texts(change.get("wired_at")) else []:
                if caller and caller.task and (change.get("kind") != "design" or caller.task.startswith(f"{look.abbrev}-")):
                    fault = look.place(caller.task)
                    look.test(at, "wired_at", caller.task, fault if fault and fault.missing else None, errors)
    for where, own, row, live in _outcomes(spec, tasks):
        for name in dict.fromkeys(RECEIVER_RE.findall(row["then"])):
            if name not in own:
                fault = look.item(name)[1] if ITEM_RE.fullmatch(name) else look.place(name)
                if live or (fault and fault.missing):
                    look.test(where, "then", name, fault, errors)


def _outcomes(spec, tasks):
    """(where, the ids of the tasks that decide, outcome, whether one of them has not started) for each outcome with a `then`."""
    import scaffold_plan as sp
    deciders, found = {}, []
    for kind, where, up in tasks:
        if kind == "task":
            one = [(sp._numbered_id(up, up["task"]), up["pending"])]
            for verdict in sp._rows(up["task"], "verdicts"):
                deciders.setdefault(id(sp._word_list(verdict, up)), []).extend(one)
            found += [(at, criterion, one) for at, criterion in sp._located(up["task"], "criteria", where)]
    found += [(at, fact, deciders.get(id(fact), [])) for at, fact in sp._located(spec, "facts", "plan")]
    for sprint_at, sprint in _each(spec, "sprints"):
        for session_at, session in _each(sprint, "sessions"):
            inside = [("", up["pending"]) for kind, _where, up in tasks if kind == "task" and up["session"] is session]
            found += [(at, gate, inside) for at, gate in sp._located(session, "gates", f"{sprint_at}.{session_at}")]
    for at, obj, by in found:
        own = {name for name, _pending in by} if len(by) == 1 else set()
        for spot, row in sp._located(obj, "outcomes", at):
            if sp._is_text(row.get("then")):
                yield spot, own, row, any(pending for _name, pending in by)


def _resolved(spec, look, errors):
    """Each backlog item that the plan closes is open, and so stands each open sub-item of a decomposed one in the list."""
    from markdown_parser import normalize_id
    from parse_backlog import blocking_rows_map, find_item_file
    from score_backlog import read_item_for_report, ready_to_close_block
    if version_of(spec) == 1:
        return  # an old plan can have closed its items since
    given = spec.get("resolves")
    texts = [text for text in (given if isinstance(given, list) else [given]) if isinstance(text, str) and text.strip()]
    text = ", ".join(texts)
    if not text or re.match(r"\s*(?:none|n/a)\b", text, re.IGNORECASE):
        return
    names = list(dict.fromkeys(ITEM_RE.findall(text)))
    if not names:
        errors.append(f"plan: 'resolves' names no backlog item by its id, such as `BB-{{NNN}}`, or `none`, got {json.dumps(text, ensure_ascii=False)}")
    if re.search(rf"{ITEM_RE.pattern}\s*(?:to|through|and|,|-|–|\.\.\.?)\s*\d+\s*(?:[,;.)]|$)|{ITEM_RE.pattern}\s*(?:to|through|-|–|\.\.\.?)\s*(?:BB|BLI)-\d", text):
        errors.append(f"plan: 'resolves' must name each item by its full id, because nobody reads a range or a number alone, got {json.dumps(text, ensure_ascii=False)}")
    rows, listed = None, {normalize_id(name) for name in names}
    for name in names:
        status, fault = look.item(name)
        look.test("plan", "resolves", name, fault, errors)
        if fault or status is None or not look.config.get("_index_path"):
            continue
        rows = blocking_rows_map(look.config) if rows is None else rows
        blocking = rows.get(normalize_id(name))
        parent = ready_to_close_block(read_item_for_report(find_item_file(name, look.config)), blocking)
        for sub in parent["sub_items"] if parent else ():
            if dict(blocking)[sub] not in CLOSED_STATUSES and normalize_id(sub) not in listed:
                errors.append(f"plan: 'resolves' names {name}, and its sub-item {sub} is open and stands in no `resolves`. Add {sub}, or close it first")


# The rules of `resolve`, in their order. Each one takes the spec, the config, the project root, the walk over the tasks,
# and the lists of errors and notes.
RULES = (_ids, _repositories, moved_outputs, _paths, parts, promises, quoted_statements, _verdicts, _agents, _receivers, callers, outcomes, item_cover, served, writers, evidence, code_proofs, effects, named_files, readers, turns,
         limits, modes, blind_tasks, gate_answers, own_commits, dependencies, made_values, read_by, assumptions, untouched_outputs, blind_reads, shared_deliverables, tree_checks,
         live_schema, reviews, destructive_order)
