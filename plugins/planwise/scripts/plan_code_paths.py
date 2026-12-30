#!/usr/bin/env python3
"""What Python code does with a path: the folders that it lists, and the texts that its tests search in a file.

`_Code(index, name, tree, behind=None)` reads the syntax tree of the file `name`. `behind` is the `_Code` of the same file as it stands on the
disk, for code that a plan adds to it. `index` answers three calls: `index.reach._imported(module, folder)` gives the files of an import,
`index.module(name)` the `_Code` of another file or None, and `index.spots(name, value)` the paths that a value can mean.

* `value(node, chain)`: the paths that an expression can mean
* `lists(path, folder)`: the first call that lists a path
* `searches(path)`: the texts that an assertion wants in a file
* `cut`: the places (`file:line`) of the paths with more than `MOST_PATHS` combinations. Such a path is unknown

`_glob_form(pattern)` gives the regular expression of a path pattern. No code runs.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import ast
import functools
import itertools
import posixpath
import re


def _covers(keys, name):
    return any(name == key or name.startswith(f"{key}/") for key in keys)


UNKNOWN = frozenset([None])
MOST_PATHS = 64
SAME_PATH = {"resolve", "absolute", "as_posix", "expanduser", "abspath", "realpath", "normpath", "fspath", "str", "Path", "PurePath", "PurePosixPath", "joinpath", "join"}


class _Code:
    """The folders that Python code lists, and the literals that its tests search in a file.

    A value is a set of (`path`, `file` or `text`, whether it starts at the file of the code, the path), and None in it stands for one that nobody knows.
    """

    def __init__(self, index, name, tree, behind=None):
        self.index, self.name, self.behind = index, name, behind
        self.held, self.imports, self.functions, self.calls, self.asserts = {}, {}, {}, [], []
        self.tree, self.called, self.known, self.cut = tree, {}, {}, set()  # {the name of a function: its calls}, and what `_once` keeps
        self._visit(tree, (tree,))

    def _bind(self, target, value, chain):
        if isinstance(target, (ast.Tuple, ast.List)):
            values = value.elts if isinstance(value, (ast.Tuple, ast.List)) and len(value.elts) == len(target.elts) else [None] * len(target.elts)
            for own, one in zip(target.elts, values, strict=True):
                self._bind(own, one, chain)
        elif isinstance(target, ast.Name):
            self.held.setdefault((chain[-1], target.id), []).append((value, chain))
        elif isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id in ("self", "cls"):
            around = next((scope for scope in reversed(chain) if isinstance(scope, ast.ClassDef)), None)
            self.held.setdefault((around, target.attr), []).append((value, chain))

    def _visit(self, node, chain):
        for child in ast.iter_child_nodes(node):
            inner = chain
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.functions.setdefault(child.name, (child, chain))
                inner = (*chain, child)
            elif isinstance(child, ast.ClassDef):
                inner = (*chain, child)
            elif isinstance(child, ast.Assign):
                for target in child.targets:
                    self._bind(target, child.value, chain)
            elif isinstance(child, (ast.AnnAssign, ast.NamedExpr)) and child.value is not None:
                self._bind(child.target, child.value, chain)
            elif isinstance(child, ast.AugAssign):
                self._bind(child.target, None, chain)
            elif isinstance(child, (ast.For, ast.AsyncFor, ast.comprehension)):
                for one in child.iter.elts if isinstance(child.iter, (ast.Tuple, ast.List, ast.Set)) else [None]:
                    self._bind(child.target, one, chain)
            elif isinstance(child, ast.withitem) and child.optional_vars is not None:
                self._bind(child.optional_vars, child.context_expr, chain)
            elif isinstance(child, ast.Import):
                self.imports.update({(one.asname or one.name): (one.name, None) for one in child.names})
            elif isinstance(child, ast.ImportFrom):
                self.imports.update({(one.asname or one.name): (child.module or "", one.name) for one in child.names})
            elif isinstance(child, ast.Assert):
                self.asserts.append((child.test, chain))
            if isinstance(child, ast.Call):
                self.calls.append((child, chain))
                self.called.setdefault(_called(child), []).append((child, chain))
            self._visit(child, inner)

    # -- values

    def _once(self, read, name, chain, given, depth):
        """The result of a method, kept for each depth. Code that refers to itself asks for one value along many ways.
        A value that is still being read is unknown, such as a name that two files import from each other."""
        key = (read, name, chain, depth, frozenset(given.items()))
        if key not in self.known:
            self.known[key] = UNKNOWN
            self.known[key] = getattr(self, read)(name, chain, given, depth)
        return self.known[key]

    def _name(self, name, chain, given, depth):
        return self._once("_bound_to", name, chain, given, depth)

    def _bound_to(self, name, chain, given, depth):
        for k, scope in reversed(list(enumerate(chain))):
            if isinstance(scope, ast.ClassDef) and k != len(chain) - 1:
                continue
            if (scope, name) in self.held:
                return self._union(self.held[(scope, name)], given, depth)
            if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
                names = [one.arg for one in (*scope.args.posonlyargs, *scope.args.args, *scope.args.kwonlyargs)]
                if name in names:
                    return self._parameter(scope, name, names, given, depth)
        if name in self.imports:
            return self._imported(*self.imports[name], depth)
        return self.behind._name(name, (self.behind.tree,), given, depth) if self.behind else UNKNOWN

    def _union(self, rows, given, depth):
        return frozenset().union(*(self.value(node, chain, given, depth) if node is not None else UNKNOWN for node, chain in rows))

    def _parameter(self, function, name, names, given, depth):
        if (function, name) in given:
            return given[(function, name)]
        if name in self.functions and any("fixture" in ast.unparse(own) for own in self.functions[name][0].decorator_list):
            return self._returned(name, (), {}, depth)
        at = names.index(name) - (names[0] in ("self", "cls"))
        found = []
        for call, chain in self.called.get(function.name, ()):
            node = next((own.value for own in call.keywords if own.arg == name), call.args[at] if 0 <= at < len(call.args) else None)
            found.append((node, chain))
        return self._union(found, given, depth) if found else UNKNOWN

    def _imported(self, module, name, depth):
        for own, path in ((name, module), (None, f"{module}.{name}")):
            for file in self.index.reach._imported(path, posixpath.dirname(self.name)) if path.strip(".") else ():
                code = self.index.module(file) if file and file != self.name else None
                if code and own:
                    found = code._name(own, (code.tree,), {}, depth)
                    self.cut |= code.cut
                    return found
        return UNKNOWN

    def _returned(self, name, _chain, given, depth):
        function, chain = self.functions[name]
        rows = [(node.value, (*chain, function)) for node in ast.walk(function) if isinstance(node, (ast.Return, ast.Yield)) and node.value is not None]
        return self._union(rows, given, depth) if rows else UNKNOWN

    def value(self, node, chain, given=None, depth=0):
        given = given or {}
        if depth > 12:
            return UNKNOWN

        def of(own):
            return self.value(own, chain, given, depth + 1)

        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return frozenset([("path", False, node.value.replace("\\", "/"))])
        if isinstance(node, ast.Name):
            return frozenset([("path", True, self.name)]) if node.id == "__file__" else self._name(node.id, chain, given, depth + 1)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            return self._joined([of(node.left), of(node.right)], node.lineno)
        if isinstance(node, ast.IfExp):
            return of(node.body) | of(node.orelse)
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute) and node.value.attr == "parents" and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, int):
            return _above(of(node.value.value), node.slice.value + 1)
        if isinstance(node, ast.Attribute):
            if node.attr == "parent":
                return _above(of(node.value), 1)
            if isinstance(node.value, ast.Name) and node.value.id in ("self", "cls"):
                around = next((scope for scope in reversed(chain) if isinstance(scope, ast.ClassDef)), None)
                return self._union(self.held[(around, node.attr)], given, depth + 1) if (around, node.attr) in self.held else UNKNOWN
            if isinstance(node.value, ast.Name) and node.value.id in self.imports:
                module, name = self.imports[node.value.id]
                return self._imported(f"{module}.{name}" if name else module, node.attr, depth + 1)
        return self._result(node, chain, given, depth, of) if isinstance(node, ast.Call) else UNKNOWN

    def _result(self, node, chain, given, depth, of):
        """The value of a call."""
        name, function = _called(node), node.func
        method = isinstance(function, ast.Attribute) and not (isinstance(function.value, ast.Name) and function.value.id in ("os", "pathlib", "posixpath")) and ast.unparse(function.value) != "os.path"
        if name in ("read_text", "read_bytes") and method:
            return _turned(of(function.value), "path", "text")
        if name == "open":
            return _turned(of(function.value if method else node.args[0]), "path", "file") if method or node.args else UNKNOWN
        if name == "read" and method:
            return _turned(of(function.value), "file", "text")
        if name == "decode" and method:
            return _turned(of(function.value), "text", "text")
        if name == "replace" and method and [own.value for own in node.args if isinstance(own, ast.Constant)] in (["\r\n", "\n"], [b"\r\n", b"\n"]):
            return _turned(of(function.value), "text", "text")
        if name == "dirname" and node.args:
            return _above(of(node.args[0]), 1)
        if name == "cwd":
            return frozenset([("path", False, ".")])
        if name in SAME_PATH and (method or node.args) and not (name == "join" and method):
            return self._joined([*([of(function.value)] if method else []), *map(of, node.args)], node.lineno)
        if name in self.functions:
            own, _chain = self.functions[name]
            names = [one.arg for one in (*own.args.posonlyargs, *own.args.args, *own.args.kwonlyargs)]
            names = names[1:] if names[:1] in (["self"], ["cls"]) else names
            values = {(own, key): of(arg) for key, arg in zip(names, node.args, strict=False)}
            values.update({(own, one.arg): of(one.value) for one in node.keywords if one.arg in names})
            return self._once("_returned", name, (), values, depth + 1)
        if self.behind and name in self.behind.functions:
            return self.behind._result(node, (self.behind.tree,), {}, depth + 1, of)
        return UNKNOWN

    def _joined(self, values, line):
        rows = list(itertools.islice(itertools.product(*values), MOST_PATHS + 1))
        if len(rows) > MOST_PATHS:
            self.cut.add(f"{self.name}:{line}")
            return UNKNOWN
        found = set()
        for row in rows:
            if None in row or any(kind != "path" for kind, _anchored, _path in row):
                found.add(None)
                continue
            anchored, path = row[0][1:]
            for _kind, own, more in row[1:]:
                anchored, path = (own, more) if own else (anchored, posixpath.join(path, more))
            found.add(("path", anchored, posixpath.normpath(path)))
        return frozenset(found) or UNKNOWN

    # -- what it lists and searches

    def listings(self):
        """(the line, the values of the folder, the pattern below it or None, whether it goes below the folder) for each call that lists one."""
        for call, chain in self.calls:
            name, function = _called(call), call.func
            front = function.value if isinstance(function, ast.Attribute) else None
            module = front is None or (isinstance(front, ast.Name) and front.id in ("os", "glob"))
            first = call.args[0] if call.args else None
            if name in ("iterdir", "listdir", "scandir", "walk") and (first if module else front) is not None:
                yield call.lineno, self.value(first if module else front, chain), None, name == "walk"
            elif name in ("glob", "iglob", "rglob") and first is not None:
                for value in self.value(first, chain) - {None}:
                    if module:
                        yield call.lineno, frozenset([(*value[:2], "." if not value[1] else "")]), value[2], False
                    else:
                        yield call.lineno, self.value(front, chain), ("**/" if name == "rglob" else "") + value[2], False

    def lists(self, path, folder):
        """(the line, whether a pattern matches the path) of the first call that lists a path, or None."""
        for line, values, pattern, deep in self.listings():
            for value in values - {None}:
                for top in self.index.spots(self.name, value):
                    if pattern is None:
                        if folder == top or (deep and _covers([top], folder)):
                            return line, False
                    elif re.fullmatch(_glob_form(posixpath.normpath(posixpath.join(top, pattern))), path):
                        return line, True
        return None

    def searches(self, path):
        """(the literal, the line) of each text that an assertion wants in the file of a path."""
        wanted = [pair for test, chain in self.asserts for pair in ((own, chain) for own in _conditions(test))]
        for call, chain in self.calls:
            if _called(call) == "assertIn" and len(call.args) > 1:
                wanted.append(((call.args[0], call.args[1]), chain))
            elif _called(call) == "assertTrue" and call.args:
                wanted += [(own, chain) for own in _conditions(call.args[0])]
        for (literal, text), chain in wanted:
            if isinstance(literal, ast.Constant) and isinstance(literal.value, (str, bytes)) and literal.value:
                values = self.value(text, chain)
                value = next(iter(values)) if len(values) == 1 else None
                if value and value[0] == "text" and path in self.index.spots(self.name, value):
                    yield literal.value if isinstance(literal.value, str) else literal.value.decode("utf-8", errors="replace"), literal.lineno


def _called(call):
    return call.func.attr if isinstance(call.func, ast.Attribute) else call.func.id if isinstance(call.func, ast.Name) else ""


def _conditions(test):
    """(the literal, the text) of each `in` that an assertion needs to be true."""
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And):
        return [pair for own in test.values for pair in _conditions(own)]
    if isinstance(test, ast.Compare) and len(test.ops) == 1:
        left, right = test.left, test.comparators[0]
        if isinstance(test.ops[0], ast.In):
            return [(left, right)]
        if (isinstance(left, ast.Call) and _called(left) == "count" and isinstance(left.func, ast.Attribute) and left.args and isinstance(right, ast.Constant) and isinstance(right.value, int)
                and right.value + isinstance(test.ops[0], ast.Gt) > 0 and isinstance(test.ops[0], (ast.Eq, ast.Gt, ast.GtE))):
            return [(left.args[0], left.func.value)]
    return []


def _above(values, count):
    return frozenset(value and ("path", value[1], posixpath.normpath(posixpath.join(value[2], *[".."] * count))) for value in values)


def _turned(values, before, after):
    return frozenset((after, *value[1:]) if value and value[0] == before else None for value in values)


@functools.lru_cache(maxsize=4096)
def _glob_form(pattern):
    """The regular expression of a path pattern."""
    out, k = "", 0
    while k < len(pattern):
        if pattern.startswith("**/", k):
            out, k = out + r"(?:.*/)?", k + 3
        elif pattern.startswith("**", k):
            out, k = out + ".*", k + 2
        elif found := re.compile(r"\[[!^]?\]?[^\]/]*\]").match(pattern, k):
            out, k = out + re.sub(r"^\[!", "[^", found[0]).replace("\\", "\\\\"), found.end()
        else:
            out, k = out + {"*": "[^/]*", "?": "[^/]"}.get(pattern[k], re.escape(pattern[k])), k + 1
    try:
        re.compile(out)
    except re.error:
        return re.escape(pattern)
    return out
