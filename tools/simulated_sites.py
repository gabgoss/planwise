#!/usr/bin/env python3
"""Find every simulated OSError in the test files, from the syntax tree. Dev-repo tool.

A site is one of three forms:

- raise:  a `raise` whose exception names an OSError class
- kwarg:  a `side_effect=` keyword whose value names an OSError class
- assign: an `x.side_effect = ...` assignment whose value names an OSError class

An OSError class is a builtin subclass of OSError (PermissionError, FileNotFoundError, ...) or a
class the file derives from one. A site is `counted` when it goes through tests/simulated_error.py:
`raise <x>.error(...)`, or `side_effect=<x>.side_effect(...)`. Any other site is `raw`.

tests/test_simulated_errors_use_helper.py fails on a raw site. tools/mutation_audit.py reads every
site to know which tests simulate an error.

Usage:  python -B tools/simulated_sites.py [tests folder]   # prints each raw site, exits 1 on one
"""

import ast
import builtins
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
OS_ERRORS = frozenset(
    name for name in dir(builtins)
    if isinstance(getattr(builtins, name), type) and issubclass(getattr(builtins, name), OSError)
)
# The helper itself raises the counted error, and the lint test holds bad snippets as text.
EXEMPT = frozenset({"simulated_error.py"})


def _names(node):
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name):
            yield sub.id
        elif isinstance(sub, ast.Attribute):
            yield sub.attr


def _calls_method(node, method):
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == method


def _patched_attribute(call):
    """The patched attribute's name for patch(...), patch.object(...) or monkeypatch.setattr(...)."""
    func = call.func
    name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""
    args = call.args
    if name in ("object", "setattr") and len(args) >= 2 and isinstance(args[1], ast.Constant):
        return args[1].value
    if name in ("patch", "setattr") and args and isinstance(args[0], ast.Constant) and isinstance(args[0].value, str):
        return args[0].value.rsplit(".", 1)[-1]
    return None


def _os_error_classes(tree):
    local = set(OS_ERRORS)
    grew = True
    while grew:
        grew = False
        for node in ast.walk(tree):
            if (isinstance(node, ast.ClassDef) and node.name not in local
                    and any(name in local for base in node.bases for name in _names(base))):
                local.add(node.name)
                grew = True
    return local


def scan_source(source, rel):
    """Every site in one file's source, as dicts: file, line, end, form, counted, attr, qual, test, cls."""
    tree = ast.parse(source)
    errors = _os_error_classes(tree)
    sites = []

    def names_error(node):
        return any(name in errors for name in _names(node))

    def visit(node, stack):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                visit(child, stack + [child])
                continue
            found = []
            if isinstance(child, ast.Raise) and child.exc is not None and names_error(child.exc):
                found.append(("raise", _calls_method(child.exc, "error"), None))
            elif isinstance(child, ast.Call):
                for kw in child.keywords:
                    if kw.arg == "side_effect" and names_error(kw.value):
                        found.append(("kwarg", _calls_method(kw.value, "side_effect"), _patched_attribute(child)))
            elif isinstance(child, ast.Assign) and names_error(child.value):
                for target in child.targets:
                    if isinstance(target, ast.Attribute) and target.attr == "side_effect":
                        owner = target.value
                        attr = owner.attr if isinstance(owner, ast.Attribute) else owner.id if isinstance(owner, ast.Name) else None
                        found.append(("assign", _calls_method(child.value, "side_effect"), attr))
            for form, counted, attr in found:
                cls = next((s.name for s in stack if isinstance(s, ast.ClassDef)), None)
                test = next((s.name for s in stack if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef))
                             and s.name.startswith("test")), None)
                nodeid = f"{rel}::{cls}::{test}" if cls and test else f"{rel}::{test}" if test else None
                sites.append({
                    "file": rel, "line": child.lineno, "end": child.end_lineno, "form": form, "counted": counted,
                    "attr": attr, "qual": ".".join(s.name for s in stack) or "<module>", "test": nodeid, "cls": cls,
                })
            visit(child, stack)

    visit(tree, [])
    return sites


def scan(tests_dir=REPO / "tests"):
    """(sites, files scanned) over every .py file directly in `tests_dir`, the exempt files left out."""
    sites, files = [], 0
    for path in sorted(Path(tests_dir).glob("*.py")):
        if path.name in EXEMPT:
            continue
        files += 1
        sites += scan_source(path.read_bytes(), f"tests/{path.name}")
    return sites, files


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    sites, files = scan(Path(argv[0]) if argv else REPO / "tests")
    raw = [s for s in sites if not s["counted"]]
    for site in raw:
        print(f"{site['file']}:{site['line']}: a {site['form']} simulated OSError that skips tests/simulated_error.py")
    print(f"{files} file(s), {len(sites)} site(s), {len(raw)} raw")
    return 1 if raw else 0


if __name__ == "__main__":
    sys.exit(main())
