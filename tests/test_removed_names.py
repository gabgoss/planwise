"""Find each module-level name a change removes from a plugin script or tool, and every place that still uses it.

Deleting a name that a test patches or imports leaves a failing test that a
``--collect-only`` run does not see: collection imports the test modules, and
the patch only runs in ``setUp``. A shared fixture base spreads the failure to
files that never name the symbol.

The check compares the module-level bindings of ``plugins/planwise/scripts/*.py``
and ``tools/*.py`` at the merge base of HEAD and ``--base-ref`` with the same
files in the working tree. A binding is a def, async def or class name; an
assignment, annotated assignment or augmented assignment target, tuple
unpacking included; an import binding; and a for or with target. Each is read
at the top level and inside top-level if, try, except, else, finally, for,
while and with bodies. A ``from __future__`` import and an ``except ... as``
name are not bindings. A module that is gone counts its own stem as the
removed name.

Each removed name is searched as a word over every file git lists, tracked or
untracked but not ignored. A hit in a Python file becomes a FINDING when the
hit line imports the name from its module, reads it as an attribute of the
module, patches it with ``patch.object`` or ``setattr``, or names it in a
string patch target ``"module.name"``. Every other hit prints with its place
and fails nothing. A hit under ``tests/`` inside a pytest fixture, or inside a
class another test class inherits, prints the files that use that fixture.

Run from anywhere:

    python -B tests/test_removed_names.py [--base-ref origin/main]

Exit 0 with no finding, 1 with a finding, 2 when git or the base ref cannot
resolve.
"""
import argparse
import ast
import contextlib
import functools
import io
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import NamedTuple

REPO = Path(__file__).resolve().parents[1]
MODULE_DIRS = ("plugins/planwise/scripts", "tools")


class Removed(NamedTuple):
    """One removed name. An empty ``name`` means the whole module is gone."""

    module: str
    name: str

    @property
    def word(self):
        return self.name or self.module

    def __str__(self):
        return f"{self.module}.{self.name}" if self.name else self.module


class Report(NamedTuple):
    findings: list  # (path, line, Removed)
    hits: list  # (path, line, word)
    fixtures: list  # (seed, path, line, users)


_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
_BLOCKS = (ast.If, ast.Try, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith)
if hasattr(ast, "TryStar"):
    _BLOCKS += (ast.TryStar,)


def _target_names(node):
    if isinstance(node, ast.Name):
        yield node.id
    elif isinstance(node, (ast.Tuple, ast.List)):
        for element in node.elts:
            yield from _target_names(element)
    elif isinstance(node, ast.Starred):
        yield from _target_names(node.value)


def _statement_bindings(stmt):
    if isinstance(stmt, _DEFS):
        yield stmt.name
    elif isinstance(stmt, ast.Assign):
        for target in stmt.targets:
            yield from _target_names(target)
    elif isinstance(stmt, (ast.AnnAssign, ast.AugAssign, ast.For, ast.AsyncFor)):
        yield from _target_names(stmt.target)
    elif isinstance(stmt, ast.Import):
        for alias in stmt.names:
            yield alias.asname or alias.name.split(".")[0]
    elif isinstance(stmt, ast.ImportFrom) and stmt.module != "__future__":
        for alias in stmt.names:
            if alias.name != "*":
                yield alias.asname or alias.name
    elif isinstance(stmt, (ast.With, ast.AsyncWith)):
        for item in stmt.items:
            if item.optional_vars is not None:
                yield from _target_names(item.optional_vars)


def module_bindings(source):
    """Return the names a module binds at its top level, or None when it does not parse."""
    try:
        pending = list(ast.parse(source).body)
    except (SyntaxError, ValueError):
        return None
    names = set()
    while pending:
        stmt = pending.pop()
        names.update(_statement_bindings(stmt))
        if isinstance(stmt, _BLOCKS):
            for field in ("body", "orelse", "finalbody"):
                pending.extend(getattr(stmt, field, None) or [])
            for handler in getattr(stmt, "handlers", None) or []:
                pending.extend(handler.body)  # the handler's own "as" name is unbound on exit
    return names


def removed_names(base, head, skipped=None):
    """Return the Removed entries for two maps of module stem to source bytes.

    A stem whose source does not parse on either side is left out and, when
    ``skipped`` is a list, appended to it.
    """
    removed = []
    for stem in sorted(base):
        if stem not in head:
            removed.append(Removed(stem, ""))
            continue
        before, after = module_bindings(base[stem]), module_bindings(head[stem])
        if before is None or after is None:
            if skipped is not None:
                skipped.append(stem)
            continue
        removed.extend(Removed(stem, name) for name in sorted(before - after))
    return removed


def _word_pattern(words):
    alternatives = "|".join(re.escape(word) for word in sorted(words))
    return re.compile(rf"\b(?:{alternatives})\b")


def _lines(text):
    return text.split("\n")


# Callees that take (module object, attribute name), and callees that take a "module.name" string.
_ATTRIBUTE_CALLEES = ("patch.object", "setattr", "getattr", "delattr")
_STRING_TARGET_CALLEES = ("patch", "setattr")


def _string(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _loaded_module(node, alias, returners):
    """Return the module stem an expression evaluates to, or None.

    The forms: a name an import or an assignment bound to a module,
    ``importlib.import_module("m")``, ``importlib.reload(<module>)``,
    ``sys.modules["m"]``, and a call to a function whose every return is one
    of those (``returners``, gathered over the scanned files).
    """
    if node is None:
        return None
    text = ast.unparse(node)
    if text in alias:
        return alias[text]
    if isinstance(node, ast.Subscript) and ast.unparse(node.value).endswith("modules"):
        return _string(node.slice)
    if isinstance(node, ast.Call):
        callee = ast.unparse(node.func)
        if callee.endswith("import_module") and node.args:
            return _string(node.args[0])
        if callee.endswith("reload") and node.args:
            return _loaded_module(node.args[0], alias, returners)
        return returners.get(callee.split(".")[-1])
    return None


def _module_returners(files):
    """Return function name -> module stem for each function whose every return loads that one module."""
    returners = {}
    for path, text in files.items():
        if not path.endswith(".py") or ("import_module" not in text and "modules[" not in text):
            continue
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            continue
        for function in ast.walk(tree):
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            loaded = {
                _loaded_module(node.value, {}, {})
                for node in ast.walk(function)
                if isinstance(node, ast.Return) and node.value is not None
            }
            if len(loaded) == 1 and None not in loaded:
                module = loaded.pop()
                # Two functions of one name that load different modules resolve to neither.
                returners[function.name] = module if returners.get(function.name, module) == module else None
    return returners


def _loop_constants(tree, variable):
    """Return the constants that a for loop over a literal binds to ``variable``, or None when none resolves it."""
    if not isinstance(variable, ast.Name):
        return None
    found = None
    for loop in ast.walk(tree):
        if not isinstance(loop, (ast.For, ast.AsyncFor)) or not isinstance(loop.iter, (ast.Tuple, ast.List, ast.Set)):
            continue
        if isinstance(loop.target, ast.Name) and loop.target.id == variable.id:
            index = None
        elif isinstance(loop.target, ast.Tuple) and any(
            isinstance(e, ast.Name) and e.id == variable.id for e in loop.target.elts
        ):
            index = next(i for i, e in enumerate(loop.target.elts) if isinstance(e, ast.Name) and e.id == variable.id)
        else:
            continue
        values = []
        for element in loop.iter.elts:
            if index is not None:
                if not isinstance(element, (ast.Tuple, ast.List)) or len(element.elts) <= index:
                    return None
                element = element.elts[index]
            if _string(element) is None:
                return None
            values.append(element)
        found = (found or []) + values
    return found


def _attribute_references(tree, attribute, module, names):
    """Yield (line, Removed) for the removed names an attribute argument can hold."""
    if _string(attribute) is not None:
        if attribute.value in names and attribute.value:
            yield attribute.lineno, Removed(module, attribute.value)
        return
    constants = _loop_constants(tree, attribute)
    if constants is None:
        # The attribute is computed: every string in the file that names a removed name of the module is suspect.
        constants = [node for node in ast.walk(tree) if _string(node) is not None]
    for constant in constants:
        if constant.value and constant.value in names:
            yield constant.lineno, Removed(module, constant.value)


def _references(source, gone, returners=None):
    """Yield (line, Removed) for each reference in ``source`` to a name in ``gone`` (module -> names)."""
    returners = returners or {}
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return
    alias = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for item in node.names:
                if item.name in gone:
                    alias[item.asname or item.name] = item.name
                    if "" in gone[item.name]:
                        yield getattr(item, "lineno", node.lineno), Removed(item.name, "")
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module in gone:
            if "" in gone[node.module]:
                yield node.lineno, Removed(node.module, "")
            for item in node.names:
                if item.name in gone[node.module]:
                    yield getattr(item, "lineno", node.lineno), Removed(node.module, item.name)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            module = _loaded_module(node.value, alias, returners)
            if module in gone:
                for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    alias[ast.unparse(target)] = module
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            module = _loaded_module(node.value, alias, returners)
            if module in gone and node.attr in gone[module]:
                yield node.end_lineno, Removed(module, node.attr)
        if not isinstance(node, ast.Call):
            continue
        callee = ast.unparse(node.func)
        keywords = {keyword.arg: keyword for keyword in node.keywords if keyword.arg}
        first = node.args[0] if node.args else (keywords["target"].value if "target" in keywords else None)
        if callee.endswith("patch.multiple"):
            module = _loaded_module(first, alias, returners) or (_string(first) if first is not None else None)
            if module in gone:
                if "" in gone[module] and _string(first) is not None:
                    yield first.lineno, Removed(module, "")
                for keyword in node.keywords:
                    if keyword.arg and keyword.arg != "target" and keyword.arg in gone[module]:
                        yield getattr(keyword, "lineno", node.lineno), Removed(module, keyword.arg)
            continue
        if callee.endswith(_ATTRIBUTE_CALLEES):
            module = _loaded_module(first, alias, returners)
            second = node.args[1] if len(node.args) > 1 else (
                keywords["attribute"].value if "attribute" in keywords else None
            )
            if module in gone and second is not None:
                yield from _attribute_references(tree, second, module, gone[module])
        target = _string(first) if first is not None else None
        if callee.endswith(_STRING_TARGET_CALLEES) and target:
            module, _, rest = target.partition(".")
            name = rest.split(".")[0]
            if module in gone and "" in gone[module]:
                yield first.lineno, Removed(module, "")
            elif module in gone and name and name in gone[module]:
                yield first.lineno, Removed(module, name)


def _start(node):
    return min([node.lineno] + [decorator.lineno for decorator in getattr(node, "decorator_list", [])])


def _is_fixture(node):
    for decorator in getattr(node, "decorator_list", []):
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if ast.unparse(target).endswith("fixture"):
            return True
    return False


def _inheritance(test_files):
    """Return base name -> names of the classes under tests/ that inherit it, by the base's last dotted segment."""
    children = {}
    for text in test_files.values():
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                for base in node.bases:
                    children.setdefault(ast.unparse(base).split("[")[0].split(".")[-1], set()).add(node.name)
    return children


def _fixture_seeds(tree, line, children):
    """Yield the name of each enclosing fixture function, and each enclosing class another class inherits."""
    chain = sorted(
        (node for node in ast.walk(tree) if isinstance(node, _DEFS) and _start(node) <= line <= node.end_lineno),
        key=_start,
    )
    for node in chain:
        inherited = isinstance(node, ast.ClassDef) and node.name in children
        if inherited or (not isinstance(node, ast.ClassDef) and _is_fixture(node)):
            yield node.name


def _users(seed, children, test_files):
    names, pending = {seed}, [seed]
    while pending:
        for child in children.get(pending.pop(), ()):
            if child not in names:
                names.add(child)
                pending.append(child)
    pattern = _word_pattern(names)
    return sorted(path for path, text in test_files.items() if pattern.search(text))


def scan(removed, files):
    """Search every file for the removed names and sort each hit into a finding or a plain hit."""
    if not removed:
        return Report([], [], [])
    gone = {}
    for entry in removed:
        gone.setdefault(entry.module, set()).add(entry.name)
    by_word = {}
    for entry in removed:
        by_word.setdefault(entry.word, []).append(entry)
    pattern = _word_pattern(by_word)
    hits = []
    for path in sorted(files):
        for number, line in enumerate(_lines(files[path]), 1):
            hits.extend((path, number, word) for word in sorted(set(pattern.findall(line))))
    findings, seen = [], set()
    hit_paths = sorted({path for path, _n, _w in hits if path.endswith(".py")})
    returners = _module_returners(files) if hit_paths else {}
    for path in hit_paths:
        hit_words = {(number, word) for p, number, word in hits if p == path}
        for line, entry in _references(files[path], gone, returners):
            if (line, entry.word) in hit_words and (path, line, entry) not in seen:
                seen.add((path, line, entry))
                findings.append((path, line, entry))
    findings.sort(key=lambda finding: (finding[0], finding[1], str(finding[2])))
    test_files = {path: text for path, text in files.items() if path.startswith("tests/") and path.endswith(".py")}
    fixtures, seeds_seen = [], set()
    test_hits = [(path, number) for path, number, _w in hits if path in test_files]
    if test_hits:
        children = _inheritance(test_files)
        trees = {}
        for path, number in test_hits:
            if path not in trees:
                try:
                    trees[path] = ast.parse(test_files[path])
                except (SyntaxError, ValueError):
                    trees[path] = None
            if trees[path] is None:
                continue
            for seed in _fixture_seeds(trees[path], number, children):
                if (path, seed) not in seeds_seen:
                    seeds_seen.add((path, seed))
                    fixtures.append((seed, path, number, _users(seed, children, test_files)))
    return Report(findings, hits, fixtures)


def _git(root, *args, data=None):
    try:
        return subprocess.run(["git", "-C", str(root), *args], input=data, capture_output=True, check=False)
    except OSError:
        return None


def _is_module_path(path):
    folder, _, name = path.rpartition("/")
    return folder in MODULE_DIRS and name.endswith(".py")


def list_files(root):
    """Return the repo-relative paths git lists in the working tree: tracked, and untracked but not ignored."""
    result = _git(root, "ls-files", "-z", "-co", "--exclude-standard")
    if result is None or result.returncode:
        return None
    return sorted({path for path in result.stdout.decode("utf-8").split("\0") if path})


def read_text_files(root, listed):
    """Return path to text for each listed file that exists and reads as UTF-8."""
    files = {}
    for path in listed:
        full = Path(root) / path
        if not full.is_file():
            continue
        try:
            files[path] = full.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
    return files


def _merge_base(root, ref):
    result = _git(root, "merge-base", "HEAD", ref)
    if result is None or result.returncode:
        return None
    return result.stdout.decode("ascii").strip() or None


def _base_sources(root, base):
    listed = _git(root, "ls-tree", "-r", "-z", "--name-only", base, "--", *MODULE_DIRS)
    if listed is None or listed.returncode:
        return None
    paths = [path for path in listed.stdout.decode("utf-8").split("\0") if _is_module_path(path)]
    if not paths:
        return {}
    batch = _git(root, "cat-file", "--batch", data="".join(f"{base}:{path}\n" for path in paths).encode("utf-8"))
    if batch is None or batch.returncode:
        return None
    sources, data, position = {}, batch.stdout, 0
    for path in paths:
        end = data.index(b"\n", position)
        size = int(data[position:end].split()[2])
        sources[Path(path).stem] = data[end + 1:end + 1 + size]
        position = end + 1 + size + 1
    return sources


def main(argv=None, root=REPO):
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--base-ref", default="origin/main", help="the branch the change merges into")
    args = parser.parse_args(argv)
    base = _merge_base(root, args.base_ref)
    listed = list_files(root) if base else None
    base_sources = _base_sources(root, base) if listed is not None else None
    if base_sources is None:
        print(f"base ref {args.base_ref} did not resolve")
        return 2
    head_sources = {
        Path(path).stem: (Path(root) / path).read_bytes()
        for path in listed
        if _is_module_path(path) and (Path(root) / path).is_file()
    }
    skipped = []
    removed = removed_names(base_sources, head_sources, skipped)
    for stem in skipped:
        print(f"unparsable: {stem} (its removed names were not read)")
    report = scan(removed, read_text_files(root, listed) if removed else {})
    finding_places = {(path, line) for path, line, _entry in report.findings}
    for entry in removed:
        print(f"removed: {entry}")
    for path, line, entry in report.findings:
        print(f"FINDING {path}:{line}: {entry}")
    for path, line, word in report.hits:
        if (path, line) not in finding_places:
            print(f"hit {path}:{line}: {word}")
    for seed, path, line, users in report.fixtures:
        print(f"fixture {seed} ({path}:{line}) users: {', '.join(users)}")
    hit_files = len({path for path, _line, _word in report.hits})
    print(
        f"removed names: {len(removed)}, word hits: {len(report.hits)} in {hit_files} files, "
        f"findings: {len(report.findings)}"
    )
    return 1 if report.findings else 0


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

SCRIPTS = REPO / "plugins" / "planwise" / "scripts"
CONFTEST = "tests/conftest.py"
PATCH_LINE = 'doctor_sweeps, "INSTALLED_RULES"'
FIXTURE_BASE = "_UpgradeArtifactsFixtureBase"


@functools.lru_cache(maxsize=1)
def _plant():
    """Rename INSTALLED_RULES in the live doctor_sweeps.py, in memory, and leave the tests alone."""
    module = (SCRIPTS / "doctor_sweeps.py").read_bytes()
    planted = module.replace(
        b"import DESCOPED_RULES, INSTALLED_RULES",
        b"import DESCOPED_RULES\n    from rule_registry import INSTALLED_RULES as RULES_INSTALLED",
        1,
    ).replace(b"in INSTALLED_RULES:", b"in RULES_INSTALLED:", 1)
    return module, planted


@functools.lru_cache(maxsize=1)
def _live_files():
    return read_text_files(REPO, list_files(REPO))


def _line_of(text, needle):
    lines = [number for number, line in enumerate(text.split("\n"), 1) if needle in line]
    if len(lines) != 1:
        raise AssertionError(f"expected one line holding {needle!r}, found {lines}")
    return lines[0]


def _tmp_git(cwd, *args):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
         "-c", "core.autocrlf=false", "-C", str(cwd), *args],
        check=True, capture_output=True,
    )


def _repo(tmp, head_module, stand_module=None):
    """Build a repo whose base commit holds X and Y, then set the work branch's module to head_module.

    With stand_module, a branch named ``stand`` adds a commit on top of the base; otherwise
    ``stand`` points at the base itself.
    """
    root = Path(tmp)
    _tmp_git(root, "init", "-q", "-b", "work")
    (root / "tools").mkdir()
    (root / "tests").mkdir()
    (root / "tools" / "m.py").write_text("X = 1\nY = 2\n", encoding="utf-8", newline="\n")
    (root / "tests" / "test_m.py").write_text(
        "import m\n\n\ndef test_y():\n    assert m.Y\n", encoding="utf-8", newline="\n"
    )
    _tmp_git(root, "add", "-A")
    _tmp_git(root, "commit", "-q", "--no-verify", "-m", "base")
    _tmp_git(root, "branch", "stand")
    if stand_module is not None:
        _tmp_git(root, "checkout", "-q", "stand")
        (root / "tools" / "m.py").write_text(stand_module, encoding="utf-8", newline="\n")
        _tmp_git(root, "commit", "-q", "--no-verify", "-am", "stand-in main")
        _tmp_git(root, "checkout", "-q", "work")
    (root / "tools" / "m.py").write_text(head_module, encoding="utf-8", newline="\n")
    _tmp_git(root, "commit", "-q", "--no-verify", "--allow-empty", "-am", "work")
    return root


def _plain_hits(report):
    """The hits the CLI prints as ``hit`` lines: every hit whose place is not a finding."""
    places = {(path, line) for path, line, _entry in report.findings}
    return [hit for hit in report.hits if hit[:2] not in places]


def _run_main(argv, root):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = main(argv, root=root)
    return code, out.getvalue()


class TestPlant(unittest.TestCase):
    """The incident, planted in memory on the live doctor_sweeps.py and the live test tree."""

    def setUp(self):
        self.module, self.planted = _plant()
        self.assertEqual(self.planted.count(b"RULES_INSTALLED"), 2, "the plant did not apply: doctor_sweeps.py changed")
        self.files = _live_files()
        self.removed = removed_names({"doctor_sweeps": self.module}, {"doctor_sweeps": self.planted})

    def test_plant_reports_the_conftest_patch(self):
        self.assertEqual([str(r) for r in self.removed], ["doctor_sweeps.INSTALLED_RULES"])
        line = _line_of(self.files[CONFTEST], PATCH_LINE)
        report = scan(self.removed, self.files)
        self.assertEqual(report.findings, [(CONFTEST, line, Removed("doctor_sweeps", "INSTALLED_RULES"))])

    def test_plant_good_input_has_no_finding(self):
        good = dict(self.files)
        good[CONFTEST] = good[CONFTEST].replace(PATCH_LINE, 'doctor_sweeps, "RULES_INSTALLED"', 1)
        self.assertNotEqual(good[CONFTEST], self.files[CONFTEST])
        self.assertEqual(scan(self.removed, good).findings, [])

    def test_plant_fixture_users_reach_files_that_never_name_the_symbol(self):
        line = _line_of(self.files[CONFTEST], PATCH_LINE)
        report = scan(self.removed, self.files)
        seeds = {seed: users for seed, path, _line, users in report.fixtures if path == CONFTEST}
        self.assertIn(FIXTURE_BASE, seeds, report.fixtures)
        users = seeds[FIXTURE_BASE]
        for quiet in ("tests/test_customization_handoff.py", "tests/test_verdicts_cache_pair.py"):
            with self.subTest(user=quiet):
                self.assertIn(quiet, users)
                self.assertNotIn("INSTALLED_RULES", self.files[quiet])
        self.assertTrue(any(p == CONFTEST and n == line for p, n, _w in report.hits) or report.findings)


class TestBindings(unittest.TestCase):
    def test_name_in_top_level_try_counts(self):
        base = b"try:\n    from x import A, B\nexcept ImportError:\n    raise\n"
        head = b"try:\n    from x import A\nexcept ImportError:\n    raise\n"
        self.assertEqual(removed_names({"m": base}, {"m": head}), [Removed("m", "B")])

    def test_name_kept_as_a_function_local_still_counts_removed(self):
        base = b"X = 1\n\n\ndef f():\n    X = 2\n    return X\n"
        head = b"def f():\n    X = 2\n    return X\n"
        self.assertEqual(removed_names({"m": base}, {"m": head}), [Removed("m", "X")])

    def test_name_moved_within_the_module_is_not_removed(self):
        base = b"A = 1\n\n\ndef f():\n    pass\n"
        head = b"def f():\n    pass\n\n\nif True:\n    A = 1\n"
        self.assertEqual(removed_names({"m": base}, {"m": head}), [])

    def test_future_import_and_except_name_are_not_bindings(self):
        source = b"from __future__ import annotations\ntry:\n    import json\nexcept ValueError as exc:\n    pass\n"
        self.assertEqual(module_bindings(source), {"json"})
        self.assertEqual(removed_names({"m": source}, {"m": b"import json\n"}), [])

    def test_every_binding_form_is_read(self):
        source = (
            b"import os.path\nimport re as regex\nfrom x import y as z\n"
            b"a, (b, *c) = 1, (2, 3)\nd: int = 1\ne = 0\ne += 1\n"
            b"async def f():\n    pass\nclass K:\n    pass\n"
            b"for i in []:\n    j = i\nelse:\n    k = 1\n"
            b"while False:\n    w = 1\n"
            b"with open(__file__) as (h, g):\n    q = 1\n"
            b"if True:\n    pass\nelse:\n    v = 1\n"
            b"try:\n    pass\nexcept Exception:\n    r = 1\nelse:\n    s = 1\nfinally:\n    t = 1\n"
        )
        self.assertEqual(
            module_bindings(source),
            {"os", "regex", "z", "a", "b", "c", "d", "e", "f", "K", "i", "j", "k", "w", "h", "g", "q", "v",
             "r", "s", "t"},
        )
        self.assertIsNone(module_bindings(b"def broken(:\n"))

    def test_deleted_module_reports_its_stem_and_importers(self):
        removed = removed_names({"gone": b"X = 1\n", "kept": b"Y = 1\n"}, {"kept": b"Y = 1\n"})
        self.assertEqual(removed, [Removed("gone", "")])
        files = {
            "tests/test_a.py": "import gone\n\n\ndef test_x():\n    assert gone.X\n",
            "tests/test_b.py": "from gone import X\n",
            "docs/notes.md": "the gone module\n",
        }
        report = scan(removed, files)
        self.assertEqual(
            report.findings,
            [("tests/test_a.py", 1, Removed("gone", "")), ("tests/test_b.py", 1, Removed("gone", ""))],
        )
        self.assertEqual(_plain_hits(report), [("docs/notes.md", 1, "gone"), ("tests/test_a.py", 5, "gone")])


class TestScan(unittest.TestCase):
    def test_every_reference_form_is_a_finding(self):
        removed = [Removed("m", "N")]
        files = {
            "tests/test_forms.py": (
                "import m as mm\n"
                "from m import N\n"
                "from unittest import mock\n"
                "x = mm.N\n"
                'mock.patch.object(mm, "N", 1)\n'
                'monkeypatch.setattr(mm, "N", 1)\n'
                'mock.patch("m.N")\n'
                'monkeypatch.setattr("m.N.inner", 1)\n'
                "N = 3\n"
                'other.patch.object(not_m, "N", 1)\n'
            ),
        }
        report = scan(removed, files)
        self.assertEqual([line for _p, line, _r in report.findings], [2, 4, 5, 6, 7, 8])
        self.assertEqual([line for _p, line, _w in _plain_hits(report)], [9, 10])

    def test_a_name_another_module_keeps_is_not_a_finding(self):
        removed = [Removed("m", "N")]
        files = {"tests/test_other.py": 'import other\n\nother.N\nmock.patch.object(other, "N", 1)\n'}
        report = scan(removed, files)
        self.assertEqual(report.findings, [])
        self.assertEqual(len(report.hits), 2)

    def test_fixture_function_and_non_base_parent_class_are_recognised(self):
        removed = [Removed("m", "X")]
        files = {
            "tests/conftest.py": (
                "import m\nimport pytest\n\n\n@pytest.fixture\ndef thing():\n    return m.X\n\n\n"
                "class HelperFixture:\n    def setUp(self):\n        self.x = m.X\n"
            ),
            "tests/test_one.py": "def test_x(thing):\n    assert thing\n",
            "tests/test_two.py": "from conftest import HelperFixture\n\n\nclass Child(HelperFixture):\n    pass\n",
            "tests/test_three.py": "import test_two\n\n\nclass Grand(test_two.Child):\n    pass\n",
            "tests/test_four.py": "def test_alone():\n    pass\n",
        }
        report = scan(removed, files)
        users = {seed: set(found) for seed, _path, _line, found in report.fixtures}
        self.assertEqual(set(users), {"thing", "HelperFixture"})
        self.assertIn("tests/test_one.py", users["thing"])
        self.assertTrue({"tests/test_two.py", "tests/test_three.py"} <= users["HelperFixture"])
        self.assertNotIn("tests/test_four.py", users["HelperFixture"] | users["thing"])
        self.assertEqual(len(report.findings), 2)


class TestIndirectReferences(unittest.TestCase):
    """A module or an attribute name that reaches the patch through a variable, a keyword or a loader."""

    def test_loop_bound_attribute_and_keyword_forms_are_findings(self):
        removed = [Removed("m", "N"), Removed("m", "K")]
        files = {
            "tests/test_loop.py": (
                "import m\n"
                "from unittest import mock\n"
                "for name, value in (\n"
                '    ("N", 1),\n'
                '    ("KEEP", 2),\n'
                "):\n"
                "    mock.patch.object(m, name, value).start()\n"
                'mock.patch.object(target=m, attribute="K", new=1)\n'
                "mock.patch.multiple(m, N=1)\n"
                'getattr(m, "K")\n'
                'mock.patch.multiple("m", K=2)\n'
                'LABEL = "N"\n'
            ),
        }
        report = scan(removed, files)
        # Line 12 holds the removed name as an unrelated string: the loop resolves the patched names, so it stays a hit.
        self.assertEqual([line for _p, line, _r in report.findings], [4, 8, 9, 10, 11])
        self.assertIn(("tests/test_loop.py", 12, "N"), report.hits)

    def test_unresolved_variable_attribute_falls_back_to_the_file_string_constants(self):
        removed = [Removed("m", "N")]
        files = {
            "tests/test_var.py": (
                "import m\n"
                "from unittest import mock\n"
                'NAMES = ["N", "OTHER"]\n'
                "for name in NAMES:\n"
                "    mock.patch.object(m, name, 1).start()\n"
            ),
            "tests/test_plain.py": 'import m\n\nLABEL = "N"\n',
        }
        report = scan(removed, files)
        self.assertEqual(report.findings, [("tests/test_var.py", 3, Removed("m", "N"))])

    def test_string_patch_target_on_a_deleted_module_is_a_finding(self):
        removed = [Removed("gone", "")]
        files = {"tests/test_s.py": 'from unittest import mock\n\n\n@mock.patch("gone.helper")\ndef test_x(h):\n    pass\n'}
        self.assertEqual(scan(removed, files).findings, [("tests/test_s.py", 4, Removed("gone", ""))])

    def test_module_from_a_loader_or_a_helper_is_resolved(self):
        removed = [Removed("m", "N")]
        files = {
            "tests/conftest.py": (
                "import importlib\nimport sys\n\n\ndef _engine():\n"
                '    if "m" in sys.modules:\n        return importlib.reload(sys.modules["m"])\n'
                '    return importlib.import_module("m")\n'
            ),
            "tests/test_loaded.py": (
                "import importlib\nimport sys\nfrom conftest import _engine\n\n\n"
                "def test_a():\n    ts = _engine()\n    ts.N()\n\n\n"
                'def test_b():\n    x = importlib.import_module("m")\n    x.N\n    sys.modules["m"].N\n'
            ),
        }
        report = scan(removed, files)
        self.assertEqual([(p, line) for p, line, _r in report.findings],
                         [("tests/test_loaded.py", 8), ("tests/test_loaded.py", 13), ("tests/test_loaded.py", 14)])

    def test_real_tree_loop_patch_in_test_list_diverged(self):
        module = (SCRIPTS / "doctor_cli.py").read_bytes()
        planted = module.replace(
            b"from rule_registry import DESCOPED_RULES, INSTALLED_RULES",
            b"from rule_registry import DESCOPED_RULES\n    from rule_registry import INSTALLED_RULES as RULES_INSTALLED",
            1,
        ).replace(b'(("installed", INSTALLED_RULES)', b'(("installed", RULES_INSTALLED)', 1)
        self.assertEqual(planted.count(b"RULES_INSTALLED"), 2, "the plant did not apply: doctor_cli.py changed")
        files = _live_files()
        removed = removed_names({"doctor_cli": module}, {"doctor_cli": planted})
        self.assertEqual([str(r) for r in removed], ["doctor_cli.INSTALLED_RULES"])
        path = "tests/test_list_diverged.py"
        line = _line_of(files[path], '("INSTALLED_RULES", [(self.RULE_FILENAME')
        self.assertIn((path, line, removed[0]), scan(removed, files).findings)

    def test_real_tree_engine_helper_in_test_context_calibration(self):
        module = (SCRIPTS / "token_saver.py").read_bytes()
        planted, count = re.subn(rb"\n    parse_context_report,\r?\n", b"\n", module, count=1)
        self.assertEqual(count, 1, "the plant did not apply: token_saver.py changed")
        files = _live_files()
        removed = removed_names({"token_saver": module}, {"token_saver": planted})
        self.assertEqual([str(r) for r in removed], ["token_saver.parse_context_report"])
        path = "tests/test_context_calibration.py"
        lines = _lines(files[path])
        found = [line for p, line, _r in scan(removed, files).findings if p == path]
        self.assertTrue(found)
        for line in found:
            with self.subTest(line=line):
                self.assertIn("ts.parse_context_report", lines[line - 1])


class TestGit(unittest.TestCase):
    def test_base_is_the_merge_base(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _repo(tmp, "X = 1\n", stand_module="X = 1\nY = 2\nZ = 3\n")
            code, out = _run_main(["--base-ref", "stand"], root)
        self.assertIn("removed: m.Y", out)
        self.assertNotIn("m.Z", out)
        self.assertIn("FINDING tests/test_m.py:5: m.Y", out)
        self.assertEqual(code, 1, out)

    def test_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out = _run_main(["--base-ref", "stand"], _repo(tmp, "X = 1\nY = 2\n"))
        self.assertEqual(code, 0, out)
        self.assertEqual(out.splitlines()[-1], "removed names: 0, word hits: 0 in 0 files, findings: 0")
        with tempfile.TemporaryDirectory() as tmp:
            code, out = _run_main(["--base-ref", "stand"], _repo(tmp, "X = 1\n"))
        self.assertEqual(code, 1, out)
        self.assertEqual(out.splitlines()[-1], "removed names: 1, word hits: 1 in 1 files, findings: 1")
        missing = "no-such-ref-for-this-test"
        result = subprocess.run(
            [sys.executable, "-B", str(Path(__file__).resolve()), "--base-ref", missing],
            capture_output=True, text=True, encoding="utf-8", check=False,
        )
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn(f"base ref {missing} did not resolve", result.stdout)


if __name__ == "__main__":
    sys.exit(main())
