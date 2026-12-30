#!/usr/bin/env python3
"""The paid call that a test can reach.

`paid_call(test, *, root=None, reach=None)` gives `path:line` of the first hit of `PAID_COMMANDS` that a test can run, or None. `test` is a path
from `root`, and `reach` a `Reach` that several calls share. In Python this code can run:

* the test file, the code at the level of a module that running code imports, and the `__main__` block of a file that a command starts
* a function, method, class or constant that running code names. `_Names` reads what a name is bound to: a local name, a name of the own file, a
  name behind an import, a method of the own class or its bases, or a text such as `module.name`. A name that can mean two things means both. An
  import alone runs nothing, because each call behind it holds the name again. A module outside the repository runs no function of it
* each function with this name in all loaded files, when nobody can tell what holds the name, as in `made.start()`, or when a text equals the name
* a fixture with the name of a parameter
* a constant that another constant of the file holds, when code names the other one. The import alone only builds the value
* what runs without a name: a fixture with `autouse`, a hook `pytest_*`, a function behind a decorator that nobody knows, a `__getattr__`
* each function of the files that code imports, and of its own file, when this code picks a name at run time, as in `getattr(module, name)`

A text that is Python code with an import counts as code. A file in another language counts as a whole. A comment and a docstring start nothing.

A text that code only shows starts nothing. It stands, also as a part of an f-string or of a sum, as a direct argument of one of these:

* the builtin `print` without `file=`, or with `file=sys.stdout` or `file=sys.stderr`
* `sys.stdout.write`, `sys.stderr.write` and `sys.exit`
* the class that a `raise` statement calls. Its name begins with a capital letter, because another function can run its text
* `help=`, `description=`, `epilog=`, `usage=` and `metavar=` of any call

A list or a tuple whose texts are exactly the patterns of `PAID_COMMANDS` starts nothing either, because no pattern is a command.

The key in `rows.get("a")` and `rows.pop("a")` names nothing, when `rows` is a local name that only one dictionary in the code is assigned to.

A value in the braces of an f-string is code. When the file binds `print` or `sys` to something else in any scope, or takes a star import from
a module that is not of the standard library, their texts count. A text that a variable holds counts too.

What nobody can see here: the targets of `make` and the scripts of `package.json`, a name that a program builds when it runs, a command that
several lines put together, a plugin that the settings of a test runner load, a module that code picks at run time and no text names, and a shown
text that something runs after all: another program that gets the output, or the raised class or the function with `help=` itself.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import ast
import builtins
import functools
import posixpath
import re
import shlex
from collections import deque, namedtuple
from pathlib import Path

from plan_reach import PAID_COMMANDS, PROGRAM_PATTERNS, PYTHON_TESTS, SETUP_RE, Reach

INERT_CALLS = {"Path", "compile", "dict", "format", "frozenset", "join", "list", "set", "split", "tuple"}  # a constant that only these build starts nothing
# A function behind one of these runs only when somebody names it.
INERT_DECORATORS = {"abstractmethod", "asynccontextmanager", "cache", "cached_property", "classmethod", "contextmanager", "dataclass", "deleter", "expectedFailure", "fixture", "getter", "lru_cache",
                    "object", "overload", "patch", "property", "setter", "skip", "skipIf", "skipUnless", "staticmethod", "total_ordering", "wraps"}
# Calls that take a name from a value: the place of the value. The second ones take the name of a module.
PICKS = {"getattr": 1, "attrgetter": 0, "methodcaller": 0}
MODULE_PICKS = {"import_module", "__import__", "importorskip", "resolve_name", "run_module"}
NAMED_MODULES = {*MODULE_PICKS, "delattr", "patch", "setattr"}  # calls whose first text can name a module
ALL_NAMES = {"dir", "eval", "exec", "getmembers", "globals", "locals", "vars"}
CODE_TEXT_RE = re.compile(r"^\s*(?:from\s+[\w.]+\s+)?import\s+[\w*(]", re.MULTILINE)
CLAUDE_RE = re.compile(rf"(?:^|[;&|]|/c)\s*(?:\S*[/\\])?(?={PAID_COMMANDS[0]})")
CALLS = PAID_COMMANDS[PROGRAM_PATTERNS:]

BUILTINS = frozenset(dir(builtins))
# Calls that take an object and the name of one of its attributes as a text.
NAMED_ATTRIBUTES = {"delattr", "getattr", "hasattr", "object", "setattr"}
SHOWN_OPTIONS = {"description", "epilog", "help", "metavar", "usage"}
SCREENS = {"sys.stderr", "sys.stdout"}
SHOWS = {"sys.exit", "sys.stderr.write", "sys.stdout.write"}
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
LITERALS = (ast.Constant, ast.JoinedStr, ast.List, ast.Tuple, ast.Set, ast.Dict, ast.ListComp, ast.SetComp, ast.DictComp)

# What a part of a file does: the names that it holds as `_Names` gives them, the modules that it imports, those of which it takes each name, the texts that may be a
# command, the line of its first paid call, and whether it picks a name (1) or a module (2) at run time.
Facts = namedtuple("Facts", "names modules stars texts line picks")


@functools.lru_cache(maxsize=2048)
def _parsed(text):
    """The syntax tree of Python code, or None. Each text that the code only shows, and each pattern of `PAID_COMMANDS` in their list, has the attribute `shown`."""
    from plan_program_texts import _tree
    tree = _tree.__wrapped__(text, "python")
    if tree is not None:
        _mark_shown(tree)
    return tree


def _is_shown(node):
    return getattr(node, "shown", False)


def _dotted(node):
    """`a.b.c` for a name with its attributes, and None for another expression."""
    names = []
    while isinstance(node, ast.Attribute):
        names.insert(0, node.attr)
        node = node.value
    return ".".join([node.id, *names]) if isinstance(node, ast.Name) else None


def _mark_shown(tree):
    calls, raised, rebound, has_sys = [], set(), set(), False
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            calls.append(node)
        elif isinstance(node, ast.Raise):
            raised.add(id(node.exc))
        elif isinstance(node, ast.Import):
            names = {one.asname or one.name.split(".")[0] for one in node.names if (one.name, one.asname or "sys") != ("sys", "sys")}
            has_sys = has_sys or len(names) < len(node.names)
            rebound |= names
        elif isinstance(node, ast.ImportFrom):
            rebound.update(one.asname or one.name for one in node.names)
            if any(one.name == "*" for one in node.names) and (node.level or node.module.split(".")[0] not in sys.stdlib_module_names):
                rebound.update(("print", "sys"))
        elif isinstance(node, (ast.List, ast.Tuple)) and [getattr(own, "value", None) for own in node.elts] == [*PAID_COMMANDS]:
            for own in node.elts:
                own.shown = True
        elif isinstance(node, ast.Assign):
            for own in node.targets if isinstance(node.value, ast.Dict) else ():
                own.mapping = True
        elif isinstance(node, ast.Name):
            rebound.update(() if isinstance(node.ctx, ast.Load) else (node.id,))
        else:  # a function, a class, a parameter, `except … as` or a pattern of `match`
            rebound.update(name for name in (getattr(node, "name", None), getattr(node, "arg", None), getattr(node, "rest", None)) if name and not isinstance(node, (ast.alias, ast.keyword)))
    is_sys = has_sys and "sys" not in rebound
    for node in calls:
        name = _dotted(node.func)
        files = [own.value for own in node.keywords if own.arg in ("file", None)]
        prints = name == "print" and name not in rebound and all(is_sys and _dotted(own) in SCREENS for own in files)
        raises = id(node) in raised and _last_name(node).lstrip("_")[:1].isupper()
        is_all = prints or raises or (is_sys and name in SHOWS)
        ahead = [*(node.args if is_all else ()), *(own.value for own in node.keywords if own.arg and (is_all or own.arg in SHOWN_OPTIONS))]
        while ahead:
            own = ahead.pop()
            if isinstance(own, ast.BinOp) and isinstance(own.op, ast.Add):
                ahead += (own.left, own.right)
            elif isinstance(own, ast.JoinedStr):
                own.shown = True
                ahead += own.values
            elif isinstance(own, ast.Constant):
                own.shown = True


def paid_call(test, *, root=None, reach=None):
    """`path:line` of the first paid call that a test can run, or None."""
    return _Run(reach or Reach(root or Path.cwd())).of(test)


def _is_paid(text):
    return CLAUDE_RE.search(text) is not None or any(re.search(pattern, text) for pattern in CALLS)


def _last_name(node):
    node = node.func if isinstance(node, ast.Call) else node
    return node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else ""


def _facts(nodes, quiet=False, around=(), alone=False):
    """The `Facts` of these nodes in the classes `around`. With `quiet` they are constants, which start nothing by themselves, and with `alone` they
    are the whole code of a text."""
    names, modules, stars, texts, lines, picks = _Names(nodes, around, alone, quiet).found, {}, {}, {}, [], 0
    walked = [node for top in nodes for node in ast.walk(top)]
    docs = {id(node.value) for node in walked if isinstance(node, ast.Expr)}

    def read(text, line):
        """A text can be a command or code."""
        nonlocal picks
        if _is_paid(text):
            lines.append(line)
        texts[text] = None
        if CODE_TEXT_RE.search(text) and (tree := _parsed(text)):
            inner = _facts(tree.body, alone=True)
            for own, more in ((names, inner.names), (modules, inner.modules), (stars, inner.stars), (texts, inner.texts)):
                own.update(dict.fromkeys(more))
            lines.extend([line] if inner.line else [])
            picks = max(picks, inner.picks)

    for node in walked:
        if isinstance(node, ast.Attribute):
            picks = max(picks, node.attr == "__dict__")
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            from plan_program_texts import _imports
            modules.update(dict.fromkeys(_imports(node)))
            if isinstance(node, ast.ImportFrom):
                stars.update({node.module: None} if node.module and any(one.name == "*" for one in node.names) else {})
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs and not quiet and not _is_shown(node):
            read(node.value, node.lineno)
        elif isinstance(node, ast.JoinedStr) and not quiet and not _is_shown(node):
            whole = "".join(part.value if isinstance(part, ast.Constant) else "x" for part in node.values)
            if CODE_TEXT_RE.search(whole):
                read(whole, node.lineno)
        elif isinstance(node, ast.Call):
            called, first = _last_name(node), node.args[0] if node.args else None
            is_text = isinstance(first, ast.Constant) and isinstance(first.value, str)
            if any(re.fullmatch(pattern, f"{called}(") for pattern in CALLS):
                lines.append(node.lineno)
            if called in NAMED_MODULES and is_text and re.fullmatch(r"\w+(?:\.\w+)*", first.value):
                modules[first.value] = None
            if called in MODULE_PICKS and first is not None and not is_text:
                picks = 2
            at = PICKS.get(called)
            if (at is not None and node.args[at:] and not isinstance(node.args[at], ast.Constant)) or (called in ALL_NAMES and (isinstance(node.func, ast.Name) or called == "getmembers")):
                picks = max(picks, 1)
        words = [own for own in (node.elts if isinstance(node, (ast.List, ast.Tuple)) else node.args if isinstance(node, ast.Call) else ()) if not _is_shown(own)]
        if len(words) > 1 and not quiet and (command := _command_of(words)):
            texts[command] = None
            if _is_paid(command):
                lines.append(node.lineno)
    return Facts(names, modules, stars, texts, min(lines, default=None), int(picks))


def _command_of(nodes):
    """A list of words as one command, or None when nobody knows its program. A value whose name holds `claude` stands for this program."""
    words = [own.value if isinstance(own, ast.Constant) and isinstance(own.value, str) else
             "python" if isinstance(own, ast.Attribute) and own.attr == "executable" else None for own in nodes]
    if words[0] is None and "claude" in ast.unparse(nodes[0]).lower():
        words[0] = "claude"
    return shlex.join([word or "x" for word in words]) if words[0] else None


def _bound(nodes):
    """{a name: what each statement of one scope binds it to}: `("module", its name, the attributes behind it)` for an import, "defined" for a
    function or a class, "mapping" for a dictionary that the code writes out, and "assigned" for the rest."""
    found, ahead, freed = {}, list(nodes), set()
    while ahead:
        node = ahead.pop()
        if isinstance(node, (*FUNCTIONS, ast.ClassDef)):
            found.setdefault(node.name, []).append("defined")
            continue
        if isinstance(node, ast.Lambda):
            continue
        if isinstance(node, COMPREHENSIONS):
            ahead += [own.target for own in ast.walk(node) if isinstance(own, ast.NamedExpr)]
            continue
        if isinstance(node, ast.Import):
            for one in node.names:
                found.setdefault(one.asname or one.name.split(".")[0], []).append(("module", one.name if one.asname else one.name.split(".")[0], ()))
        elif isinstance(node, ast.ImportFrom):
            for one in node.names:
                found.setdefault(one.asname or one.name, []).append(("module", "." * node.level + (node.module or ""), (one.name,)))
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            freed.update(node.names)
        elif isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            found.setdefault(node.id, []).append("mapping" if getattr(node, "mapping", False) else "assigned")
        elif name := getattr(node, "rest" if isinstance(node, ast.MatchMapping) else "name", None) if isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar, ast.MatchMapping)) else None:
            found.setdefault(name, []).append("assigned")
        ahead += ast.iter_child_nodes(node)
    return {name: values for name, values in found.items() if name not in freed}


def _level_of(nodes):
    """`_bound` for the level of a module, where a function can assign another value to a dictionary."""
    return {name: ["assigned" if value == "mapping" else value for value in values] for name, values in _bound(nodes).items()}


def _attributes_of(node):
    """The names that the body of a class gives to its objects. The node keeps them, because each use of an attribute asks for them."""
    if hasattr(node, "attributes"):
        return node.attributes
    given = {own.attr for own in ast.walk(node) if isinstance(own, ast.Attribute) and isinstance(own.ctx, ast.Store) and isinstance(own.value, ast.Name) and own.value.id in ("self", "cls")}
    node.attributes = given | set(_bound(node.body))
    return node.attributes


class _ClassScope(dict):
    """The names of the body of a class, which its methods do not see."""


class _Names:
    """The names that some nodes of a file hold, as the keys of `found`. Most keys end in the attributes behind the name.

    `("own", name, …)` is a name of the file, `("held", name, ())` one that a constant at the level of the file holds, `("free", name, …)` one that a text of code does not bind, `("module", module, …)` one behind an import,
    `("self", classes, …)` one of the own object, `("member", classes, …)` one in the body of a class, `("text", "a.b")` a text, `("fixture", name)`
    a parameter, and `("word", name)` a name of something unknown. A local name gives no key, because its value counts where it is assigned.
    """

    def __init__(self, nodes, around=(), alone=False, quiet=False):
        self.found, self.alone, self.quiet = {}, alone, quiet
        scopes = (_level_of(nodes),) if alone else ()
        for node in nodes:
            try:
                self.visit(node, scopes, around)
            except RecursionError:  # an expression too deep to follow, so each name in it counts by its word
                self.words(getattr(own, "id", getattr(own, "attr", None)) for own in ast.walk(node) if isinstance(own, (ast.Name, ast.Attribute)))

    def add(self, *key):
        self.found[key] = None

    def words(self, names):
        for name in names:
            self.add("word", name)

    def visit(self, node, scopes, around=()):
        """`around` holds the classes whose body holds this node itself. For a class in a function it is the node of the class."""
        if isinstance(node, (*FUNCTIONS, ast.Lambda)):
            self.function(node, scopes, around)
        elif isinstance(node, ast.ClassDef):
            for own in (*node.decorator_list, *node.bases, *node.keywords):
                self.visit(own, scopes, around)
            inner = (*scopes, _ClassScope(_bound(node.body))) if scopes else ()
            for own in node.body:
                self.visit(own, inner, node if scopes else (*around, node.name))
        elif isinstance(node, COMPREHENSIONS):
            self.visit(node.generators[0].iter, scopes, around)
            inner = (*scopes, _bound([own.target for own in node.generators]))
            for own in ast.iter_child_nodes(node):
                for part in ast.iter_child_nodes(own) if isinstance(own, ast.comprehension) else [own]:
                    if part is not node.generators[0].iter:
                        self.visit(part, inner, around)
        elif isinstance(node, ast.Attribute) or (isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Store)):
            self.chain(node, scopes, around)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if self.quiet or _is_shown(node):  # a text of a constant counts with the name of the constant, and a shown one never
                return
            if re.fullmatch(r"[^\W\d]\w*(?:\.[^\W\d]\w*)+", node.value):
                self.add("text", node.value)
            elif found := re.search(r"(?:^|[.:])(\w+)$", node.value):
                self.add("word", found[1])
        elif not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)):
            read = None
            if isinstance(node, ast.Call) and _last_name(node) in NAMED_ATTRIBUTES and len(node.args) > 1 and isinstance(getattr(node.args[1], "value", None), str):
                read = node.args[1]
                self.chain(ast.Attribute(node.args[0], read.value, ast.Load()), scopes, around)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("get", "pop") and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.func.value, ast.Name):
                name = node.func.value.id
                if next((scope[name] for scope in reversed(scopes) if name in scope), None) == ["mapping"]:
                    read = node.args[0]  # the key only finds an entry, and no call gives it back
            for own in ast.iter_child_nodes(node):
                if own is not read:
                    self.visit(own, scopes, around)

    def function(self, node, scopes, around):
        given, body = node.args, [node.body] if isinstance(node, ast.Lambda) else node.body
        params = [*given.posonlyargs, *given.args, *filter(None, (given.vararg, given.kwarg)), *given.kwonlyargs]
        for own in (*given.defaults, *filter(None, (*given.kw_defaults, *(param.annotation for param in params)))):
            self.visit(own, scopes, around)
        inner = {name: list(values) for name, values in _bound(body).items()}
        for name in {name for top in body for own in ast.walk(top) if isinstance(own, ast.Nonlocal) for name in own.names if name in inner}:
            inner[name].append("assigned")
        for param in params:
            inner.setdefault(param.arg, []).append("assigned")
        if not isinstance(node, ast.Lambda):
            for own in (*node.decorator_list, *filter(None, [node.returns])):
                self.visit(own, scopes, around)
            for param in params:
                self.add("fixture", param.arg)
            first = [*given.posonlyargs, *given.args][:1]
            if around and first and inner[first[0].arg] == ["assigned"] and not any(_last_name(own) == "staticmethod" for own in node.decorator_list):
                inner[first[0].arg] = [("self", around)]
        outer = tuple(scope for scope in scopes if not isinstance(scope, _ClassScope))
        for own in body:
            self.visit(own, (*outer, inner))

    def chain(self, node, scopes, around):
        """A name with the attributes behind it, such as `a.b.c`."""
        names = []
        while isinstance(node, ast.Attribute):
            names.insert(0, node.attr)
            node = node.value
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "super":
            own = next((value for scope in reversed(scopes) for values in scope.values() for value in values if value[0] == "self"), None)
            self.own_object(own[1], names) if own else self.words(names)
        elif not isinstance(node, ast.Name):
            self.visit(node, scopes, around)
            self.words(names[1:] if isinstance(node, LITERALS) else names)
        elif values := next((scope[node.id] for scope in reversed(scopes) if node.id in scope), None):
            for value in values:
                if value[0] == "module":
                    self.add("module", value[1], (*value[2], *names))
                elif value[0] == "self":
                    self.own_object(value[1], names)
                else:
                    self.words(names)
        else:
            held = self.quiet and not names and getattr(node, "held", False)
            self.add("free" if self.alone else "held" if held else "own", node.id, tuple(names))
            if isinstance(around, tuple) and around:
                self.add("member", around, (node.id, *names))

    def own_object(self, around, names):
        if isinstance(around, tuple):
            self.add("self", around, tuple(names))
        else:  # a class in a function, whose methods run with it
            self.words(names[1:] if names and names[0] in _attributes_of(around) else names)


class _Links:
    """What the names of a part of a file mean: `targets` as pairs of a file and a part, `fixtures`, and `words` that stand for each function so named.

    A thing on the way is `("module", name, folder)`, `("class", path, classes)` or None for one that nobody knows. What lies outside the repository
    is no thing at all, because no attribute of it is a function of the repository.
    """

    def __init__(self, reach, path, names):
        self.reach, self.targets, self.words, self.fixtures, self.open = reach, {}, {}, {}, set()
        folder = posixpath.dirname(path)
        for kind, name, *rest in names:
            if kind in ("word", "fixture"):
                (self.words if kind == "word" else self.fixtures)[name] = None
            elif kind == "own" or (kind == "held" and reach.code(path).bound.get(name) != ["assigned"]):
                self.walk(self.defined(path, name), rest[0])
            elif kind == "held":  # a constant in another one, which counts when code names the other one
                continue
            elif kind == "free":
                self.walk([None] if name not in BUILTINS else [], (name, *rest[0]))
            elif kind == "module":
                self.walk([("module", name, folder)], rest[0])
            elif kind == "self":
                self.walk([("class", path, name)], rest[0])
            elif kind == "member":
                if self.member(path, name, rest[0][0]):
                    self.words.update(dict.fromkeys(rest[0][1:]))
            else:
                self.text(name, folder)

    def text(self, text, folder):
        first, *names = text.split(".")
        places = [".".join([first, *names[:n]]) for n in range(len(names))]
        if first in sys.stdlib_module_names or any(self.file(place, folder) for place in places):
            self.walk([("module", first, folder)], names)
        else:
            self.words[names[-1]] = None

    def file(self, module, folder):
        return self.reach._imported(module, folder)[0]

    def walk(self, things, names):
        for name in names:
            things = [found for thing in things for found in self.step(thing, name)]
        return things

    def step(self, thing, name):
        """What the attribute `name` of a thing is."""
        if thing is not None and thing[0] == "class":
            _kind, path, around = thing
            if not self.member(path, around, name):
                self.words[name] = None
            return [("class", path, (*around, name)) if (*around, name) in self.reach.code(path).classes else None]
        if thing is not None:
            _kind, module, folder = thing
            path, below = self.file(module, folder), f"{module}.{name}"
            code = self.reach.code(path) if path else None
            if code and name in code.bound:
                return self.defined(path, name)
            if self.file(below, folder):
                return [("module", below, folder)]
            if code:
                return self.defined(path, name)
            if not path and self.reach.is_outside(module, folder):
                return []
        self.words[name] = None
        return [None]

    def defined(self, path, name):
        """What a name at the level of a file is."""
        code, folder = self.reach.code(path), posixpath.dirname(path)
        if (path, name) in self.open:
            return [None]
        self.open.add((path, name))
        things, values = [], code.bound.get(name, ())
        for value in values:
            if value[0] == "module":
                things += self.walk([("module", value[1], folder)], value[2])
            else:
                self.targets.update({(path, part): None for part in code.by_word.get(name, ()) if part.path[0] == name})
                things.append(("class", path, (name,)) if (name,) in code.classes else None)
        if not values and code.stars:
            for star in code.stars:
                own = self.file(star, folder)
                if own and self.reach.code(own) and name in self.reach.code(own).bound:
                    things += self.defined(own, name)
        if (not things and not values and (code.stars or name not in BUILTINS)) or (len(values) > 1 and "assigned" in values):
            self.words[name] = None
            things.append(None)
        self.open.discard((path, name))
        return things

    def member(self, path, around, name, seen=()):
        """Whether a class or one of its known bases has this attribute. Each method so named is a target."""
        code = self.reach.code(path)
        parts = [part for part in code.by_word.get(name, ()) if part.path[:len(around) + 1] == (*around, name)] if code else []
        self.targets.update({(path, part): None for part in parts})
        found = bool(parts)
        for node in code.classes.get(around, ()) if code else ():
            found = found or name in _attributes_of(node)
            for base in node.bases:
                names = []
                while isinstance(base, ast.Attribute):
                    names.insert(0, base.attr)
                    base = base.value
                for thing in self.walk(self.defined(path, base.id), names) if isinstance(base, ast.Name) else ():
                    if thing and thing[0] == "class" and thing not in seen:
                        found = self.member(thing[1], thing[2], name, (*seen, thing)) or found
        return found


class _Part:
    """Some nodes of a file that run together, and the words that make them run. `path` holds the classes around them and their own name."""

    def __init__(self, nodes, words=(), quiet=(), around=(), name=None, fixture=False):
        self.nodes, self.words, self.quiet, self.around, self.fixture = nodes, tuple(words), quiet, around, fixture
        self.path, self._facts, self.files, self.links = (*around, name), None, None, None

    @property
    def facts(self):
        if self._facts is None:
            loud, quiet = _facts(self.nodes, around=self.around), _facts(self.quiet, quiet=True, around=self.around)
            self._facts = loud._replace(names={**loud.names, **quiet.names}, modules={**loud.modules, **quiet.modules}, picks=max(loud.picks, quiet.picks))
        return self._facts


class _Parts:
    """The parts of a Python file: `levels` run with the import, `started` with a start, `always` with the import too, and one of `parts` when somebody names it."""

    def __init__(self, tree):
        self.tree, self.parts, self.always = tree, [], []
        self._level, self._main, self.classes = {}, [], {}  # {the classes around: (the nodes, the constants)}
        self._sort(tree.body, ())
        self.levels, self.started = [_Part(nodes, quiet=quiet, around=around) for around, (nodes, quiet) in self._level.items()], _Part(self._main)
        self.whole = _Part([node for node in tree.body if not _is_main_block(node)])
        self.bound = _level_of(tree.body)
        stored = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)}
        for name in sorted({name for node in ast.walk(tree) if isinstance(node, ast.Global) for name in node.names if name in stored}):
            self.bound.setdefault(name, []).append("assigned")
        self.stars = [value[1] for value in self.bound.get("*", ())]
        self.imported = [_Part([ast.Name(name, ast.Load())], (name,), name=name) for name, values in self.bound.items() if any(value[0] == "module" and value[2] for value in values)]
        self.parts += self.imported
        self.by_word = {}
        for part in self.parts:
            for word in part.words:
                self.by_word.setdefault(word, []).append(part)

    def _sort(self, body, around):
        """Sort statements into the parts. `around` holds the names of the classes around them."""
        level, quiet = self._level.setdefault(around, ([], []))
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                level += [*node.decorator_list, *node.args.defaults, *filter(None, node.args.kw_defaults)]
                options = {own.arg: own.value for call in node.decorator_list if isinstance(call, ast.Call) and _last_name(call) == "fixture" for own in call.keywords}
                named = [options["name"].value] if isinstance(options.get("name"), ast.Constant) else []
                autouse = "autouse" in options and not (isinstance(options["autouse"], ast.Constant) and not options["autouse"].value)
                part = _Part([node], (node.name, *named, *around), around=around, name=node.name, fixture=any(_last_name(own) == "fixture" for own in node.decorator_list))
                self.parts.append(part)
                if autouse or node.name.startswith("pytest_") or (not around and re.fullmatch(r"__\w+__", node.name)) or not all(map(_is_inert, node.decorator_list)):
                    self.always.append(part)
            elif isinstance(node, ast.ClassDef):
                self.classes.setdefault((*around, node.name), []).append(node)
                level += [*node.bases, *(own.value for own in node.keywords), *node.decorator_list]
                if not all(map(_is_inert, node.decorator_list)):  # the decorator holds the class, and can make one
                    level.append(ast.Name(node.name, ast.Load()))
                self._sort(node.body, (*around, node.name))
            elif _is_main_block(node):
                self._main += node.body
                self._sort(node.orelse, around)
            elif isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None and _is_constant(node.value):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                words = [own.id if isinstance(own, ast.Name) else own.attr for target in targets for own in ast.walk(target) if isinstance(own, (ast.Name, ast.Attribute))]
                if words != ["__all__"]:
                    if not around and all(isinstance(own, ast.Name) and not own.id.startswith(("__", "pytest")) for own in targets):  # nothing but its name leads to this value
                        for own in ast.walk(node.value):
                            own.held = True
                    quiet += [node.value, *targets]
                    self.parts += [_Part([node.value], (word, *around), around=around, name=word) for word in words]
                    if words == ["pytest_plugins"]:
                        level += [ast.Import([ast.alias(own.value)]) for own in ast.walk(node.value) if isinstance(own, ast.Constant) and isinstance(own.value, str)]
            elif any(isinstance(getattr(node, field, None), list) for field in ("body", "handlers", "cases")):
                self._sort_block(node, around)
            else:
                level.append(node)

    def _sort_block(self, node, around):
        """The statements of an `if`, a `try`, a `with`, a loop or a `match` run at the level where the block stands."""
        for _field, value in ast.iter_fields(node):
            for own in value if isinstance(value, list) else [value]:
                if isinstance(own, ast.stmt):
                    self._sort([own], around)
                elif isinstance(own, (ast.ExceptHandler, ast.match_case)):
                    self._sort_block(own, around)
                elif isinstance(own, ast.AST):
                    self._level[around][0].append(own)


def _is_main_block(node):
    test = node.test if isinstance(node, ast.If) else None
    return isinstance(test, ast.Compare) and ast.unparse(test) in ("__name__ == '__main__'", "'__main__' == __name__")


def _is_inert(decorator):
    return _last_name(decorator) in INERT_DECORATORS or re.match(r"(?:\w+\.)?mark\.", ast.unparse(decorator)) is not None


def _is_constant(value):
    """A value that starts nothing while the module is read."""
    return not any((isinstance(node, ast.Call) and _last_name(node) not in INERT_CALLS) or isinstance(node, (ast.Await, ast.Yield, ast.YieldFrom)) for node in ast.walk(value))


class _Run:
    """The code that can run in one test."""

    def __init__(self, reach):
        self.reach, self.loaded, self.names, self.fixtures, self.done, self.ahead = reach, set(), set(), set(), set(), deque()

    def of(self, test):
        name = self.reach.name(self.reach.root / test)
        python = name.endswith(".py")
        for path in self.reach.starts(f"{'python -m pytest' if python else 'npx jest'} {shlex.quote(name)}"):
            if path == name or path.endswith(".py") == python:  # a runner of another language reads no conftest.py
                self._load(path, whole=path == name or not SETUP_RE.fullmatch(posixpath.basename(path)))
        while self.ahead:
            path, part = self.ahead.popleft()
            line = self._line_of(path) if part is None else part.facts.line
            if line:
                return f"{path}:{line}"
            if part is not None:
                self._follow(path, part)
            else:
                for own in self.reach.behind(path):
                    self._start(own)
        return None

    def _line_of(self, name):
        """The first line of a file in another language that holds a paid call."""
        from plan_program_texts import _language, _uncommented
        text = self.reach.text(name)
        if not any(re.search(pattern, text) for pattern in PAID_COMMANDS):
            return None
        language = _language(name, text)
        lines = (_uncommented(text, language) if language else text).split("\n")
        return next((k for k, own in enumerate(lines, 1) if any(re.search(pattern, own) for pattern in PAID_COMMANDS)), None)

    def _add(self, name, part):
        if (name, id(part)) not in self.done:
            self.done.add((name, id(part)))
            self.ahead.append((name, part))

    def _load(self, name, whole=False, main=False):
        code = self.reach.code(name)
        if code is None:
            self._add(name, None)
            return
        if name not in self.loaded:
            self.loaded.add(name)
            for part in (*code.levels, *code.always, *(part for word, parts in code.by_word.items() for part in parts if word in self.names or (part.fixture and word in self.fixtures))):
                self._add(name, part)
        if whole:
            self._add(name, code.whole)
            for part in code.imported:  # a test runner takes an imported test too
                self._add(name, part)
            for path in filter(None, [self.reach.find("__init__.py", posixpath.dirname(name))]):
                self._load(path)
        if main:
            self._add(name, code.started)

    def _start(self, name):
        self._load(name, whole=PYTHON_TESTS.fullmatch(posixpath.basename(name)) is not None, main=True)

    def _take_all(self, name):
        """Each function of a file, because nobody knows which one runs."""
        self._load(name)
        if code := self.reach.code(name):
            for part in code.parts:
                self._add(name, part)

    def _name(self, words, fixtures=False):
        """Running code holds these words, so what they name in the loaded files can run. With `fixtures` they name fixtures only."""
        known = self.fixtures if fixtures else self.names
        for word in words:
            if word not in known:
                known.add(word)
                for path, part in self.reach.users.get(word, ()):
                    if path in self.loaded and (part.fixture or not fixtures):
                        self._add(path, part)

    def _follow(self, name, part):
        facts, folder, reach = part.facts, posixpath.dirname(name), self.reach
        links = reach.links(name, part)
        self._name(links.words)
        self._name(links.fixtures, fixtures=True)
        for path, own in links.targets:
            self._load(path)
            self._add(path, own)
        if part.files is None:
            part.files = (reach.modules_of(facts.modules, folder), reach.modules_of(facts.stars, folder), list(dict.fromkeys(path for text in facts.texts for path in reach._named(text, folder) if path)))
        imported, stars, started = part.files
        for path in imported:
            self._load(path)
        for path in started:
            self._start(path)
        for path in stars:
            self._take_all(path)
        if facts.picks:
            from plan_program_texts import _imports
            tree = reach.code(name).tree
            modules = _imports(tree)
            if facts.picks == 2:
                modules += [own.value for own in ast.walk(tree) if isinstance(own, ast.Constant) and isinstance(own.value, str) and re.fullmatch(r"[A-Za-z_]\w*(?:\.\w+)*", own.value)]
            for path in (name, *reach.modules_of(modules, folder)):
                self._take_all(path)
