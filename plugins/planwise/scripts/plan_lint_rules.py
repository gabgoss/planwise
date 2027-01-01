#!/usr/bin/env python3
"""Refuse a searched text without a writer, a comparison without a clear earlier state, and drop a task order that the fields explain.

`_lint_criteria` of `plan_criteria_rules.py` and `_lint_tasks` of `scaffold_plan.py` call these functions, for a task of version 2 only:

* `searched_texts(check, where, errors, up)`: a check that searches a text owes `literal_from`, which names the writer of the text, and
  `passes_on`, a sample of correct output. `derive` of `plan_fields.py` fills both where it can, and reports a text without a writer, a typed
  writer that does not hold the text, and a sample that the pattern does not match. A check behind `derive` has a `kind`, and what `derive` has
  judged is not judged again. An absent text that `fails_on` or `fails_with` shows owes no writer. A check that only expects absent texts, or
  `same as`, owes no sample. The same holds for a search in `$(...)` or in a condition. No sample is owed either for one whose sample `derive` can still build from `old` and `new` of a change. A completed task owes nothing.
* `earlier_state(check, where, errors, up)`: `base` is a commit, a fact or `copy in step <n>`. A command of this step stores the copy in a file that the check
  reads, or runs a program that names no file for its output, and work comes between the copy and the check. A copy counts as read when the check names its
  files by a variable, and when nobody can tell the target of the copy from the command. `touch` counts for a check that asks for the time of the file. A `git status` owes `--porcelain`, `--untracked-files=all` and typed paths, and the top of a repository is no such
  path. A program that both readings run is no longer the same when a later step writes it, and the lint reports it when such a step also writes a
  file that both readings read. A program that is itself the work passes, and so does code that both readings only measure.
* `stored_values(task, where, errors, up)`: a hash, a size or a count that a step stores is taken behind the last write of its file. A value that
  is stored before the work is an earlier state, and passes when it goes into no output of the task, or when a check has `base: copy in step <n>`.
  The number of the files in a folder changes only when a step creates, deletes or moves one of them. A list with a filter that `_listing` cannot read, such
  as `rg -t` or a pattern of `fd` that is no ending, gives no error. What git reads from commits changes with no edit.
* `explained_order(tasks, where, up)`: the entries of `depends_on` that the fields explain, as [(task, entry, line)]. It gives an entry without `why`
  the cause. An entry for a session or a sprint counts when each task there has a cause. For a task of another session only a kind of `STATE` counts,
  because `prerequisites` of `plan_order_rules.py` reads no other one there. `up["search"]` is the dict `shared` that a build hands on to `resolve`, `edges`
  and `to_core`, so all of them use one index of the repository.
* `drop_order(entries, notes)`: removes these entries, and adds their lines to the notes. It runs behind the rules on the tasks, because an
  error names an entry by its place in the list.

What they cannot see: a hash, a size or a count that a script, `awk`, `ls -l` or a method of .NET takes, a property such as `$file.Length` of a variable, a value
that a function or a file hands on, which file of an output folder a step writes, a pattern behind `xargs` or `find -exec`, the text behind a search in
`$(...)` or in a condition, and the step of a fact whose `made_by` names only its task.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import os
import posixpath
import re
from fnmatch import fnmatch
from functools import partial
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace

from plan_edges import STATE, _uses, causes_of
from plan_fields import _plain, _spread, _walk, repository_of
from plan_moving_rules import LISTERS
from plan_order_rules import MADE_RE, _pairs, _target
from plan_output_rules import (
    _folder,
    _name_of,
    _operands,
    _parts,
    _runs,
    _words_of,
)
from plan_producer_rules import RELOCATES, _owes_producer, _reached
from plan_search_words import (
    FD_VALUES,
    MAGIC_RE,
    PASS_ON,
    RG_VALUES,
    _excluded,
    _groups,
    _ignored,
    _listed_keys,
    _listing,
    _lists_files,
    _searches,
    _texts,
)
from plan_take_rules import only_lints

COPY_RE = re.compile(r"copy in step (\d+)\b.*", re.DOTALL)
STATUS = "git status --porcelain --untracked-files=all"
PORCELAIN_RE = re.compile(r"--porcelain(?:=v?[12])?|-z|--null")
UNTRACKED_RE = re.compile(r"(?:--untracked-files|-[a-z]*u)(?:=?(all|no|normal))?")
HASHES_RE = re.compile(r"(?:sha\d*|md5|b[23]|ck)sum|shasum|md5|cksum|get-filehash")
DIGESTS_RE = re.compile(r"dgst|md[245]|sha\d+(?:-\d+)?|sha3-\d+|blake2\w+|sm3|rmd160|ripemd(?:160)?")  # the commands of `openssl`
SIZES = {"stat", "du"}
# The cmdlets that write what a pipe gives them, and the files that keep nothing.
KEEPERS = {"tee", "tee-object", "out-file", "set-content", "add-content", "export-csv", "export-clixml"}
NOTHING_RE = re.compile(r"/dev/null|nul:?|\$null", re.IGNORECASE)
CONDITIONS = {"if", "elif", "elseif", "while", "until"}
TESTS = {"test", "[", "[["}
SETS = {"export", "local", "declare", "readonly", "typeset"}
# Commands that show something and store nothing by themselves.
SHOWS = (PASS_ON - {"tee"}) | LISTERS | SIZES | TESTS | {"echo", "printf", "cd", "pushd", "popd", "true", "false", ":", "exit", "diff", "cmp"}
SHOWS_OF_GIT = {"status", "diff", "log", "show", "grep", "ls-files", "rev-parse", "hash-object", "ls-tree", "ls-remote", "blame", "annotate", "shortlog", "rev-list", "cat-file", "describe",
                "merge-base", "diff-tree", "reflog", "for-each-ref", "show-ref", "name-rev", "check-ignore", "fetch", "config", "remote", "clean", "rm"}
# Commands that change or ask something and keep no contents of a file.
KEEP_NOTHING = {"mkdir", "rmdir", "rm", "unlink", "touch", "chmod", "chown", "sleep", "date", "kill", "wait", "set", "unset", "shopt", "which", "type", "env", "pwd", "uname", "whoami", "hostname", "id",
                "ps", "df", "file", "read", "less", "more", "basename", "dirname", "realpath", "readlink", "fd", "fdfind", "get-content", "gc", "test-path", "remove-item", "ri", "new-item", "ni",
                "write-host", "write-output", "start-sleep", "get-date", "get-item", "gi", "select-string", "sls", "compare-object", "measure-object", "measure", *SETS}
COPIERS = {"cp", "mv", "install", "rsync", "scp", "ln", "copy", "xcopy", "robocopy", "copy-item", "cpi", "move-item"}
# An option that names the file for the output of a program.
OUT_RE = re.compile(r"(--?(?:o|out|output|outfile|dest|destination|junit-?xml|report)(?:[-_]?(?:file|path|dir|folder))?)(?:=(.*))?", re.IGNORECASE)
# The commands of git that read only commits, and a revision among the words of the other ones.
FROM_COMMITS = {"log", "shortlog", "show", "whatchanged", "rev-list", "ls-tree", "cat-file", "diff-tree", "rev-parse", "merge-base", "describe", "archive", "format-patch", "range-diff", "reflog",
                "for-each-ref", "show-ref", "name-rev", "cherry"}
REVISION_RE = re.compile(r"(?:HEAD|@|ORIG_HEAD|FETCH_HEAD)(?:[~^@].*)?|[0-9a-f]{7,40}(?:[~^].*)?|\{(?:base|fact:[^}]*)\}(?:[~^].*)?|[^/].*\.{2,3}.*|[\w./-]+[~^]\d*")
FD_OPENS = {"-x", "-X", "--exec", "--exec-batch", "-S", "--size", "--changed-within", "--changed-before"}
# The options that ask for the time of a file, with the file behind them. The two of `test` have one in front of them too.
TIMES_RE = re.compile(r"-[ac]?newer(?:[aBcm]{2})?|--newer|--older|-nt|-ot")
# A name that only the shell knows. `$?` and `$#` are numbers.
OPEN_RE = re.compile(r"\$(?![?#])|[%{]")
INTERPRETER_RE = re.compile(r"python[\d.]*|pypy[\d.]*|py|node|bun|deno|tsx|ts-node|bash|sh|zsh|dash|ksh|pwsh|powershell|perl|ruby|php|rscript|source|\.")


# ---- the texts that a check searches

def searched_texts(check, where, errors, up):
    """The writer of each searched text, and a sample on which the pattern hits."""
    import scaffold_plan as sp
    if not sp._is_text(check.get("command")) or not up["pending"]:
        return
    searches = _searches(check, up, _folder(check, up))
    typed, judged = sp._has(check, "literal_from"), sp._has(check, "kind")
    rooted = SimpleNamespace(root=True)  # an author can name a writer without a project too
    lacking = [] if typed or (judged and up["site"].root) else [
        searches[group[0]].shown for group in _groups(searches) if _owes_producer(searches[group[0]], check, rooted, up)]
    if lacking:
        errors.append(f"{where}: missing required key 'literal_from': the check searches {', '.join(map(sp._quoted, lacking))}, and nothing says who writes "
                      "this text. Name its writer: `step <n>`, a named part of an output, `today: <path>` or `tool: <program>`")
    if typed and not judged and sp._is_texts(check["literal_from"]) and searches and len(check["literal_from"]) not in (1, len(searches)):
        errors.append(f"{where}: 'literal_from' has {len(check['literal_from'])} entries, and the check searches {len(searches)} texts: "
                      f"{', '.join(sp._quoted(search.shown) for search in searches)}. Name one place for each, or one for all of them")
    present = [search for search in searches if search.form is not None and search.wanted == "present"]
    if not present or lacking:
        return
    if not sp._has(check, "passes_on"):
        if not typed or _can_build(present, up, judged):
            return
        errors.append(f"{where}: missing required key 'passes_on' (owed when the check searches a text, and no change with `old` and `new` gives the line). "
                      f"Give a line of correct output that holds {sp._quoted(present[0].shown)}")
    elif not judged and sp._is_text(check["passes_on"]):
        sample = _plain(check["passes_on"], up)
        errors.extend(f"{where}: 'passes_on' is {sp._quoted(check['passes_on'])}, which does not hold the searched text {sp._quoted(present[group[0]].shown)}. "
                      "Give a sample that the check accepts"
                      for group in _groups(present) if not any(present[k].form.search(text) for k in group for text in _texts(present[k], sample)))


def _can_build(searches, up, judged):
    """`derive` did not look at the files yet, and `new` of a change with `old` shares a word with the searched text in a file of the search."""
    import scaffold_plan as sp
    if judged and up["site"].root:
        return False
    task = up["task"]
    homes = [(sp._file_key(_plain(out["path"], up), up), set(re.findall(r"\w+", _plain(change["new"], up)))) for change in sp._rows(task, "changes")
             if sp._is_text(change.get("old")) and sp._is_text(change.get("new")) and change.get("kind") not in RELOCATES
             for out in sp._home_outputs(change, task, up) if sp._is_text(out.get("path"))]
    return any(_reached(key, search.files) and words & set(re.findall(r"\w+", " ".join(piece for pieces in search.pieces for piece in pieces)))
               for search in searches if search.files for key, words in homes)


# ---- the earlier state of a comparison

def earlier_state(check, where, errors, up):
    """The form and the place of `base`, and each `git status` of the command."""
    import scaffold_plan as sp
    command, steps = check.get("command"), sp._rows(up["task"], "steps")
    if sp._is_text(command):
        _status(command, check, where, errors, up)
    if not sp._is_text(check.get("base")):
        return
    base = check["base"].strip()
    copied = COPY_RE.fullmatch(base)
    if not copied:
        if not sp.COMMIT_RE.fullmatch(base):
            errors.append(f"{where}: 'base' must be a commit id, a fact such as `{{fact:<id>}}`, or `copy in step <n>`, got {sp._quoted(check['base'])}")
        return
    taken = int(copied[1])
    if not 1 <= taken <= len(steps):
        errors.append(f"{where}: 'base' names step {taken}, and the task has {len(steps)} steps")
        return
    early = [k for k in sp._check_steps(check, up) if k < taken]
    if early:
        errors.append(f"{where}: 'base' is a copy that step {taken} takes, and step {early[0]} runs the check before it. Take the copy in an earlier step")
    elif not any(_stores(run, _compared(check, up), _timed(check, up), up) for run in sp._rows(steps[taken - 1], "runs") if sp._is_text(run.get("command"))):
        errors.append(f"{where}: 'base' is a copy that step {taken} takes, and no command of this step keeps anything that the check reads. Give the step a command such as "
                      "`cp <file> <copy>` in `runs`, or name the step that takes the copy")
    elif not _works_behind(taken, check, up):
        errors.append(f"{where}: 'base' is a copy that step {taken} takes, and no step changes or runs anything between the copy and the check, so the two "
                      "readings are always equal. Take the copy before the work")
    elif sp._is_text(command):
        _changed_program(command, check, taken, where, errors, up)


def _keeps_nothing(words):
    """A command shows, checks or asks something, and leaves no contents behind."""
    program = _name_of(words)
    return program in SHOWS or program in KEEP_NOTHING or HASHES_RE.fullmatch(program) or (program == "git" and set(words[1:2]) <= SHOWS_OF_GIT) or only_lints(words)


def _compared(check, up):
    """The keys of the files that a check reads, or None when nobody can tell: it has no command, runs a program of the project, names a file by a
    variable, or compares with `same as`."""
    import scaffold_plan as sp
    if not sp._is_text(check.get("command")) or any(entry.strip().startswith("same as") for entry in sp._spec_strings(check.get("expect"))):
        return None
    parts = _parts(check["command"], up, check)
    if any(part.bare and not _keeps_nothing([str(word) for word in sp._launched(list(part.bare))]) and _name_of(part.bare) not in KEEPERS for part in parts):
        return None
    keys = {key for part in parts for key in _keys_of(part, check, up)} | {sp._file_key(_plain(path, up), up) for path in sp._spec_strings(check.get("reads"))}
    return None if any(map(OPEN_RE.search, keys)) else keys


def _timed(check, up):
    """The keys of the files whose time a check asks for, and each word of a program that nobody knows."""
    import scaffold_plan as sp
    found = set()
    for part in _parts(check["command"], up, check) if sp._is_text(check.get("command")) else ():
        words = [str(word) for word in sp._launched(list(part.bare))]
        names = words[1:] if words and (_name_of(words) == "stat" or not _keeps_nothing(words)) else [
            name for front, word, behind in zip(["", *words], words, [*words[1:], ""], strict=False) if TIMES_RE.fullmatch(word) for name in ([front] if word in ("-nt", "-ot") else []) + [behind]]
        found |= {sp._file_key(sp._in_folder(sp._in_folder(_folder(check, up), part.folder), name), up) for name in names if name and not name.startswith("-")}
    return found


def _stores(run, compared, timed, up):
    """A command keeps something in a file that the check reads, or sets the time that it asks for. Nobody knows what a program of the project does, so it counts when it
    names no file for its output."""
    import scaffold_plan as sp
    for part in _parts(run["command"], up, run):
        words = [str(word) for word in sp._launched(list(part.bare))]
        kept, read = _targets(part, run, up) | _copies(words, part, run, up), compared if compared is None else compared | timed
        if _name_of(words) == "touch":
            kept, read = _copies(words, part, run, up), timed
        if any(read is None or re.search(r"[$%{*]", key) or _reached(key, read) or any(OPEN_RE.search(name) or _reached(name, [key]) for name in read) for key in kept):
            return True
        if words and not kept and not _keeps_nothing(words):
            return True
    return False


def _copies(words, part, row, up):
    """The keys of the files or folders into which a command copies, or that an option names for its output. A star stands for a target that nobody can tell."""
    import scaffold_plan as sp
    program, rest, names = _name_of(words), words[1:], []
    if program in COPIERS:
        given = [value for option, value in pairwise(rest) if re.fullmatch(r"-t|-dest\w*", option, re.IGNORECASE)] + [
            form[1] for word in rest if (form := re.fullmatch(r"(?:--target-directory=|-dest\w*:)(.+)", word, re.IGNORECASE))]
        rest = [word for word in rest if program not in ("robocopy", "xcopy", "copy") or not re.fullmatch(r"/{1,2}(?:[A-Za-z?]|[A-Za-z-]+:.*|[A-Z]+)", word)]
        sources = {"-path", "-literalpath"}
        named = _operands(rest, {"-m", "-o", "-g", "-e", *sources})
        if program in ("robocopy", "xcopy"):
            names = named[1:2]  # behind the target stand the names of files
        elif len(named) > 2 and rest[-2:-1] != ["--"] and any(option.startswith("-") and value is named[-1] for option, value in pairwise(rest)):
            names = given or ["*"]  # the last word can be the value of the option in front of it
        else:
            names = given or (named[-1:] if len(named) > 1 or sources & set(map(str.lower, rest)) else [])
    elif program == "touch":
        names = _operands(rest, {"-d", "-t", "-r", "--date", "--reference"})
    elif words[:3] == ["git", "worktree", "add"]:
        names = _operands(rest[2:], {"-b", "-B", "--reason"})[:1]
    elif program == "sed":
        ending = next((form[1] for word in rest if (form := re.fullmatch(r"(?:-i|--in-place=)(.+)", word))), "")
        names = [f"{word}{ending}" for word in rest if ending and sp._is_path_word(word) and not word.startswith("-")]
    elif program == "dd":
        names = [word[3:] for word in rest if word.startswith("of=")]
    elif program == "tar" and rest and "c" in rest[0]:
        names = next(([value] for option, value in pairwise(rest) if re.fullmatch(r"-?\w*f|--file", option)), [])
    elif program == "sort" or not _keeps_nothing(words) or only_lints(words):
        names = [form[2] or value for word, value in zip(rest, [*rest[1:], ""], strict=False) if (form := OUT_RE.fullmatch(word))]
    folder = sp._in_folder(_folder(row, up), part.folder)
    return {sp._file_key(sp._in_folder(folder, name), up) for name in names if name and not NOTHING_RE.fullmatch(name)}


def _works_behind(taken, check, up):
    """A step from the copy to the check writes an output or runs a command. An output whose step nobody knows counts too."""
    import scaffold_plan as sp
    task = up["task"]
    last = max(sp._check_steps(check, up), default=len(sp._rows(task, "steps")))
    writes = [_writes(out, up) for out in sp._rows(task, "outputs") if sp._is_text(out.get("path"))]
    return any(not steps or any(taken <= k <= last for k in steps) for steps in writes) or any(
        sp._rows(step, "runs") for step in sp._rows(task, "steps")[taken:last])


def _status(command, check, where, errors, up):
    """Refuse a `git status` whose lines depend on the settings of a machine or on the work of others."""
    import scaffold_plan as sp
    base = _folder(check, up)
    for part in _parts(command, up, check):
        words = list(map(str, part.bare))
        if words[:2] != ["git", "status"]:
            continue
        cut = words.index("--") if "--" in words else len(words)
        options = [word for word in words[2:cut] if word.startswith("-")]
        paths = [word for word in words[2:cut] if not word.startswith("-")] + words[cut + 1:]
        folder = sp._in_folder(base, part.folder)
        shown = [form[1] or "all" for word in options if (form := UNTRACKED_RE.fullmatch(word))]
        lacks = [f"`{word}`" for word, given in (
            ("--porcelain", any(map(PORCELAIN_RE.fullmatch, options))), ("--untracked-files=all", shown[-1:] == ["all"])) if not given]
        # `xargs` and `find` put the paths behind the command.
        if not (part.front and part.front[0] == "xargs") and "{}" not in paths and not any(_names_part_of_tree(path, folder, up) for path in paths):
            lacks.append("typed paths")
        if lacks:
            errors.append(f"{where}: 'command' runs `git status` without {' and '.join(lacks)}, so its lines change with the settings of the machine or with the "
                          f"work of others. Write `{_correct_status(part, folder, up)}`")


def _names_part_of_tree(path, folder, up):
    """A pathspec names a file or a folder, and not the whole tree or only what it leaves out."""
    import scaffold_plan as sp
    magic, top = MAGIC_RE.match(path), False
    if magic:
        words, signs = (magic["words"] or "").split(","), magic["signs"] or ""
        if "exclude" in words or re.search(r"[!^]", signs):
            return False
        path, top = path[magic.end():], "top" in words or "/" in signs
    key = sp._file_key(path if top else sp._in_folder(folder, path), up) if path else "."
    return key not in (".", "/") and not re.fullmatch(r"[*/.]+", key) and not _is_top(re.sub(r"(?:/\*+)+$", "", key), up)


def _is_top(key, up):
    """A folder is the top of a git repository: on the disk, by `repos` of the config, or as a folder beside the project that is not on this disk."""
    import scaffold_plan as sp
    root = up["site"].root
    if root and (full := Path(os.path.abspath(root / os.path.expanduser(key)))).exists():
        return repository_of(full) == full
    typed = [sp._file_key(row["path"], up) for row in sp._rows(up.get("config") or {}, "repos") if sp._is_text(row.get("path"))]
    return key in typed or re.fullmatch(r"(?:\.\./)+[^/*]+", key) is not None


def _correct_status(part, folder, up):
    """The command over the outputs of the task, as the folder of the typed one sees them."""
    import scaffold_plan as sp
    paths = []
    for out in sp._rows(up["task"], "outputs"):
        old = [out["moved_from"]] if out.get("action") == "move" and sp._is_text(out.get("moved_from")) else []
        paths += [path for path in ([*old, out["path"], *sp._split_paths(out)] if sp._is_text(out.get("path")) else [])]
    if folder:
        here = sp._file_key(folder, up)
        seen = [posixpath.relpath(sp._file_key(path, up), here) for path in paths if posixpath.isabs(here) == posixpath.isabs(sp._file_key(path, up))]
        paths = [path for path in seen if not path.startswith("../")] or ([] if _is_top(here, up) else seen)
    git = "git" + "".join(f" {word}" for word in part.front) if part.front and part.front[0].startswith("-") else "git"
    told = [f'"{path}"' if re.search(r"\s", path) else path for path in dict.fromkeys(paths)] or ["<path>"]
    return f"{STATUS.replace('git', git, 1)} -- {' '.join(told)}"


def _executed(part, row, up):
    """The keys of the files that a command executes: its program, or the script behind an interpreter."""
    import scaffold_plan as sp
    words = sp._launched(list(_words_of(part)))
    if not words:
        return set()
    names, rest = [words[0]], iter(words[1:])
    for word in rest if INTERPRETER_RE.fullmatch(_name_of(words)) else ():
        if word == "-m":
            module = str(next(rest, "")).replace(".", "/")
            names = [f"{module}.py", f"{module}/__main__.py"]
            break
        if word in ("-c", "-e", "-Command"):
            break
        if word in ("-W", "-X", "-r", "--require", "-ExecutionPolicy", "run") or word.startswith("-"):
            next(rest, "") if word in ("-W", "-X", "-r", "--require", "-ExecutionPolicy") else None
            continue
        names = [word]
        break
    return {sp._file_key(sp._in_folder(sp._in_folder(_folder(row, up), part.folder), str(name)), up) for name in names}


def _changed_program(command, check, taken, where, errors, up):
    """Refuse a comparison whose two readings run a program that changes between them, beside a file that they read."""
    import scaffold_plan as sp
    task = up["task"]
    runs = [run for run in sp._rows(sp._rows(task, "steps")[taken - 1], "runs") if sp._is_text(run.get("command"))]
    early = [(part, run) for run in runs for part in _parts(run["command"], up, run)]
    late = [(part, check) for part in _parts(command, up, check)]
    run_by_both = set.intersection(*({key for part, row in reading for key in _executed(part, row, up)} for reading in (early, late)))
    if not run_by_both:
        return
    read = [{key for part, row in reading for key in _keys_of(part, row, up)} - run_by_both for reading in (early, late)]
    programs, others = {}, []
    for key, path, out in _own_files(task, up):
        steps = [k for k in _writes(out, up) if k > taken]
        if steps and key in run_by_both:
            programs[path] = min(steps)
        elif steps and all(_meets(key, path, keys) for keys in read):
            others.append(path)
    if programs and others:
        program = next(iter(programs))
        errors.append(f"{where}: both readings of the comparison run {program}, and step {programs[program]} writes it between them, beside {others[0]}. A "
                      f"difference then says nothing about {others[0]}. Change the program in another task, or before the copy of step {taken}")


# ---- the values that a step stores

def _own_files(task, up):
    """[(the key, the path, the output)] of each file that a task writes, with the parts of a split file."""
    import scaffold_plan as sp
    return [(sp._file_key(_plain(path, up), up), path, out) for out in sp._rows(task, "outputs") if sp._is_text(out.get("path"))
            for path in (out["path"], *sp._split_paths(out))]


def _meets(key, path, names):
    """A command that names these files, folders or globs reads an output, or a file below an output that is a folder."""
    return _reached(key, names) or (path.endswith("/") and any(name.startswith(f"{key}/") for name in names))


def _search_of(part):
    """(the options, the files, the kind) of a search command, or None."""
    import scaffold_plan as sp
    words = sp._launched(list(part.bare))
    kind = "git" if words[:2] == ["git", "grep"] else None if _lists_files(words) else "rg" if words[:1] == ["rg"] else "grep" if words and words[0] in sp._SEARCHES else None
    return (*sp._search_words(words[1 + (kind == "git"):], kind), kind) if kind else None


def _is_lister(part):
    return part.bare[:2] in (["git", "ls-files"], ["git", "ls-tree"]) or _name_of(part.bare) in LISTERS | {"fd", "fdfind"} or _lists_files(part.bare)


def _left_out(part, row, up):
    """The globs of the files that a lister leaves out of its list, or None when nobody can read one of its filters."""
    import scaffold_plan as sp
    listing = _listing(part)
    if listing is None:
        return None
    folder, found = sp._in_folder(_folder(row, up), part.folder), []
    for kind, text in listing[1]:
        if kind == "name":
            found += [text, f"*/{text}"]
        elif kind == "path":  # `find` spells each file with the folder from which it starts
            found += [text, text.removeprefix("*/")] if text.startswith("*") else [sp._file_key(sp._in_folder(folder, text), up)]
        else:
            found += _excluded(text, folder, up) if kind == "spec" else _ignored(text, folder, up)
    if listing[2] is not None:
        found += ["*/" * listing[2] + "*" if key == "." else key + "/*" * (listing[2] + 1) for key in _starts_of(part, row, up)]
    return found


def _reads_commits(part):
    """A command of git reads no file of today."""
    words = [str(word) for word in part.bare]
    if words[:1] != ["git"] or not words[1:]:
        return False
    if words[1] in FROM_COMMITS:
        return True
    rest = words[2:]
    typed = _operands(rest[:rest.index("--")] if "--" in rest else rest, {"-e", "-f", "-m", "-A", "-B", "-C", "-L", "-S", "-G"})
    revisions = [word for word in (typed[0 if {"-e", "-f"} & set(rest) else 1:] if words[1] == "grep" else typed) if "--" in rest or REVISION_RE.fullmatch(word)]
    if words[1] == "diff" and "--no-index" not in rest:
        return len(revisions) > 1 or any(".." in word and not word.startswith("../") for word in revisions)
    return words[1] in ("blame", "annotate", "grep") and bool(revisions)


def _keys_of(part, row, up):
    """The keys of the files that a command reads or lists, without the files into which it writes and without a word that is no file."""
    import scaffold_plan as sp
    words = list(part.bare[1:])
    if _reads_commits(part):
        return set()
    if search := _search_of(part):
        options, words, kind = search
        words = words or (["."] if part.before not in sp.PIPES and (kind != "grep" or {"-r", "-R"} & set(options)) else [])
    elif _is_lister(part):
        names = (_listing(part) or ((),))[0]
        starts = _starts_of(part, row, up)
        return _listed_keys(names, starts, sp._in_folder(_folder(row, up), part.folder), up) if names else starts
    elif _name_of(part.bare) in KEEPERS | {"echo", "printf"}:
        words = []
    return _keys(words, part, row, up)


def _starts_of(part, row, up):
    """The keys of the files and folders from which a lister starts."""
    words, program = list(part.bare[1:]), _name_of(part.bare)
    if program == "find":
        words = words[:next((k for k, word in enumerate(words) if re.match(r"-[^HLP\d]|[(!]", word)), len(words))]
    elif program in ("rg", "fd", "fdfind"):
        words = words[:next((k for k, word in enumerate(words) if word in ("-x", "-X", "--exec", "--exec-batch")), len(words))]
        words = _operands(words, RG_VALUES if program == "rg" else FD_VALUES)[program != "rg":]
    else:
        words = [word for word in _operands(words[program == "git":], {"-filter", "-I"}) if _excluded(word, "", None) is None]
    return _keys([word for word in words if not word.startswith("-")] or ["."], part, row, up)


def _keys(words, part, row, up):
    """The keys of the files among the words and the redirects of a command."""
    import scaffold_plan as sp
    folder = sp._in_folder(_folder(row, up), part.folder)
    words = [word for word in words if not word.startswith("-")] + [target for sign, target in part.redirects if sign.endswith("<")]
    return {sp._file_key(sp._in_folder(folder, str(name)), up) for word in words if word and not re.search(r"\s", word) for name in sp._members(word)}


def _targets(part, row, up):
    """The keys of the files into which a command writes its output."""
    import scaffold_plan as sp
    folder = sp._in_folder(_folder(row, up), part.shell or part.folder)
    names = [target for sign, target in part.redirects if re.fullmatch(r"(?:1?|&)>[>|]?|>&", sign) and not sp._is_stream(sign, target)]
    if part.bare[:1] and part.bare[0].lower() in KEEPERS:
        names += [word for word in part.bare[1:] if not word.startswith("-")]
    return {sp._file_key(sp._in_folder(folder, str(name)), up) for name in names if not NOTHING_RE.fullmatch(str(name))}


def _measure(part):
    """`hash`, `size` or `count` for a command that measures a file, or None."""
    import scaffold_plan as sp
    words = [str(word) for word in sp._launched(list(part.bare))]
    program = words[0].lower() if words else ""
    if HASHES_RE.fullmatch(program):
        return None if {"-c", "--check"} & set(words) else "hash"
    if words[:2] == ["git", "hash-object"] or (program == "openssl" and DIGESTS_RE.fullmatch(" ".join(words[1:2]))) or (
            program == "certutil" and "-hashfile" in map(str.lower, words)):
        return "hash"
    if program in SIZES or (program == "wc" and any(re.fullmatch(r"-\w*c\w*|--bytes", word) for word in words)):
        return "size"
    if program in ("wc", "measure-object", "measure"):
        return "count"
    if (search := _search_of(part)) and {"-c", "--count-matches"} & set(search[0]):
        return "count"
    if program in ("fd", "fdfind") and (behind := next((words[k + 1:] for k, word in enumerate(words) if word in ("-x", "-X", "--exec", "--exec-batch")), None)):
        return _measure(SimpleNamespace(bare=behind))
    return None


def _measured(row, up):
    """(what a command measures, the keys of the measured files, those of the folders whose files it counts, the keys of the files that take the value) for each
    pipe of a command. A list gives (the keys, the globs of the files that it leaves out, True when the command opens its files), and nothing when nobody
    can read its filters."""
    parts, pipes = _parts(row["command"], up, row), {}
    for part in parts:
        pipes.setdefault((id(part.list), part.place), []).append(part)
    for pipe in pipes.values():
        at = next((k for k, part in enumerate(pipe) if _measure(part)), None)
        if at is not None:
            what, read = _measure(pipe[at]), pipe[:at + 1]
        else:  # a property behind parentheses in PowerShell, such as `(Get-Item <path>).Length`
            read = [part for part in parts if part.list.above is pipe[0].list and part.list.place == pipe[0].place]
            shown = next((word for part in pipe if (word := _name_of(part.bare[:1]) if len(part.bare) else "") in (".length", ".count")), None)
            if not shown or not read or any(map(_measure, read)):
                continue
            what = "size" if shown == ".length" and any(_name_of(part.bare) in ("get-item", "gi") for part in read) else "count"
        # `xargs` and `-exec` open each file that a list names, and some tests of `find` and `fd` ask for its state.
        opened = any("xargs" in part.front or (part.nested and not read[0].nested) or
                     (part.bare[:1] == ["find"] and {"-size", "-newer", "-mtime", "-mmin", "-empty"} & set(part.bare)) or
                     (_name_of(part.bare) in ("fd", "fdfind") and FD_OPENS & set(part.bare)) for part in read)
        listed = [(_keys_of(part, row, up), left, opened) for part in read if _is_lister(part) and (left := _left_out(part, row, up)) is not None]
        keys = {key for part in read if not _is_lister(part) for key in _keys_of(part, row, up)}
        if any("xargs" in part.front for part in read):
            keys |= {key for part in read if part.bare[:1] in (["echo"], ["printf"]) for key in _keys_of(_as_reader(part), row, up)}
        yield what, keys, listed, _kept_in(pipe, pipes, row, up, set())


def _as_reader(part):
    """`echo <path>` in front of `xargs`, as a command that reads the path."""
    return SimpleNamespace(bare=["cat", *part.bare[1:]], front=[], redirects=[], folder=part.folder, before=part.before)


def _kept_in(pipe, pipes, row, up, seen):
    """The keys of the files that take what a pipe prints: those of its own redirects, or else those of the command that holds its `$(...)` or its
    parentheses, and of a command that prints a variable which this one sets. A condition and `test` print nothing."""
    import scaffold_plan as sp
    seen.add(id(pipe[0]))
    if any(sp._to_file(part) or (part.bare[:1] and part.bare[0].lower() in KEEPERS) for part in pipe):
        return {key for part in pipe for key in _targets(part, row, up)}
    search = _search_of(pipe[-1])
    if any(part.head or CONDITIONS & set(part.front) or _name_of(part.bare) in TESTS for part in pipe) or (search and "-q" in search[0]):
        return set()
    around, names, first = [], set(), pipe[0]
    for other in pipes.values():
        for part in other:
            if first.list.above is part.list and first.list.place == part.place:
                around.append(other)
                if part.bare[1:2] == ["="] and part.bare[0].startswith("$"):
                    names.add(part.bare[0][1:])
            if not first.nested or other is pipe:
                continue
            texts = [str(word) for word in part.typed if re.search(r"[$<>]\(\)", word.outer)] + [str(target) for sign, target in part.redirects if sign.startswith("<<")]
            held = [text for text in texts if all(str(word) in text for word in first.typed)]
            if held and (not part.bare or part.bare[0] in SETS):
                names |= {form[1] for text in held if (form := re.match(r"(\w+)\+?=", text))}
            elif held:
                around.append(other)
    if names:
        used = re.compile(rf"\$\{{?(?:{'|'.join(map(re.escape, sorted(names)))})\b", re.IGNORECASE)
        around = [other for other in pipes.values() if any(part.bare[1:2] != ["="] and used.search(" ".join(map(str, (*part.bare, *(
            target for sign, target in part.redirects if sign.startswith("<<")))))) for part in other)]
    return {key for other in around if id(other[0]) not in seen for key in _kept_in(other, pipes, row, up, seen)}


def _explains(step, text, up):
    """A step reads or runs the source of a part, so it need not write the part."""
    import scaffold_plan as sp
    words = {word.strip("`\"',;:") for word in (text or "").split()}
    paths = [read["path"] for read in sp._rows(step, "reads") if sp._is_text(read.get("path"))]
    commands = [form for run in sp._rows(step, "runs") if sp._is_text(run.get("command")) for form in (_plain(run["command"], up), _spread(run["command"], up))]
    return any(sp._same_file(word, path, up) for word in words if word for path in paths) or any(
        command in text or words & {word for word in command.split() if sp._is_path_word(word)} for command in commands if text)


def _writes(out, up):
    """The numbers of the steps that write an output: by its changes, its parts, the command that makes it, and each redirect into it.

    `from` of a part names the step that supplies it. When a change says which step writes the file, a step that only reads or runs the source is none.
    """
    import scaffold_plan as sp
    task, keys = up["task"], {sp._file_key(_plain(path, up), up) for path in (out["path"], *sp._split_paths(out))}
    changes = [change for change in sp._rows(task, "changes") if any(home is out for home in sp._home_outputs(change, task, up))]
    found = {change["step"] for change in changes if sp.is_int(change.get("step"))}
    steps, typed = sp._rows(task, "steps"), bool(found)
    if len(found) < len(changes):
        reading = sp._writing_steps(out, task, up)
        found |= reading if len(reading) == 1 else set()
    for number, text in filter(None, map(sp._step_of, sp._rows(out, "holds"))):
        if not (typed and 1 <= number <= len(steps) and _explains(steps[number - 1], text, up)):
            found.add(number)
    for k, step in enumerate(steps, 1):
        runs = [run for run in sp._rows(step, "runs") if sp._is_text(run.get("command"))]
        if any(keys & _targets(part, run, up) for run in runs for part in _parts(run["command"], up, run)) or (
                sp._is_text(out.get("made_by")) and _runs(step, out["made_by"], up)):
            found.add(k)
    return found


def stored_values(task, where, errors, up):
    """Each hash, size or count that a step stores comes behind the last write of its file."""
    import scaffold_plan as sp
    up = {**up, "task": task}
    files = _own_files(task, up)
    bases = [str(check["base"]).strip() for criterion in sp._rows(task, "criteria") for check in sp._rows(criterion, "checks") if sp._has(check, "base")]
    copies = {int(form[1]) for base in bases if (form := COPY_RE.fullmatch(base))}
    writes = {}

    def steps_of(out):
        if id(out) not in writes:
            writes[id(out)] = sorted(_writes(out, up))
        return writes[id(out)]

    def in_list(key, listed, is_opened, covers):
        return any(opened == is_opened and covers(names) and not any(fnmatch(key, glob) for glob in left) for names, left, opened in listed)

    def test(at, k, what, keys, listed, into, remedy):
        goes_out = any(_meets(key, path, into) for key, path, _out in files)
        for key, path, out in files:
            if out.get("action") == "delete" or key in into or not (_meets(key, path, keys) or in_list(key, listed, True, partial(_meets, key, path))):
                continue
            late = [step for step in steps_of(out) if step > k]
            again = any(step <= k for step in steps_of(out))
            if late and (again or goes_out):
                errors.append(f"{at}: step {k} stores the {what} of {path}, and step {late[0]} writes this file {'again' if again else 'afterwards'}, so the "
                              f"stored {what} is wrong behind the work. Take it behind step {late[-1]}, or{remedy}")
                return
        moves = []  # (the step, the verb, the path) of each file that comes into the list or leaves it
        for key, path, out in files if listed else ():
            old = [sp._file_key(_plain(out["moved_from"], up), up)] if out.get("action") == "move" and sp._is_text(out.get("moved_from")) else []
            verb = {"create": "creates", "delete": "deletes", "move": "moves"}.get(out.get("action"), "creates" if path != out["path"] else None)
            if verb and key not in into and any(in_list(name, listed, False, partial(_reached, name)) for name in (key, *old)) and steps_of(out):
                moves.append((steps_of(out)[0], verb, path))
        late = sorted(row for row in moves if row[0] > k)
        if late and (len(late) < len(moves) or goes_out):
            errors.append(f"{at}: step {k} stores the {what} of a list of files, and step {late[0][0]} {late[0][1]} {late[0][2]}, so the stored {what} is wrong "
                          f"behind the work. Take it behind step {late[-1][0]}, or{remedy}")

    for k, (at, step) in enumerate(sp._located(task, "steps", where), 1):
        for spot, run in sp._located(step, "runs", at) if k not in copies else ():
            if sp._is_text(run.get("command")):
                for what, keys, listed, into in _measured(run, up):
                    if into:
                        test(spot, k, what, keys, listed, into, f" when it is the earlier state of a comparison, give the check `base: copy in step {k}`")
    own = sp._numbered_id(up, task)
    for at, fact in sp._located(up["plan"], "facts", "plan"):
        made = MADE_RE.fullmatch(str(fact.get("made_by")).strip())
        if made and made[1] == own and made[2] and sp._is_text(fact.get("command")) and f"{{fact:{fact.get('id')}}}" not in bases:
            # The command of a fact runs from the project root.
            for what, keys, listed, _into in _measured(fact, {**up, "task": {}}):
                test(at, int(made[2]), what, keys, listed, set(), f" when it is the earlier state of a comparison, give the check `base: {{fact:{fact.get('id')}}}`")


# ---- the order of the tasks

def _covered(entry, spec, own):
    """The ids of the tasks that an entry of `depends_on` names, or none when the task itself is among them, which `dependencies` refuses."""
    import scaffold_plan as sp
    to, found = _target(entry, spec), []
    for sprint in sp._rows(spec, "sprints") if to else ():
        for session in sp._rows(sprint, "sessions"):
            for task in sp._rows(session, "tasks"):
                if (sprint.get("number"), session.get("number"), task.get("number"))[:len(to)] == to:
                    found.append(sp._numbered_id({"plan": spec, "sprint": sprint, "session": session}, task))
    return [] if own in found else found


def _told(name, own, causes):
    """Why a task needs another one, or "" when the fields do not say it. Between two sessions one cause must be of a kind that `prerequisites` counts."""
    held = [cause for cause in causes.get(own, ()) if cause.task == name]
    counts = name.rpartition("-")[0] == own.rpartition("-")[0] or any(cause.kind in STATE for cause in held)
    return "; ".join(dict.fromkeys(cause.text for cause in held)) if counts else ""


def _uses_code(up):
    """A task names a file of code that stands on the disk, a folder or a glob, so it can use a test or a module that reads an edited file."""
    import scaffold_plan as sp
    root = up["site"].root
    paths = [path for out in sp._rows(up["task"], "outputs") for path in (out.get("path"), out.get("moved_from")) if sp._is_text(path)]
    keys = {*(use.look.key for use in _uses(up)), *(sp._file_key(_plain(path, up), up) for path in paths)} - {".", ""}
    return any("*" in key or "?" in key or (root / key).is_dir() or (sp.path_kind(key) == "code" and (root / key).is_file()) for key in keys)


def _behind_the_search(causes, up):
    """The causes with those by the readers of an edited file, for each entry of the plan that `causes` leaves open.

    The search is slow, so it runs once for a lint, with the index and the results of `up["search"]`, and only over the files of the tasks that such an entry names, when the task that holds the entry
    uses code of today. A file that it leaves out is named in a dict of its own, so the calls behind the lint still search it. Inside a session this task can edit what the other one uses first, so its files count too when that one uses code.
    """
    import scaffold_plan as sp
    spec, root, files, wanted = up["plan"], Path(os.path.abspath(up["site"].root)), {}, set()  # `resolve` and `edges` spell the root so
    shared = up["search"] if up.get("search") is not None else {}
    here = dict(shared)
    walk = list(_walk(spec, up["config"], root, here))
    around = {sp._numbered_id(row, row["task"]): row for kind, _where, row in walk if kind == "task"}
    for own, other in around.items():
        task = other["task"]
        for entry in sp._rows(task, "depends_on"):
            lacking = [name for name in _covered(entry, spec, own) if not _told(name, own, causes)]
            wanted.update(lacking if lacking and _uses_code(other) else ())
            wanted.update(own for name in lacking if name in around and name.rpartition("-")[0] == own.rpartition("-")[0] and _uses_code(around[name]))
        rows = [(out.get("moved_from") if out.get("action") == "move" else out.get("path"), out.get("action")) for out in sp._rows(task, "outputs")]
        files[own] = {(str(root), sp._file_key(_plain(path, other), other), action) for path, action in rows if sp._is_text(path) and sp._is_text(action)}
    known = shared.setdefault("readers", {})
    skipped = set().union(*files.values()) - {search for name in wanted for search in files.get(name, ())} - known.keys()
    here["readers"] = {**known, **dict.fromkeys(skipped, ())}  # a file that stands here is not searched
    found = causes_of(spec, walk, root, up["config"])
    known.update((search, rows) for search, rows in here["readers"].items() if search not in skipped)
    shared.update((key, value) for key, value in here.items() if key != "readers")
    return found


def explained_order(tasks, where, up):
    """[(the task, the entry, the line for the notes)] of each typed entry that the fields explain. One to a sprint that runs at the same time
    stays, because the rule `dependencies` refuses it."""
    import scaffold_plan as sp
    spec, root, found = up["plan"], up["site"].root, []
    rows = [(task, entry, at, sp._numbered_id(up, task), _covered(entry, spec, sp._numbered_id(up, task)))
            for k, task in enumerate(tasks) if isinstance(task, dict) for at, entry in sp._located(task, "depends_on", f"{where}.task[{k}]")]
    rows = [row for row in rows if row[4]]
    if not rows:
        return []
    kept = up.setdefault("texts", {})  # one result for each lint
    if "causes" not in kept:
        # What the fields say needs no search.
        kept["causes"], kept["searched"] = causes_of(spec, list(_walk(spec, up["config"], root)), root, up["config"], imports=False), root is None
    if not kept["searched"] and not all(_told(name, own, kept["causes"]) for _task, _entry, _at, own, names in rows for name in names):
        kept["causes"], kept["searched"] = _behind_the_search(kept["causes"], up), True
    for task, entry, at, own, names in rows:
        why = {name: _told(name, own, kept["causes"]) for name in names}
        if all(why.values()):
            cause = why[names[0]] if len(names) == 1 else "; ".join(f"{name}: {why[name]}" for name in names)
            if not sp._has(entry, "why"):
                entry["why"] = cause
            if any(own_number in pair and _target(entry, spec)[0] in pair - {own_number} for own_number in [up["sprint"].get("number")] if sp.is_int(own_number) for pair in _pairs(spec)):
                continue
            found.append((task, entry, f"{at}: dropped the entry {entry['task'].strip()}, because the fields give this order: {own} {cause}"))
    return found


def drop_order(entries, notes):
    """Remove the entries that the fields explain, and tell each one."""
    for task, entry, line in entries:
        task["depends_on"] = [row for row in task["depends_on"] if row is not entry]
        if not task["depends_on"]:
            del task["depends_on"]
        if notes is not None:
            notes.append(line)
