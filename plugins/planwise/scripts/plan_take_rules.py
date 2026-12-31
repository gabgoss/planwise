#!/usr/bin/env python3
"""Find the shared things that the commands of a task take: the rule `shared things` of `DERIVE` in `plan_derive_rules.py`.

The rule writes a `takes` entry for the git index, a run over the whole tree and each temp or scratch name in a command, with the command as
its cause. A typed entry for the same thing gets only the cause.

`_whole_tree` and `_tree_words` say whether a command tests, lints or sweeps the whole tree, and which paths it names. Other rules ask them too.
A command of the config is known by its program, its script and its verbs, whatever paths and options stand behind them. `only_lints` says that a command
reads files and tests no value in them. For a general program such as `rg` or `python -c`, no option takes a word away, because its letters mean other
things there.

What it cannot see: a program that tests a tree and stands neither in `WHOLE_TREE` nor in the config, the package behind a name for `cargo -p`, and
whether a path behind an option of an interpreter that runs no script, as in `node --test tests/`, is one. It counts as what the command reads.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import os
import posixpath
import re
from pathlib import Path

from plan_fields import _from_root, _git, _objects, _plain, _spread, repository_of
from plan_search_words import PASS_ON

# Programs that test, lint or sweep a tree, each with the words behind it that make it do so. An empty tuple: the program alone does.
WHOLE_TREE = {
    **dict.fromkeys(("pytest", "py.test", "tox", "nox", "jest", "vitest", "rspec", "ctest", "flake8", "pylint", "mypy", "pyright", "eslint", "tsc", "black", "isort",
                     "unittest", "phpunit", "yamllint", "markdownlint"), ((),)),
    "ruff": (("check",), ("format",)), "golangci-lint": (("run",),), "go": (("test",), ("vet",)), "cargo": (("test",), ("clippy",)), "dotnet": (("test",),),
    "make": (("test",), ("lint",), ("check",)), "mvn": (("test",),), "gradle": (("test",),), "bundle": (("exec", "rspec"),),
    **dict.fromkeys(("npm", "pnpm", "yarn", "bun"), (("test",), ("run", "test"), ("run", "lint"), ("lint",)))}
# Their options with a value behind them that says nothing about the files.
TREE_VALUES = {"-c", "-k", "-m", "-n", "-p", "-o", "-W", "-j", "--config", "--config-file", "--rootdir", "--junitxml", "--basetemp", "--ignore", "--deselect", "--select",
               "--extend-select", "--exclude", "--numprocesses", "--maxfail", "--tb", "--durations", "--cov", "--cov-report", "--output-format", "--project", "--env", "-e",
               "--color", "--cache-dir", "--line-length", "--target-version", "--max-warnings", "--reporter"}
# The same for single programs.
WORKSPACE = {"-w", "--workspace", "-F", "--filter"}
OWN_VALUES = {
    "unittest": {"-t", "--top-level-directory"}, "black": {"-t"}, "mypy": {"--package", "--module"}, **dict.fromkeys(("npm", "pnpm", "yarn", "bun"), WORKSPACE),
    "cargo": {"--features", "-F", "--target", "--target-dir", "--profile", "--manifest-path", "--message-format", "--test-threads", "--skip", "--format", "-D", "-A", "-Z", "--package", "--test", "--bin",
              "--bench", "--example"},
    "go": {"-run", "-bench", "-skip", "-count", "-timeout", "-tags", "-parallel", "-cpu", "-coverprofile", "-covermode", "-coverpkg", "-ldflags", "-gcflags", "-mod", "-modfile"},
    "dotnet": {"--filter", "--logger", "-l", "--configuration", "--framework", "-f", "--results-directory", "-r", "--verbosity", "-v", "--settings", "-s", "--collect"}}
# The programs that run Jest, itself or behind a script of the package.
JEST = ("npm", "pnpm", "yarn", "bun", "jest")
# The options that choose some tests or a package by its name, for a program that names no files. Jest takes a path there too.
CHOOSES = {
    "cargo": r"(?:-p|--(?:package|test|bin|bench|example))(?:=.*)?", "mvn": r"-D(?:it\.)?test=.+|(?:-pl|--projects)(?:=.*)?", "gradle": r"--tests(?:=.*)?", "go": r"--?run(?:=.*)?",
    "dotnet": r"--filter(?:=.*)?", **dict.fromkeys(JEST, r"(?i:--(?!\w*ignore)\w*patterns?)=.*\w.*")}
# Programs that check the form of files, and never a value in them. For a program that also tests, the verb says it.
LINTERS = {"ruff", "flake8", "pylint", "mypy", "pyright", "eslint", "tsc", "black", "isort", "yamllint", "markdownlint", "golangci-lint", "shellcheck", "hadolint", "prettier", "stylelint", "vale",
           "codespell", "py_compile", "compileall", "json.tool"}
# Commands that change only the shell, and general programs, which do many things: a command of the config with one of them is known only by all its words.
SETTINGS = {"cd", "pushd", "popd", "set", "export", "echo", "printf", "true", "false", ":", "exit", "test", "[", "[["}
GENERAL = PASS_ON | {"python", "find", "ls", "diff", "cmp", "docker", "env"}
# The options with which an interpreter runs no script, and those in front of its script that take the next word as their value. PowerShell knows no case.
SHELL_OPTIONS = r"-\w*[cns]\w*|--(?:version|help)", r"[-+]\w*[oO]|--(?:rcfile|init-file)"
POWERSHELL_OPTIONS = r"(?i:-(?:c|command\w*|cwa|e|ec|en\w*|h|help|\?))", r"(?i:-(?:ex\w*|ep|w\w*|in\w*p\w*|if|o\w*|config\w*|cus\w*|set\w*|v\w*))"
IN_FRONT = {
    "node": (r"-[cepi]|-pe|--(?:check|eval|print|test|run|interactive|version|help)(?:=.*)?", r"-[rC]|--(?:require|import|loader|experimental-loader|conditions|test-reporter|test-reporter-destination|title|env-file)"),
    "perl": (r"-(?![IMmxC])\w*[eEnpcv]\w*", r"-I"), "ruby": (r"-(?![IrCEKWx])\w*[enpc]\w*|--(?:version|help)", r"-[IrCE]"), "php": (r"-[lrSimvBRFEa]|--.*", r"-[dczt]"),
    **dict.fromkeys(("bash", "sh", "zsh", "dash"), SHELL_OPTIONS), **dict.fromkeys(("pwsh", "powershell"), POWERSHELL_OPTIONS)}
TEMP_RE = re.compile(r"(?:(?:\$\{?(?:env:)?(?:TMPDIR|TEMP|TMP)\b\}?|%(?:TEMP|TMP)%|/(?:var/)?tmp)|(?P<own>(?:[^/]*/)*?\.?(?:tmp|temp|scratch)))(?:/+(?P<below>[^/]+))?(?:/.*)?",
                     re.IGNORECASE)


def _shared_things(_spec, config, root, tasks, _last, _errors, _notes):
    """A `takes` entry for each shared thing that a command of the task shows, with the command as its cause."""
    import scaffold_plan as sp
    from plan_derive_rules import _version_2_tasks
    fresh = all(up["pending"] for _where, up, _task in _version_2_tasks(tasks))
    for where, up, task in _version_2_tasks(tasks):
        if not isinstance(task.get("takes", []), list):
            continue
        found = {}
        for _at, _kind, obj, around in _objects(task, "task", where, {**up, "task": task}):
            for key in ("command", "made_by", "control"):
                if sp._is_text(obj.get(key)):
                    base = next((_plain(row["folder"], around) for row in (obj, task) if sp._is_text(row.get("folder"))), "")
                    for thing in _takes_of(_spread(obj[key], around), sp._is_powershell(obj, task), base, config, root, {**up, "fresh": fresh}):
                        found.setdefault(thing, []).append(obj[key])
        takes = list(task.get("takes") or [])
        for (kind, name), causes in found.items():
            named = kind in ("scratch", "temp name")
            hits = [take for take in takes if isinstance(take, dict) and sp._is_text(take.get("name")) and (
                take.get("kind") in ("scratch", "temp name") and sp._below(sp._file_key(name, up), sp._file_key(_plain(take["name"], up), up)) is not None
                if named else take.get("kind") == kind and (take["name"] == name or take.get("cause") in causes or not sp._has(take, "cause")))]
            for take in hits[:1]:
                if not sp._has(take, "cause"):
                    take["cause"] = causes[0]
            if not hits:
                take = {"kind": kind, "name": name, "cause": causes[0]}
                freed = [k for k, step in enumerate(sp._rows(task, "steps"), 1) if any(sp._removes(run, name, {**up, "task": task}) for run in sp._rows(step, "runs"))]
                takes.append({**take, "freed_in": freed[0]} if named and len(freed) == 1 else take)
        if takes:
            task["takes"] = takes


def _takes_of(command, powershell, base, config, root, up):
    """(kind, name) of each shared thing that a command takes."""
    import scaffold_plan as sp
    found, sweeps = [], [text for repo in sp._rows(config or {}, "repos") if sp._is_text(repo.get("path")) for text in
                         (repo.get("sweep"), *(gate.get("command") for gate in sp._rows(repo, "gates") if gate.get("kind") in ("lint", "test"))) if sp._is_text(text)]
    typed = [_plain(take["name"], up).strip() for take in sp._rows(up["task"], "takes") if take.get("kind") in ("scratch", "temp name") and sp._is_text(take.get("name"))]
    for part in sp._scan(command, powershell).parts:
        words = sp._launched(list(part.bare))
        folder = sp._in_folder(base, part.folder)
        place = _tree_of(folder, root)
        # `-n` of `git commit` skips the hooks, and the commit still happens.
        dry = "--dry-run" in words or (words[1:2] != ["commit"] and any(re.fullmatch(r"-[A-Za-z]*n[A-Za-z]*", word) for word in words[2:]))
        if words[:1] == ["git"] and words[1:2] and words[1] in ("add", "stage", "rm", "mv", "commit") and not dry:
            found.append(("git index", f"the git index{place[0]}"))
        if place[1] and _whole_tree(words, sweeps, root and root / folder):
            found.append(("whole tree run", f"the whole tree{place[0]}"))
        kind = "rg" if words[:1] == ["rg"] else "grep"
        if words[:1] and words[0] in sp._SEARCHES:  # the pattern of a search is no path
            words = sp._search_words(words[1:], kind)[1]
        for word in [*words, *(str(target) for sign, target in part.redirects if "<<" not in sign)]:
            for text in re.split(r"[\s\"'`;|&<>(),=]+", word.replace("\\", "/")):
                form = TEMP_RE.fullmatch(text.rstrip("/")) if "://" not in text else None
                if not form or (not form["below"] and not (form["own"] and form["own"].lower().endswith("scratch"))):
                    continue
                own = form["own"] is not None
                # A path in a folder that the task typed is taken by that entry, also when the folder lies deeper than the first one below the temp folder.
                place = posixpath.normpath(sp._in_folder(folder, text)) if own else text
                if mine := next((name for name in typed if sp._below(sp._file_key(place, up), sp._file_key(name, up)) is not None), None):
                    found.append(("temp name", mine))
                    continue
                name = text[:form.end("below")] if form["below"] else form["own"]
                name = posixpath.normpath(sp._in_folder(folder, name)) if own else name
                if own and _is_kept(name, root, up):
                    continue
                found.append(("scratch" if own and "scratch" in form["own"].lower() else "temp name", name))
    return list(dict.fromkeys(found))


def _is_kept(name, root, up):
    """A file of the repository or an output of a task stands at or below a path, so its name is no temp name.

    Behind the start of a task its scratch files stand on the disk too, so only a file that git tracks counts then.
    """
    import scaffold_plan as sp
    key = sp._file_key(name, up)
    there = root and (root / key).exists() and (up["fresh"] or _git(repository_of(root / key) or root, "ls-files", "-z", "--", str(root / key)))
    return bool(there) or any(sp._below(act.key, key) is not None or sp._below(key, act.key) is not None for act in up["site"].acts)


def _tree_of(folder, root):
    """(" of <repository>" for another repository than that of the plan, True when the folder is the top of a repository)."""
    if not root:
        return ("" if folder in ("", ".") else f" of {folder}"), folder in ("", ".")
    full = Path(os.path.abspath(os.path.join(root, os.path.expanduser(folder))))
    above = repository_of(full)
    own = above in (None, repository_of(root)) or above == root
    return "" if own else f" of {_from_root(above, root)}", full in (root, above)


def _script_first(words):
    """The words of an interpreter without the options in front of its script. They stay as they are when one of them says that no script runs."""
    no_script, valued = IN_FRONT[_name(words)]
    k = 1
    while words[k:] and re.match(r"[-+].", words[k]):
        if re.fullmatch(no_script, words[k]):
            return words
        k += 2 if re.fullmatch(valued, words[k]) else 1
    return [words[0], *words[k:]] if words[k:] else words


def _program_words(words):
    """The words of a command without a launcher, and with a module of Python or the script of an interpreter directly behind its program."""
    import scaffold_plan as sp
    words = sp._launched(words)
    if re.fullmatch(r"py(?:thon)?[\d.]*(?:\.exe)?", os.path.basename(words[0]) if words else ""):
        k = words.index("-m") if "-m" in words else 0
        if k and not any(word.endswith(".py") for word in words[:k]):
            return words[k + 1:]
        rest = words[1:]
        while rest and rest[0].startswith("-") and rest[0] not in ("-", "-c"):
            rest = rest[2 if sp.PYTHON_VALUES.fullmatch(rest[0]) else 1:]
        words = ["python", *rest]
    return _script_first(words) if _name(words) in IN_FRONT else words


def only_lints(words):
    """A command checks the form of files, so no value in them makes it fail."""
    import scaffold_plan as sp
    words = _program_words(words)
    name = _name(words)
    return name in LINTERS or (name in WHOLE_TREE and bool({"lint", "vet", "clippy"} & set(words[1:3]))) or bool(set(sp.SYNTAX_ONLY.get(name, ())) & set(words[1:2]))


def _name(words):
    return os.path.basename(words[0] if words else "").removesuffix(".exe")


def _names_path(word, base):
    from scaffold_plan import _is_path_word
    return _is_path_word(word) or word in (".", "..") or bool(base and (base / word).exists())


def _spelled(word):
    return posixpath.normpath(word) if "/" in word else word


def _runs_script(words):
    """An interpreter has its script directly behind it."""
    from scaffold_plan import SYNTAX_ONLY
    return _name(words) in ("python", *SYNTAX_ONLY) and bool(words[1:2]) and not words[1].startswith("-")


def _values_of(words):
    """The options of a program that have a value behind them, or None for a general program, where nobody knows them."""
    import scaffold_plan as sp
    name = _name(words)
    if name in (*GENERAL, *sp._SEARCHES, *sp.SYNTAX_ONLY) and not _runs_script(words):
        return None
    return TREE_VALUES | OWN_VALUES.get(name, set())


def _operands(words, valued):
    """The words that are neither an option nor the value of one."""
    found, skip = [], False
    for word in words:
        if skip or (word.startswith("-") and len(word) > 1):
            skip = not skip and word in valued
        else:
            found.append(word)
    return found


def _front_of(words, base):
    """(the program of a command of the config with its script and its verbs, the options that have a value there), or None.

    A general program is known by each word in front of its first path, or by all its words when a path stands directly behind it."""
    name, known = _name(words), _values_of(words)
    if not name or name in SETTINGS:
        return None
    if known is None:
        typed = _operands(words, ())
        stop = next((k for k, word in enumerate(typed) if k and _names_path(word, base)), len(typed))
        return [_spelled(word) for word in (typed[:stop] if stop > 1 else typed)], set()
    front, valued, option, is_open = [_spelled(word) for word in words[:1 + _runs_script(words)]], set(), None, True
    for word in words[len(front):]:
        if word.startswith("-") and len(word) > 1:
            option = None if "=" in word else word
            continue
        if option in TREE_VALUES or (option and len(front) > 1 and not _names_path(word, base)):
            valued.add(option)
        elif _names_path(word, base):
            is_open = False
        elif is_open:
            front.append(word)
        option = None
    return front, valued


def _module_path(name, base, is_package):
    """The path of a package or a module, at the root or below `src`."""
    path = name.replace(".", "/")
    front = "src/" if base and not (base / path.partition("/")[0]).exists() and (base / "src" / path.partition("/")[0]).exists() else ""
    return f"{front}{path}{'' if is_package or (base and (base / front / path).is_dir()) else '.py'}"


def _tree_words(words, sweeps, base):
    """The paths that a test, a lint or a sweep names: [] for the whole tree, None for another command and for one that chooses its tests by a name."""
    from plan_derive_rules import _commands_of
    words = _program_words(words)
    name = _name(words)
    known = [[name, *verb] for verb in WHOLE_TREE.get(name, ()) if words[1:1 + len(verb)] == list(verb)]
    valued = _values_of(words) or set()
    size = max(map(len, known), default=0)
    for front, own in () if known else filter(None, (_front_of(_program_words(typed), base) for text in sweeps for typed in _commands_of(text))):
        if front == [_spelled(word) for word in _operands(words, valued | own)[:len(front)]]:
            size, valued = max(size, len(front)), valued | own
    if not size or {"--help", "--version"} & set(words):
        return None
    operands = _operands(words, valued)
    # The script of an interpreter and the verb of `go` are no paths, and neither is a text of code.
    first = 1 + (name == "go" or _runs_script(words))
    found = [word for k, word in enumerate(operands) if k >= size or (not known and k >= first and _names_path(word, base) and not re.search(r"[\s()]", word))]
    if name in JEST:
        found += [value for word in words[1:] if re.fullmatch(CHOOSES[name], word) and _names_path(value := word.partition("=")[2], base)]
    # `make test FILES=<path>` hands a path on in a variable.
    found = [path for word in found for path in [re.sub(r"^\w+=", "", word)] if path == word or _names_path(path, base)]
    if name == "unittest" and "discover" in found:
        typed = [word.partition("=")[2] for word in words if word.startswith("--start-directory=")]
        found = (typed or [word for word in found if word != "discover"])[:1]  # behind it stand the pattern and the top folder
    elif name == "mypy":
        both = [(word.partition("=")[0], word.partition("=")[2] if word.startswith("--") and "=" in word else after) for word, after in zip(words, [*words[1:], ""], strict=True)]
        found += [_module_path(value, base, option in ("-p", "--package")) for option, value in both if option in ("-p", "--package", "-m", "--module") and value]
    if known and name in ("cargo", "mvn", "gradle", "make"):
        names, found = found if words[1] == "test" and name == "cargo" else [], found if name == "make" else []
        found = [word for word in found if _names_path(word, base)]
        if names:
            return None
    if not all(re.fullmatch(r"(?:\./?)?(?:\.\.\.|\*\*?|\*\*/\*)?", word) for word in found):
        return found
    return None if known and any(re.fullmatch(CHOOSES.get(name, "(?!)"), word) for word in words[1:]) else []


def _whole_tree(words, sweeps, base=None):
    """A test, lint or sweep command names no file and no folder."""
    return _tree_words(words, sweeps, base) == []
