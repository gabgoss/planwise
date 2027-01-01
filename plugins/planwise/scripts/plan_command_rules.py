"""Test the typed commands and the effects of one version 2 task, and run no command. `scaffold_plan.py` offers these functions again.

* `_lint_commands`, `_lint_command`, `_lint_shell`: each command of an object, and what no runner may do in it.
* `_lint_bars`, `_bars`, `_repo_of`: a command that an item of the plan or a `repos` entry of the config forbids.
* `_lint_effects`, `_lint_target`, `_lint_before`, `_lint_costs`: the approval, the cost, the tests before and the undo of an effect.
* `_clauses`, `LABEL_RE`, `CLAUSE_RE`: the clauses of a rule in prose.

The docstring of `plan_schema_2.py` states each rule under "Commands", "Effects", "Limits of a runner" and "Forbidden commands". `shell_scan.py` reads the commands.
"""

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import os
import posixpath
import re
from pathlib import Path, PurePosixPath

from plan_names import _spec_strings
from plan_schema_2 import SCHEMA_2
from plan_spec_base import (
    ALWAYS,
    RUN_KINDS,
    TASK_ID_RE,
    WORD_BREAK_RE,
    _below,
    _citations,
    _costs_none,
    _criterion_id,
    _fact_ids,
    _file_key,
    _has,
    _is_text,
    _is_texts,
    _located,
    _numbered_id,
    _outside,
    _place,
    _plan_tasks,
    _quoted,
    _rows,
    _same_file,
    _words_of,
)
from scaffold_render import is_int, is_outputs_path
from shell_scan import (
    ANCHORED_RE,
    DELETERS,
    FORBIDDEN_VERBS,
    HOST_NAME_RE,
    SHELL_NAME_RE,
    _in_folder,
    _is_powershell,
    _is_program,
    _is_stream,
    _options,
    _prints_count,
    _program,
    _scan,
    _shell_scripts,
    _shell_words,
    _valued,
)


def _forbidden_verb(bare, kind):
    """The git verb of a command that a runner may not use, or None. Only a check may run `git add -N`."""
    if len(bare) < 2 or bare[0] != "git" or bare[1] not in FORBIDDEN_VERBS:
        return None
    verb, rest = bare[1], bare[2:]
    if verb == "stash" and rest[:1] and rest[0] in FORBIDDEN_VERBS[verb]:
        return None
    if verb == "clean" and any(re.fullmatch(r"-[dfiqxX]*n[dfinqxX]*|--dry-run", word) for word in rest):
        return None
    if verb == "add" and kind in ("check", "item check") and any(word in ("-N", "--intent-to-add") for word in rest):
        return None
    return verb


# Programs that write a file, each with the options that leave a file on the disk as it is or add to it.
_KEEPS = re.compile(r"-[abdfHiLlPprRsTuvxZ]*n\w*|--no-clobber")
_KEEPS_PS = re.compile(r"-(?:noc|app)\w*", re.IGNORECASE)
WRITERS = {"mv": _KEEPS, "cp": _KEEPS, "tee": re.compile(r"-[ip]*a[aip]*|--append"),
           **dict.fromkeys(("move-item", "copy-item", "set-content", "out-file"), _KEEPS_PS)}
# The options of perl and sed with a value behind them, and their switch for an edit in place. A letter with a value ends a cluster.
IN_PLACE = {"perl": (re.compile(r"-(?:[acgnpsStTuUwWX]|[l0][0-7]*)*[eEI]"), re.compile(r"-(?:[acgnpsStTuUwWX]|[l0][0-7]*)*i")),
            "sed": (_valued("efl", "expression|file|line-length"), re.compile(r"-[bEnrsuz]*i|--in-place"))}


def _is_no_file(sign, target):
    """A redirect goes to a stream or to the null device."""
    return _is_stream(sign, target) or bool(re.match(r"/dev/|(?i:NUL|\$null)\b|$", target))


def _replaces(part):
    """A command deletes or overwrites a path. `>>` adds to a file, and the null device is none."""
    for sign, target in part.redirects:
        if re.fullmatch(r"\d*>[|&]?|&>", sign) and not _is_no_file(sign, target):
            return True
    if not part.bare:
        return False
    program, rest = part.bare[0].lower(), part.bare[1:]
    if program in DELETERS:
        return True
    if program in WRITERS:
        return not any(WRITERS[program].fullmatch(word) for word in rest)
    if program == "find":
        return "-delete" in rest
    if program == "git":
        return rest[:1] == ["rm"]
    if program not in IN_PLACE:
        return False
    valued, switch = IN_PLACE[program]
    return any(switch.match(word) for word in _options(rest, valued, mixed=program == "sed"))


INSTALLERS = {"pip", "pip3", "pipx", "uv", "conda", "mamba", "poetry", "npm", "pnpm", "yarn", "bun", "gem", "cargo", "go", "dotnet", "apt",
              "apt-get", "apk", "dnf", "yum", "brew", "choco", "scoop", "winget", "claude", "make"}
INSTALL_WORDS = {"install", "i", "ci", "add", "sync", "uninstall", "remove", "update", "upgrade"}
# Options of the installers with a value behind them, in front of the verb or behind it, and those of one program.
FRONT_VALUES = {"-C", "--prefix", "--cwd", "--directory", "--dir", "--project", "--registry", "--index-url", "--python", "--proxy", "--log", "--cache",
                "--cache-dir", "--loglevel", "--filter", "--userconfig", "--config-file", "--manifest-path"}
OWN_VALUES = {"npm": {"-w", "--workspace"}, "pnpm": {"-F"}, "make": {"-f", "--file", "--makefile", "-I", "-o", "-W"}, "uv": {"--color", "-p"}, "cargo": {"--color", "--config", "-Z"},
              "poetry": {"-P"}, "claude": {"--plugin-dir", "--model", "--settings"}, **{name: {"-o", "--option", "-c", "-t", "--target-release"} for name in ("apt", "apt-get")}}
# Options of the verb with a value that names no package.
INSTALL_VALUES = FRONT_VALUES | {"-i", "--index-url", "--extra-index-url", "-c", "--constraint", "-t", "--target", "--prefix", "--registry", "-n", "--name", "--python"}
# The names among them that take no value in one program, and `--name` of winget, whose value is the package.
SWITCHES = {"conda": {"-C"}, "mamba": {"-C"}, "dnf": {"-C"}, "yum": {"-C"}, "npm": {"-n"}, "uv": {"-n"}, "poetry": {"-n"}, "cargo": {"-n"}, "dotnet": {"-n"},
            "pnpm": {"-i"}, "yarn": {"-i"}, "bun": {"-i"}, "apk": {"-i"}, "scoop": {"-i"}, "brew": {"-i", "-n"}, "choco": {"-i", "-n"}, "go": {"-i", "-n"},
            "make": {"-i", "-n", "-t"}, "winget": {"-i", "--name"}}


def _installed(bare):
    """The packages that an install command names, an empty list when it names none, or None for another command."""
    if bare and re.fullmatch(r"(?i)(?:install|uninstall|update)-(?:module|package|script)", bare[0]):
        return [word for word in bare[1:] if not word.startswith("-")]
    if bare and re.fullmatch(r"python[\d.]*|py", bare[0]) and "-m" in bare:
        bare = bare[bare.index("-m") + 1:]
    if not bare or bare[0] not in INSTALLERS:
        return None
    rest, own, switches = bare[1:], OWN_VALUES.get(bare[0], set()), SWITCHES.get(bare[0], set())
    while rest and (rest[0].startswith("-") or rest[0] in ("pip", "tool", "plugin", "global")):
        del rest[:2 if rest[0] in (FRONT_VALUES | own) - switches else 1]
    if not rest or rest[0] not in INSTALL_WORDS or (bare[0] == "make" and rest[0] != "install"):
        return None
    valued = (INSTALL_VALUES | own) - switches
    names = [word for k, word in enumerate(rest[1:], 1) if not word.startswith("-") and not word.live and rest[k - 1] not in valued]
    return [name for word in names if re.search(r"\w", name := re.split(r"(?<=.)[=<>~!@\[;]", posixpath.basename(word.rstrip("/")))[0])]


def _names_install(names, step):
    """The text of a step says that it installs, and names each package."""
    text = step["text"].lower() if step and _is_text(step.get("text")) else ""
    return bool(re.search(r"\b(?:re|un)?install|\bupdat|\bupgrad|\bremov", text)) and all(name.lower() in text for name in names)


SCOPE_RE = re.compile(r"plan|(?:[A-Z][A-Z0-9]*-(?:META-)?)?S(\d+)(?:-(\d+))?")


def _item_scope(item):
    """The numbers of the sprint and the session that an item binds, none for the whole plan. None: the scope has no known form."""
    if not _has(item, "scope"):
        return ()
    form = SCOPE_RE.fullmatch(item["scope"].strip()) if _is_text(item["scope"]) else None
    return tuple(int(n) for n in form.groups() if n) if form else None


def _repo_of(path, up):
    """(place, entry) of the `repos` entry of the config with the longest path at or above this one, or None."""
    root = up["site"].root if up.get("site") else None

    def spelled(text):
        text = text.replace("\\", "/")
        if root and Path(text).drive == "" and Path(root).drive:
            text = re.sub(r"^/([A-Za-z])(?=/|$)", r"\1:", text)  # the form of Git Bash
        # The home folder of another user, or a drive on a system without drives, is no path here, so its text decides.
        full = os.path.expanduser(text)
        if root and (os.path.isabs(full) or not ANCHORED_RE.match(full)):
            return Path(os.path.abspath(os.path.join(root, full)))
        return PurePosixPath(text if ANCHORED_RE.match(text) else posixpath.normpath(text))

    def holds(above, own):
        if not own.is_relative_to(above):
            return False
        rest = own.relative_to(above).parts
        return rest[:1] != ("..",) and bool(above.parts or not rest or not ANCHORED_RE.match(rest[0]))

    own, found = spelled(path or "."), []
    repos = (up.get("config") or {}).get("repos")
    for k, entry in enumerate(repos if isinstance(repos, list) else []):
        if isinstance(entry, dict) and _is_text(entry.get("path")):
            above = spelled(entry["path"])
            if type(above) is type(own) and holds(above, own):
                found.append((len(above.parts), k, entry))
    return max(found, key=lambda row: row[0])[1:] if found else None


def _pattern_re(words):
    """A pattern matches whole words. `*` stands for any text, and a space between quotes belongs to its word."""
    text = " ".join(re.escape(word.replace(" ", "\0")).replace(r"\*", ".*") for word in words)
    return re.compile(rf"(?:^| ){text}(?: |$)", re.DOTALL)


def _joined_words(parts):
    """The words of the commands of one script, with the operators between them. A line end joins like `;`."""
    parts = [part for part in parts if not part.nested]
    return [word for k, part in enumerate(parts, 1) for word in (*part.typed, *([part.after.replace("\n", ";")] if k < len(parts) else []))]


def _bars(command, row, up):
    """(pattern, who forbids it) for each pattern of an item in scope, or of a `repos` entry, that a command matches."""
    task, plan, found = up.get("task"), up.get("plan") or {}, []
    powershell = _is_powershell(row, task)
    scripts = _shell_scripts(command, powershell)
    lines = [_joined_words(script) for script in scripts]

    def hits(patterns, used):
        for pattern in patterns if isinstance(patterns, list) else []:
            own = _shell_scripts(pattern, powershell)[0] if _is_text(pattern) else []
            words = _shell_words(pattern, powershell) or pattern.split() if _is_text(pattern) else []
            if not words:
                continue
            if len(own) > 1:  # the pattern itself joins two commands
                form, texts = _pattern_re(_joined_words(own)), lines
            else:
                form, texts = _pattern_re(words), [one for part in used for one in (part.typed, part.bare, part.plain)]
            if any(form.search(" ".join(word.replace(" ", "\0") for word in one)) for one in texts):
                yield pattern

    if task:
        numbers = tuple(obj.get("number") for obj in (up["sprint"], up["session"]))
    else:  # a fact of a hand-off belongs to the task that makes it
        made_by = TASK_ID_RE.match(row["made_by"].strip()) if _is_text(row.get("made_by")) else None
        numbers = tuple(int(n) for n in made_by.groups()) if made_by else ()
    for item in _rows(plan, "items"):
        scope = _item_scope(item)
        if _has(item, "forbids") and scope is not None and numbers[:len(scope)] == scope:
            found += [(pattern, str(item.get("id"))) for pattern in hits(item["forbids"], [part for script in scripts for part in script])]

    folder = next((obj["folder"] for obj in (row, task or {}) if _is_text(obj.get("folder"))), "")
    entries, held = {}, {}  # the parts of an entry are the keys of a dict, so each part counts once
    for part in (part for script in scripts for part in script):
        opened = [(part.shell, target) for sign, target in part.redirects if "<<" not in sign and not _is_no_file(sign, target) and not target.live]
        for start, path in [(part.folder, ""), *part.named, *opened]:
            place = _in_folder(_in_folder(folder, start), path)
            if place not in held:
                held[place] = _repo_of(place, up)
            repo = held[place]
            if repo:
                entries.setdefault(repo[0], (repo[1], {}))[1][part] = True
    for k, (entry, used) in entries.items():
        found += [(pattern, f"config.repos[{k}]") for pattern in hits(entry.get("forbids"), used)]
    return list(dict.fromkeys(found))


def _lint_bars(command, row, where, errors, up, key="command"):
    """Refuse a command that an item of the plan or a `repos` entry of the config forbids."""
    to = f" to {_numbered_id(up, up['task'])}" if up.get("task") else ""
    errors.extend(f"{where}: '{key}' matches `{pattern}`, which {who} forbids{to}; use another command: {_quoted(command)}"
                  for pattern, who in _bars(command, row, up))


def _joined_replacement(script):
    """A command that deletes or overwrites a path has a neighbour: a command in another entry of its list, or of a list
    around it. The commands of one pipe share an entry. The `read` that feeds a loop, with the test beside it, is no neighbour."""
    fed = {part.list for part in script if part.head and part.bare[:1] == ["read"]}
    entries = {}
    for part in script:
        if part.list in fed and part.head and part.bare and part.bare[0] in ("read", "test", "[", "[["):
            continue
        level, place = part.list, part.place
        while level and place not in entries.setdefault(level, set()):
            entries[level].add(place)
            level, place = level.above, level.place
    alone = set()
    for part in filter(_replaces, script):
        level = part.list
        while level and level not in alone:
            if len(entries.get(level, ())) > 1:
                return True
            alone.add(level)
            level = level.above
    return False


def _lint_shell(typed, kind, where, errors, up, powershell=False):
    """What a runner may not do: a forbidden git verb, a delete that is joined with its check, and an install that nobody asked for."""
    scripts = _shell_scripts(typed, powershell)
    parts = [part for script in scripts for part in script]
    for verb in dict.fromkeys(filter(None, (_forbidden_verb(part.bare, kind) for part in parts))):
        errors.append(f"{where}: 'command' runs `git {verb}`, which rewrites the shared tree or index. The orchestrator stages and commits. "
                      f"To read an earlier state, use `git show <commit>:<path>`: {_quoted(typed)}")
    if any(map(_joined_replacement, scripts)):
        errors.append(f"{where}: 'command' deletes or overwrites a path and is joined with another command by `&&`, `||` or `;`. Give the "
                      f"delete a run of its own, and its check the next one: {_quoted(typed)}")
    if any(names is not None and not _names_install(names, up.get("step") if kind == "run" else None) for names in (_installed(p.bare) for p in parts)):
        errors.append(f"{where}: 'command' installs, updates or removes a package, and no step text asks for it. Run it in a step whose text "
                      f"names the install, such as \"Install pandas.\": {_quoted(typed)}")


def _lint_command(row, kind, where, errors, known, up):
    """One typed command, by its text alone: the slots, the variables, the program and the expected count.

    `kind` is the kind of its object in `SCHEMA_2`. `known` holds the citations that a brace may name, and a check or a run
    of a task may name `{base}` too. `up` holds the objects around it, with "task" and "step" when the command stands in one.
    """
    from lint_verification_gates import _holds_slot
    typed, powershell = row["command"], _is_powershell(row, up.get("task"))
    if kind in ("check", "run") and up.get("task"):
        known = {*known, "base"}  # the run writes the base commit into `{base}`
    command = re.sub(r"(?<!\$)\{([^{}]*)\}", lambda m: "x" if m[1] in known else m[0], typed)
    unknown = re.search(r"(?<!\$)\{(?:fact|claim):[^{}]*\}", command)
    if unknown:
        errors.append(f"{where}: 'command' names {unknown[0]}, which no fact or claim holds: {_quoted(typed)}")
    elif _holds_slot(command):
        errors.append(f"{where}: 'command' holds an open slot, which no fact and no claim fills: {_quoted(typed)}")
    if any(word.strip("\"'`") == "..." for word in command.split()):
        errors.append(f"{where}: 'command' holds a word that is only `...`: {_quoted(typed)}")
    scan = _scan(command, powershell)
    names = scan.names | {name.removeprefix("fact:") for name in known if name.startswith("fact:")}
    # `derive` writes the text of a `text` fact into the command, and this text may read a variable.
    names |= {name for fact in _rows(up["plan"], "facts") if fact.get("kind") == "text" and _is_text(fact.get("value"))
              for name in re.findall(r"\$\{?(?:(?i:env):)?([A-Za-z_]\w*)", fact["value"])}
    names |= {name for name in scan.uses if not powershell and HOST_NAME_RE.fullmatch(name)}
    errors.extend(f"{where}: 'command' uses ${name}, which neither the command nor a fact sets: {_quoted(typed)}"
                  for name in dict.fromkeys(scan.uses) if name not in names and not SHELL_NAME_RE.fullmatch(name))
    word = _program(command, powershell)
    if not scan.parts or (word is not None and not _is_program(word)):
        errors.append(f"{where}: 'command' must open with a program or a script, got {_quoted(typed)}")
    owed, expects = SCHEMA_2[kind].get("expect"), list(_spec_strings(row.get("expect")))
    if owed and (expects or ALWAYS not in owed) and all(re.fullmatch(r"\s*exit \d+\s*", e) for e in expects) and _prints_count(command, powershell):
        errors.append(f"{where}: 'expect' must state the count, for example `= 0`, because the exit code of this program passes a "
                      f"wrong count: {_quoted(typed)}")
    _lint_shell(typed, kind, where, errors, up, powershell)
    _lint_bars(typed, row, where, errors, up)


def _lint_commands(obj, kind, where, errors, known, up):
    """`_lint_command` for each object at or below this one that has a `command`, by the forms of `SCHEMA_2`."""
    if "command" in SCHEMA_2[kind] and _is_text(obj.get("command")):
        _lint_command(obj, kind, where, errors, known, up)
    up = {**up, "step": obj} if kind == "step" else up
    for key, (form, *_clauses) in SCHEMA_2[kind].items():
        below = re.search(r"[\[{](.+)[\]}]", form) if isinstance(form, str) else None
        if below and isinstance(obj.get(key), dict):
            _lint_commands(obj[key], below[1], f"{where}.{key}", errors, known, up)
        elif below:
            for at, row in _located(obj, key, where):
                _lint_commands(row, below[1], at, errors, known, up)


BEFORE_WORDS = ("review", "rehearsal", "condition")
_NUMBER = r"(?:-?\d+(?:\.\d+)?|\{(?:fact|claim):[^{}]+\})"
# The forms of `expect` that a command can meet.
EXPECT_RE = re.compile(rf'exit \d+|(?:=|>=|<=) {_NUMBER}|empty|(?:has|not) ".+"|same as (?:items|base|\{{(?:fact|claim):[^{{}}]+\}})', re.DOTALL)
PUBLISH_RE = re.compile(r"(?<![A-Za-z])(?:push|publish|release|upload)(?![A-Za-z])")

# A cost: one number and one unit without a space, so that the costs of all tasks can be added.
COST_RE = re.compile(r"\d+(?:\.\d+)? ([^\W\d_][^\s\d,;]*|[$\u20ac\u00a3])")
COST_KEYS = ("cost_expected", "cost_per_launch", "cost_total")


def _cost_unit(cost):
    """The unit of a well-formed cost, or None."""
    form = COST_RE.fullmatch(cost.strip()) if _is_text(cost) else None
    return form[1] if form else None


def _lint_costs(effect, where, errors, plan):
    """The three costs of an effect: their form, the unit of the first cost in the plan, and no cost beside `cost_expected: none`."""
    free, owes = _costs_none(effect), effect.get("kind") in ("paid", "live")
    first = next((unit for task in _plan_tasks(plan) for row in _rows(task, "effects") for key in COST_KEYS
                  if (unit := _cost_unit(row.get(key)))), "")
    for key in COST_KEYS:
        cost = effect.get(key)
        if not _is_text(cost) or (free and cost.strip().lower() == "none"):
            continue
        unit = _cost_unit(cost)
        if free and not owes:
            errors.append(f"{where}: '{key}' is {cost.strip()}, and 'cost_expected' is none, which stands for all three costs. Drop '{key}', or type "
                          "the expected cost")
        elif unit is None:
            errors.append(f"{where}: '{key}' must read `<number> <unit>`, such as `3 USD`, with no range, no band and no word such as "
                          f"about, so that the costs of the plan can be added, got {_quoted(cost)}")
        elif unit.lower().removesuffix("s") != first.lower().removesuffix("s"):
            errors.append(f"{where}: '{key}' is in {unit}, and the plan counts its costs in {first}; one plan uses one unit, got {_quoted(cost)}")


def _is_output(word, path, up):
    """A word names an output of a task: by its path, by the end of its path, or by the path of a file in it."""
    key, own = _file_key(word, up), _file_key(path, up)
    return _below(key, own) is not None or (f"/{own}".endswith(f"/{key}") and _same_file(word, path, up))


# The start of a word that hides a folder: a variable of a shell, `~/` or `../`. An option or a sign such as `@` may stand in front of it.
AFAR_RE = re.compile(r"(?:-\w|\w+:(?://)?|[^\w/\\$%~.]+)?(?:(?:\$(?:env:)?\w+|%\w+%)[^/]*|~|(?:\./)*\.\.)/")


def _names_afar(text, path, up):
    """A word of a text ends in the whole path of an output, and it starts with a variable, a command in its place, `~/` or `../`."""
    own = posixpath.normpath(path.replace("\\", "/"))
    # Each sign that would end a word inside the path gives way to one that does not.
    joined = WORD_BREAK_RE.sub("\x01", own)
    text = re.sub(r"`[^`\n]*`(?=/)", "$_", re.sub(r"[\"']", "", text.replace("\\", "/")))
    for _depth in range(2):  # a command may stand inside another one
        text = re.sub(r"\$\([^()]*\)|\$\{\{?[^{}]*\}\}?", "$_", text)
    text = text.replace(own, joined)
    ends = r"(?![\w.-])" if path.endswith(("/", "\\")) else r"(?![\w-]|[./]\w)"
    for word in _words_of(text):
        start = AFAR_RE.match(word)
        rest = posixpath.normpath(word[start.end():]) if start else ""
        found = re.search(rf"(?:^|/)({re.escape(joined)}){ends}", rest)
        # The folder of another session in front of an `Outputs/` path makes it another file.
        folder = re.search(r"(?:^|/)((?:Sprint|Session)-.*)$", rest[:found.end(1)]) if found and is_outputs_path(own) else None
        if found and (not folder or f"/{_file_key(path, up)}".endswith(f"/{folder[1]}")):
            return True
    return False


def _step_files(task, number, up):
    """The outputs of a task that a step reads or names in a command. A step that names none stands for all of them.

    So does a step that names them only behind a folder which nobody can look up, because this may be another file.
    """
    step = _rows(task, "steps")[number - 1]
    paths = [out["path"] for out in _rows(task, "outputs") if _is_text(out.get("path"))]
    texts = [r["command"] for r in _rows(step, "runs") if _is_text(r.get("command"))]
    reads = [r["path"] for r in _rows(step, "reads") if _is_text(r.get("path"))]

    def named(path, text):
        # The second test finds a path with a space, and one behind a colon as in `HEAD:docs/rows.md`.
        return any(_is_output(word, path, up) for word in _words_of(text)) or re.search(rf"(?<![\w./\\-]){re.escape(path)}(?![\w-]|[./\\]\w)", text)

    near = [p for p in paths if any(named(p, text) for text in texts) or any(_is_output(r, p, up) for r in reads)]
    return [p for p in paths if p in near or any(_names_afar(text, p, up) for text in texts + reads)] if near else paths


def _live_checks(task, number, target, up):
    """(check id, command or None, live step) of each check of a live step on the output that this step sends out."""
    tasks, files = _rows(up["session"], "tasks"), _step_files(task, number, up)
    for other in tasks[:_place(task, tasks)]:
        steps = _rows(other, "steps")
        for effect in _rows(other, "effects"):
            live = effect.get("step")
            if effect.get("kind") != "live" or not is_int(live) or not 1 <= live <= len(steps) or (other is task and live == number):
                continue
            if effect.get("target") != target and not any(_same_file(a, b, up) for a in _step_files(other, live, up) for b in files):
                continue
            named = set(_spec_strings(steps[live - 1].get("checks")))
            for criterion in _rows(other, "criteria"):
                name = _criterion_id(criterion, other)
                for k, check in enumerate(_rows(criterion, "checks"), 1):
                    check_id = check["id"] if _is_text(check.get("id")) else f"{name}.{k}"
                    if named & {name, check_id}:
                        yield check_id, check["command"].strip() if _is_text(check.get("command")) else None, live


def _lint_effects(task, where, errors, up):
    """The approval, the cost, the tests before and the undo of each effect of a version 2 task."""
    steps, known = _rows(task, "steps"), _citations(up["plan"], task)
    measured = _fact_ids(up["plan"], task, "measured", "handoff")
    number = task.get("number")
    ids = [_numbered_id(up, {"number": n}) for n in range(1, number + 1)] if is_int(number) else []
    gates = [gate.get("id") for gate in _rows(up["session"], "gates") if gate.get("before") in ids]
    scratch = [str(take.get("name")).replace("\\", "/").rstrip("/") for take in _rows(task, "takes") if take.get("kind") == "scratch"]

    for at, effect in _located(task, "effects", where):
        kind, step, target = effect.get("kind"), effect.get("step"), effect.get("target")
        text = target.strip().replace("\\", "/") if _is_text(target) else ""
        folder = next((s for s in scratch if s and f"{text}/".startswith(f"{s}/")), None)
        if folder and kind in ("delete", "outside write"):
            errors.append(f"{at}: 'target' lies in the scratch folder {folder} of `takes`, so this is no effect; drop the entry")
            continue
        placed = is_int(step) and 1 <= step <= len(steps)
        if is_int(step) and not placed:
            errors.append(f"{at}: 'step' must name a step of the task, 1 to {len(steps)}, got {step}")
        runs = [r["command"] for r in _rows(steps[step - 1], "runs") if _is_text(r.get("command"))] if placed else []
        if placed and kind in RUN_KINDS and (len(runs) > 1 or (not runs and kind != "live")):
            errors.append(f"{at}: step {step} holds {len(runs)} entries in `runs`, and the step of a {kind} effect holds the one run "
                          "that has the effect; give each other command a step of its own")
        _lint_target(target, at, errors, measured)

        foreign = bool(re.search(r"/|\.\w+$", text)) and not re.search(r"\s|://", text) and _outside(text, up)
        owed = [key for key in ("approval", "cost_expected") if (foreign or "://" in text) and kind not in (*RUN_KINDS, "outside write")]
        owed += [key for key in ("undo", "log", "control") if foreign and kind not in ("hook", "settings", "delete")]
        errors.extend(f"{at}: missing required key '{key}': {text} lies outside the repository" for key in owed if not _has(effect, key))
        if _is_text(effect.get("approval")) and effect["approval"] not in gates:
            errors.append(f"{at}: 'approval' must name a gate of this session whose `before` is this task or an earlier one, got "
                          f"{_quoted(effect['approval'])}")
        if kind in ("paid", "live") and _costs_none(effect):
            errors.append(f"{at}: 'cost_expected' must be a cost, because the kind is {kind}, got \"none\"")

        _lint_costs(effect, at, errors, up["plan"])

        conditions = _lint_before(effect, at, errors, known, {**up, "task": task})
        for key in ("undo", "control"):
            text = effect[key] if _is_text(effect.get(key)) else ""
            for command in re.findall(r"`([^`]+)`", text) or ([text] if text and key == "control" else []):
                _lint_bars(command, effect, at, errors, {**up, "task": task}, key)
        if placed and kind == "outside write" and any(PUBLISH_RE.search(command) for command in runs):
            checks = list(_live_checks(task, step, target, up))
            lacking = [(name, live) for name, command, live in checks if command and command not in conditions]
            errors.extend(f"{at}: 'before' lacks a `condition:` with the command of the check {name} of live step {live}, which tests "
                          "the same output" for name, live in lacking)
            if not lacking and len(conditions) < len(checks):
                errors.append(f"{at}: 'before' holds {len(conditions)} `condition:` entries, and the live steps on the same output have "
                              f"{len(checks)} checks")


def _lint_target(target, where, errors, measured):
    """The target of an effect: one known thing, or `{fact:<id>}; none: <what happens>` when a query picks it."""
    if not _is_text(target):
        return
    cited = re.match(r"\{fact:([^{}]+)\}\s*(?:;|$)", target.strip())
    if cited:
        if not re.fullmatch(r"\{fact:[^{}]+\}; none: \S.*", target.strip(), re.DOTALL):
            errors.append(f"{where}: 'target' must read `{{fact:<id>}}; none: <what happens>` when a query picks it, got {_quoted(target)}")
        elif cited[1] not in measured:
            errors.append(f"{where}: 'target' must cite a measured fact, which counts the searched set, got {_quoted(target)}")
    elif re.search(r"\$\{?\w|%\w+%", target):
        errors.append(f"{where}: 'target' holds a shell variable, so nobody knows what the step reaches, got {_quoted(target)}")
    elif re.search(r"\*|\{[^{}]*,[^{}]*\}", target) or ("?" in target and "://" not in target):
        errors.append(f"{where}: 'target' holds a glob, so nobody knows what the step reaches, got {_quoted(target)}")


def _lint_before(effect, where, errors, known, up):
    """The entries of `before`; returns the command of each condition."""
    entries = effect["before"] if _is_texts(effect.get("before")) else []
    found, conditions = set(), []
    for entry in entries:
        word, _colon, text = entry.strip().partition(":")
        text = text.strip()
        if word not in BEFORE_WORDS or not _colon:
            errors.append(f"{where}: 'before' must hold entries that open with review:, rehearsal: or condition:, got {_quoted(entry)}")
            continue
        found.add(word)
        if word == "condition":
            form = re.fullmatch(r"`([^`]+)` expect (.+)", text, re.DOTALL)
            if not form or not EXPECT_RE.fullmatch(form[2].strip()):
                errors.append(f"{where}: a condition of 'before' must read `condition: `<command>` expect <form>`, such as "
                              f"condition: `git diff --quiet` expect exit 0, got {_quoted(entry)}")
                continue
            conditions.append(form[1].strip())
            _lint_command({"command": form[1], "expect": [form[2]]}, "condition", f"{where}.before", errors, known, up)
            continue
        named = re.match(rf"(?:step (\d+)|{TASK_ID_RE.pattern})(?=,\s*\S|$)", text)
        if re.match(r"none\b", text):
            if not re.fullmatch(r"none,\s*\S.*", text, re.DOTALL):
                errors.append(f"{where}: 'before' gives no reason behind `{word}: none`; type `{word}: none, <reason>`")
        elif not named:
            errors.append(f"{where}: 'before' must open `{word}:` with `step <n>` or a task id, or read `none, <reason>`, got {_quoted(entry)}")
        elif named[1] and is_int(effect.get("step")) and effect["step"] > 0 and not 1 <= int(named[1]) < effect["step"]:
            errors.append(f"{where}: 'before' must name a step before step {effect['step']}, got {_quoted(entry)}")
    if entries and effect.get("kind") in RUN_KINDS:
        errors.extend(f"{where}: 'before' lacks an entry `{word}:`, which each {effect['kind']} step owes" for word in BEFORE_WORDS if word not in found)
    return conditions


# The clauses of a rule in prose, such as a record rule or an entry of `before`: what parts two clauses, and the label in front of one.
CLAUSE_RE = re.compile(r"\s*(?:,\s|[()]|\b(?:and|but|while|whereas|then|so)\s)\s*", re.IGNORECASE)
LABEL_RE = re.compile(r"\s*(?::(?=\s|$)|[-=]+>|\u2192|=|\||\s[-\u2013\u2014]+\s)\s*")


def _clauses(rule):
    """(number of the sentence, clause, a label stands in front of it, it is a label itself, the sentence behind it) for each clause
    of a record rule. A label is a text in front of a sign such as a colon."""
    for number, sentence in enumerate(re.split(r"[;\n]|\.(?:\s|$)", re.sub(r"[*`\"]", "", rule))):
        breaks = sorted((hit.start(), hit.end(), form is LABEL_RE) for form in (CLAUSE_RE, LABEL_RE) for hit in form.finditer(sentence))
        begin, labelled = 0, False
        for stop, following, label in [*breaks, (len(sentence), len(sentence), False)]:
            clause = sentence[begin:stop].strip(" -+\t")
            if clause:
                yield number, clause, labelled, label, sentence[stop:]
                labelled = label
            begin = max(begin, following)
