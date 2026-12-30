#!/usr/bin/env python3
"""Refuse a command that reads a file which is not there, or which nobody can name before the run.

* named_files: each path that a typed command reads stands below its folder, or in the outputs of this or an earlier task. A shell variable
  or a glob in its place needs an entry of `reads` that names the file, unless the command gives the variable plain paths. For a program
  that does not only show, search, list or run files, a word counts when it has a known file ending. A here-document, the value of a known option,
  a process substitution and a file that the command takes from `mktemp` are none. A variable keeps such a temp path through an assignment, a loop,
  a condition and a `cd`.

What it cannot see: an operand such as `src` of a program that nobody knows, and a file that a script opens.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import os
import re

from plan_fields import _from_root, _plain
from plan_output_rules import (
    COPIERS,
    FILE_WRITERS,
    GLOB_RE,
    MANAGERS,
    NAMES_ONLY,
    OTHER_VALUES,
    OTHER_VALUES_PS,
    TEXT_READERS,
    _covering,
    _folder,
    _interpreted,
    _list,
    _name_of,
    _only_names,
    _operands,
    _parts,
    _tasks,
    _words_of,
)

# The options of each program whose value is no file that the command must find, with the value in the next word or behind an equals sign.
FILE_VALUES = {program: set(options.split()) for program, options in {
    "head": "-n -c --lines --bytes", "tail": "-n -c -s --lines --bytes --pid --sleep-interval --max-unchanged-stats",
    "cut": "-d -f -c -b --delimiter --fields --characters --bytes --output-delimiter", "comm": "--output-delimiter",
    "sort": "-k -t -S -T -o --key --field-separator --buffer-size --temporary-directory --output --parallel --batch-size --compress-program --sort",
    "uniq": "-f -s -w --skip-fields --skip-chars --check-chars",
    "nl": "-b -d -f -h -i -l -n -s -v -w --body-numbering --section-delimiter --footer-numbering --header-numbering --line-increment --join-blank-lines --number-format "
          "--number-separator --starting-line-number --number-width",
    "diff": "-U -C -D -F -I -L -S -W -X -x --label --ignore-matching-lines --exclude --exclude-from --starting-file --width --show-function-line --ifdef --tabsize --horizon-lines "
            "--palette --line-format --old-line-format --new-line-format --unchanged-line-format --old-group-format --new-group-format --changed-group-format --unchanged-group-format",
    "cmp": "-n -i --bytes --ignore-initial", "sed": "-e -f -l --expression --file --line-length",
    "awk": "-e -f -F -i -v --source --file --field-separator --include --assign", "gawk": "-e -f -F -i -v --source --file --field-separator --include --assign",
    "jq": "-f -L --from-file --library-path --indent", "yq": "-f -I -o -p -s --from-file --front-matter --expression --indent --output-format --input-format --split-exp",
    "stat": "-c -f --format --printf", "file": "-e -F -m -P --exclude --separator --magic-file --parameter",
    "ls": "-I -T -w --ignore --hide --tabsize --width --block-size --sort --time --time-style --format --indicator-style --quoting-style",
    "tree": "-H -I -L -o -P -T --charset --filelimit --gitfile --infofile --sort --timefmt",
    "du": "-B -d -t -X --block-size --max-depth --threshold --exclude --exclude-from --time-style",
    "get-content": "-totalcount -tail -encoding -head -first -last -readcount -delimiter -filter -include -exclude -stream -erroraction",
    "get-childitem": "-filter -include -exclude -depth -attributes -erroraction", "measure-object": "-property -erroraction"}.items()}
FILE_VALUES.update(gci=FILE_VALUES["get-childitem"], dir=FILE_VALUES["get-childitem"])
# The options that give the script of a program, in whose place the first plain word is a file.
SCRIPT_OPTIONS = {"sed": {"-e", "-f", "--expression", "--file"}, "awk": {"-e", "-f", "--source", "--file"}, "gawk": {"-e", "-f", "--source", "--file"},
                  "jq": {"-f", "--from-file"}, "yq": {"--from-file", "--expression"}}
# The options of `jq` that take a name and a value, and those of them whose value is a file.
PAIRS = {"--arg": False, "--argjson": False, "--slurpfile": True, "--rawfile": True, "--argfile": True}
YQ_VERBS = {"eval", "e", "eval-all", "ea"}
LISTS_FILES = {"ls", "stat", "file", "du", "md5sum", "sha1sum", "sha256sum", "dir", "tree", "get-childitem", "gci"}
GIT_FILES = {"diff", "status", "ls-files", "add", "blame", "check-ignore"}
# An option whose value a program writes.
MAKES_RE = re.compile(r"-o$|--?(?:out|dest|log|report|write|save|junit|cov|to$|target)", re.IGNORECASE)
LOOSE_RE = re.compile(r"\$|`|%\w+%")
SHELL_VARIABLE_RE = re.compile(r"\$(?:\{(\w+)\}|(\w+))")
PROCESS_RE = re.compile(r"[<>]\(")
# Each variable that a word holds, also with a default or a cut behind its name.
ANY_VARIABLE_RE = re.compile(r"\$\{?(\w+)")
TEMP_FILE_RE = re.compile(r"\$\(\s*mktemp\b|`\s*mktemp\b")


def _valued(word, valued):
    """(the option of a word that takes a value or None, whether the value is the next word). `-rk` holds `-k`, and `-k2` holds its value."""
    if word in valued or (len(word) > 2 and word.lower() in valued):
        return word, True
    name = word.partition("=")[0]
    if name != word and name in valued:
        return name, False
    at = next((k for k, letter in enumerate(word) if k and f"-{letter}" in valued), 0) if re.match(r"-[^-]", word) else 0
    return (f"-{word[at]}", at == len(word) - 1) if at else (None, False)


def _plain_words(words, valued):
    """(the words that are neither an option nor the value of one, the options with a value)."""
    found, options, skip = [], set(), False
    for k, word in enumerate(words):
        if skip:
            skip = False
        elif word == "--":
            return found + words[k + 1:], options
        elif word.startswith("-") and len(word) > 1:
            name, skip = _valued(word, valued)
            options |= {name} - {None}
        else:
            found.append(word)
    return found, options


def _scripted(program, rest):
    """The files of a program whose first plain word is a script, unless an option gives the script."""
    more = []
    if program == "jq":
        own = []
        while rest:
            word, *rest = rest
            if word in ("--args", "--jsonargs"):
                break  # each word behind it is a value, or the script
            if word in PAIRS:
                more += rest[1:2] if PAIRS[word] else []
                rest = rest[2:]
            else:
                own.append(word)
        rest = own
    names, options = _plain_words(rest, FILE_VALUES[program])
    if program == "yq" and names[:1] and names[0] in YQ_VERBS:
        names = names[1:]
    names = names[0 if options & SCRIPT_OPTIONS[program] else 1:]
    return more + [name for name in names if program not in ("awk", "gawk") or not re.match(r"[A-Za-z_]\w*=", name)]


def _path_operands(part, given):
    """[(word, whether the program always takes it as a path)] of what a command reads. `given` holds the values of its own variables, and None for a temp file.

    A text that the command brings along, the output of a process and the value of an option are no files.
    """
    import scaffold_plan as sp
    words = sp._listed(_words_of(part))
    program, rest = _name_of(words), words[1:]
    found = [(target, True) for sign, target in part.redirects if re.fullmatch(r"\d*<", sign)]
    if words[:2] == ["git", "grep"] or program in sp._SEARCHES:
        kind = "git" if program == "git" else "rg" if program == "rg" else "grep"
        found += [(name, True) for name in sp._search_words(words[1 + (kind == "git"):], kind)[1]]
    elif program == "git":
        behind = rest.index("--") + 1 if "--" in rest else len(rest)
        found += [(name, True) for name in rest[behind:] if not name.startswith(":")] if rest[:1] and rest[0] in GIT_FILES else []
        found += [(name, False) for name in rest[1:behind] if rest[0] in GIT_FILES and ":" not in name]
    elif program in ("awk", "gawk", "sed", "jq", "yq"):
        found += [(name, True) for name in _scripted(program, rest)] if "-i" not in rest else []
    elif program == "select-string":
        found += [(rest[k + 1], True) for k, word in enumerate(rest[:-1]) if word.lower() in ("-path", "-literalpath")]
    elif program == "find":
        stop = next((k for k, word in enumerate(rest) if re.match(r"-(?![HLP]$)|[(!]$", word)), len(rest))
        found += [(name, True) for name in rest[:stop] if not name.startswith("-")]
    elif program in COPIERS:
        names = _operands(rest, OTHER_VALUES_PS if "-item" in program else OTHER_VALUES.get(program, ()))
        found += [(name, True) for name in (names if {"-t", "--target-directory"} & set(rest) else names[:-1]) if ":" not in name[2:]]
    elif program in MANAGERS and _only_names(part):
        return found  # the names of packages
    elif program in ("tr", "test", "[", "[[", "echo", "printf", "touch", "mkdir", "md", "new-item") or program in sp.DELETERS | FILE_WRITERS | NAMES_ONLY | sp.GOES_TO:
        return found
    elif program in TEXT_READERS or program in LISTS_FILES:
        names = _plain_words(rest, FILE_VALUES.get(program, ()))[0]
        found += [(name, True) for name in names if not (program in ("dir", "tree") and re.fullmatch(r"/[A-Za-z]", name))]
    elif words:
        script = _interpreted([str(word) for word in words])[-1][0]
        own = script if script in rest and _name_of([rest[rest.index(script) - 1]]) != "-m" and re.search(r"/|\.\w+$", script) else None
        found += [(own, True)] if own else [(words[0], False)]
        before = ""
        for word in rest:
            name, equals, value = word.partition("=") if word.startswith("-") else ("", "", word)
            if value and not MAKES_RE.match(name or before) and word != own and (equals or not name):
                found.append((value if equals else word, False))
            before = str(word) if word.startswith("-") and not equals else ""
    spelled = []
    for word, sure in found:
        for member in sp._members(word):
            text = str(member) if not getattr(member, "live", False) else re.sub(r"\$\(\)", "$()", member.outer)
            text = text.split("::")[0]
            names = [form[1] or form[2] for form in SHELL_VARIABLE_RE.finditer(text)]
            if PROCESS_RE.match(member) or TEMP_FILE_RE.match(member) or _holds_temp(text, given) or re.fullmatch(r"\d+", text):
                continue
            values = given.get(names[0], []) if len(names) == 1 else []
            spelled += [(SHELL_VARIABLE_RE.sub(lambda _form, value=value: value, text), sure) for value in values] or [(text, sure)]
    return spelled


def _holds_temp(text, given):
    """A text holds a variable that stands for a temp path."""
    return any(given.get(name, "") is None for name in ANY_VARIABLE_RE.findall(text))


def _in_temp_folder(parts):
    """The ids of the commands that work in a temp folder without a name, as behind `cd "$(mktemp -d)"`. Such a `cd` ends with its parentheses."""
    import scaffold_plan as sp
    found, begun = set(), []  # the list of commands of each such `cd`
    for part in parts:
        around = part.list
        while around is not None and around not in begun:
            around = around.above
        if around is not None:
            found.add(id(part))
        if part.bare and part.bare[0].lower() in sp.GOES_TO | sp.GOES_BACK:
            to = next((word for word in part.bare[1:] if word == "-" or not word.startswith("-")), "")
            if TEMP_FILE_RE.match(to):
                begun.append(part.list)
            elif around is not None and (not to or to == "-" or re.match(r"[/$]", to) or sp.ANCHORED_RE.match(to)):
                begun.remove(around)
    return found


def _given(parts):
    """{variable: the words that the command itself gives it}, by an assignment or by the list of a `for`. A variable for a temp path has None.

    A variable with a temp path in one branch and a plain path in another one has the plain path.
    """
    import scaffold_plan as sp
    given, others, temps = {}, set(), {}
    for part in parts:
        typed = part.typed[next((k for k, word in enumerate(part.typed) if word not in sp.SHELL_KEYWORDS), len(part.typed)):]
        words = [str(getattr(word, "outer", word)) for word in typed]
        for k, word in enumerate(words):
            if k == 0 and word in ("export", "local", "declare", "readonly", "typeset"):
                continue
            form = sp.ASSIGN_RE.match(word)
            if not form:
                break
            given.setdefault(form[1], []).append(word[form.end():])
            temps.setdefault(form[1], []).append(TEMP_FILE_RE.match(str(typed[k]), form.end()) is not None)
        if len(words) > 2 and words[0] == "for" and words[2] == "in":
            given.setdefault(words[1], []).extend(words[3:])
            temps.setdefault(words[1], []).extend(TEMP_FILE_RE.match(str(word)) is not None for word in typed[3:])
        if set(words[:3]) & {"read", "mapfile", "readarray"}:
            others |= set(words)
    known, before = {}, None
    while known != before:  # `a=$(mktemp -d); b=$a/x; c=$b/y`
        before = known
        known = {}
        for name, values in given.items():
            left = [value for value, made in zip(values, temps[name], strict=True) if not made and not _holds_temp(value, before)]
            if name not in others and values and not any(LOOSE_RE.search(value) or not value for value in left):
                known[name] = left or None
    return known


def _is_plain_file(text):
    """A word has a known file ending, and no sign of an address, a pattern or a revision."""
    import scaffold_plan as sp
    ending = os.path.splitext(text)[1].lower()
    return ending in sp.TEXT_ENDINGS | sp.MEDIA_ENDINGS | sp.EXECUTED and not re.search(r"[\s'\"=@,;|()^\\]|://|^[^/]*:(?![\\/])", text) and os.path.basename(text) != ending


def _named_in(rows, path, up):
    """An entry of `reads` names a file for a word with a variable, or one that matches a glob."""
    import fnmatch

    import scaffold_plan as sp
    names = [_plain(str(row.get("path")) if isinstance(row, dict) else row, up).strip() for row in rows]
    names = [sp._file_key(name, up) for name in names if name and name != "none"]
    if LOOSE_RE.search(path):
        return bool(names)
    key = sp._file_key(path, up)
    return any(name == key or fnmatch.fnmatchcase(name, key) or sp._below(key[:GLOB_RE.search(key).start()].rpartition("/")[0], name) is not None for name in names)


def named_files(spec, config, root, tasks, errors, _notes):
    """Each file that a typed command reads has a name, and exists from its folder when the command runs."""
    import scaffold_plan as sp
    from lint_gate_checks_commands import _checkable_path
    from plan_fields import _all_files
    if not root:
        return
    rows = []
    for where, up, task in _tasks(tasks):
        if not up["pending"]:
            continue
        steps = sp._located(task, "steps", where)
        read = [row for _at, step in steps for row in sp._rows(step, "reads")]
        rows += [(at, run, up, sp._rows(step, "reads")) for step_at, step in steps for at, run in sp._located(step, "runs", step_at)]
        rows += [(at, check, up, list(sp._spec_strings(check.get("reads")))) for criterion_at, criterion in sp._located(task, "criteria", where)
                 for at, check in sp._located(criterion, "checks", criterion_at)]
        rows += [(at, claim, up, read) for at, claim in sp._located(task, "claims", where)]
    acts, own = tasks[-1][2]["site"].acts if tasks else [], {id(row) for _at, row, _up, _reads in rows}
    if rows:  # a fact and the check of a rule run at the build or behind a task
        start = {**tasks[0][2], "task": {}, "site": tasks[-1][2]["site"]}
        rows += [(at, fact, start, []) for at, fact in sp._located(spec, "facts", "plan")]
        rows += [(f"{at}.check", item["check"], start, []) for at, item in sp._located(spec, "items", "plan") if isinstance(item.get("check"), dict)]
    for at, row, up, read in rows:
        if not sp._is_text(row.get("command")):
            continue
        parts, base, told = _parts(row["command"], up, row), _folder(row, up), set()
        given, away, keys = _given(parts), _in_temp_folder(parts), _covering(up["task"], up) if id(row) in own else set()
        for part in parts:
            folder = sp._in_folder(base, part.folder).rstrip("/") if base or part.folder != "/" else "/"
            for text, sure in _path_operands(part, given):
                path = sp._in_folder(folder, text) if folder else text
                if (id(part) in away or _holds_temp(folder, given)) and not SHELL_VARIABLE_RE.search(text) and not re.match("/", text) and not sp.ANCHORED_RE.match(text):
                    continue  # a file below a temp folder of the command
                if not text or text in ("-", ".") or text in told or re.search(r"(?<!\$)\{", path) or sp._is_no_file("<", text) or re.match(r"/dev/|\w+://", text):
                    continue
                key, loose = sp._file_key(path, up), LOOSE_RE.search(path)
                if any(sp._below(key, act.key) is not None or sp._below(act.key, key) is not None for act in up["site"].acts) or any(
                        sp._below(key, name) is not None for name in keys) or (not loose and sp._state(up["site"], key, True)[0] in ("there", "open")):
                    continue
                if loose or not _checkable_path(text):
                    if (sure or _is_plain_file(LOOSE_RE.sub("", GLOB_RE.sub("", text)))) and not _named_in(read, path, up):
                        told.add(text)
                        errors.append(f"{at}: the command reads {text}, and nobody can name this file before the run. Type the path, or name the file in `reads`"
                                       + (" of the step" if ".runs[" in at else ""))
                    continue
                if not sure and not _is_plain_file(text):
                    continue
                told.add(text)
                later = next((act.task for act in acts if act.kind != "remove" and sp._below(key, act.key) is not None), None)
                same = [name for name in _all_files(up, root, config) if os.path.basename(name) == os.path.basename(key)]
                shown = [_from_root(root / name, root / os.path.expanduser(folder or ".")) for name in same]
                hint = f"The later task {later} writes it" if later else f"The right path from this folder is {shown[0]}" if len(shown) == 1 else (
                    f"{len(shown)} files have this name: {_list(shown[:3])}" if shown else "No file has this name")
                errors.append(f"{at}: the command reads {text} from the folder {folder or '.'}, and neither the disk nor an output of this or an earlier task holds it there. {hint}")
