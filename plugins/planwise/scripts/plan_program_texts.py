#!/usr/bin/env python3
"""Say what a program prints: the texts of its source, and the search for the program of a command that prints a text.

`plan_producer_rules.py` calls `_tool_producer` for a searched text without a typed writer, and `_tool_fault` for a typed `tool: <program>`.
`sources` gives the code of a program with that of the modules that it imports. `_texts_of` builds each line that this code can print, with a
hole for each value, and `_printed` tests the pattern on them. A comment, a docstring and a name of the code are no printed text. `_language`
says by the ending or the first line of a file which signs open a comment.

No reader can follow each output. A typed program of the repository passes with a note under these conditions, by `_unfollowed`:

1. The command starts this program. `python` stands for code on the command line.
2. The code prints a line that is only a value, or it imports a module of `PRINTERS`, or the pattern holds a name of `_shown_names`.
3. Each word of the pattern stands in a text of the code, of its modules, or of that module of `PRINTERS`, or it is such a name.

What it cannot see: whether a program from outside the repository prints a text, a line that a program builds from texts of several statements,
and the value in a printed line.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import ast
import builtins
import functools
import importlib.util
import json
import os
import posixpath
import re
import textwrap
import warnings
from pathlib import Path

from plan_fields import _plain, _spread

# ---- what a program prints

HOLE = "\0"  # a value that the source formats, which can be any text
FORMATTED_RE = re.compile(r"%(?:\([^)]*\))?[-+ #0]*[\d*]*(?:\.[\d*]+)?[sdrifgxXeEc]|(?<!\{)\{[\w.\[\]]*(?:![rsa])?(?::[^{}]*)?\}(?!\})")
SHELL_VALUE_RE = re.compile(r"\$\{[^}]*\}|\$\([^)]*\)|\$\w+|`[^`]*`|#\{[^}]*\}")
STRING_RE = re.compile(r"\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`")
PRINTS_RE = re.compile(r"(?:\bconsole\.\w+|\b[Pp]rint\w*|\bputs|\becho|\bWrite-(?:Host|Output)|\bfmt\.\w+)\b\s*\(?(.*)")
LANGUAGES = {".py": "python", ".pyw": "python", **dict.fromkeys((".sh", ".bash", ".zsh", ".ksh", ".bats"), "shell"), **dict.fromkeys((".ps1", ".psm1"), "powershell"),
             **dict.fromkeys((".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx"), "script"), ".sql": "sql", ".lua": "lua"}
INTERPRETERS = {"python": "python", **dict.fromkeys(("sh", "bash", "zsh", "dash", "ksh"), "shell"), "pwsh": "powershell", **dict.fromkeys(("node", "deno", "bun", "ts", "tsx"), "script"), "lua": "lua"}
SHEBANG_RE = re.compile(r"#!\s*(?:\S*/)?(?:env\s+(?:(?:-\S+|\w+=\S*)\s+)*(?:\S*/)?)?([a-z]+)")
# For each language the texts in which no comment starts, and its comments. A language without an entry loses its whole comment lines only.
COMMENTS = {name: re.compile(rf"(?P<text>{text})|{comment}", re.DOTALL | re.MULTILINE) for name, (text, comment) in {
    "shell": (r"""\\.|\$'(?:\\.|[^'\\])*'|'[^']*'|"(?:\\.|\$\((?:[^()]|\([^()]*\))*\)|\$(?!\()|[^"\\$])*"|<<-?[ \t]*(?P<quote>['"]?)(?P<end>\w+)(?P=quote)[^\n]*\n.*?^[ \t]*(?P=end)\b""",
              r"(?:^|(?<=[\s;|&()]))#[^\n]*"),
    "powershell": (r"""'[^']*'|"(?:`.|[^"`])*\"""", r"<#.*?#>|(?:^|(?<=[\s;|&(){}]))#[^\n]*"),
    # A pattern between two slashes can hold a quote, and an address in the text of a page holds two slashes.
    "script": (rf"{STRING_RE.pattern}|[(,=:\[!&|?{{}};]\s*/(?![/*])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+/", r"/\*.*?\*/|\A#![^\n]*|(?<!:)//[^\n]*"),
    "sql": (r"""'[^']*'|"[^"]*\"""", r"/\*.*?\*/|(?:^|(?<=\s))--[^\n]*"),
    "lua": (rf"{STRING_RE.pattern}|\[(?P<level>=*)\[.*?\](?P=level)\]", r"--\[(?P<deep>=*)\[.*?\](?P=deep)\]|--[^\n]*"),
    "": (STRING_RE.pattern, r"^[ \t]*(?:#|//|--(?=\s))[^\n]*|^[ \t]*/\*(?:(?!\*/).)*\*/[ \t]*$"),
}.items()}
# The names that code of another language defines: a function, a function of a shell, and a variable.
NAMED_RE = re.compile(r"\b(?:def|function|func|fn|class|sub)\s+([\w-]+)|^\s*([\w-]+)\s*\(\)|^\s*(?:(?:const|let|var|local|export|readonly|my)\s+)*\$?(\w+)\s*:?=(?!=)",
                      re.MULTILINE | re.IGNORECASE)
PYTHON_RE = re.compile(r"py(?:thon)?[\d.]*(?:\.exe)?")
# Modules of Python that print texts of their own for the code that imports them.
PRINTERS = {"argparse", "optparse", "logging", "unittest", "doctest"}
ARGPARSE_TEXTS = ["usage: \0", "options:", "optional arguments:", "positional arguments:", "  -h, --help\0show this help message and exit", *(f"\0: error: {text}" for text in (
    "the following arguments are required: \0", "unrecognized arguments: \0", "one of the arguments \0 is required", "argument \0: invalid choice: \0 (choose from \0)",
    "argument \0: invalid \0 value: \0", "argument \0: expected one argument", "argument \0: expected at least one argument"))]
KINDS = {"DIGIT": str.isdigit, "SPACE": str.isspace, "WORD": lambda c: c.isalnum() or c == "_"}


def _language(name, source):
    """The language of a source by the ending of its file, or else by its first line. "" for one that nobody knows here."""
    first = SHEBANG_RE.match(source)
    return LANGUAGES.get(posixpath.splitext(name)[1].lower()) or INTERPRETERS.get(first[1] if first else "", "")


def _holed(text):
    """The text of a format with a hole for each value."""
    return FORMATTED_RE.sub(HOLE, text).replace("{{", "{").replace("}}", "}").replace("%%", "%")


@functools.lru_cache(maxsize=512)
def _tree(source, language):
    """The syntax tree of Python code, or None for a source that is no Python."""
    if language != "python":
        return None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return ast.parse(textwrap.dedent(source))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


def _called(node):
    """The last name of the function that a call names, or ""."""
    func = node.func if isinstance(node, ast.Call) else None
    return func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""


def _python_texts(tree):
    """(each text that Python code can print, with a hole for each value; those that a call prints as they are)."""
    given, used, texts, shown, words = {}, set(), [], [], {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            fixed = node.value.value if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str) else None
            given[node.targets[0].id] = fixed if node.targets[0].id not in given else None
        for word in node.keywords if isinstance(node, ast.Call) else ():
            words.setdefault(word.arg, word.value)
    imported = {name.partition(".")[0] for name in _imports(tree)}
    if "unittest" not in imported and not any(isinstance(node, ast.Name) and node.id == "__doc__" for node in ast.walk(tree)):
        for node in ast.walk(tree):  # nobody prints these docstrings, and a text that is the whole source is none
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and (len(node.body) > 1 or node is not tree) and ast.get_docstring(node, False) is not None:
                used.add(id(node.body[0].value))

    def shape(node):
        """The text of an expression. It marks each part that it uses, because such a part is no text of its own."""
        used.add(id(node))
        if isinstance(node, ast.Constant):
            return str(node.value)
        if isinstance(node, ast.Name) and given.get(node.id) is not None:
            return given[node.id]
        if isinstance(node, ast.JoinedStr):
            return "".join(shape(value) for value in node.values)
        if isinstance(node, ast.FormattedValue) and isinstance(node.value, ast.Name) and node.format_spec is None:
            return shape(node.value)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return shape(node.left) + shape(node.right)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
            return _holed(shape(node.left))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format":
            return _holed(shape(node.func.value))
        if _joins(node):
            sign, rows = shape(node.func.value), node.args[0]
            return sign.join(map(shape, rows.elts)) if isinstance(rows, (ast.List, ast.Tuple)) else f"{HOLE}{sign}{HOLE}"
        used.discard(id(node))
        return HOLE

    def pair(key, value):
        """A key with its value, as JSON and as Python show it."""
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            fixed = isinstance(value, ast.Constant) and isinstance(value.value, (str, int, float, type(None)))
            colon = ":" if "separators" in words else ": "
            texts.extend((f"{HOLE}{json.dumps(key.value)}{colon}{json.dumps(value.value) if fixed else HOLE}{HOLE}", f"{HOLE}{key.value!r}: {repr(value.value) if fixed else HOLE}{HOLE}"))

    def row(cells):
        """A row of a sheet."""
        sign = shape(words["delimiter"]) if "delimiter" in words else ","
        shown.append(sign.join(map(shape, cells.elts)) if isinstance(cells, (ast.List, ast.Tuple)) else HOLE)

    def raised(error):
        """The last line of a traceback."""
        func = error.func if isinstance(error, ast.Call) else error
        name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
        said = shape(error.args[0]) if isinstance(error, ast.Call) and error.args else ""
        if name == "SystemExit" or not name[:1].isupper():
            return said
        known = isinstance(getattr(builtins, name, None), type)  # the module stands in front of another one
        said = repr(said) if name == "KeyError" and said and HOLE not in said else said
        return f"{'' if known else HOLE}{name}{': ' if said else ''}{said}"

    for node in ast.walk(tree):
        if id(node) in used:
            continue
        name = _called(node)
        if name == "print" and isinstance(node.func, ast.Name):
            more = {word.arg: shape(word.value) for word in node.keywords if word.arg in ("sep", "end")}
            shown.append(more.get("sep", " ").join(map(shape, node.args)) + ("" if "\n" in more.get("end", "\n") else HOLE))
        elif name in ("write", "pprint", "pp") and node.args:
            shown.append(shape(node.args[0]))
        elif name in ("writerow", "writerows") and node.args:
            rows = node.args[0]
            for cells in rows.elts if name == "writerows" and isinstance(rows, (ast.List, ast.Tuple)) else [rows]:
                row(cells)
        elif name == "writeheader" and "fieldnames" in words:
            row(words["fieldnames"])
        elif name in ("dict", "update"):
            for word in node.keywords:
                pair(ast.Constant(word.arg), word.value)
        elif name == "error" and node.args and "argparse" in imported:
            texts.append(f"{HOLE}: error: {shape(node.args[0])}")
        elif isinstance(node, ast.Raise) and node.exc:
            texts.append(raised(node.exc))
        elif isinstance(node, ast.Assert):
            texts.append(f"AssertionError: {shape(node.msg)}" if node.msg else "AssertionError")
        elif isinstance(node, (ast.Assign, ast.AugAssign)):
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                if isinstance(target, ast.Subscript):
                    pair(target.slice, node.value if isinstance(node, ast.Assign) else None)
        elif isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values, strict=True):
                pair(key, value)
        elif isinstance(node, (ast.JoinedStr, ast.BinOp)) or name == "format" or _joins(node):
            texts.append(shape(node))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            texts += [node.value, _holed(node.value)]
        if isinstance(node, (ast.Raise, ast.Assert)):  # code can print the message of an error alone
            message = node.msg if isinstance(node, ast.Assert) else node.exc.args[0] if isinstance(node.exc, ast.Call) and node.exc.args else None
            texts += [shape(message)] if message else []
    return [*texts, *shown, *(ARGPARSE_TEXTS if "argparse" in imported else [])], shown


def _joins(node):
    """A call joins a list with a fixed sign."""
    return _called(node) == "join" and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Constant) and isinstance(node.func.value.value, str) and len(node.args) == 1


def _shown_names(source, language, tree):
    """The names of the code that a program can print although no text of it spells them: the fields and the name of a class with annotations, those of
    an enum with its members, and the short keys of an object of JavaScript, such as `{lost}`."""
    found = set()
    for node in ast.walk(tree) if tree else ():
        if isinstance(node, ast.ClassDef):
            bases = [base.id if isinstance(base, ast.Name) else getattr(base, "attr", "") for base in node.bases]
            fields = [row.target for row in node.body if isinstance(row, ast.AnnAssign)]
            if any(base.endswith(("Enum", "Flag")) for base in bases):
                fields += [target for row in node.body if isinstance(row, ast.Assign) for target in row.targets]
            names = [field.id for field in fields if isinstance(field, ast.Name)]
            found.update([node.name, *names] if names else [])
    if language == "script":
        code, held = re.sub(r"\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'", " ", _uncommented(source, language)), None
        while code != held:  # the inner objects first
            held = code
            found.update(name.strip() for keys in re.findall(r"\{([^{}]*)\}", code) for name in keys.split(",") if re.fullmatch(r"\s*[A-Za-z_$][\w$]*\s*", name))
            code = re.sub(r"\{[^{}]*\}", " ", code)
    return frozenset(found)


def _uncommented(source, language):
    """Code of another language without its comments. A `text` holds none."""
    return source if language == "text" else COMMENTS.get(language, COMMENTS[""]).sub(lambda m: m["text"] or "", source)


def _unnamed(source, language):
    """Code of another language without its comments, its variables and the names that it defines. What is left can be a printed word."""
    code = _uncommented(source, language)
    names = {next(filter(None, m.groups())) for m in NAMED_RE.finditer(code)}
    form = re.compile("|".join([rf"(?P<text>{STRING_RE.pattern})", SHELL_VALUE_RE.pattern, *(rf"(?<![\w-]){re.escape(name)}(?![\w-])" for name in sorted(names))]))
    return form.sub(lambda m: m["text"] or " ", code)


def _other_texts(source, language):
    """The two lists of `_python_texts` for code of another language: its strings, the words behind a command that prints, and the here-documents."""
    def plain(text):
        return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m[1], m[1]), text)

    def forms(rows):
        return [form for text in rows for form in dict.fromkeys((text, SHELL_VALUE_RE.sub(HOLE, text), _holed(SHELL_VALUE_RE.sub(HOLE, text))))]

    code, shown = _uncommented(source, language), []
    texts = [m[2] for m in re.finditer(r"<<-?\s*['\"]?(\w+)['\"]?[^\n]*\n(.*?)\n\s*\1\b", source, re.DOTALL)]
    texts += [plain(m[0][1:-1]) for m in STRING_RE.finditer(code)]
    if re.search(r"JSON\.stringify|\bconsole\.", code):
        for name in re.findall(r"[{,]\s*(\w+)\s*:(?!:)", STRING_RE.sub("", code)):
            texts += [f'{HOLE}"{name}":{HOLE}', f"{HOLE}{name}: {HOLE}"]
    for m in PRINTS_RE.finditer(code):
        shell, line, at = re.match(r"echo|Write-", m[0]) is not None, "", 0
        words = re.sub(r"^(?:-\w+\s+)+", "", m[1]) if shell else m[1]
        for string in [*STRING_RE.finditer(words), None]:
            between = words[at:string.start() if string else len(words)]
            if shell:
                line += re.split(r"\s*(?:[;|&)]|\d?>)", between)[0]
            else:
                # Between two strings a comma prints a blank, a plus nothing, and each other word a value.
                between = re.sub(r"[^,+]*[\w$][^,+]*", HOLE, re.sub(r"[)\]};\s]+$", "", between) if string is None else between)
                line += re.sub(r"\s*\+\s*", "", re.sub(r"\s*,\s*", " ", between))
            line += plain(string[0][1:-1]) if string else ""
            at = string.end() if string else at
            if shell and re.search(r"[;|&)]|\d?>", between):
                break
        shown.append(line.rstrip() if shell else line)
    return forms([*texts, *shown]), forms(shown)


@functools.lru_cache(maxsize=512)
def _texts_of(source, language):
    """(each line that the code can print, the words of its fixed texts, True when it prints a line that is only a value, `_shown_names`)."""
    tree = _tree(source, language)
    texts, shown = _other_texts(source, language) if tree is None else _python_texts(tree)
    lines = dict.fromkeys(line for text in texts for line in text.splitlines())
    only = any(HOLE in line and not re.search(r"\w", line) for text in shown for line in text.splitlines())
    return list(lines), frozenset(word for line in lines for word in re.findall(r"\w+", line)), only, _shown_names(source, language, tree)


def _anchored(form):
    """The pattern names the start or the end of a line."""
    return re.search(r"[\^$]", re.sub(r"\\.|\[\^?\]?[^\]]*\]", "", form.pattern, flags=re.DOTALL)) is not None


def _printed(search, source, language):
    """Code can print a line that matches the pattern. The rest of a source that nobody can take apart counts too, but no line of code starts or
    ends as the printed one, so an anchor is tested on the printed texts only."""
    lines, words, _only, _names = _texts_of(source, language)
    if any(_says(search, line, words) for line in lines):
        return True
    return _tree(source, language) is None and not _anchored(search.form) and search.form.search(_unnamed(source, language)) is not None


def _says(search, line, words):
    """One printed line matches the pattern. A line with a hole needs a word of the pattern in its fixed text, or else any text would do."""
    if HOLE not in line:
        return search.form.search(line) is not None
    small = search.form.flags & re.IGNORECASE
    fixed = re.findall(rf"{HOLE}?\w+{HOLE}?", line.lower() if small else line)

    def shown(word):
        return any(word in part.strip(HOLE) or (len(part.strip(HOLE)) > 2 and ((part.endswith(HOLE) and word.startswith(part.strip(HOLE)))
                   or (part.startswith(HOLE) and word.endswith(part.strip(HOLE))))) for part in fixed)

    def possible(pieces):
        wanted = re.findall(r"\w*[^\W\d_]\w*", (" ".join(pieces)).lower() if small else " ".join(pieces))
        if not wanted:
            return any(re.search(r"[^\W\d_]", part) for part in fixed)
        return any(map(shown, wanted)) or (line.strip(f"{HOLE} ") != "" and set(wanted) <= ({word.lower() for word in words} if small else words))
    return any(map(possible, search.pieces)) and _fits(search.form, line)


def _fits(form, line):
    """A pattern matches a line whose holes can each hold any text. It follows the parsed pattern with the set of the places that it can have reached."""
    try:
        from re import _parser as parser
    except ImportError:
        import sre_parse as parser
    size, small = len(line), form.flags & re.IGNORECASE

    def onward(places):
        """The places with those behind each hole, because a value can be empty or end here."""
        found = set(places)
        for k in sorted(places):
            while k < size and line[k] == HOLE:
                k += 1
                found.add(k)
        return found

    def one(op, value, c):
        """One sign of the pattern accepts a character."""
        if op == "ANY":
            return True
        if op in ("LITERAL", "NOT_LITERAL"):
            return (chr(value) == c or bool(small and chr(value).lower() == c.lower())) is (op == "LITERAL")
        hit, inverse = False, False
        for kind, item in value:
            name = str(kind)
            if name == "NEGATE":
                inverse = True
            elif name == "LITERAL":
                hit = hit or one(name, item, c)
            elif name == "RANGE":
                hit = hit or any(item[0] <= ord(sign) <= item[1] for sign in ((c.lower(), c.upper()) if small else (c,)) if len(sign) == 1)
            elif name == "CATEGORY":
                word = str(item).split("_")
                hit = hit or KINDS.get(word[-1], str.isspace)(c) is ("NOT" not in word)
        return hit is not inverse

    def near(k):
        return HOLE in line[max(k - 1, 0):k + 1]

    def word(k):
        return 0 <= k < size and KINDS["WORD"](line[k])

    def run(signs, places):
        for kind, value in signs:
            op, places = str(kind), onward(places)
            if op in ("LITERAL", "NOT_LITERAL", "ANY", "IN"):
                places = {k if line[k] == HOLE else k + 1 for k in places if k < size and (line[k] == HOLE or one(op, value, line[k]))}
            elif op == "AT":
                at = str(value)
                places = (places & onward({0}) if "BEGINNING" in at else {k for k in places if k == size} if "END" in at else
                          {k for k in places if near(k) or (word(k - 1) != word(k)) is ("NON" not in at)})
            elif op in ("SUBPATTERN", "ATOMIC_GROUP"):
                places = run(value[-1] if op == "SUBPATTERN" else value, places)
            elif op == "BRANCH":
                places = set().union(*(run(way, places) for way in value[1]))
            elif op in ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT"):
                least, most, inner = value
                for _k in range(min(least, size + 2)):
                    places = run(inner, places)
                fresh, count = places, least
                while fresh and count < most:
                    fresh, count = run(inner, fresh) - places, count + 1
                    places = places | fresh
            elif op in ("ASSERT", "ASSERT_NOT"):
                way, inner = value
                places = {k for k in places if near(k) or bool(k and run(inner, {k - 1}) if way < 0 else run(inner, {k})) is (op == "ASSERT")}
            else:
                places = set(range(size + 1))  # such as a reference to a group, which nobody can follow here
            if not places:
                break
        return places
    return bool(run(parser.parse(form.pattern, form.flags & ~re.UNICODE), set(range(size + 1))))


# ---- the programs of a command

def _imports(tree):
    """The dotted name of each module that Python code may import."""
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [one.name for one in node.names]
        elif isinstance(node, ast.ImportFrom):
            found += [name for name in (node.module, *(f"{node.module or ''}.{one.name}".strip(".") for one in node.names)) if name]
    return found


def _modules_of(name, text, folders):
    """The path of each file that an import in this code can mean."""
    folder, tree = posixpath.dirname(name), _tree(text, _language(name, text))
    if tree is None:
        rows = re.findall(r"^\s*(?:from\s+([.\w]+)\s+import\s+([\w ,]+)|import\s+([\w., ]+))|(?:require\(|from\s+|import\s+)['\"](\.[^'\"]+)['\"]", text, re.MULTILINE)
        beside = [path for *_python, path in rows if path]
        names = [one for base, members, plain, _path in rows for one in ([base, *(f"{base}.{word.strip()}" for word in members.split(","))] if base else re.split(r"[\s,]+", plain))]
    else:
        beside, names = [], _imports(tree)
    above = list(dict.fromkeys((*folders, folder, posixpath.dirname(folder), "", "src")))
    found = [(f"{base.strip('.').replace('.', '/')}{end}", above) for base in names if base.strip(".") for end in (".py", "/__init__.py")]
    found += [(f"{path}{end}", [folder, posixpath.dirname(folder), "", "src"]) for path in beside for end in ("", ".js", ".ts", ".mjs")]
    return [posixpath.normpath(posixpath.join(top, path)) for path, tops in found for top in tops]


def sources(places, key, up, task, behind=False, code=None, folders=()):
    """[(a path, its text)] of a program and of the modules of the repository that it imports. `code` is the text of a program without a file,
    and `folders` are those that its command adds for the search of a module. `behind` gives the texts behind the changes of the task."""
    seen, ahead = {}, [key]
    if code is not None:
        seen, ahead = {key: code}, _modules_of(key, code, folders)
    while ahead and len(seen) < 60:
        name = ahead.pop()
        if name in seen or not (places.root / name).is_file():
            continue
        seen[name] = (places.behind if behind else places.today)(name, up, task)
        ahead += _modules_of(name, seen[name], folders)
    return list(seen.items())


def _outside(word, up):
    """A path names a program that no repository of the plan holds, so nobody can read it."""
    import scaffold_plan as sp
    text = sp._in_folder("", word).replace("\\", "/")
    return re.match(r"\{plugin_root\}/|(?:\S*/)?node_modules/\.bin/", text) is not None or re.match(r"~|/|[A-Za-z]:/", sp._file_key(text, up)) is not None


def _programs(command, check, up, places):
    """The path of each program of the repository that a command starts."""
    import scaffold_plan as sp
    from plan_derive_rules import _starts
    if not places.root:
        return []
    folder = next((_plain(row["folder"], up) for row in (check, up["task"]) if sp._is_text(row.get("folder"))), "")
    keys = dict.fromkeys(key for key, _start in _starts("", command, sp._is_powershell(check, up["task"]), folder, places.root, up))
    return [key for key in keys if not _outside(key, up)]


def _code_of(search, places, up, task, key, code=None, folders=()):
    """[(a text, its language)] of a program with its modules: the files, and what the tasks up to this one put into them."""
    held = sources(places, key, up, task, search.wanted == "present", code, folders)
    names = dict.fromkeys([key, *(name for name, _text in held), *(_modules_of(key, code, folders) if code is not None else ())])
    written = [name for name in names if any(act.key == name and act.kind != "remove" for act in up["site"].acts)]
    files = dict(held)
    return written, [(text, _language(name, text)) for name, text in held] + [
        (made, _language(name, files.get(name) or made)) for _where, other_up, other in [*places.until(task), (None, up, task)]
        for name in written for place in places.given(other_up, other, [name]) if place.change for made in ["\n".join(place.lines)]]


def _prints(search, places, up, task, key, code=None, folders=()):
    """The source of a program, or what a task up to this one puts into it, prints the searched text."""
    import scaffold_plan as sp
    from plan_producer_rules import _holds
    written, texts = _code_of(search, places, up, task, key, code, folders)
    if any(_printed(search, text, language) for text, language in texts):
        return True
    for _where, other_up, other in [*places.until(task), (None, up, task)] if written else ():
        if any(_holds(place, search) for place in places.given(other_up, other, written) if not place.change and place.kind != "symbol"):
            return True
        for change in sp._rows(other, "changes"):  # a case says what the new code prints
            if any(sp._file_key(_plain(out["path"], other_up), other_up) in written for out in sp._home_outputs(change, other, other_up)) and any(
                    search.form.search(said) or _printed(search, said, "text") for case in sp._rows(change, "cases") for said in [_plain(str(case.get("result")), other_up)]):
                return True
    return False


@functools.lru_cache(maxsize=16)
def _printer_words(name):
    """The words of the texts of a module of `PRINTERS`, in lower case."""
    spec = importlib.util.find_spec(name)
    path = Path(spec.origin) if spec and spec.origin and spec.origin.endswith(".py") else None
    files = sorted(path.parent.glob("*.py")) if path and path.name == "__init__.py" else [path] if path and path.is_file() else []
    return frozenset(word.lower() for file in files for word in _texts_of(file.read_text(encoding="utf-8", errors="replace"), "python")[1])


def _unfollowed(search, places, up, task, key, code=None, folders=()):
    """Nobody can follow the output of a program, and each word of the pattern stands in a text of its code, so a typed writer passes with a note."""
    texts = _code_of(search, places, up, task, key, code, folders)[1]
    trees = [tree for text, language in texts if (tree := _tree(text, language))]
    printers = PRINTERS & {name.partition(".")[0] for tree in trees for name in _imports(tree)}
    found = [_texts_of(text, language) for text, language in texts]
    values, names = printers or any(row[2] for row in found), {name for row in found for name in row[3]}
    if not values and not names:
        return False
    words = {word for row in found for word in row[1]}
    small = search.form.flags & re.IGNORECASE or printers
    if printers:
        words |= {word for name in printers for word in _printer_words(name)} | set(re.findall(r"\w+", posixpath.basename(key)))
    if "unittest" in printers:  # it prints the name of each test
        words |= {node.name for tree in trees for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name.lower().startswith("test")}
    words, names = ({word.lower() for word in row} if small else row for row in (words, names))
    wanted = [set(re.findall(r"\w*[^\W\d_]\w*", (" ".join(pieces)).lower() if small else " ".join(pieces))) for pieces in search.pieces]
    return any(own <= words | names and (values or own & names) for own in wanted)


def _started(words):
    """(`-c`, `-m` or "" for a file; the word behind it, or the file) of a command that starts Python."""
    from scaffold_plan import PYTHON_VALUES
    k = 1
    while k < len(words) and words[k].startswith("-") and words[k] not in ("-", "-c", "-m"):
        k += 2 if PYTHON_VALUES.fullmatch(words[k]) else 1
    option = words[k] if words[k:k + 1] in (["-c"], ["-m"]) else ""
    return option, "".join(words[k + bool(option):k + bool(option) + 1])


def _inline(search):
    """(the name of the interpreter, the code, the folders of its modules) for each Python code on the command line."""
    import scaffold_plan as sp
    for part in search.tools or []:
        words = sp._launched(list(part.bare))
        if not PYTHON_RE.fullmatch(os.path.basename(words[0])):
            continue
        option, code = _started(words)
        texts = [str(code)] if option == "-c" else [str(target) for sign, target in part.redirects if sign.startswith("<<")] if code in ("", "-") and not option else []
        paths = [path for word in part.words if str(word).startswith("PYTHONPATH=") for path in re.split(r"[:;]", str(word).partition("=")[2])]
        for text in texts:
            more = [*paths, "", *re.findall(r"sys\.path\.(?:insert\(\s*0\s*,|append\()\s*['\"]([^'\"]+)", text)]
            yield os.path.basename(words[0]), text, [posixpath.normpath(sp._in_folder(part.folder, path)) for path in more]


def _tool_producer(search, places, up, task, check):
    """`tool: <program>` when a program of the command prints the text, or None."""
    import scaffold_plan as sp
    command = _spread(check["command"], up)
    own = _programs(command, check, up, places)
    if hit := next((key for key in own if _prints(search, places, up, task, key)), None):
        return f"tool: {hit}", None
    for program, code, folders in _inline(search):
        if _prints(search, places, up, task, INLINE, code, folders) if places.root else _printed(search, code, "python"):
            return f"tool: {program}", None
    names = []
    for part in search.tools or []:
        words = sp._launched(list(part.bare))
        program = os.path.basename(words[0])
        option, script = _started(words) if PYTHON_RE.fullmatch(program) else (None, "")
        typed = next((str(word) for word in part.words if os.path.basename(word) == words[0] and "/" in word), str(words[0]))
        if words[0] in ("echo", "printf"):
            text = " ".join(map(str, words[1:]))
            if _printed(search, f"echo {text}", "text") or _printed(search, f'"{text}"', "text"):
                return f"tool: {program}", None
        elif option == "-m":
            names.append(script)
        elif option is not None or words[0] in sp.SYNTAX_ONLY:
            script = str(script) if option is not None else next((str(word) for word in words[1:] if not word.startswith("-")), "")
            if option != "-c" and script and _outside(script, up):
                names.append(posixpath.basename(script.replace("\\", "/")))
            elif option is None and not sp._is_path_word(script):
                names.append(words[0])
        elif _outside(typed, up) or "/" not in typed:
            names.append(posixpath.basename(typed))  # a relative path is a program of the repository, and nobody can read a missing one
    names = [name for name in names if not any(name.replace(".", "/") in key or key.endswith(posixpath.normpath(name)) for key in own) and not re.search(r"[/\\]", name)]
    return (f"tool: {names[-1]}", None) if names and not own else None


INLINE = "<code>.py"  # the name of code on the command line, which no file has


def _tool_fault(name, search, places, up, task, check, doubts):
    """Why a typed program does not print the text, or None. `doubts` gets a note on a program whose output nobody can follow."""
    import scaffold_plan as sp
    key = sp._file_key(name, up)
    if _outside(name, up):
        return None
    runs = [check] if search.tools or not search.files else [run for step in sp._rows(task, "steps") for run in sp._rows(step, "runs") if sp._is_text(run.get("command"))]
    started = [program for run in runs for program in _programs(_spread(run["command"], up), run, up, places)]
    there = (places.root / key).is_file() or any(act.key == key and act.kind != "remove" for act in up["site"].acts)
    interprets = PYTHON_RE.fullmatch(name) is not None
    codes = [(INLINE, code, folders) for _program, code, folders in _inline(search)] if interprets else []
    if there:
        codes = [(key, None, ())]
    elif "/" not in name and not codes:  # the short name of a program that the command starts, or its interpreter
        codes = [(program, None, ()) for program in started if interprets or name in sp.SYNTAX_ONLY or name in (posixpath.basename(program), posixpath.splitext(posixpath.basename(program))[0])]
    if not codes:
        return "which names no program of today and no output of the plan" if "/" in name else None
    if search.form is None or any(_prints(search, places, up, task, *code) for code in codes):
        return None
    if any((code[0] == INLINE or code[0] in started) and _unfollowed(search, places, up, task, *code) for code in codes):
        doubts.append(f"says that {name} prints {sp._quoted(search.shown)}, and the build cannot follow the output of this program. Run it once, and compare what it prints")
        return None
    return "whose source does not hold it"
