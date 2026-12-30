#!/usr/bin/env python3
"""Mark each value that the work of another task moves, and refuse a git command whose base moves.

Two rules of `derive`:

* drift_words: a claim or a fact moves when its command reads a file that another task writes, or names a number series that another task
  has in `takes`. A command that only lists names, such as `ls`, moves with a new, moved or deleted file and not with an edit. For a claim
  each other task counts. For a fact a task counts when some other one uses the fact, but never the task in `made_by`. The order of the tasks
  does not matter, and a completed task moves nothing any more. `on_drift` becomes `halt` when a `path`, a `split`, `stops` or a criterion
  cites the value, and `substitute` otherwise. Another typed word needs its reason, as in `pinned because <reason>`, which stays in the text.
  A typed number, commit or next id in `expect` of a check or a run is refused when it comes from such a value: `expect_from` cites it, or the
  command itself reads what another task writes. In a text of `has` only a count of tests, files, items or lines is such a number. A limit, a 0, one hit of a search, and a number whose `expect_from` names a source that stays
  do not come from it.
* git_bases: a typed `git diff`, `git log` or `git show` holds `{base}`, or a full commit id that stands in a fact, in front of its paths. An
  `expect` with `same as base` counts too. `git diff --no-index` compares two files and needs none. A claim or a fact that records the last commit with
  `git log -1` needs none either. Only a check and a run can hold `{base}`, so the message for a claim or a fact names the commit id.

`moved_after(spec, row, task)` names the last task before a task that moves a value, for the mark in a text.

What they cannot see: a file that a program opens and its command does not name, and a list of files that a pipe hands on.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import fnmatch
import os
import posixpath
import re
from collections import namedtuple
from pathlib import Path

from plan_fields import CITATION_RE, _each, _objects, _plain, _spread, version_of

# One write of a task: `new` for a file that comes or goes, `edit` for one that stays. A series has the kind `number` and its name as the key.
Write = namedtuple("Write", "task key kind")
# What a command reads: a path, whether only the names count, whether the folders below count, whether a search reads it, the pattern of the names,
# and the place of the command in its text.
Look = namedtuple("Look", "key names deep search form part", defaults=(None, None))
DRIFT_RE = re.compile(r"(substitute|halt|pinned)\b(?:\s+because\s+(\S.*))?.*", re.DOTALL)
LISTERS = {"ls", "dir", "find", "tree", "get-childitem", "gci"}
# Programs beside the settings of a shell whose paths say nothing about what another program of the line opens.
IDLE = {"pwd", "mkdir", "md", "rm", "rmdir", "touch", "chmod", "sleep", "date"}
SERIES_RE = re.compile(r"\b(?:next|free|highest|last|max|ids?|numbers?)\b", re.IGNORECASE)
NO_NAME = {"the", "of", "a", "an", "id", "number", "serie", "next", "free", "in", "for"}
NUMBER_RE = re.compile(r"\s*(=|>=|<=)\s*(-?\d+(?:\.\d+)?)\s*")
# A count of tests or files in a printed line. Nobody can tell what another number there counts.
COUNTED_RE = re.compile(r"(?<![\w.,:/-])(\d{1,9}) (?:passed|failed|skipped|deselected|(?:tests?|files?|items?|lines?)\b)")
COMMIT_RE = re.compile(r"(?<![\w-])(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}(?![\w-])")
NEXT_ID_RE = re.compile(r"(?<![\w-])[A-Z][A-Z0-9]*-?\d+(?![\w-])")
FULL_ID_RE = re.compile(r"(?<![\w-])(?:[0-9a-f]{64}|[0-9a-f]{40})(?![\w-])")
BASE_RE = re.compile(r"(?<!\{)\{base\}(?!\})")
COMPARES = ("diff", "log", "show")
WITHOUT_BASE = ("claim", "fact", "item check")  # the lint refuses `{base}` in their commands
ONE_COMMIT_RE = re.compile(r"(?<!\S)(?:-1|-n ?1|--max-count[= ]1)(?!\S)")
CHANGES_RE = re.compile(r"(?<!\S)(?:-p|-u|--patch|--(?:stat|numstat|shortstat|dirstat|name-only|name-status|raw|summary|compact-summary)(?:=\S*)?)(?!\S)")
# The keys beside `command` that hold a whole command.
OTHER_COMMANDS = {"output": ("made_by",), "criterion": ("items_from",), "change": ("keeps_from",), "effect": ("undo", "control"), "verdict": ("recompute",)}


# ---- what each task writes

def _around(spec, tasks=()):
    """`up` of each task in the order of the spec. The walk gives those of version 2, and `tasks` is this walk."""
    import scaffold_plan as sp
    known = {id(up["task"]): up for kind, _where, up in tasks if kind == "task"}
    site = tasks[0][2]["site"] if tasks else sp.Site(None, None, [])
    for _at, sprint in _each(spec, "sprints"):
        for _spot, session in _each(sprint, "sessions"):
            for _place, task in _each(session, "tasks"):
                yield known.get(id(task)) or {"config": None, "plan": spec, "sprint": sprint, "session": session, "task": task, "folder": None, "site": site}


def _writes(around):
    """Each `Write` of the tasks that are not complete."""
    import scaffold_plan as sp
    done, found = {act.task for up in around for act in up["site"].acts if act.done}, []
    for up in around:
        task, own = up["task"], []
        name = sp._numbered_id(up, task)

        def add(path, kind, up=up, own=own, name=name):
            own.append(Write(name, sp._file_key(_plain(path, up), up), kind))

        if version_of(up["plan"], up["session"]) == 1:
            for path in task["outputs"] if sp._is_texts(task.get("outputs")) else []:
                add(sp.role_spellings(sp.plain_path(sp._clean_file_cell(path)), up["site"].root or Path.cwd())[-1] or path, "new")
        for out in sp._rows(task, "outputs"):
            if sp._is_text(out.get("path")):
                # A task that edits a folder can add files to it.
                add(out["path"], "edit" if out.get("action") == "edit" and sp.path_kind(out["path"]) != "folder" else "new")
                for path in (*([out["moved_from"]] if out.get("action") == "move" and sp._is_text(out.get("moved_from")) else []), *sp._split_paths(out)):
                    add(path, "new")
        own += [Write(name, take["name"], "number") for take in sp._rows(task, "takes") if take.get("kind") == "number" and sp._is_text(take.get("name"))]
        found += own if name not in done else []
    return found


# ---- what a command reads

BUILD_VERBS = {"build", "test", "compile", "bundle"}
# Tools that build or test with one of these words behind them, and tools that do nothing else.
BUILD_TOOLS = {"vite", "next", "nuxt", "astro", "ng", "nx", "turbo", "parcel", "playwright", "cypress", "node", "docker-compose", "uv", "poetry", "hatch"}
ONLY_BUILD = {"build", "webpack", "rollup", "esbuild"}


def _builds(words):
    """A program builds, tests or runs the project of its folder, and does not only tell about itself."""
    from plan_take_rules import WHOLE_TREE, _name, _program_words
    words = _program_words(list(map(str, words)))
    verbs = WHOLE_TREE.get(_name(words)) or ((("build",), ("compose",)) if _name(words) == "docker" else ())
    if {"--version", "--help"} & set(words) or (verbs != ((),) and re.fullmatch(r"-[vVh]|version|help", " ".join(words[1:]))):
        return False
    if verbs:
        return _name(words) != "docker" or tuple(words[1:2]) in verbs
    words = words[1:] if _name(words) in ("npx", "bunx", "pnpx") else words
    verb = words[1] if len(words) > 1 else ""
    return (_name(words) in BUILD_TOOLS and verb.lstrip("-") in BUILD_VERBS) or (_name(words) in ONLY_BUILD and (not verb or verb.startswith("-") or verb in BUILD_VERBS))


def _looks(command, row, up, *, folders=False):
    """Each `Look` of a command. `up["task"]` gives its folder and its shell. With `folders` the folder of a `cd` counts too when a program builds or tests in it
    and no command of the line names a path, because nobody knows which of its files this program opens."""
    import scaffold_plan as sp
    from plan_output_rules import _folder, _name_of, _operands, _parts, _words_of
    from plan_take_rules import SETTINGS, _whole_tree
    found, base, entered, inside, is_named = [], _folder(row, up), False, [], False
    for k, part in enumerate(_parts(command, up, row)):
        words = sp._listed(_words_of(part))
        program, folder, names, deep, search, form = _name_of(words), sp._in_folder(base, part.folder), False, True, False, None
        if words[:2] == ["git", "grep"] or program in sp._SEARCHES:
            kind = "git" if program == "git" else "rg" if program == "rg" else "grep"
            flags, paths = sp._search_words(words[1 + (kind == "git"):], kind)
            search = True
            if not paths and part.before not in sp.PIPES and (kind != "grep" or {"-r", "-R"} & set(flags)):
                paths = ["."]
        elif program in LISTERS or words[:2] == ["git", "ls-files"]:
            rest = words[1 + (program == "git"):]
            if program == "find":
                stop = next((k for k, word in enumerate(rest) if re.match(r"-\D|[(!]", word)), len(rest))
                paths = rest[:stop]
                wanted = [str(rest[k + 1]) for k, word in enumerate(rest[:-1]) if word in ("-name", "-iname") and rest[k - 1:k] not in (["!"], ["-not"])]
                form = wanted[0] if len(wanted) == 1 and "-o" not in rest else None
            else:
                paths = _operands(rest, {"-filter", "-I"})
            names, paths = True, paths or ["."]
            deep = program in ("find", "tree", "git") or any(re.fullmatch(r"-\w*R\w*|--recursive|-[Rr]ecurse", word) for word in rest)
        elif words and program not in ("echo", "printf", "cd") and _whole_tree(list(map(str, words)), []):
            paths = ["."]
        else:
            paths = [word.partition("=")[2] if word.startswith("-") else word for word in words] if program not in ("echo", "printf", "cd", "pushd", "popd") else []
        paths = [name for word in paths if word for name in sp._members(word)] if words else []
        entered = entered or program in ("cd", "pushd")
        if words and program not in SETTINGS | IDLE | {"tee"}:
            inside += [folder] if entered and part.folder and _builds(words) else []
            is_named = is_named or any(sign == "<" for sign, _target in part.redirects) or any(
                sp._is_path_word(word) for word in (paths if names or search else words[1:]) if not word.startswith("-"))
        for path in [*paths, *(target for sign, target in part.redirects if sign == "<")]:
            text = str(path).split("::")[0]
            if text and not re.search(r"[\s'\"]", text):
                key = sp._file_key(sp._in_folder(folder, text), up)
                # A star of git goes through the folders.
                found.append(Look(re.sub(r"\*+", "**", key) if program == "git" else key, names, deep, search, form, k))
    return found + [Look(key, False, True, False) for key in dict.fromkeys(sp._file_key(folder, up) for folder in inside) if folders and not is_named]


def _touches(look, write, root):
    """A write changes what a command reads."""
    from plan_derive_rules import _glob_re
    from scaffold_plan import _below
    if write.kind == "number" or (look.form and not write.key.endswith("/") and "." in posixpath.basename(write.key) and not fnmatch.fnmatch(posixpath.basename(write.key), look.form)):
        return False
    if re.search(r"[*?]", look.key):
        return (write.kind == "new" or not look.names) and _glob_re(look.key).fullmatch(write.key) is not None
    outside = write.key.startswith("../") or os.path.isabs(write.key)
    rest = (None if outside else f"/{write.key}") if look.key == "." else _below(write.key, look.key)
    if rest is None:
        return _below(look.key, write.key) is not None and (write.kind == "new" or not look.names)
    if not look.names:
        return True
    first = rest.lstrip("/").partition("/")
    shown = look.deep or not first[1] or (root is not None and not (root / look.key / first[0]).exists())
    return write.kind == "new" and shown


def _in_series(text, name):
    """A text asks for the next number of a series: it holds each word of the name, and a word for a number."""
    words = [word.rstrip("s") for word in re.findall(r"[^\W\d_]+", name.lower())]
    words = [word for word in words if word not in NO_NAME]
    return bool(words) and SERIES_RE.search(text) is not None and all(re.search(rf"(?<![^\W_]){re.escape(word)}", text, re.IGNORECASE) for word in words)


def _movers(row, command, up, writes, root):
    """{the id of each task that moves what a command prints: whether it takes a number}."""
    looks, found = _looks(command, row, up), {}
    text = " ".join([command, *(row[key] for key in ("counted", "statement") if isinstance(row.get(key), str))])
    for write in writes:
        if write.kind == "number" and _in_series(text, write.key):
            found[write.task] = True
        elif any(_touches(look, write, root) for look in looks):
            found.setdefault(write.task, False)
    return found


# ---- the values

def _cites(value, name):
    from scaffold_plan import _spec_strings
    return any(f"{kind}:{key}" == name for text in _spec_strings(value, skip=None) for kind, key in CITATION_RE.findall(text))


def _halts(task, name):
    """A path, a split, a stop or a criterion of the task cites the value."""
    from scaffold_plan import _rows
    outputs = _rows(task, "outputs")
    paths = [[row.get(key) for row in outputs for key in ("path", "moved_from", "split")], [read.get("path") for step in _rows(task, "steps") for read in _rows(step, "reads")]]
    return any(_cites(part, name) for part in (*paths, task.get("stops"), task.get("criteria")))


def _value_movers(row, name, own, around, writes, root):
    """The ids of the tasks that move a value. `own` is `up` of the task of a claim, and None for a fact."""
    from scaffold_plan import _is_text, _numbered_id, _rows
    if not _is_text(row.get("command")):
        return []
    if own:
        me = _numbered_id(own, own["task"])
        return [task for task in _movers(row, row["command"], own, writes, root) if task != me]
    if not around:
        return []
    users = {_numbered_id(up, up["task"]) for up in around if _cites(up["task"], name)
             or any(out.get("names_from") == row.get("id") for out in _rows(up["task"], "outputs"))}
    maker = str(row.get("made_by") or "").split(" ")[0]
    found = _movers(row, row["command"], {**around[0], "task": {}}, writes, root)
    return [task for task in found if task != maker and users != {task}]


def moved_after(spec, row, task):
    """The id of the last task in front of a task that moves a claim or a fact, or None."""
    from scaffold_plan import _numbered_id, _rows
    around = list(_around(spec))
    at = next((k for k, up in enumerate(around) if up["task"] is task), None)
    if at is None:
        return None
    claim = any(row is claim for claim in _rows(task, "claims"))
    movers = _value_movers(row, f"fact:{row.get('id')}", around[at] if claim else None, around, _writes(around), None)
    return next((name for up in reversed(around[:at]) if (name := _numbered_id(up, up["task"])) in movers), None)


def drift_words(spec, _config, root, tasks, _last, errors, _notes):
    """`on_drift` of each claim and fact that other work moves, and the typed values in `expect` that come from one."""
    import scaffold_plan as sp
    around = list(_around(spec, tasks))
    writes, moving = _writes(around), {}
    rows = [(at, fact, None, f"fact:{fact.get('id')}") for at, fact in sp._located(spec, "facts", "plan")]
    own_rows = {id(up["task"]): [(at, claim, up, f"claim:{claim['id'] if sp._is_text(claim.get('id')) else f'K{k}'}")
                                 for k, (at, claim) in enumerate(sp._located(up["task"], "claims", where), 1)] for kind, where, up in tasks if kind == "task"}
    for at, row, own, name in [*rows, *(entry for entries in own_rows.values() for entry in entries)]:
        found = _value_movers(row, name, own, around, writes, root)
        if not found:
            continue
        moving[id(own["task"]) if own else None, name] = found
        users = [own["task"]] if own else [up["task"] for up in around]
        word = "halt" if any(_halts(task, name) for task in users) else "substitute"
        form = DRIFT_RE.fullmatch(row["on_drift"]) if sp._is_text(row.get("on_drift")) else None
        if not sp._has(row, "on_drift"):
            row["on_drift"] = word
        elif form and form[1] != word and not form[2]:
            errors.append(f"{at}: 'on_drift' is {form[1]}, and the build computes {word}, because the value moves with the work of {', '.join(found)}. Remove the typed value, "
                          f"or give its reason: `{form[1]} because <reason>`")
    for kind, where, up in tasks:
        if kind == "task":
            for at, step in sp._located(up["task"], "steps", where):
                for spot, run in sp._located(step, "runs", at):
                    _typed_values(run, spot, up, writes, moving, root, errors)
            for at, criterion in sp._located(up["task"], "criteria", where):
                for spot, check in sp._located(criterion, "checks", at):
                    _typed_values(check, spot, up, writes, moving, root, errors)


def _typed_values(row, where, up, writes, moving, root, errors):
    """Refuse a typed value in `expect` that the work of another task moves."""
    import scaffold_plan as sp
    task, texts = up["task"], [text for text in sp._spec_strings(row.get("expect"))]
    command = row["command"] if sp._is_text(row.get("command")) else sp._claimed_command(row, up)
    if not command or not texts:
        return
    source = str(row.get("expect_from") or "")
    cited = [f"{kind}:{name}" for kind, name in CITATION_RE.findall(source)]
    behind = [name for ref in cited for name in moving.get((id(task) if ref.startswith("claim:") else None, ref), ())]
    movers = {name: number for name, number in _movers({**row, "counted": None}, command, up, writes, root).items() if name != sp._numbered_id(up, task)}
    searches = any(look.search for look in _looks(command, row, up))
    typed = _spread(command, up)
    for text in texts:
        number, quoted = NUMBER_RE.fullmatch(text), re.fullmatch(r'\s*(?:has|not)\s+"(.*)"\s*', text, re.DOTALL)
        words = CITATION_RE.sub("", quoted[1]) if quoted else ""
        counts = [number[2]] if number else COUNTED_RE.findall(words)
        value = next((n for n in counts if float(n) != 0), None)
        if value and not behind and (_stays(source, cited, up, writes, root) or (number and number[1] != "=") or (searches and float(value) == 1)):
            value = None
        found = behind or list(movers)
        if not value and quoted and any(movers.values()):
            value, found = next((m[0] for m in NEXT_ID_RE.finditer(words) if m[0] not in typed), None), [name for name, takes in movers.items() if takes]
        if value and found:
            errors.append(f"{where}: 'expect' holds the typed {value}, and this value moves with the work of {', '.join(dict.fromkeys(found))}. Give the command to a claim or a fact, "
                          "and cite it, as in `= {claim:K1}`")
            return
        commit = COMMIT_RE.search(words)
        if commit and commit[0] not in typed and any(part.bare[:1] == ["git"] for part in sp._scan(typed, sp._is_powershell(row, task)).parts):
            errors.append(f"{where}: 'expect' holds the commit {commit[0]}, which moves with the next commit. Hold it in a claim or a fact with its command, and cite it, as in "
                          "`has \"{fact:<id>}\"`")
            return


def _stays(source, cited, up, writes, root):
    """`expect_from` names where the number comes from, and no other task moves that."""
    import scaffold_plan as sp
    if cited or re.search(r"\bitems\b", source):
        return True
    paths = [word.rstrip(".:") for word in sp._words_of(_plain(source, up)) if sp._is_path_word(word)]
    looks = [Look(sp._file_key(path, up), False, True, False) for path in paths]
    me = sp._numbered_id(up, up["task"])
    return bool(looks) and not any(_touches(look, write, root) for look in looks for write in writes if write.task != me)


# ---- the base of a git command

def git_bases(spec, config, _root, _tasks, _last, errors, _notes):
    """Each typed comparison of git starts at the base commit of the session or at a commit that a fact holds."""
    import scaffold_plan as sp
    facts = sp._rows(spec, "facts")
    fixed = {match for fact in facts for text in sp._spec_strings(fact.get("value")) for match in FULL_ID_RE.findall(text)}
    late = {f"{{fact:{fact.get('id')}}}" for fact in facts if fact.get("kind") in ("measured", "handoff") and not sp._has(fact, "value")}
    given = {" ".join(entry[key].split()) for repo in sp._rows(config or {}, "repos") for entry in sp._rows(repo, "generated") for key in ("command", "check") if sp._is_text(entry.get(key))}
    for where, kind, obj, up in _objects(spec, "plan", "plan"):
        if any(re.match(r"\s*same as base\b", text) for text in sp._spec_strings(obj.get("expect"))):
            continue
        for key in ("command", *OTHER_COMMANDS.get(kind, ())):
            if not sp._is_text(obj.get(key)) or " ".join(obj[key].split()) in given:
                continue
            verb = _moving_base(_plain(obj[key], {"plan": spec}), sp._is_powershell(obj, up.get("task")), fixed, late, records=kind in ("claim", "fact"))
            if verb:
                path = ":<path>" if verb == "show" else " -- <path>"
                told = f"Write a full commit id that stands in a fact, as in `git {verb} {{fact:<id>}}{path}`" if kind in WITHOUT_BASE else (
                    f"Write `{{base}}`, as in `git {verb} {{base}}{path}`, or a full commit id that stands in a fact")
                errors.append(f"{where}: '{key}' runs `git {verb}` without a fixed base, so its result moves with the next commit. {told}")


def _records_commit(words):
    """`git log` prints one commit with its id, and nothing of its changes."""
    text = " ".join(words)
    forms = re.findall(r"(?<!\S)--(?:format|pretty)=(.*)", "\n".join(words))
    return words[1] == "log" and ONE_COMMIT_RE.search(text) is not None and not CHANGES_RE.search(text) and all(
        "%" not in form or re.search(r"%[Hh]", form.replace("%%", "")) for form in forms)


def _moving_base(command, powershell, fixed, late, records=False):
    """The verb of the first comparison without a fixed base, or None. With `records` a command may record the last commit."""
    import scaffold_plan as sp

    def holds(text):
        return BASE_RE.search(text) is not None or any(name in fixed for name in FULL_ID_RE.findall(text)) or any(name in text for name in late)

    names = set()
    for part in sp._scan(command, powershell).parts:
        words = [getattr(word, "outer", word) or word for word in part.words]
        names |= {m[1] for word in words if (m := sp.ASSIGN_RE.match(word)) and holds(word)}
        bare = [str(word) for word in part.bare]
        if bare[:1] != ["git"] or bare[1:2] == [] or bare[1] not in COMPARES or "--no-index" in bare or (records and _records_commit(bare)):
            continue
        front = bare[2:bare.index("--")] if "--" in bare else bare[2:]
        if not any(holds(word) or any(re.search(rf"\$\{{?{name}\b", word) for name in names) for word in front):
            return bare[1]
    return None
