#!/usr/bin/env python3
"""What a file defines, which definitions a text takes away with it, and to which definition a use of a name belongs.

* `names_of(text, file)`: the `Names` of a file or of a piece of it. `tops` and `members` give the lines of each definition, `Table.load` for a
  method or an attribute of a class, and `bound` holds the names that stand for something else inside: a local variable, a parameter, a field of a class.
* `taken(text, file, old)`: the definitions of a file that go with the text `old`, as `tops` and `members` spell them.
* `taken_out(text, file, old, new="", every=False)`: the text of a file behind a change of `old` into `new`.
* `old_or_new(old, new, joint)`: the pattern that finds the new path of a moved file, and in its first group the old one.
* `meaning(index, use, name, owner, homes, definers)`: whether a file uses the definition of `homes`, another one, or nobody can tell.

What a definition is. In Python, by its syntax tree: a function, a class, a method in its class, or an assignment at the level of the module or
of a class. There a field with a type and without a value counts too. What a method sets on `self` does not.
In another language: a name behind a word such as `function`, `const` or `struct`, or a function of a shell. A key of YAML, of JSON or of an
object is none, and neither are a parameter, a keyword argument and a local variable. In a document the word needs a sign of code behind the
name. A Python file with a wrong syntax is read by its lines.

What nobody can see here: a method of JavaScript, and an object whose class no import of the file names.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import ast
import posixpath
import re
import textwrap
from collections import namedtuple

from plan_part_rules import MODIFIERS, words_form
from plan_program_texts import _language, _tree

Names = namedtuple("Names", "tops members bound tree")

DATA = {".yml", ".yaml", ".json", ".jsonl", ".toml", ".ini", ".cfg", ".csv", ".tsv", ".xml", ".html", ".htm", ".css", ".lock"}
DOCUMENTS = {".md", ".markdown", ".mdx", ".txt", ".rst"}
FUNCTION = r"(?:function\*?|fn|func|class|type|struct|enum|interface|trait|def)"
CODE_RE = re.compile(rf"(\s*){MODIFIERS}*(?:({FUNCTION})|(const|let|var))\s+(?:mut\s+)?(?:\([^()]*\)\s*)?([A-Za-z_$][\w$]*)(\s*[(:{{=<])?")
SHELL_RE = re.compile(r"\s*(?:function\s+([\w.:-]+)|([\w.:-]+)\s*\(\s*\)\s*(?:[{(]|$))")
SHELL_SETS_RE = re.compile(r"\s*(?:(?:local|export|declare|readonly|typeset)\s+(?:-\w+\s+)*)?([A-Za-z_]\w*)=")
POWERSHELL_RE = re.compile(r"\s*(?:function|filter|class|enum)\s+(?:\w+:)?([\w-]+)", re.IGNORECASE)
PYTHON_DEF_RE = re.compile(r"\s*(?:async\s+)?(?:def|class)\s+([^\W\d]\w*)")
PYTHON_SETS_RE = re.compile(r"([^\W\d]\w*)\s*(?::[^=]+)?=(?!=)")
SYMBOL_RE = re.compile(r"(?!\d)[\w$]+(?:(?:\.|::)(?!\d)[\w$]+)*")
ENDS_IN_FILE_RE = re.compile(r"\.(?:py|sh|bash|ps1|[cm]?[jt]sx?|sql|md|txt|rst|csv|tsv|jsonl?|ya?ml|toml|ini|cfg|xml|html?|css)$")


# ---- what a text defines

def _targets(node):
    """The names that the target of an assignment sets."""
    if isinstance(node, (ast.Tuple, ast.List)):
        return [name for own in node.elts for name in _targets(own)]
    return _targets(node.value) if isinstance(node, ast.Starred) else [node.id] if isinstance(node, ast.Name) else []


def _walk(body, owner, names):
    """Add the definitions of a module or of a class. The body of a function has none."""
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            (names.members if owner else names.tops).setdefault(owner + node.name, []).append(node.lineno)
            if isinstance(node, ast.ClassDef):
                _walk(node.body, f"{owner}{node.name}.", names)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            if owner or node.value is not None:
                for name in (name for own in (node.targets if isinstance(node, ast.Assign) else [node.target]) for name in _targets(own)):
                    (names.members if owner else names.tops).setdefault(owner + name, []).append(node.lineno)
        else:
            for part in ("body", "orelse", "finalbody", "handlers", "cases"):
                inner = getattr(node, part, None)
                _walk(inner if isinstance(inner, list) else [], owner, names)


def _bound(tree):
    """Each name that the code sets, takes as a parameter or defines, at any depth."""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            found.add(node.id)
        elif isinstance(node, ast.arg):
            found.add(node.arg)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.ExceptHandler)) and node.name:
            found.add(node.name)
    return found


def names_of(text, file):
    """The `Names` of a text that stands in this file."""
    language, ending = _language(file, text), posixpath.splitext(file)[1].lower()
    tree = _tree(text, language) if language == "python" else None
    names = Names({}, {}, set(), tree)
    if tree is not None:
        _walk(tree.body, "", names)
        names.bound.update(_bound(tree))
        return names
    if ending in DATA:
        return names
    for k, line in enumerate(text.split("\n"), 1):
        name = None
        if language == "python":
            name = next((form[1] for form in (PYTHON_DEF_RE.match(line), PYTHON_SETS_RE.match(line)) if form), None)
        elif language == "shell":
            form, sets = SHELL_RE.match(line), SHELL_SETS_RE.match(line)
            name = form[1] or form[2] if form else None
            names.bound.update([sets[1]] if sets else [])
        elif language == "powershell":
            name = form[1] if (form := POWERSHELL_RE.match(line)) else None
        elif form := CODE_RE.match(line):
            if form[3] and form[1]:
                names.bound.add(form[4])  # a variable inside of a function
            elif form[5] or ending not in DOCUMENTS:
                name = form[4]
        if name:
            names.tops.setdefault(name, []).append(k)
    return names


def carriers(names, name):
    """The names with which an import brings a definition of this name: the name itself, and each class with such a member. Empty when the file
    defines no such name."""
    return {own for own in names.tops if own == name} | {own.partition(".")[0] for own in names.members if own.endswith(f".{name}")}


def symbol_in(old):
    """The name that an old text consists of, such as `Table.load` for `Table::load()`, or None."""
    bare = re.sub(r"\([^()]*\)$", "", old.strip().strip("`").strip())
    return bare.replace("::", ".") if SYMBOL_RE.fullmatch(bare) and not ENDS_IN_FILE_RE.search(bare) else None


def taken(text, file, old):
    """The definitions of a file that a change takes when it takes the text `old` out. A bare name stands for its definition, the outer one first."""
    names, symbol = names_of(text, file), symbol_in(old)
    if symbol:
        stem, _dot, rest = symbol.partition(".")
        symbol = rest if rest and stem == posixpath.splitext(posixpath.basename(file))[0] and stem not in names.tops else symbol
        if not text or symbol in names.tops or symbol in names.members:
            return {symbol}
        last = symbol.rpartition(".")[2]
        if "." in symbol:  # only the syntax tree of Python shows the methods of a type
            return {symbol} if names.tree is None and re.search(rf"(?<![\w$]){re.escape(last)}(?![\w$])", text) else set()
        return {own for own in names.members if own.endswith(f".{symbol}")}
    typed = old.strip("\n").rstrip()
    bare = typed.strip().strip("`").strip()
    if not bare:
        return set()
    begin, end = text.find(typed), len(typed)
    if begin < 0:
        form = re.search(words_form(bare), text)
        begin, end = (form.start(), form.end() - form.start()) if form else (-1, 0)
    if begin < 0:  # the text of today does not hold it, so an earlier task writes it
        own = names_of(textwrap.dedent(old.strip("\n")).strip("`"), file)
        return {*own.tops, *own.members}
    first, last = text.count("\n", 0, begin) + 1, text.count("\n", 0, begin + end) + 1
    return {own for held in (names.tops, names.members) for own, lines in held.items() if all(first <= line <= last for line in lines)}


def taken_out(text, file, old, new="", every=False):
    """A text of a file with `new` in place of its first `old`, or of `every` one. It finds `old` as the plan finds a part, with each run of blanks and
    line ends as one. A heading that goes takes its section with it."""
    from markdown_parser import fenced_lines
    from plan_change_rules import HEADING_FILES, _headings
    from plan_part_rules import _search, _spellings
    from scaffold_plan import _flat
    lines, (name, ending) = text.split("\n"), posixpath.splitext(posixpath.basename(file))
    for words, quoted in _spellings(old, True):
        if ending.lower() in HEADING_FILES and "\n" not in words and (words.startswith("#") or not (new or quoted)):
            first, last = next(iter(_search(lines, words, quoted, True, name)), (0, 0))
            title = next((title for line, _level, title in _headings(lines, fenced_lines(lines)) if line + 1 == first), None)
            if title is not None and _flat(title).lower().startswith(_flat(words.lstrip("# ")).lower()):
                return "\n".join([*lines[:first - 1], *([new, *lines[first:]] if new else lines[last:])])
            if words.startswith("#"):
                continue
        if re.search(words_form(words), text):
            return re.sub(words_form(words), lambda _hit: new, text, count=0 if every else 1)
    return text


def old_or_new(old, new, joint):
    """The pattern of the new path of a moved file. Its first group holds the old path instead, with as many of its folders as tell it from the new one,
    because the new path can be the end of the old one. `joint` is the pattern between two folders."""
    before, behind = old.split("/"), new.split("/")
    same = next((k for k, (one, other) in enumerate(zip(reversed(before), reversed(behind), strict=False)) if one != other), min(len(before), len(behind)))
    forms = [joint.join(map(re.escape, parts)) for parts in (before[-same - 1:], behind)]
    return rf"(?<![\w.-])(?:({forms[0]})|{forms[1]})(?![\w-]|\.\w)"


# ---- to which definition a use belongs

class _Imports:
    """What Python code takes from other modules. `names` holds (the module, the name), and `behind` maps (the module, the name) of `module.name`
    to the lines with it."""

    def __init__(self, tree):
        self.names, self.behind, modules, dotted = [], {}, {}, []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update({one.asname or one.name: one.name for one in node.names})
            elif isinstance(node, ast.ImportFrom):
                base = "." * node.level + (node.module or "")
                self.names += [(base, one.name) for one in node.names]
                modules.update({one.asname or one.name: f"{base}.{one.name}" for one in node.names})
            elif isinstance(node, ast.Attribute) and isinstance(node.value, (ast.Name, ast.Attribute)):
                dotted.append(node)
        for node in dotted:
            if module := modules.get(ast.unparse(node.value)):
                self.behind.setdefault((module, node.attr), []).append(node.end_lineno)

    def modules(self, name):
        """The modules from which the code takes a name."""
        return [module for module, own in self.names if own in (name, "*")] + [module for module, own in self.behind if own == name]


def _leads_to(index, module, file, paths):
    """The code can import one of these paths by the name of a module."""
    folder, plain = posixpath.dirname(file), module.strip(".").replace(".", "/")
    files = [own for own in index.reach._imported(module, folder) if own] if plain else [f"{folder}/__init__.py".lstrip("/")]
    if any(own in paths for own in files):
        return True
    bare = [f"/{path}".removesuffix(".py").removesuffix("/__init__") for path in paths if path.endswith(".py")]
    return not files and "/" in plain and any(path.endswith(f"/{plain}") for path in bare)


def _own_lines(tree, name):
    """A line for each definition of the name in a class, and for each use through `self` or `cls` inside of that class."""
    found = []
    for top in ast.walk(tree):
        if isinstance(top, ast.ClassDef):
            held = Names({}, {}, set(), None)
            _walk(top.body, ".", held)
            ahead = list(top.body) if f".{name}" in held.members else []
            found += held.members.get(f".{name}", [])
            while ahead:
                node = ahead.pop()
                if isinstance(node, ast.Attribute) and node.attr == name and isinstance(node.value, ast.Name) and node.value.id in ("self", "cls"):
                    found.append(node.end_lineno)
                ahead += [own for own in ast.iter_child_nodes(node) if not isinstance(own, ast.ClassDef)] if not isinstance(node, ast.ClassDef) else []
    return found


def meaning(index, use, name, owner, homes, definers):
    """("home", "other" or "", the lines that surely use another definition). `use` is (the file, its text, its `Names`), `owner` the class of
    a method, and `definers` maps each other file that defines the name to the names that an import brings it with, as `carriers` gives them.

    An import decides first. Then an own function of the file decides about a function, unless the code also takes the name from a module that nobody
    can follow. About a method it decides nothing, because the file can hold an object of the other class. The last answer is a name that the file sets
    itself while it never names a file of `homes`. Without an answer the first text is empty.
    """
    file, text, names = use
    others, known = [path for path in definers if path != file], sys.stdlib_module_names
    stems = [posixpath.splitext(posixpath.basename(home))[0] for home in homes]
    rows, lines = text.split("\n"), []

    def free():
        return {line for line in lines if len(re.findall(rf"(?<![\w$]){re.escape(name)}(?![\w$])", rows[line - 1])) == lines.count(line)}

    if names.tree is not None:
        taken_in = _Imports(names.tree)
        away = [key for key in taken_in.behind if key[1] == name and not _leads_to(index, key[0], file, homes)
                and (key[0].partition(".")[0] in known or _leads_to(index, key[0], file, others))]
        lines += [*(line for key in away for line in taken_in.behind[key]), *_own_lines(names.tree, name), *(names.tops.get(name, []) if owner else [])]
        modules = [module for module in taken_in.modules(owner or name) if (module, owner or name) not in away]
        if any(_leads_to(index, module, file, homes) for module in modules):
            return "home", free()
        if (not owner and not modules and name in names.tops) or (not owner and any(module.partition(".")[0] in known for module in modules)) or any(
                _leads_to(index, module, file, [path]) for path in others for own in definers[path] for module in taken_in.modules(own)):
            return "other", free()
        if modules:
            return "", free()
    else:
        from plan_program_texts import _modules_of
        language = _language(file, text)
        beside, lines = _modules_of(file, text, ()) if language == "script" else [], names.tops.get(name, []) if owner else []
        if any(home in beside for home in homes):
            return "home", free()
        own = [line for line in names.tops.get(name, []) if language != "python" or not rows[line - 1][:1].isspace()]  # an indented one can be a method
        if (own and not owner) or any(path in beside for path in others):
            return "other", free()
    if name in names.bound and not owner and not any(re.search(rf"(?<!\w){re.escape(stem)}(?!\w)", text) for stem in stems):
        return "other", free()
    return "", free()
