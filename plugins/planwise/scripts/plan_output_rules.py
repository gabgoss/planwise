#!/usr/bin/env python3
"""Refuse an output that no step writes, no check reads or nobody uses, and a command that writes or spends without an entry.

`RULES` of `plan_resolve_rules.py` runs these rules behind its own, in this order. `named_files` of `plan_named_files.py` runs in front of `readers`:

* writers: each output has a step that writes it, through `holds[].from`, `changes[].step` or a `made_by` command that stands in
  `runs`. The source that `from` names behind its step is a read, a command or a check of that step. No step reads what only a later
  step of the task makes.
* evidence: each output, each part in `holds`, each change and each path in `items` has a check that reads it, in its own criterion.
  A check reads a file when its command names the file or a folder above it, when `proves` lists it, or when a `method` has it in
  `reads`. The pattern of a search is no file.
* code_proofs: a criterion that a change of a code file names has a check that is neither a text search nor a `method`, or a
  `static_because`.
* effects: a path that a command redirects into, copies or moves to, or removes stands in `outputs`, `takes` or `effects`. A command
  that starts a program of `repos[].paid` is the run of a `paid` or `live` effect, or a rehearsal that differs from this run. No check
  starts one. A NOTE names a command that holds the words of an entry and may start it, as in `ssh box <entry>`.
* readers: a file below `Outputs/` has a reader: a later task, an item of the kind `deliverable`, a user gate, or the answer to
  `who-reads`. No two tasks create one path.

The lint of `scaffold_plan.py` refuses a part of this too. `writers` and `code_proofs` add no second error at a place where it does.

What they cannot see: an operand such as `src` of a program that nobody knows; a write inside a script or by an option such as `-o`, which a
comparison of the files before and after a run shows; and a paid program behind another script.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import copy
import json
import os
import posixpath
import re

from plan_fields import _plain, _spread

# Programs that show or count text and run nothing.
TEXT_READERS = {"grep", "egrep", "fgrep", "zgrep", "rg", "awk", "gawk", "sed", "cat", "head", "tail", "wc", "cut", "sort", "uniq", "tr", "nl", "less", "more", "diff", "cmp",
                "comm", "jq", "yq", "select-string", "get-content", "measure-object"}
COPIERS = {"cp", "mv", "scp", "rsync", "copy", "move", "copy-item", "move-item"}
MOVERS = {"mv", "move", "move-item"}
FILE_WRITERS = {"tee", "tee-object", "out-file", "set-content", "add-content"}
# The options with a value behind them that is no path of the write.
OTHER_VALUES = {"truncate": {"-s", "--size", "-r", "--reference"}, "shred": {"-n", "--iterations", "-s", "--size"}, "rsync": {"-e", "--rsh"},
                "cp": {"-S", "--suffix"}, "mv": {"-S", "--suffix"}, "scp": {"-P", "-i", "-o", "-F", "-l", "-c", "-J", "-S"}}
OTHER_VALUES_PS = {"-filter", "-include", "-exclude", "-erroraction", "-encoding", "-value", "-width", "-inputobject"}
GLOB_RE = re.compile(r"[*?\[]|\{[^{}]*(?:,|\.\.)[^{}]*\}")
# Programs beside `READERS` of `plan_measured_rules.py` that only look a program up, install it or name it.
NAMES_ONLY = {"which", "where", "whereis", "type", "man", "whatis", "command", "get-command", "gcm", "get-help", "hash", "pip", "pipx", "apt", "apt-get",
              "choco", "winget", "scoop", "chmod", "icacls", "tar", "gzip", "zip", "unzip", "write-output", "write-host", "echo", "printf"}
# Package managers that also start programs, and their verbs that only name a package.
MANAGERS = {"npm", "pnpm", "yarn", "gh", "brew"}
PACKAGE_VERBS = {"install", "i", "ci", "add", "remove", "rm", "uninstall", "un", "view", "info", "show", "outdated", "search", "update", "upgrade", "list", "ls", "why"}
# The options with which a packer runs a command.
PACKER_RUNS_RE = re.compile(r"--(?:to-command|checkpoint-action|use-compress-program|info-script|new-volume-script|rmt-command|rsh-command|unzip-command)\b|-I|-TT$")
# The verbs of git that run a command of the caller.
GIT_RUNS = {"bisect", "rebase", "submodule", "filter-branch"}
# Commands of PowerShell that run the block behind them.
BLOCK_RUNNERS = {"start-job", "start-threadjob", "invoke-command", "icm", "foreach-object", "foreach", "%", "where-object", "?", "measure-command", "try", "do", "else"}
STARTERS = {"start-process", "saps", "start"}
START_SWITCHES = ("nonewwindow", "wait", "passthru", "usenewenvironment", "loaduserprofile", "whatif", "confirm")
# What a variable of PowerShell takes: `$x =`, `[string]$x=`, `$env:X +=`.
SETS_RE = re.compile(r"(?:\[[\w.\[\]]+\])?\$\{?[\w:]+\}?(?:\.\w+|\[[^\[\]]*\])*")


def _tasks(tasks):
    """(where, up, task) of each task, where `up` also holds the task."""
    return [(where, up, up["task"]) for kind, where, up in tasks if kind == "task"]


def _refused(rule, where, up):
    """The errors that a rule of the lint gives for a task."""
    errors = []
    rule(up["task"], where, errors, up)
    return errors


def _folder(row, up):
    from scaffold_plan import _is_text
    return next((_plain(obj["folder"], up) for obj in (row, up["task"]) if _is_text(obj.get("folder"))), "")


def _parts(command, up, row):
    import scaffold_plan as sp
    return sp._scan(_spread(command, up), sp._is_powershell(row, up["task"])).parts


def _words_of(part):
    """The words of a command from its program on, with the folder of the program, which `bare` leaves out."""
    return _from_program(part.words, part.bare)


def _from_program(typed, bare):
    import scaffold_plan as sp
    words = sp._launched(list(bare))
    # Behind `find ... -exec` the words of the inner command follow, so the last match counts and not the end.
    at = next((k for k in range(len(typed) - len(bare), -1, -1) if list(typed[k + 1:k + len(bare)]) == list(bare[1:])), None) if bare else None
    return typed[at:at + len(bare)] if words == bare and at is not None else words


# ---- the step that writes each output

def _runs(step, command, up):
    """A step runs a whole command: the same words, and the same redirects when the command has some."""
    import scaffold_plan as sp

    def spelled(text, row):
        return [(list(map(str, part.bare)), [list(map(str, pair)) for pair in part.redirects]) for part in _parts(text, up, row) if part.bare]

    for run in sp._rows(step, "runs"):
        if not sp._is_text(run.get("command")):
            continue
        given, wanted = spelled(run["command"], run), spelled(command, run)
        if wanted and any(all(words == own and (not signs or signs == other) for (own, signs), (words, other) in zip(wanted, given[k:], strict=False))
                          for k in range(len(given) - len(wanted) + 1)):
            return True
    return False


def _supplies(named, step, up):
    """The text behind `step <n>:` names a read, a command or a check of the step."""
    import scaffold_plan as sp
    named = _spread(named, up).strip().strip("`")
    words = named.split()
    for read in sp._rows(step, "reads"):
        if sp._is_text(read.get("path")) and (named.startswith(_plain(read["path"], up)) or sp._names_file(named, _plain(read["path"], up), up)):
            return True
    for run in sp._rows(step, "runs"):
        own = _spread(run["command"], up).split() if sp._is_text(run.get("command")) else []
        short, long = sorted((words, own), key=len)
        if short and any(long[k:k + len(short)] == short for k in range(len(long))):
            return True
        if len(words) == 1 and sp._is_path_word(named) and sp._names_file(" ".join(own), named, up):
            return True
    return any(re.search(rf"(?<![\w.]){re.escape(name.strip())}(?!\.?\w)", named) for name in sp._spec_strings(step.get("checks")))


def _written_by(out, task, up):
    """[(name of a part or a change or None, the numbers of its steps)] for what a task writes into an output."""
    import scaffold_plan as sp
    steps, found = sp._rows(task, "steps"), []
    if sp._is_text(out.get("made_by")):
        found.append((None, {k for k, step in enumerate(steps, 1) if _runs(step, out["made_by"], up)}))
    for part in sp._rows(out, "holds"):
        source = sp._step_of(part)
        found.append((str(part.get("name")).strip(), {source[0]} & set(range(1, len(steps) + 1)) if source else set()))
    for change in sp._rows(task, "changes"):
        if any(own is out for own in sp._home_outputs(change, task, up)):
            step = change.get("step")
            named = {step} & set(range(1, len(steps) + 1)) if sp.is_int(step) else set()
            alone = {k for k, row in enumerate(steps, 1) if any(
                sp._is_text(read.get("path")) and sp._same_file(read["path"], out["path"], up) for read in sp._rows(row, "reads"))}
            found.append((_called(change), named or alone))
    return found


def _called(change):
    """The name of what a change makes, such as `load_rows` for `load_rows(path)`."""
    return re.sub(r"^(?:async\s+)?(?:def|class|function)\s+", "", str(change.get("new") or change.get("old") or "")).split("(")[0].strip()


def writers(_spec, _config, _root, tasks, errors, _notes):
    """Each output and each part comes from a step that has its source, and no step reads what a later one makes."""
    import scaffold_plan as sp
    for where, up, task in _tasks(tasks):
        steps, known = sp._rows(task, "steps"), _refused(sp._lint_parts, where, up)
        made = []
        for at, out in sp._located(task, "outputs", where):
            if not sp._is_text(out.get("path")):
                continue
            path, found = _plain(out["path"], up), _written_by(out, task, up)
            if sp._is_text(out.get("made_by")) and not found[0][1]:
                errors.append(f"{at}: 'made_by' is `{out['made_by']}`, which stands in `runs` of no step, so no step writes {path}. Add the command to `runs` "
                              "of the step that writes the file")
            elif not found:
                errors.append(f"{at}: no step writes {path}. Name the step in `from` of a part in `holds`, or in `step` of a change that has the file in "
                              "`home`, or type the command of a step that writes it in `made_by`")
            for spot, part in sp._located(out, "holds", at):
                number, named = sp._step_of(part) or (0, None)
                if named and 1 <= number <= len(steps) and not any(error.startswith(f"{spot}:") for error in known) and not _supplies(named, steps[number - 1], up):
                    held = [_plain(row[key], up) for key, name in (("path", "reads"), ("command", "runs")) for row in sp._rows(steps[number - 1], name)
                            if sp._is_text(row.get(key))]
                    errors.append(f"{spot}: 'from' names {named}, and step {number} has no such read and no such command. It has "
                                  f"{', '.join(f'`{text}`' for text in held) or 'none'}")
            if out.get("action") in ("create", "move"):
                made.append(({sp._file_key(name, up) for name in (path, *sp._split_paths({**out, "path": path}))}, path, found))
        for n, (at, step) in enumerate(sp._located(task, "steps", where), 1):
            for spot, read in sp._located(step, "reads", at):
                key = sp._file_key(_plain(read["path"], up), up) if sp._is_text(read.get("path")) else None
                for keys, path, found in made if key else ():
                    if any(sp._below(key, own) is not None for own in keys):
                        part = str(read.get("part") or "")
                        own = [numbers for name, numbers in found if name and sp._names_part(part, name)]
                        numbers = set().union(*(own or [numbers for _name, numbers in found]))
                        if numbers and min(numbers) > n:
                            errors.append(f"{spot}: 'path' is {path}, which step {min(numbers)} makes later. Read it in a step behind that one, or put the step "
                                          "that writes it first")


# ---- the check that reads each output

def _operands(words, valued):
    """The words of a command that are neither an option nor the value of one."""
    found, skip, plain = [], False, False
    for word in words:
        if skip:
            skip = False
        elif word == "--" and not plain:
            plain = True
        elif word.startswith("-") and len(word) > 1 and not plain:
            skip = word in valued or word.lower() in valued
        else:
            found.append(word)
    return found


def _name_of(words):
    return _without_ending(os.path.basename(str(words[0]).replace("\\", "/"))).lower() if words else ""


def _without_ending(name):
    """The name of a program without the ending that Windows finds by itself."""
    return re.sub(r"(?<=.)\.(?:exe|cmd|bat)$", "", name, flags=re.IGNORECASE)


def _spoken(command, row, up):
    """The words of a command that can name a file, each from the project root. The pattern of a search is none."""
    import scaffold_plan as sp
    found, base = [], _folder(row, up)
    for part in _parts(command, up, row):
        words = sp._listed(_words_of(part))
        program, folder = _name_of(words), sp._in_folder(base, part.folder)
        if words[:2] == ["git", "grep"] or program in sp._SEARCHES:
            whole = program in ("git", "rg")
            flags, names = sp._search_words(words[1 + (program == "git"):], "git" if program == "git" else "rg" if program == "rg" else "grep")
            if not names and part.before not in sp.PIPES and (whole or {"-r", "-R"} & set(flags)):
                names = ["."]
        elif program in ("awk", "gawk", "sed"):
            scripted = any(re.match(r"-[ef]|--(?:expression|file)", word) for word in words)
            names = _operands(words[1:], {"-e", "-f", "-F", "-v"})[0 if scripted else 1:]
        elif program == "select-string":
            lower = [word.lower() for word in words]
            names = _operands(words[1:], {"-pattern"})[0 if "-pattern" in lower else 1:]
            names += [words[k + 1] for k, word in enumerate(lower[:-1]) if word in ("-path", "-literalpath")]
        else:
            names = words[1:] if words[:1] != ["echo"] else []
            names = [*words[:1], *names]
        for name in [*(name for word in names for name in sp._members(word)), *(target for sign, target in part.redirects if sign == "<")]:
            text = re.sub(r"\$\([^()]*\)", "", getattr(name, "outer", name)) if getattr(name, "live", False) else str(name)
            found.append(sp._in_folder(folder, text) if folder and not re.search(r"[\s='\"]|^-", text) else text)
    return [text for text in found if text]


def _speaks(text, path, up):
    """A text names a file or a folder above it."""
    import scaffold_plan as sp
    return sp._file_key(text, up) == sp._file_key(path, up) or sp._names_file(text, path, up, above=True)


def _reads(check, paths, name, others, up):
    """A check reads these files, or the part of them with this name. `others` are the names of the other parts."""
    import scaffold_plan as sp
    command = check["command"] if sp._is_text(check.get("command")) else sp._claimed_command(check, up)
    texts = _spoken(command, check, up) if command else [_plain(text, up) for text in sp._spec_strings(check.get("reads"))]
    if any(_speaks(text, path, up) for text in texts for path in paths):
        return True
    for entry in (_plain(text, up).strip() for text in sp._spec_strings(check.get("proves"))):
        named = [part for part in {name, *others} if part and sp._names_part(entry, part)]
        named = [part for part in named if not any(part != other and part in other for other in named)]
        if any(_speaks(entry, path, up) for path in paths):
            if name is None or not named or name in named:
                return True
        elif name in named or (name is None and named):
            files = [word for word in sp._words_of(entry) if any(sp._names_file(word, path, up) for path, _new in sp._own_files(up["task"]))]
            if not files:
                return True
    return False


def _check_ids(criterion, task):
    import scaffold_plan as sp
    name = sp._criterion_id(criterion, task)
    return [str(check["id"]) if sp._is_text(check.get("id")) else f"{name}.{k}" for k, check in enumerate(sp._rows(criterion, "checks"), 1)]


def evidence(_spec, config, _root, tasks, errors, _notes):
    """A check of its own criterion reads each output, each part, each change and each path in `items`."""
    import scaffold_plan as sp
    generated = {" ".join(row["command"].split()) for repo in sp._rows(config or {}, "repos") for row in sp._rows(repo, "generated") if sp._is_text(row.get("command"))}
    for where, up, task in _tasks(tasks):
        criteria = {sp._criterion_id(row, task): row for row in sp._rows(task, "criteria") if sp._rows(row, "checks")}
        if not criteria:
            continue
        alone = next(iter(criteria)) if len(sp._rows(task, "criteria")) == 1 else None
        for at, out in sp._located(task, "outputs", where):
            if not sp._is_text(out.get("path")):
                continue
            path = _plain(out["path"], up)
            paths = [path, *sp._split_paths({**out, "path": path})]
            rows = [(str(part.get("name")).strip(), part.get("criterion")) for part in sp._rows(out, "holds")]
            rows += [(_called(change), change.get("criterion")) for change in sp._rows(task, "changes") if any(own is out for own in sp._home_outputs(change, task, up))]
            # `derive` chose the criterion of a generated file, so each one can hold its check.
            if not rows or " ".join(str(out.get("made_by")).split()) in generated:
                rows = [(None, None)]
            names, missing = [name for name, _criterion in rows if name], {}
            for name, criterion in rows:
                criterion = str(criterion).strip() if criterion else alone
                if name is not None and criterion not in criteria:
                    continue  # the lint asks for the key, and the rule on ids tests its value
                own = [criteria[criterion]] if name is not None else list(criteria.values())
                if not any(_reads(check, paths, name, names, up) for row in own for check in sp._rows(row, "checks")):
                    missing.setdefault(criterion if name is not None else None, []).append(name)
            for criterion, lost in missing.items():
                own = [criteria[criterion]] if criterion else list(criteria.values())
                checks = [name for row in own for name in _check_ids(row, task)]
                parts = [name for name in dict.fromkeys(lost) if name]
                errors.append(f"{at}: no check {f'of {criterion} ' if criterion else ''}reads {path}{f', which holds {_list(parts)}' if parts else ''}. "
                              f"{_list(checks)} {'does' if len(checks) == 1 else 'do'} not name it. Name the file in the command of a check, or list it in "
                              f"`proves`, such as {json.dumps([path], ensure_ascii=False)}")
        for at, criterion in sp._located(task, "criteria", where):
            for item in criterion["items"] if sp._is_texts(criterion.get("items")) else []:
                item = _plain(item, up).strip().strip("`")
                if _is_file(item, up) and sp._rows(criterion, "checks") and not any(_reads(check, [item], None, (), up) for check in sp._rows(criterion, "checks")):
                    errors.append(f"{at}: 'items' holds {item}, and no check of the criterion reads it. {_list(_check_ids(criterion, task))} must name the file or a "
                                  "folder above it, or list it in `proves`")


def _list(names):
    return ", ".join(names)


def _is_file(text, up):
    """A member of a list is the path of a file: one that stands on the disk or in an output, or a path with a known ending."""
    import scaffold_plan as sp
    if re.search(r"\s", text) or not sp._is_path_word(text) or "*" in text or "://" in text:
        return False
    ending = os.path.splitext(text)[1].lower()
    key = sp._file_key(text, up)
    return ("/" in text and ending in sp.TEXT_ENDINGS | sp.MEDIA_ENDINGS | sp.EXECUTED) or sp._state(up["site"], key, True)[0] == "there"


# ---- the proof of a code change

def _only_searches(check, up):
    """A check looks at text only: a `method`, or a command that runs nothing and shows or counts text."""
    import scaffold_plan as sp
    command = check["command"] if sp._is_text(check.get("command")) else sp._claimed_command(check, up)
    if not command:
        return True
    if sp._executes(_spread(command, up), sp._is_powershell(check, up["task"])):
        return False
    return any(_name_of(words) in TEXT_READERS or words[:2] in (["git", "grep"], ["git", "diff"], ["git", "show"])
               for part in _parts(command, up, check) if (words := sp._launched(list(part.bare))))


def code_proofs(_spec, _config, _root, tasks, errors, _notes):
    """A criterion of a code change has a check that runs something, or says why nothing can run."""
    import scaffold_plan as sp
    for where, up, task in _tasks(tasks):
        criteria, known = sp._located(task, "criteria", where), _refused(sp._lint_executed, where, up)
        refused = {id(out) for at, out in sp._located(task, "outputs", where) if any(error.startswith(f"{at}:") for error in known)}
        found = {}
        for change in sp._rows(task, "changes"):
            code = [out for out in sp._home_outputs(change, task, up) if "code" in sp.file_kinds(out)]
            if code and not all(id(out) in refused for out in code):
                name = str(change.get("criterion")).strip() if sp._has(change, "criterion") else sp._criterion_id(criteria[0][1], task) if len(criteria) == 1 else None
                found.setdefault(name, []).append((_called(change), _plain(code[0]["path"], up)))
        for at, criterion in criteria:
            changes, checks = found.get(sp._criterion_id(criterion, task)), sp._rows(criterion, "checks")
            if changes and checks and not sp._has(criterion, "static_because") and all(_only_searches(check, up) for check in checks):
                told = _list(dict.fromkeys(f"`{name}` in {path}" for name, path in changes))
                errors.append(f"{at}: this criterion proves {told}, and each of its checks only searches or reads text, which says nothing about what the code does. "
                              "Add a check that runs the code, such as `python -m pytest tests/test_load.py`, or say in `static_because` why nothing can run it")


# ---- the commands that write or spend

def _targets(command, row, up):
    """[(what the command does, its paths, other paths that it may mean)] of each write of a command, each path from the project root."""
    import scaffold_plan as sp
    found, roots, base = [], [], _folder(row, up)
    for part in _parts(command, up, row):
        folder = sp._in_folder(base, part.folder)
        for sign, target in part.redirects:
            if ">" in sign and "<" not in sign and not sp._is_no_file(sign, target):
                found.append(("writes", [sp._in_folder(sp._in_folder(base, part.shell), str(target))], []))
        words = sp._listed(sp._launched(list(part.bare)))
        program, rest = _name_of(words), words[1:]
        if program == "git" and rest[:1] in (["rm"], ["mv"]):
            if "--cached" in rest or {"-n", "--dry-run"} & set(rest):
                continue
            program, rest = str(rest[0]), rest[1:]
        if program == "find":
            starts = next((k for k, word in enumerate(rest) if re.match(r"-(?![HLP]$)|[(!]$", word)), len(rest))
            roots = [sp._in_folder(folder, str(word)) for word in rest[:starts] if not word.startswith("-")] or [folder or "."]
            found += [("removes", [name], []) for name in roots] if "-delete" in rest else []
            continue
        names = _operands(rest, OTHER_VALUES_PS if "-item" in program or program in FILE_WRITERS else OTHER_VALUES.get(program, ()))
        names = names[:1] if program in ("set-content", "add-content", "out-file") else names
        names = [str(name) for word in names for name in sp._members(word)]
        if program in COPIERS:
            found += _copies(program, [str(word) for word in rest], names, folder, up)
        elif program in sp.DELETERS or program in FILE_WRITERS:
            verb = "removes" if program in sp.DELETERS else "writes"
            names = [name for name in names if not (program in ("del", "erase", "rd", "rmdir") and re.fullmatch(r"/[A-Za-z]", name))]
            if verb == "removes" and names in ([], ["{}"]):  # `find -exec` and `xargs` give the names
                found += [(verb, [name], []) for name in (roots if part.nested else ["$names"] if part.before in sp.PIPES else [])]
                continue
            found += [(verb, [sp._in_folder(folder, name)], []) for name in names if name not in ("{}", "-") and not sp._is_no_file(">", name)]
    return found


def _copies(program, words, names, folder, up):
    """The writes of a copy or a move: the new files, and for a move the old ones that go."""
    import scaffold_plan as sp
    into = next((words[k + 1] for k, word in enumerate(words[:-1]) if word in ("-t", "--target-directory")), None)
    into = into or next((word.partition("=")[2] for word in words if word.startswith("--target-directory=")), None)
    if into:
        names = [name for name in names if name != into]
    lower = [word.lower() for word in words]
    if "-destination" in lower[:-1]:
        target = words[lower.index("-destination") + 1]
        names = [*(name for name in names if name != target), target]
    if not names or (not into and len(names) < 2):
        return []
    sources, target = (names, into) if into else (names[:-1], names[-1])
    place, root = sp._in_folder(folder, target), up["site"].root
    ends = [posixpath.basename(source.replace("\\", "/").rstrip("/")) for source in sources]
    files = [posixpath.join(place, end) if end not in ("", ".", "..") else place for end in ends]
    is_folder = into or len(sources) > 1 or re.search(r"(?:^|[/\\])\.{0,2}$", target) or (root and (root / sp._file_key(place, up)).is_dir()) or any(
        sp._below(sp._file_key(out["path"], up), sp._file_key(place, up)) for out in sp._rows(up["task"], "outputs") if sp._is_text(out.get("path")))
    found = [("writes", files, []) if is_folder else ("writes", [place], files)]
    return found + ([("removes", [sp._in_folder(folder, source) for source in sources], [])] if program in MOVERS else [])


def _covering(task, up):
    """The keys of the files and folders that the fields of a task name as written, taken or reached."""
    import scaffold_plan as sp
    names = [name for out in sp._rows(task, "outputs") if sp._is_text(out.get("path"))
             for name in (out["path"], out.get("moved_from"), *sp._split_paths(out)) if sp._is_text(name)]
    names += [take["name"] for take in sp._rows(task, "takes") if take.get("kind") in ("scratch", "temp name") and sp._is_text(take.get("name"))]
    for effect in sp._rows(task, "effects"):
        if sp._is_text(effect.get("target")):
            names += [effect["target"].strip(), *(word for word in sp._words_of(effect["target"]) if sp._is_path_word(word))]
    return {sp._file_key(_plain(name, up), up) for name in names}


def _is_covered(path, keys, up):
    import scaffold_plan as sp
    key = sp._file_key(path, up)
    if key in keys:  # a file name can hold the signs of a glob
        return True
    if GLOB_RE.search(key):  # nobody knows which files match, so an entry must hold the folder
        key = "/".join(key[:GLOB_RE.search(key).start()].split("/")[:-1]) or "."
    return any(sp._below(key, own) is not None for own in keys)


def _own_words(typed, bare):
    """The words of a command from its program on, behind an assignment of PowerShell such as `$x =` or `[string]$x=` too."""
    import scaffold_plan as sp
    words = list(_from_program(typed, bare))
    while words and (sets := SETS_RE.match(words[0])):
        text = "".join(words[:2]) if sets.end() == len(words[0]) else str(words[0])
        sign = re.compile(r"(?:[-+*/%]|\?\?)?=(?!=)").match(text, sets.end())
        if not sign:
            break
        used = 2 if sets.end() == len(words[0]) else 1
        words = [*([sp.Word(text[sign.end():])] if text[sign.end():] else []), *words[used:]]
        words = list(_from_program(words, sp._bare_words(words)[0]))
    return words


def _started(part):
    """[(program, script or module that a command starts, the words behind it)]. The last one is what an entry of `paid` names."""
    return _starts(_own_words(part.words, part.bare), 0)


def _starts(words, depth):
    """The starts of one command. A wrapper of Windows or PowerShell hands on the command in its words or in its text."""
    import scaffold_plan as sp
    if not words:
        return []
    name = _name_of(words)
    found, inner = [(str(words[0]), [str(word) for word in words[1:]])], []
    if depth > 4:
        return found
    if name in STARTERS:
        inner = _start_process(words[1:])
    elif name in sp.LAUNCHERS and words[0] != name:  # `npx.cmd`
        inner = [own] if (own := sp._launched([name, *words[1:]]))[:1] != [name] else _managed(name, words)
    elif name in ("npm", "pnpm", "yarn"):
        inner = _managed(name, words)
    elif name in BLOCK_RUNNERS:
        inner = [[word[1:], *words[k + 1:]] if len(word) > 1 else words[k + 1:] for k, word in enumerate(words) if k and word.startswith("{")]
    elif depth or name in sp.TEXT_RUNNERS:  # the scan reads the script of a plain command, and not that of a command behind a wrapper
        text = sp._script_of([sp.Word(name), *(word if isinstance(word, sp.Word) else sp.Word(word) for word in words[1:])])[0]
        inner = [_own_words(part.words, part.bare) for part in sp._scan(text, True).parts] if text else []
    if inner:
        for own in filter(None, inner):
            own = [sp.Word(word) for word in own]
            found += _starts(_from_program(own, sp._bare_words(own)[0]), depth + 1)
        return found
    return _interpreted([str(word) for word in words])


def _managed(name, words):
    """[the command] that `npm x`, `yarn <program>`, `yarn run <program>` or `pnpm <program>` starts, or an empty list for a verb of the manager."""
    import scaffold_plan as sp
    valued = sp.FRONT_VALUES | sp.LAUNCHERS[name][1]
    rest = sp._behind_options(words[1:], valued)
    if name == "npm" or rest[:1] == ["run"]:
        rest = sp._behind_options(rest[1:], valued) if rest[:1] == ["x" if name == "npm" else "run"] else []
    return [[re.sub(r"(?<=.)@.*", "", rest[0]), *rest[1:]]] if rest and rest[0] not in PACKAGE_VERBS else []


def _start_process(words):
    """The command that `Start-Process` or `start` starts, in each way to read its words."""
    import scaffold_plan as sp
    given, more, plain, rest = None, [], [], iter(sp._listed(words))
    for word in rest:
        option = word[1:].lower() if re.match(r"-[A-Za-z]", word) else None
        if option is None:
            plain.append(word)
        elif "filepath".startswith(option):
            given = next(rest, None)
        elif "argumentlist".startswith(option) or option == "args":
            more.append(next(rest, ""))
        elif not any(switch.startswith(option) for switch in START_SWITCHES):
            next(rest, None)
    file, *others = [word for word in ([given] if given else []) + plain if word and not re.match(r"/\w+$", word)] or [""]
    first = next((k for k, word in enumerate(words) if word and not re.match(r"/\w+$|-", word)), len(words))

    def parted(texts):
        return [piece for text in texts for piece in re.split(r"[\s,'\"]+", text) if piece]

    return [[file, *parted([*others, *more])] if file else [], [*words[first:first + 1], *parted(words[first + 1:])]]


def _interpreted(words):
    """The program in front of these words, and the script or the module that an interpreter runs."""
    import scaffold_plan as sp
    if words[0] == "-m":  # an entry of `paid` that names a module of Python
        words = ["python", *words]
    found, name = [(words[0], words[1:])], _name_of(words)
    if name in ("source", "."):
        return [(words[1], words[2:])] if words[1:] else []
    python = re.fullmatch(r"py(?:thon)?[\d.]*", name) is not None
    if not python and name not in sp.SYNTAX_ONLY:
        return found
    valued = sp.PYTHON_VALUES if python else sp.SHELL_VALUES if name in sp.SHELLS else None
    k = 1
    while k < len(words) and words[k].startswith("-") and len(words[k]) > 1:
        if words[k] in sp.SYNTAX_ONLY.get(name, ()) or words[k] in ("-c", "-e", "--eval") or words[k].lower() == "-command":
            return found
        if words[k] == "-m" or (name in ("pwsh", "powershell") and words[k].lower() in ("-file", "-f")):
            return [*found, (words[k + 1], words[k + 2:])] if words[k + 1:] else found
        k += 2 if valued and valued.fullmatch(words[k]) else 1
    return [*found, (words[k], words[k + 1:])] if k < len(words) else found


def _holds_words(rest, wanted):
    """The words behind a program hold those of an entry of `paid`: the plain ones with only options in front of them, and each option at any place.

    An option can have its value behind an equals sign, or stand in a group such as `-cp`. The value of another option can read as
    one of the entry. It counts too, because a run that costs money must not pass unseen.
    """
    first = next((k for k, word in enumerate(wanted) if word.startswith("-")), len(wanted))
    verb, options = wanted[:first], []
    for word in wanted[first:]:
        if word.startswith("-"):
            options.append([text for text in word.partition("=")[::2] if text])
        else:
            options[-1].append(word)

    def stands(name, *value):
        group = rf"-[A-Za-z]{{0,2}}{re.escape(name[1:])}[A-Za-z]{{0,2}}" if len(name) == 2 else re.escape(name)
        return any((re.fullmatch(group, word) and rest[k + 1:k + 1 + len(value)] == list(value)) or (
            word.startswith(f"{name}=") and value[:1] in ((), (word.partition("=")[2],))) for k, word in enumerate(rest))

    front = next((k for k, word in enumerate(rest) if not word.startswith("-") and not (k and rest[k - 1].startswith("-"))), len(rest))
    return (not verb or any(rest[k:k + len(verb)] == verb for k in range(front + 1))) and all(stands(*option) for option in options)


def _paid_entries(config):
    """[(entry of `repos[].paid`, the path of its repository, its program, the words behind that)]."""
    import scaffold_plan as sp
    paid = []
    for repo in sp._rows(config or {}, "repos"):
        for entry in repo["paid"] if sp._is_texts(repo.get("paid")) else []:
            first = next((starts for part in sp._scan(entry).parts if (starts := _started(part))), None)
            if first:  # `yarn deploy` names a script of the project, and no program `deploy`
                paid.append((entry, str(repo.get("path") or "."), *first[0 if _name_of(first[0][:1]) in ("pnpm", "yarn") else -1]))
    return paid


def _is_named(name, folder, wanted, repo, up):
    """A word names the program of an entry: the same name without the ending of Windows, or the same script."""
    import scaffold_plan as sp
    plain, place, bare = _without_ending(name.replace("\\", "/")), sp._in_folder(folder, name), _without_ending(wanted)
    script = "/" in bare or os.path.splitext(bare)[1].lower() in sp.EXECUTED
    if plain == bare or f"{plain.replace('.', '/')}.py" == wanted:
        return True
    if script:
        return sp._file_key(place, up) in (sp._file_key(wanted, up), sp._file_key(posixpath.join(repo, wanted), up)) or (
            "/" not in wanted and sp._same_file(place, wanted, up))
    return posixpath.basename(plain).lower() == bare.lower()


def _paid_programs(command, row, config, up):
    """The entries of `repos[].paid` that a command starts."""
    import scaffold_plan as sp
    paid, found, base = _paid_entries(config), [], _folder(row, up)
    for part in _parts(command, up, row) if paid else ():
        for name, rest in _started(part):
            found += [entry for entry, repo, wanted, behind in paid
                      if _is_named(name, sp._in_folder(base, part.folder), wanted, repo, up) and _holds_words(rest, behind)]
    return list(dict.fromkeys(found))


def _only_names(part):
    """A command reads, looks up or prints what stands behind its program, and starts nothing of it."""
    import scaffold_plan as sp
    words = [str(word) for word in _own_words(part.words, part.bare)]
    name = _name_of(words)
    if re.fullmatch(r"py(?:thon)?[\d.]*", name):
        words = next((words[k + 1:] for k, word in enumerate(words) if word == "-m" and all(own.startswith("-") for own in words[1:k])), [])
        name = _name_of(words)
    if set(words[1:]) & set(sp.SYNTAX_ONLY.get(name, ())) or (name == "awk" and not any(re.search(r"\bsystem\s*\(|\|", word) for word in words)):
        return True
    if name == "git":
        return words[1:2] == [] or words[1] not in GIT_RUNS
    if name in MANAGERS:
        verbs = [word for word in _operands(words[1:], sp.FRONT_VALUES | sp.LAUNCHERS.get(name, ((), set()))[1]) if word != "global"][:2 if name == "gh" else 1]  # `gh extension install`
        return not verbs or bool(PACKAGE_VERBS & set(verbs))
    if name in ("tar", "zip") and any(map(PACKER_RUNS_RE.match, words[1:])):
        return False
    return name not in ("awk", "gawk", "xargs") and name in sp.READERS | TEXT_READERS | COPIERS | sp.DELETERS | FILE_WRITERS | NAMES_ONLY


def _perhaps_paid(command, row, config, up):
    """The entries of `repos[].paid` whose words a command holds where nobody sees a start: behind an unknown program, in a text or in a variable."""
    import scaffold_plan as sp
    paid, base = _paid_entries(config), _folder(row, up)
    parts = _parts(command, up, row) if paid else []
    # A shell at the end of a pipe runs the text that an `echo` prints.
    runs_text = any(part.before in sp.PIPES and _name_of(part.bare) in sp.SHELLS | sp.TEXT_RUNNERS and "-n" not in part.bare for part in parts)

    def tokens(part):
        texts = [re.sub(r"^\$?\w+=", "", word) for word in part.words] + [text for sign, text in part.redirects if "<<" in sign]
        return [piece for text in texts for piece in re.split(r"[\s'\"`,;()\[\]{}|&<>]+", text) if piece]

    found, whole = set(), [word for part in parts for word in tokens(part)]
    for at, part in enumerate(parts):
        if _only_names(part) and not runs_text:
            continue
        own = tokens(part)
        behind = tokens(parts[at + 1]) if part.after == "(" and parts[at + 1:] else []  # a list such as `@('-p', 'x')`
        for k, word in enumerate(own):
            rest = [*own[k + 1:], *behind]
            rest += whole if any(re.match(r"[$@]\w", other) for other in rest) else []
            found |= {entry for entry, repo, wanted, needs in paid
                      if _is_named(word, sp._in_folder(base, part.folder), wanted, repo, up) and _holds_words(rest, needs)}
    return [entry for entry in dict.fromkeys(row[0] for row in paid) if entry in found and entry not in _paid_programs(command, row, config, up)]


def _words(command, row, up):
    return [list(map(str, part.typed)) for part in _parts(command, up, row)]


def _rehearsals(tasks):
    """{(the task, the number of a step or None for each one): [the words of each run that the rehearsal stands for]}."""
    import scaffold_plan as sp
    by_id, found = {sp._numbered_id(up, task): task for _where, up, task in tasks}, {}
    for _where, up, task in tasks:
        steps = sp._rows(task, "steps")
        for effect in sp._rows(task, "effects"):
            step = effect.get("step")
            runs = [_words(run["command"], run, up) for run in sp._rows(steps[step - 1], "runs") if sp._is_text(run.get("command"))] if (
                sp.is_int(step) and 1 <= step <= len(steps)) else []
            for entry in effect["before"] if sp._is_texts(effect.get("before")) else []:
                named = re.match(rf"\s*rehearsal:\s*(?:step (\d+)|({sp.TASK_ID_RE.pattern}))(?=\W|$)", entry)
                place = (task, int(named[1])) if named and named[1] else (by_id.get(named[2]), None) if named else (None, None)
                if place[0] is not None:
                    found.setdefault((id(place[0]), place[1]), []).extend(runs)
    return found


def effects(_spec, config, _root, tasks, errors, notes):
    """Each path that a command writes or removes has an entry, and each start of a paid program is the run of an effect or a rehearsal."""
    import scaffold_plan as sp
    tasks = _tasks(tasks)
    rehearsals = _rehearsals(tasks)
    for where, up, task in tasks:
        keys = _covering(task, up)
        spends = {row["step"] for row in sp._rows(task, "effects") if row.get("kind") in ("paid", "live") and sp.is_int(row.get("step"))}
        rows = [(at, n, run) for n, (step_at, step) in enumerate(sp._located(task, "steps", where), 1) for at, run in sp._located(step, "runs", step_at)]
        rows += [(at, None, check) for criterion_at, criterion in sp._located(task, "criteria", where) for at, check in sp._located(criterion, "checks", criterion_at)]
        rows += [(at, None, claim) for at, claim in sp._located(task, "claims", where)]
        for at, number, row in rows:
            command = row.get("command")
            if not sp._is_text(command):
                continue
            for verb, paths, others in _targets(command, row, up):
                lost = [path for path in paths if not _is_covered(path, keys, up)]
                if not lost or (others and all(_is_covered(path, keys, up) for path in others)):
                    continue
                told = _list(posixpath.normpath(path) for path in lost)
                if all(re.search(r"\$|%\w+%|`", path) for path in lost):
                    line = f"{at}: the command {verb} {told}, and nobody can tell which path this is before the run"
                    notes += [line] if line not in notes else []
                    continue
                errors.append(f"{at}: the command {verb} {told}, which stands in no `outputs`, `takes` or `effects` of the task. Add the file to `outputs`, take its "
                              "folder as `scratch` in `takes`, or name it as the `target` of an entry in `effects`")
            for entry in _perhaps_paid(command, row, config, up) if number is None or number not in spends else ():
                line = (f"{at}: the command holds the words of {entry}, which `paid` of the config names, and nobody can tell whether it starts it. If it does, " + (
                    "type it in `runs` of a step with an effect of the kind paid" if number is None else f"add an effect of the kind paid with `step` {number}"))
                notes += [line] if line not in notes else []
            for entry in _paid_programs(command, row, config, up):
                if number is None:
                    errors.append(f"{at}: the command starts {entry}, which `paid` of the config names, and a {'claim' if '.claims[' in at else 'check'} must not spend. "
                                  "Type the command in `runs` of a step with an effect of the kind paid, and test what it wrote")
                    continue
                places = [runs for place in ((id(task), number), (id(task), None)) if (runs := rehearsals.get(place)) is not None]
                if number in spends or (places and _words(command, row, up) not in [words for runs in places for words in runs]):
                    continue
                errors.append(f"{at}: the command starts {entry}, which `paid` of the config names, and " + (
                    "this rehearsal has the text of the paid run itself. Give it another text, such as one with `--dry-run`" if places else
                    f"step {number} has no effect of the kind paid or live. Add one to `effects` with `step` {number}, or name the step behind `rehearsal:` in "
                    "`before` of the effect that it rehearses"))


# ---- the reader of each output

def readers(spec, _config, _root, tasks, errors, _notes):
    """Somebody reads each file below `Outputs/`, and one task creates each path."""
    import scaffold_plan as sp
    from plan_question_types import Subject
    from plan_questions_tasks import _who_reads
    seen = copy.deepcopy(spec)
    for sprint in sp._rows(seen, "sprints"):  # a gate names the outputs of its own session
        for session in sp._rows(sprint, "sessions"):
            if sp.is_int(sprint.get("number")) and sp.is_int(session.get("number")):
                folder = f"Sprint-{sprint['number']:02d}-X/Session-{session['number']:02d}-X"
                for gate in sp._rows(session, "gates"):
                    if sp._is_text(gate.get("hands")):
                        gate["hands"] = re.sub(r"(?<![\w./\\-])(?:\./)?(?=Outputs[/\\])", f"{folder}/", gate["hands"])
    for hit in _who_reads(Subject(spec=seen)):
        if hit.lacking:
            errors.append(f"{hit.about}: nobody reads {hit.evidence['output']}. Name it in `reads` or in a check of a later task, in an item of the kind deliverable or "
                          "in `hands` of a gate, answer `who-reads` with the person or the later plan, or remove the output")
    made = {}
    for where, up, task in _tasks(tasks):
        name = sp._numbered_id(up, task)
        for at, out in sp._located(task, "outputs", where):
            keys = {key: sp._file_key(_plain(out[key], up), up) for key in ("path", "moved_from") if sp._is_text(out.get(key))}
            if "path" not in keys:
                continue
            if out.get("action") == "create" and made.get(keys["path"], name) != name:
                errors.append(f"{at}: {name} creates {out['path']}, and {made[keys['path']]} creates it too. Take the action 'edit', or another path")
            if out.get("action") == "create":
                made.setdefault(keys["path"], name)
            made.pop(keys["path"] if out.get("action") == "delete" else keys.get("moved_from"), None)
