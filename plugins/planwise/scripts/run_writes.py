#!/usr/bin/env python3
"""Say why a write of a typed command is not free: it leaves the copies, goes through a link, or nobody can read its path.

* `_written(read)`: the reason, or None. `read` is a `_Reading` of `run_commands.py`.
* `_strays(read, words, folder, inputs=False)`: the same for the words of one program that may write. With `inputs` it may read a file of a plugin.
* `_awk_code(text)`: a program text of `awk` without its strings and regular expressions, and these strings.

A path counts from the root only when its first folder is on this machine, or behind an option that names an output or a folder. The texts of inline
code count only when the code can write, delete or start a program. A file of a plugin may be an input of a script or of a reader.

What nobody can see here: the words that `xargs` gives a program, an unread value behind an option that names no place, or one that `jq` or `git log`
prints, a path that code puts together, the second `-e` of an interpreter, a folder from the root that the command would make itself, a database that
code opens, and a write of a function that inline code imports.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import ast
import os
import re

from run_commands import (
    MADE_TEMP_RE,
    OUTPUT_RE,
    VARIABLE_RE,
    _code_of,
    _interpreters,
    _is_python,
    _of_plugin,
    _script,
    _typed,
    _words,
)
from run_copies import child_environment

# Programs that change what each operand names, or that link to it.
CHANGERS = {"chmod", "chown", "chgrp", "icacls", "attrib", "setfacl", "ln", "link", "mklink", "mkfifo", "new-item", "ni", "install", "rsync"}
# The programs of the lists of readers that can write, and those whose writes `_targets`, `_other_writes` and `CHANGERS` name.
MAY_WRITE = {"awk", "gawk", "sed", "yq", "git", "py_compile", "compileall", "json.tool", "ruff", "flake8", "pylint", "mypy", "pyright", "black", "isort", "pycodestyle", "bandit", "eslint", "prettier", "tsc",
             "shellcheck", "shfmt", "sqlfluff", "sqlfmt", "nbqa", "nbstripout", "invoke-scriptanalyzer"}
NO_FILE_RE = re.compile(r"/dev/(?:null|zero|u?random|tty|std(?:in|out|err)|fd/\d+)")
# What code calls to write, to delete or to start a program. A mode such as `"w"` of `open` counts.
WRITES_RE = re.compile(r"(?<!stdout\.)(?<!stderr\.)\bwrite\w*|(?<![/\\])\b(?:append[Ff]ile\w*|create\w*|unlink\w*|remove\w*|rm\w*|rename\w*|os\.replace|mk\w+|makedirs|touch|copy\w*|cp\w*|move|symlink\w*|(?:hard)?link\w*|truncate\w*|utimes?\w*|(?:make|unpack)_archive|\w*FileHandler|inplace|(?:emptyDir|(?:ensure|output)(?:File|Json|Link|Dir))\w*|ch(?:mod|own)\w*|"
                       r"system|[Pp]open\w*|exec\w*|spawn\w*|subprocess|child_process|startfile|save\w*|to_\w+|extract\w*|eval|qx|FileUtils)\b(?![-/\\])|`|[\"'](?:[rbt]*[wax][bt+]*|r[bt]*\+[bt]*|\+?>.*?)[\"']")
# What code of perl, ruby or php calls to read or to print. These languages have too many names for a write, so any other call counts as one.
STRICT = {"perl", "ruby", "php"}
ONLY_READS = set(re.findall(r"\w+", """print printf puts p pp say echo format inspect if unless while until for foreach as each in do end then else elsif elseif and or not eq ne lt gt le ge x my our local use strict warnings
    no new return next last break continue exit die def sub function qw join split explode implode map grep select reject sort sort_by uniq reverse keys values each_with_index each_line each_char with_index
    length size count strlen sum min max first last take drop empty defined isset scalar chomp chop strip trim rtrim lc uc ucfirst upcase downcase substr index match scan gsub sub include start_with end_with
    preg_match preg_match_all preg_replace str_replace str_contains to_i to_s to_f to_a to_h to_sym open opendir readdir close eof read readline readlines lines file file_get_contents fopen fgets fread fclose File IO Dir
    JSON YAML parse load json_decode json_encode decode_json generate file_exists is_file is_dir filesize exist exists directory glob entries children basename dirname extname expand_path join key has_key dig fetch
    require require_once require_relative include_once var_dump print_r array_sum array_map array_filter array_keys count_values date time now nil null true false undef BEGIN END"""))
CALL_RE = re.compile(r"(?<![$@%&\w.>:])([A-Za-z_]\w*)[?!]?(?=\s*[(\"]|\s+(?!(?:if|unless|while|and|or|do|in|eq|ne|x)\b)[$@A-Za-z_])|(?:\.|->|::)([a-z_]\w*)")
PATTERN_RE = re.compile(r"(?<![\w$@])(?:s|y|tr)/(?:\\.|[^/\\\n])*/(?:\\.|[^/\\\n])*/\w*|(^|[~(,{|&!;]|\b(?:if|unless|split|and|or))\s*m?/(?:\\.|[^/\\\n])+/\w*")
# Programs that print a number, a date, a value or names below what they are given, and those that only pass such a text on.
TELLS = {"jq", "ls", "find", "wc", "seq", "date", "basename", "dirname", "expr", "mktemp", "pwd", "echo", "printf", "cd"}
TELLS_GIT = {"log", "ls-files", "diff", "rev-parse", "merge-base", "rev-list", "symbolic-ref", "describe"}
PIPES = ("|", "|&")
PASSES = {"sort", "uniq", "head", "tail", "tr", "cut", "sed", "awk", "grep"}
VALUE_RE = re.compile(r"\$(?:\{(\w+)[^{}]*\}|(\w+))")
SUBSTITUTION_RE = re.compile(r"\$\(((?:[^()]|\((?:[^()]|\([^()]*\))*\))*)\)")
FOLDER_RE = re.compile(r"--[\w-]*(?:dir|directory|folder|basetemp)(?:=.*)?", re.DOTALL)  # an option that names a folder
# Options without a value, and those whose letter often names a file or a folder: the word behind one counts as an operand.
FLAG_RE = re.compile(r"-[qvrRfFiwsBdC]+|--(?:fix|unsafe-fixes|write|in-place|force|recursive|quiet|verbose|all|check|diff|strict)")
SHELL_ROOTS = {"tmp", "usr", "etc", "home", "var", "opt", "mnt", "bin"}  # a shell finds these on Windows too
SLASHED = {"cmd", "findstr", "where", "msbuild", "tasklist", "robocopy", "xcopy"}
SEARCH_PATHS = {"PATH", "PYTHONPATH", "NODE_PATH", "LD_LIBRARY_PATH", "MANPATH"}  # a program only reads there
# A path in the text of a program: behind a quote, a blank or a redirect, from the root, a drive or the home folder, or with a step upwards.
PATH_IN_TEXT_RE = re.compile(r"(?:^|(?<=[\s=>\"'`(,]))((?:[A-Za-z]:[\\/]|[\\/]{1,2}(?=[\w.])|~[\\/])[^\s\"'`;|&<>()]*|(?:[^\s\"'`;|&<>()=]*[\\/])?\.\.(?=[\\/]|$)[^\s\"'`;|&<>()]*)")
QUOTED_RE = re.compile(r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|\bq[qwx]?\s*(?:\([^)]*\)|\{[^}]*\}|\[[^\]]*\]|/[^/]*/|\|[^|]*\|)", re.DOTALL)


def _known(read, text):
    """A word with the values of the variables that the command, the environment of a copy or the shell gives. Any other one stays."""
    def value(match):
        name = match[1] or match[2]
        if (found := read.values.get(name)) is None:
            found = read.base.as_posix() if name == "PWD" and read.base else None if name in read.scan.names else env.get(name, env.get(name.upper()) if os.name == "nt" else None)
        return match[0] if found is None else str(found).replace("\0", "")
    env = child_environment(read.copies) if "$" in text else {}
    return VARIABLE_RE.sub(value, re.sub(r"\$\(\s*pwd\s*\)", "$PWD", text))


def _told(read, text):
    """A value with a plain word for each command in it that prints a number, or names inside the copies. None when nobody can read it."""
    import scaffold_plan as sp
    temp = read.copies.temp.as_posix()

    def one(found):
        if not _names_inside(read, sp._scan(found[1]).parts):
            return found[0]
        return read.copies.root.as_posix() if re.search(r"\bpwd\b|--show-toplevel", found[1]) else "." if re.match(r"\s*dirname\b", found[1]) else "x"
    text = re.sub(r"\$\(\(.*?\)\)", "0", MADE_TEMP_RE.sub(f"{temp}/made", str(text)))
    text = SUBSTITUTION_RE.sub(one, text)
    return None if "$(" in text or "`" in text else text


def _names_inside(read, parts):
    """The programs of a pipe or a substitution print a number, or names inside the copies. The last one of a pipe decides, or the one whose text it passes on."""
    from plan_output_rules import _name_of
    parts = [part for part in parts if part.bare]
    behind, passes = None, False
    for part in reversed(parts):
        if behind is not None and behind.before in PIPES and not passes:
            behind = part
            continue
        name, rest = _name_of(_words(part)), [str(word) for word in _words(part)[1:]]
        lists = name in TELLS or (name == "git" and rest[:1] and rest[0] in TELLS_GIT) or ("grep" in (name, *rest[:1]) and any(re.fullmatch(r"-[A-Za-z]*[clL][A-Za-z]*", word) for word in rest))
        behind, passes = part, not lists and name in PASSES and part.before in PIPES
        if not (lists or passes) or _strays(read, rest, read.where(part) or "", True) or any(_spellings(read, word)[1] for word in rest) or (name == "dirname" and not _all_relative(read, rest)):
            return False
    return bool(parts)  # `$(<file)` holds no program


def _all_relative(read, words):
    """Each value of each word is a path without a step upwards, so that the folder above it lies inside the copies."""
    found = [_spellings(read, word) for word in words]
    return not any(unread or any(re.search(r"^(?:[/\\~]|[A-Za-z]:)|\.\.|[$`]", text) for text in texts) for texts, unread in found)


def _input_of(read, k):
    """The parts of the pipe or of the `<(...)` that gives the part `k` or its loop a text. None for a file or a text."""
    import scaffold_plan as sp
    front = k
    while front and (read.parts[front].before in PIPES or read.parts[front].nested):
        front -= 1
    if front < k:
        return read.parts[front:k]
    source = next((target for part in read.parts[k:] if part is read.parts[k] or "done" in part.words for sign, target in part.redirects if sign.endswith("<")), "")
    return sp._scan(source[2:-1]).parts if source.startswith("<(") else None


def _given(read):
    """{a variable that the command sets: each value, and None for one that nobody can read}. An assignment, a loop and `read` set one."""
    from shell_scan import ASSIGN_RE, SHELL_KEYWORDS, _names_set
    if read.given is not None:
        return read.given
    read.given = {}
    for k, part in enumerate(read.parts):
        found = [(named[1], str(word)[named.end():]) for word in part.words if (named := ASSIGN_RE.match(word))]
        words = [str(word) for word in part.words if word not in SHELL_KEYWORDS]
        if words[:1] in (["for"], ["select"]) and words[2:3] == ["in"]:
            found += [(words[1], text) for text in words[3:]]
        for name, text in found:
            members = [word.strip("\"'") for word in text[1:-1].split()] if text.startswith("(") and "$(" not in text else [text]
            read.given.setdefault(name, []).extend([_told(read, member) for member in members])
        if part.bare and part.bare[0] in ("read", "mapfile", "readarray", "printf"):
            value = "x" if (source := _input_of(read, k)) and _names_inside(read, source) else None
            for name in _names_set(part) - {name for name, _text in found}:
                read.given.setdefault(name, []).append(value)
    return read.given


def _spellings(read, word, seen=()):
    """(a word with each value that the command gives its variables, why nobody can read one of them or None)."""
    given = _given(read)
    name = next((name for found in VALUE_RE.finditer(word) if (name := found[1] or found[2]) in given and name not in seen), None)
    if name is None:
        return [word], None
    found, unread = {}, None
    for value in dict.fromkeys(given[name]):
        if value is None or len(found) > 1000:
            unread = f"nobody can read the value of `${name}`"
            continue
        texts, told = _spellings(read, VALUE_RE.sub(lambda own, value=value: value if name in own.groups() else own[0], word), (*seen, name))
        found.update(dict.fromkeys(texts))
        unread = unread or told
    return list(found), unread


def _is_there(text):
    """A path from the root counts only when its first folder is on this machine, because `/api/v1` is a text too. Each other form counts."""
    top = re.match(r"/(?!/)([^/]*)", text.replace("\\", "/"))
    if top is None or "$" in top[1]:
        return True
    place = f"{top[1]}:/" if os.name == "nt" and re.fullmatch(r"[A-Za-z]", top[1]) else f"/{top[1]}"
    return top[1] in SHELL_ROOTS or (top[1] != "" and os.path.exists(place))


def _strays(read, words, folder, inputs=False):
    """Why a word of a program that may write names a path outside of the copies, or None. Each value of a variable counts.

    With `inputs` a file of a plugin passes, but not behind an option that names a place. A value that nobody can read passes only behind an
    option that names no place.
    """
    for front, word in zip(["", *words], words, strict=False):
        option = word if re.match(r"--?[A-Za-z][\w-]*=", word) else front if re.match(r"--?[A-Za-z]", front) and "=" not in front and not FLAG_RE.fullmatch(front) else ""
        is_folder = FOLDER_RE.fullmatch(option) is not None
        is_place = is_folder or OUTPUT_RE.fullmatch(option or f"--{word.lower().replace('_', '-')}") is not None
        texts, unread = _spellings(read, str(word))
        if told := next(filter(None, (_stray(read, _known(read, text), folder, is_folder, inputs and not is_place) for text in texts)), None if option and not is_place else unread):
            return told
    return None


def _stray(read, word, folder, is_folder, inputs):
    """The same for one word without a variable. The path can stand behind an option or a sign such as `=`."""
    attached = re.match(r"-[A-Za-z](?=[A-Za-z]:[\\/]|[\\/~]|\.\.(?:[\\/]|$))", word)
    for start in sorted({0, *([attached.end()] if attached else []), *(found.end() for found in re.finditer(r"[=,:;@]-?", word))}):
        front, text = word[:start], re.split(r"[,;]", word[start:])[0]
        if re.search(r"(?:^|[=,:;@])[A-Za-z]:$", front) and re.match(r"[\\/]", text):
            continue  # the rest of a drive
        if re.search(r"\w{2}:$", front) and text.startswith("//"):
            if not front.endswith("file:"):
                break  # an address
            text = re.sub(r"^/(?=[A-Za-z]:)", "", text[2:])
        rooted = re.match(r"[A-Za-z]:[\\/]|/|~(?:[\\/\w]|$)|\\\\\w", text) or (os.name == "nt" and (top := re.match(r"\\[\w .-]+", text)) and os.path.exists(top[0]))
        if not (rooted and (is_folder or _is_there(text))) and not re.search(r"(?:^|[\\/])\.\.(?:[\\/]|$)", text):
            continue
        path = read.full(text, folder)
        if not NO_FILE_RE.fullmatch(text) and (told := read.refuses(path, text, "names")) and not (inputs and path and _of_plugin(path)):
            return told
    return None


def _can_write(name, code):
    """The code of an interpreter can write, delete or start a program."""
    if WRITES_RE.search(code):
        return True
    plain = PATTERN_RE.sub(r"\1 1 ", QUOTED_RE.sub('""', code)) if name in STRICT else ""
    return any((found[1] or found[2]) not in ONLY_READS for found in CALL_RE.finditer(plain))


def _strays_in_code(read, code, python, folder):
    """The same for the texts in the code of an interpreter, which can write, delete or start a program."""
    from plan_program_texts import _tree
    tree = _tree(code, "python") if python else None
    if tree is not None:
        texts = [node.value.decode("utf-8", errors="replace") if isinstance(node.value, bytes) else node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes))]
    else:
        texts = [re.sub(r"^(?:q[qwx]?\s*)?.|.$", "", found[0], flags=re.DOTALL) for found in QUOTED_RE.finditer(code)]
    for text in texts:
        whole = [text] if re.match(r"[A-Za-z]:[\\/]|[/~]", text) and not re.search(r"[;|&<>\n]", text) else []
        for path in whole if whole and read.refuses(read.full(text, folder), text, "") is None else PATH_IN_TEXT_RE.findall(text):
            if not NO_FILE_RE.fullmatch(path) and _is_there(path) and (told := read.refuses(read.full(path, folder), path, "holds code that names")):
                return told
    return None


def _awk_code(text):
    """(a program text of `awk` with a number for each string and without its regular expressions, the strings)."""
    strings = []

    def plain(found):
        if found[0][0] != '"':
            return f"{found[1]} 1 "
        strings.append(found[0][1:-1])
        return f'"{len(strings) - 1}"'
    return re.sub(r"\"(?:\\.|[^\"\\])*\"|(^|[{}(,~!&|;\n])\s*/(?:\\.|\[\^?\]?[^\]\n]*\]|[^/\\\n\[])+/", plain, text), strings


def _written_by_text(read, name, rest, folder):
    """Why the program text of `awk` or `sed`, or the output of a reader, does not stay in the copies, or None."""
    found = []
    if name in ("awk", "gawk"):
        given = dict(word.removeprefix("-v").split("=", 1) for k, word in enumerate(rest) if "=" in word and (word.startswith("-v") or (k and rest[k - 1] == "-v")))
        for word in rest:
            code, strings = _awk_code(word)
            while (shorter := re.sub(r"\([^()]*\)", " ", code)) != code:
                code = shorter
            for target in re.findall(r"\bprintf?\b[^;{}\n]*?>>?\s*([^;{}\n]*)", code):
                text = re.fullmatch(r"\"([0-9]+)\"", target.strip())
                found.append(strings[int(text[1])] if text else given.get(target.strip(), "$"))
        found += [word for word in rest if not word.startswith("-")] if "inplace" in rest else []
    elif name == "sed":
        given = [rest[k + 1] for k, word in enumerate(rest[:-1]) if re.fullmatch(r"-[A-Za-z]*e|--expression", word)] + [word.partition("=")[2] for word in rest if word.startswith("--expression=")]
        for word in ["\n".join(given)] if given else [word for word in rest if not word.startswith("-")][:1]:
            code = re.sub(r"(^|[;{},\n!])\s*/(?:\\.|[^/\\\n])*/", r"\1$", word)  # a sign for each address, and no text of a substitution
            code = re.sub(r"(?<![A-Za-z])([sy])([^\w\s])(?:(?:\\.|(?!\2)[^\\])*\2){2}", r"\1", code)
            code = re.sub(r"(^|[;{}\n])[\s0-9$,!~+IM]*[iac](?:\\\n|[^\n])*", r"\1", code)  # nor the text that `i`, `a` and `c` bring
            found += [text.strip() for text in re.findall(r"(?:^|[\s;{}0-9$/sgpeIiMm!])[wW]\s*((?:[A-Za-z]:[\\/]|[/~]|\$\{?\w+\}?/|(?:[^\s;}/]+/)*\.\.(?:/|$))[^\n]*)", code)]
    elif name == "sort":
        found = [rest[k + 1] for k, word in enumerate(rest[:-1]) if re.fullmatch(r"-[A-Za-z]*o|--output", word)]
        found += [shown[1] for word in rest if (shown := re.fullmatch(r"(?:-[bdfghiMnRrVcCmsuz]*o|--output=)(.+)", word))]
    elif name in ("uniq", "xxd"):
        found = [word for word in rest if not word.startswith("-")][1:][-1:]
    elif name == "find":
        found = [rest[k + 1] for k, word in enumerate(rest[:-1]) if re.fullmatch(r"-f(?:print0?|printf|ls)", word)]
    return next(filter(None, (read.refuses(read.full(_known(read, text), folder), text, "writes") for text in found if not NO_FILE_RE.fullmatch(text))), None)


def _written(read):
    """Why a write of the command is not free: it leaves the copies, goes through a link, or nobody can read its path."""
    import scaffold_plan as sp
    from plan_lint_rules import KEEP_NOTHING
    from plan_output_rules import (
        COPIERS,
        FILE_WRITERS,
        TEXT_READERS,
        _name_of,
        _targets,
    )
    from plan_reach import Reach
    from plan_spend_checks import _other_writes
    from shell_scan import SHELLS
    for name, value in read.moved:
        path = None if value is None else read.full(value)
        if path is None or read.copies.place(path) is None:
            return f"it points {name} to {value if value else 'a folder that nobody can read'}, which lies outside of every copy"
    if read.powershell and re.search(r"\$env:(?:HOME|USERPROFILE|TE?MP|CLAUDE_CONFIG_DIR|GIT_\w+)\s*=(?!=)", read.text, re.IGNORECASE):
        return "it points a folder of the environment to another place"
    writes = [(verb, path) for verb, paths, others in _targets(read.text, read.row, read.up) for path in (*paths, *others)]
    writes += [("writes", path) for path in _other_writes(read.text, read.row, read.up)]
    for verb, path in writes:
        if told := read.refuses(read.from_root(path), path, verb):
            return told
    lost, exact = False, (sp.READERS | TEXT_READERS | KEEP_NOTHING | COPIERS | sp.DELETERS | FILE_WRITERS | CHANGERS | {"truncate"}) - MAY_WRITE | {"awk", "gawk", "sed"}
    for part in read.parts:
        words = _words(part)
        if not words:
            continue
        name, rest = _name_of(words), [str(word) for word in words[1:]]
        if name in sp.GOES_TO and rest and read.full(rest[-1]) is None:
            lost = True
            continue
        if lost and (writes or name not in sp.READERS | TEXT_READERS or name == "git"):
            return "nobody can read in which folder it works"
        folder = read.where(part)
        if name in CHANGERS:
            for word in rest:
                if not word.startswith("-") and (told := read.refuses(read.full(word, folder or ""), word, "changes or links to")):
                    return told
        front = [str(word) for word in (rest if name in ("export", "declare", "typeset") else part.words) if (found := sp.ASSIGN_RE.match(word)) and found[1] not in SEARCH_PATHS]
        if told := _written_by_text(read, name, rest, folder or "") or _strays(read, front if name not in exact or name == "export" else [], folder or "", True):
            return told
        if name in exact or name == "git":
            continue
        if folder is None or read.copies.place(folder) is None:
            return f"it starts `{name}` in {folder.as_posix() if folder else 'a folder that nobody can read'}, which has no copy"
        for k, word in enumerate(rest):
            if named := OUTPUT_RE.fullmatch(word):
                targets, unread = _spellings(read, named[2] if named[2] is not None else next(iter(rest[k + 1:]), ""))
                for target in targets:
                    if re.search(r"[/\\$~]", target) and not NO_FILE_RE.fullmatch(target) and (told := read.refuses(read.full(target, folder), target, "writes")):
                        return told
                if unread:
                    return unread
        runs = name in _interpreters() or _is_python(name)
        code = _code_of(words, part) if runs else None
        writes_by_code = code is not None and name not in SHELLS and _can_write(name, code)
        if writes_by_code and (told := _strays_in_code(read, code, _is_python(name), folder)):
            return told
        script, is_module = _script(words) if runs or name in ("source", ".") else (None, False)
        own = [script, code] if runs or script else []
        # A script, code that only reads and a reader may get a file of a plugin. A formatter, a test runner and a module of no repository may not.
        if runs:
            inputs = (bool(Reach(read.copies.root).scripts(script, read.folder)) or (script == "json.tool" and len(rest) == rest.index(script) + 2)) if is_module else not writes_by_code
        else:
            inputs = name == "yq" or (name not in MAY_WRITE and re.search(r"[/\\]", _typed(part, words)) is not None)
        if name in SLASHED:  # an option there is a letter behind a slash
            rest = [word for word in rest if not re.fullmatch(r"/[A-Za-z?](?::\w*)?", word)]
        if told := _strays(read, ["" if word in own else word for word in rest], folder, inputs):
            return told
    return None
