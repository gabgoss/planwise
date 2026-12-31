#!/usr/bin/env python3
"""Refuse fields of a task that exclude each other, and a check that reads more than its task owns. `RULES` of `plan_resolve_rules.py` lists the rules:

* `untouched_outputs`: no path of `untouched` equals, holds or lies in an output of the same task. A folder with `endings` holds only such files.
* `blind_reads`: no read, check, claim or run of a task opens an output of a task that its `blind_to` withholds. A number there means a task of
  the own session. A command that only lists names, or that runs a whole test suite, opens no such file. A git command that prints contents and names
  no path reads the whole tree, and a list of files that goes to a program is opened, without the files that the same command leaves out. A list with a filter
  that nobody can read opens nothing for certain, so it gives no error. An entry that nobody can read is refused.
* `shared_deliverables`: two tasks whose steps cover one deliverable have an order, by `Order` of `plan_order_rules.py`.
* `tree_checks`: a check that runs `git diff`, `git status`, or a test, a lint or a sweep reads only files that lie in the outputs of its task or that
  no other task writes. One without a path reads the whole tree, and a command of the config that names its paths reads only these. A wider one needs `exempt` and an entry of the kind `whole tree run` in
  `takes`, which gives the task an order against each task that writes. The work of a complete task moves nothing any more.

What they cannot see: a value that `blind_to` withholds, because it has no file; a filter behind a pipe, such as `git status | grep src`, so a list of files
behind one opens nothing; a list of files in a variable or a loop; and a program
that tests a tree and stands neither in the list of `plan_take_rules.py` nor in the config.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import posixpath
import re
from fnmatch import fnmatch
from itertools import combinations

from file_checks import has_ending
from plan_edges import (
    SOURCES,
    Use,
    _outs,
    _shares,
    _takes,
    _trees,
    _whole,
    _written,
    paths_of,
)
from plan_fields import _objects, _plain, _spread
from plan_moving_rules import LISTERS, OTHER_COMMANDS, Look, _looks
from plan_order_rules import Order, _rows_of, _waits
from plan_search_words import _excluded, _given, _ignored

# An entry of `blind_to` that names a task, also with a remark behind it, and one that withholds a value or nothing.
BLIND_RE = re.compile(r"(?:tasks?\s+)?(?:((?:[A-Z][A-Z0-9]*(?:-META)?-)?S\d+-\d+-\d+)|0*(\d+))(?:\s*:.*|\s+[-\u2013\u2014]\s.*)?", re.IGNORECASE | re.DOTALL)
NO_FILE_RE = re.compile(r"(?:census|consumes):\s*\S.*|-|none|", re.IGNORECASE | re.DOTALL)
# An entry with a remark in free words behind it, and a piece of text that names a task or a value and so is no such remark.
REMARKED_RE = re.compile(r"[^:]*?\d(?:\s*:|\s+[-\u2013\u2014]\s).*|(?:census|consumes):\s*\S.*", re.IGNORECASE | re.DOTALL)
NAMED_RE = re.compile(r"(?:tasks?|census|consumes)\b|.*(?<![\w-])(?:(?:[A-Z][A-Z0-9]*-)*S\d+-\d|0\d+(?!\S)|\d+(?:\s*[-\u2013]\s*|\s+)\d)", re.IGNORECASE | re.DOTALL)
# A pathspec of git that only leaves files out.
LEFT_OUT_RE = re.compile(r":(?:[!^]|\([^)]*exclude)")
# The options with which `grep` leaves files out of its search.
GREP_LEAVES = {"--exclude", "--exclude-dir", "--exclude-from"}
# The options with which `git log` prints contents, and those with which `git diff` and `git show` print none.
PATCH_RE = re.compile(r"-p|-u|-c|--cc|-U\d+|--patch(?:-with-\w+)?|--unified(?:=.*)?")
NO_PATCH_RE = re.compile(r"-s|--no-patch|--quiet|--check|--raw|--summary|--compact-summary|--name-only|--name-status|--(?:num|short)?stat(?:=.*)?|--dirstat(?:=.*)?")
# Programs that open no file whose name they get.
NAMES_ONLY = LISTERS | {"echo", "printf", "basename", "dirname", "realpath", "readlink", "rm", "rmdir", "mkdir", "touch", "chmod", "chown", "stat", "du", "test", "[", "true", "false", ":"}
HANDS_NAMES_ON = {"sort", "uniq", "head", "tail", "tee", "cat", "tr"}


# ---- the fields of one task

def untouched_outputs(_spec, _config, root, tasks, errors, _notes):
    """No task writes what it must leave as it is."""
    import scaffold_plan as sp
    for name, where, up in _rows_of(tasks):
        outs = _outs({**up, "task": {"outputs": up["task"].get("outputs")}}, name) if up["pending"] and sp._has(up["task"], "untouched") else []
        for at, row in sp._located(up["task"], "untouched", where) if outs else ():
            if not sp._is_text(row.get("path")):
                continue
            path = _plain(row["path"], up).strip()
            out = next((out for out in outs if _shares(Use(_whole(sp._file_key(path, up)), path), out, root)), None)
            if out:
                errors.append(f"{at}: 'untouched' holds {path}, and 'outputs' of the same task holds {out.path}, so the task must write what it must leave as it is. "
                              "Drop one of the two entries, or name only the files that stay")


def _withheld(up, names):
    """(the ids of the tasks whose result a task must not see, the entries that nobody can read). The remark behind an entry can hold a comma."""
    import scaffold_plan as sp
    own, text = sp._numbered_id(up, up["task"]), up["task"].get("blind_to")
    found, lost, front = [], [], ""
    for entry in re.split(r"[,;]|\band\b", re.sub(r"\([^()]*\)|`", "", text)) if sp._is_text(text) else ():
        entry = entry.strip().rstrip(".")
        form = BLIND_RE.fullmatch(entry)
        if form:
            typed = (form[1] or "").upper()
            name = f"{own.rpartition('-')[0]}-{int(form[2]):02d}" if form[2] else typed if typed in names else f"{own.partition('-S')[0]}-{typed}"
            found += [name] if name in names and name != own else []
        elif not NO_FILE_RE.fullmatch(entry):
            if REMARKED_RE.fullmatch(front) and not NAMED_RE.match(entry):
                continue  # the rest of the remark of the entry in front
            lost.append(entry)
        front = entry or front
    return dict.fromkeys(found), lost


def _unnamed(command, row, up):
    """(`Look`, globs of the files that it leaves out) for contents that a command shows without the name of a file."""
    import scaffold_plan as sp
    from plan_lint_rules import _is_lister, _keys_of, _left_out
    from plan_output_rules import _folder, _name_of, _parts
    from plan_take_rules import _tree_of
    parts, root = _parts(command, up, row), up["site"].root
    for k, part in enumerate(parts):
        words, folder = [str(word) for word in sp._launched(list(part.bare))], sp._in_folder(_folder(row, up), part.folder)
        if words[:1] == ["git"] and words[1:2] and words[1] in ("diff", "show", "log", "whatchanged", "diff-tree", "stash"):
            rest = words[2:]
            cut = rest.index("--") if "--" in rest else len(rest)
            options = [word for word in rest[:cut] if word.startswith("-")]
            typed = [word for word in rest[:cut] if not word.startswith("-")]
            shows = any(map(PATCH_RE.fullmatch, options))
            if "--no-index" in options or not (shows or (words[1] in ("diff", "show") and not any(map(NO_PATCH_RE.fullmatch, options)))):
                continue
            objects = [word.partition(":")[2] for word in typed if words[1] == "show" and re.match(r"[^:]+:.", word)]
            yield from ((_whole(sp._file_key(sp._in_folder(folder, path) if path.startswith("./") else path, up)), ()) for path in objects)
            # A revision such as `origin/main` stands on no disk and has no ending.
            paths = [*(word for word in typed if LEFT_OUT_RE.match(word) or ":" not in word and ((root / sp._in_folder(folder, word)).exists() or word.endswith("/") or posixpath.splitext(word)[1][1:2].isalpha() if root
                                                                      else sp._is_path_word(word))), *rest[cut + 1:]]
            if not objects and all(LEFT_OUT_RE.match(word) or word in (".", ":/") for word in paths):
                left = [glob for word in paths for glob in _excluded(word, folder, up) or ()]
                outside = sp._file_key(folder or ".", up)
                yield Look(_tree_of(folder, root)[0].removeprefix(" of ") or (outside if outside.startswith("../") else "."), False, True, True), left
        elif _is_lister(part) and _goes_to_a_program(part, parts[k + 1:], parts, _name_of):
            left = _left_out(part, row, up)
            # A star crosses a slash, and the slash behind it stays: `_glob_re` reads `**/` also as no folder at all, but not `***/`.
            keys = [re.sub(r"\*+(/?)", lambda hit: "***/" if hit[1] else "**", key) for key in _keys_of(part, row, up)] if left is not None else ()
            yield from ((Look(key, False, True, True), left) for key in keys)


def _unread(command, row, up):
    """[the globs of the files that a `git` command or a search leaves out of the folders that it names] for each command of a text. A glob behind a `!` is
    one of the only files that the command opens."""
    import scaffold_plan as sp
    from plan_lint_rules import _is_lister
    from plan_output_rules import _folder, _parts
    rows = []
    for part in _parts(command, up, row):
        words, folder, found = sp._launched(list(part.bare)), sp._in_folder(_folder(row, up), part.folder), []
        rows.append(found)
        if words and words[0] not in LISTERS | {"git"} and _is_lister(part):
            found.append("*")  # `_unnamed` reads its list
        elif words[:1] == ["git"]:
            found += [glob for word in words[1:] for glob in _excluded(word, folder, up) or ()]
        elif words[:1] == ["rg"]:
            for form in filter(None, (re.fullmatch(r"(?:-g|--i?glob=?)(!?)(.+)", option) for option in sp._search_words(words[1:], "rg")[0])):
                braces = re.fullmatch(r"([^{}]*)\{([^{}]+)\}([^{}]*)", form[2])
                for name in [braces[1] + word + braces[3] for word in braces[2].split(",")] if braces else [form[2]]:
                    globs = _ignored(name, folder, up)
                    found += ["*"] if globs is None else globs if form[1] else [f"!{glob}" for text in globs for glob in (text, text.replace("/**/", "/"))]
        elif words and words[0] in sp._SEARCHES:
            for option, value in _given(words[1:], {*GREP_LEAVES, "--include"}):
                if option in GREP_LEAVES:
                    found += _grep_leaves(option, value, folder, up)
                elif option == "--include":
                    found += [glob if glob == "*" else f"!{glob}" for glob in _grep_leaves("--exclude", value, folder, up)]
    return rows


def _grep_leaves(option, value, folder, up):
    """The globs of the files that an option of `grep` leaves out. `grep` compares the name of a file or of a folder. A star stands for a value that nobody can read."""
    globs = _ignored(value, folder, up) if option != "--exclude-from" else None
    if globs is None or "/" in value.strip("/"):
        return globs or ("*",)
    return globs[:2] if option == "--exclude" else globs[2:]


def _is_left(key, globs):
    """A command leaves a file out by the globs of `_unread`. Nobody knows the names in a folder that a task writes."""
    only = [glob[1:] for glob in globs if glob.startswith("!")]
    return any(fnmatch(key, glob) for glob in globs) or (bool(only) and "." in posixpath.basename(key) and not any(fnmatch(key, glob) for glob in only))


def _goes_to_a_program(part, behind, parts, name_of):
    """A program opens the files of a list: behind `-exec` or `xargs`, or around its `$(...)`."""
    if part.nested:
        return any(not other.nested and any("$(" in getattr(word, "outer", word) for word in other.bare) and name_of(other.bare) not in NAMES_ONLY for other in parts)
    for other in behind:
        if (other.nested and part.bare[0] == "find" and {"-exec", "-execdir", "-ok"} & set(part.bare)) or "xargs" in other.front:
            return name_of(other.bare) not in NAMES_ONLY
        if (other.list, other.place) != (part.list, part.place) or name_of(other.bare) not in HANDS_NAMES_ON:
            return False  # nobody can tell which names a filter leaves
    return bool({"-x", "-X", "--exec", "--exec-batch"} & set(part.bare)) and part.bare[0] != "find"


def _opened(where, up):
    """(place, key, the text as typed or None, `Look`, globs of files that it leaves out) for each file that the fields of a task open."""
    import scaffold_plan as sp
    task = up["task"]
    for at, kind, obj, around in _objects(task, "task", where, up):
        paths = [("path", path) for path in paths_of(obj["path"], around)] if kind in ("read", "claim source") and sp._is_text(obj.get("path")) else []
        paths += [("reads", path) for text in obj["reads"] if text.strip() != "none" for path in paths_of(text, around)] if kind == "check" and sp._is_texts(obj.get("reads")) else []
        paths += [(key, word) for key in SOURCES.get(kind, ()) if sp._is_text(obj.get(key)) for word in sp._words_of(_spread(obj[key], around)) if sp._is_path_word(word)]
        for key, path in paths:
            yield at, key, path, _whole(sp._file_key(path, up)), ()
        for key in ("command", *OTHER_COMMANDS.get(kind, ())):
            if sp._is_text(obj.get(key)) and key not in SOURCES.get(kind, ()):
                command = _spread(obj[key], around)
                left = _unread(command, obj, {**around, "task": task})
                for look in _looks(command, obj, {**around, "task": task}):
                    if not look.names and (look.key != "." or look.search):
                        yield at, key, None, look, left[look.part]
                yield from ((at, key, None, look, left) for look, left in _unnamed(obj[key], obj, {**around, "task": task}))


def blind_reads(_spec, _config, root, tasks, errors, _notes):
    """No task opens a file whose content it must not see."""
    rows = _rows_of(tasks)
    names = {name: up for name, _where, up in rows}
    for _name, where, up in rows:
        withheld, lost = _withheld(up, names) if up["pending"] else ((), ())
        for entry in lost:
            errors.append(f"{where}: 'blind_to' holds {entry}, which names no task, no `census:<name>` and no `consumes:<name>`, so it withholds nothing. "
                          "Write the number or the id of each task between commas, or `-` for a task that is not blind")
        outs = [(other, out) for other in withheld for out in _outs(names[other], other)]
        told = set()
        for at, key, path, look, left in _opened(where, up) if outs else ():
            hit = next(((other, out) for other, out in outs if _shares(Use(look, ""), out, root) and (look.key == out.write.key or not _is_left(out.write.key, left))), None)
            if hit and (at, key) not in told:
                told.add((at, key))
                errors.append(f"{at}: '{key}' opens {path or hit[1].path}, and 'blind_to' of the same task withholds {hit[1].path}, because {hit[0]} writes it. "
                              "Read another file, or drop the entry of 'blind_to'")


def shared_deliverables(spec, config, root, tasks, errors, _notes):
    """Two tasks that make one deliverable run one after the other."""
    import scaffold_plan as sp
    from plan_cover_rules import _covers
    rows, order = _rows_of(tasks), Order(spec, tasks, root, config)
    covers = {name: set().union(*map(_covers, sp._rows(up["task"], "steps"))) for name, _where, up in rows}
    for at, item in sp._located(spec, "items", "plan"):
        if item.get("kind") != "deliverable" or not sp._is_text(item.get("id")):
            continue
        makers = [name for name, _where, _up in rows if item["id"].strip() in covers[name]]
        for one, two in combinations(makers, 2):
            if any(order.ups[name]["pending"] for name in (one, two)) and not _waits(rows, one, two) and not order.after(two, one) and not order.after(one, two):
                errors.append(f"{at}: the steps of {one} and of {two} cover the deliverable {item['id']}, and nothing says which one comes first. "
                              f"Name {one} in 'depends_on' of {two}, or let one task make it")


# ---- the scope of a check

def _test_paths(name, folder, root):
    """The file of a dotted name of `unittest`, which can end in a class and a method."""
    import scaffold_plan as sp
    parts = name.split(".")
    if "/" in name or name.endswith(".py") or not re.fullmatch(r"\w+(?:\.\w+)+", name):
        return name
    paths = ["/".join(parts[:n]) + ".py" for n in range(len(parts), 0, -1)]
    return next((path for path in paths if root and (root / sp._in_folder(folder, path)).is_file()), paths[0])


def _scopes(command, row, up, sweeps, root, is_known):
    """[(the paths from the project root that a tree command reads, whether it reads a whole tree)] of a check."""
    import scaffold_plan as sp
    from plan_output_rules import _folder, _parts
    from plan_take_rules import _program_words, _tree_of, _tree_words
    for part in _parts(_spread(command, up), up, row):
        words = [str(word) for word in sp._launched(list(part.bare))]
        folder = sp._in_folder(_folder(row, up), part.folder)
        if not words or {"--help", "--version"} & set(words):
            continue
        tree, is_top = _tree_of(folder, root)
        tree = tree.removeprefix(" of ") or "."
        if words[0] == "git":
            rest = words[next((k for k, word in enumerate(words) if word in ("diff", "status")), len(words)):]
            before = words[1:len(words) - len(rest)]
            if not rest or "--no-index" in rest or any(not word.startswith("-") and before[k - 1:k] != ["-c"] for k, word in enumerate(before)):
                continue
            typed = rest[rest.index("--") + 1:] if "--" in rest else [
                word for word in rest[1:] if not word.startswith("-") and (rest[0] == "status" or "*" in word or is_known(sp._in_folder(folder, word)))]
            typed = [word for word in typed if not LEFT_OUT_RE.match(word)]
            paths = [re.sub(r"\*+", "**", sp._file_key(sp._in_folder(folder, word), up)) for word in typed if not word.startswith(":")]
            yield ([tree], True) if not paths or len(paths) < len(typed) else (paths, bool({".", tree} & set(paths)))
            continue
        typed = _tree_words(words, sweeps, root and root / folder)
        if typed is None:
            continue
        if not typed:
            yield [tree if is_top else sp._file_key(folder or ".", up)], is_top
            continue
        # `docs/...` of Go is the folder with all below it.
        typed, is_unittest = [re.sub(r"(?:^|/)\.{3}$", "", word.split("::")[0]) or "." for word in typed], _program_words(words)[0] == "unittest"
        paths = [sp._file_key(sp._in_folder(folder, _test_paths(word, folder, root) if is_unittest else word), up) for word in typed]
        yield paths, bool({".", tree} & set(paths))


def _holds(own, out):
    """An output of the task covers all that another output writes."""
    from scaffold_plan import _below
    if _below(out.write.key, own.write.key) is None:
        return False
    if not own.endings or not out.endings:
        return not own.endings or has_ending(out.write.key, own.endings)
    return all(any(ending == mine or ("none" not in (ending, mine) and ending.endswith(mine)) for mine in own.endings) for ending in out.endings)


def tree_checks(_spec, config, root, tasks, errors, _notes):
    """No check of a task fails or passes by the work of another one.

    A check on a file of another task is refused also when that task comes earlier. Its own checks have judged this file already, and a check that
    fails here would blame a task that must not repair it. A file that this task writes too is its own.
    """
    import scaffold_plan as sp
    rows = _rows_of(tasks)
    done = {act.task for act in rows[-1][2]["site"].acts if act.done} if rows else set()
    outs, writers = _written([(name, up) for name, _where, up in rows])
    sweeps = [text for repo in sp._rows(config or {}, "repos") for text in (
        repo.get("sweep"), *(gate.get("command") for gate in sp._rows(repo, "gates") if gate.get("kind") in ("lint", "test"))) if sp._is_text(text)]

    def written(key, held):
        return next((out.path for out in held if _shares(Use(_whole(key), key), out, root)), None)

    for name, where, up in rows:
        others = [out for other, held in writers.items() if other != name and other not in done for out in held]
        foreign = [out for out in others if not any(_holds(own, out) for own in outs[name])]

        def is_known(path, up=up, name=name, others=others):
            key = sp._file_key(path, up)
            return bool((root and (root / key).exists()) or written(key, [*outs[name], *others]))

        for at, criterion in sp._located(up["task"], "criteria", where) if up["pending"] else ():
            for spot, check in sp._located(criterion, "checks", at):
                wide = {}
                for paths, whole in _scopes(check["command"], check, up, sweeps, root, is_known) if sp._is_text(check.get("command")) else ():
                    for key in paths:
                        if whole:
                            wide[key] = f"reads the whole tree{'' if key == '.' else f' of {key}'}"
                        elif not any(sp._below(key, out.write.key) is not None for out in outs[name]) and (path := written(key, foreign)):
                            wide[key] = f"reads {key}, and another task writes {path}" if path != key else f"reads {key}, which another task writes"
                trees = _trees(_takes(up)) if wide and sp._has(check, "exempt") else []
                lost = [told for key, told in wide.items() if not any(tree == "." or sp._below(key, tree) is not None for tree in trees)]
                if lost:
                    errors.append(f"{spot}: 'command' {' and '.join(lost)}, so this check fails or passes by work that is not of this task. Name only the outputs of the task in the command, "
                                  "or list in 'exempt' what may stay, and add an entry of the kind `whole tree run` with the name `the whole tree` to 'takes'")
