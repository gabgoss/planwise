#!/usr/bin/env python3
"""Find what a planned change breaks in files that its task does not name: the users of an old name, the tests that read an edited file, and the files that pin one.

Functions:

* `search_changes(spec, session, *, root=None, notes=None)`: a list of findings, sorted by file and line, and empty when nothing is wrong.
  `spec` is a merged spec and `session` one of its sessions. `root` is the project folder, or the working folder without one. A finding has
  the eight keys of `plan_checks.finding`. `file` is the file with the hit as a path from `root`, `line` its first line with a hit, `command`
  the pattern that ran, `field` the path of the change, and `message` holds the lines and an entry to paste. Several hits of one change in one
  file give one finding. `check` is one of these, and each finding is an error, but `ledger-pin` is a warning:
  * old-name: a file holds the old name or text of a change, or names or imports a file that the task deletes or moves, and neither an output of
    the task nor a `dismiss` entry names it
  * edited-test: a test lists the folder of a created, moved or deleted file, or uses changed shared test code, and neither an output of the
    task nor a `dismiss` entry names it. Or a test searches the edited file for a text that neither the file of today nor a change holds,
    or that a change of the task takes out of it
  * ledger-pin: a file holds an edited file beside a line number, a size or a hash, and no output, no check and no `dismiss` entry of the task
    names it. `plan_ledgers.py` says what a pin is.
  When git cannot list the files, the only finding says so. A session of version 1 has none.
* `readers(path, *, root=None, action="edit", notes=None, index=None)`: a list of dicts with three texts, sorted by path. `index` is an `_Index`
  that several calls share, with its own root. A test or script can stand in the list once for each `how`:
  * `path`: the test or script
  * `how`: `names` it, `imports` it, holds a `glob` that matches it, lists its `folder` (tests only, and only with the `action` create, move or
    delete), or uses its `shared` test code
  * `reason`: the line that shows it
* `ledgers(*paths, root=None, index=None, spec=None)`: each pin of these files in the repository, whatever a task says about it: a list of dicts with
  the pinned `path`, and the `file`, the `line`, the old `value` and the `text` of the pin. The files of the plan `spec` are left out.

`notes` receives each line that is no finding: an output of another task that holds the old name, a file whose code names too many folders to
follow, and a test that can run a paid program. Such a test is left out of `readers`.

What `search_changes` searches, for each change that has an old text and leaves none of it (so not `add`, `copy` and `design`):

* `search`, line by line as a regular expression. For `rename` and `change signature` the default is the definition that `old` names, as for a
  removed one, and without such a definition the name in `old` as a whole word.
* each pattern of an answer to the question `described-where` about the change, like a typed `search`.
* each name in `old` that `new` no longer holds. A plain word counts when it is the whole `old`, or when `old` holds its definition. A member of a
  class is searched behind a dot, and a renamed one also as a keyword, as an override and in `getattr` in code of the same language. `plan_definitions.py` says what a definition is. When the change takes the definition away, only another one in the edited
  file keeps the name, and a file that clearly uses the definition of another file is left out. When it takes only a use away, the name is not gone
  while the edited file still holds it or another file defines it.
* in tests also `old` itself, unless `new` holds it, and the name of the edited file with a line number.
* the path of each file that the task deletes or moves.

A `move` inside one file takes nothing away. A `split` or `merge` inside one file takes the old text away only when `new` holds the text in its new form.

The searched files are the tracked and the new files of the repository of `root` and of the repository of each file in `home`, the files below
the plans folder, and `new` and `holds` of the other tasks. The files of the plan itself are left out, because the build writes them from the spec.

What nobody can see here: a path that a program builds when it runs, a folder that a test takes from a call of another program, and a searched
text that is no literal.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import ast
import builtins
import json
import os
import posixpath
import re
import textwrap
from collections import namedtuple
from concurrent.futures import ThreadPoolExecutor
from itertools import pairwise
from pathlib import Path

import plan_fields as pf
from lint_verification_gates import SEVERITY_ERROR
from plan_checks import finding, short
from plan_code_paths import _called, _Code, _covers, _glob_form
from plan_definitions import (
    DATA,
    DOCUMENTS,
    _behind_dot,
    _whole,
    beside_in,
    carriers,
    family,
    free_in,
    meaning,
    name_in,
    names_of,
    old_or_new,
    renamed,
    symbol_in,
    taken,
    taken_out,
    without_dot,
)
from plan_ledgers import edited_files, pins, warnings_of
from plan_paid_calls import _parsed, paid_call
from plan_program_texts import _language
from plan_reach import PYTHON_TESTS, SCRIPT_TESTS, SETUP_RE, Reach

LEAVES_OLD = ("add", "copy", "design")  # the kinds that take no text away
RENAMES = ("rename", "change signature")
RELOCATES = ("move", "split", "merge")
PLACES = ("remove", *RELOCATES)  # their `old` can name a place, whose words are no names that go away
TEST_FOLDER_RE = re.compile(r"(?:^|/)(?:tests?|__tests__|specs?)/")
FILE_ENDING = r"\.(?:py|sh|bash|ps1|[cm]?[jt]sx?|sql|md|txt|rst|csv|tsv|jsonl?|ya?ml|toml|ini|cfg|xml|html?|css)"
FILE_RE = re.compile(rf"(?<![\w.-])(?:[\w.-]+[/\\])*[\w.-]*\w{FILE_ENDING}(?![\w-]|\.\w)")
OPTION_RE = re.compile(r"(?<![\w-])--[A-Za-z][\w-]*\w")
WORD_RE = re.compile(r"(?<![\w.-])[A-Za-z_]\w*(?![\w-])")
JOINT = r"(?:[/\\]{1,2}|[\"']\s*[,/]\s*[rfbu]?[\"'])"  # what stands between two folders of a path in a text or in code
# What stands between two lines of a text: its line ends, blank lines included. Code spells one as a sign or as a new text, and it can indent the
# next line. No two parts of the pattern can take the same sign, so a long run of blank lines costs one walk.
LINE_ENDS = r"(?:[^\S\n]|[\"']|[rfbu](?=[\"']))*(?:\\n|\n)(?:\\n|\s|[\"']|[rfbu](?=[\"']))*"
WILD_RE = re.compile(r"[\w./{}\\ $-]*\*[\w.*?\[\]{}/\\-]*")
LISTS_RE = re.compile(r"glob|iterdir|listdir|scandir|walk\(")
READS_DIR_RE = {"script": re.compile(r"\b(?:readdir|opendir)(?:Sync)?\("), "shell": re.compile(r"(?:^|[;&|(])\s*ls\s", re.MULTILINE)}
SHAPED = r"[a-zA-Z0-9]_+[a-zA-Z0-9]|[a-z][A-Z]"  # what no plain word holds
NO_NAMES = {"true", "false", "none", "null", "yes", "off", "not"}

# One search of a change: the change as `Change`, the text that a message shows, the compiled form, a text that each hit holds or None, whether
# only a whole line can decide, whether it runs in tests only, the name that may still stand elsewhere, or None, and whether the change takes its
# definition away, which is "" or the full name. `gone` is (a file that goes, the verb, the pattern of `old_or_new` or None).
# `code` is the only language that it reads, or "".
Job = namedtuple("Job", "change shown form quick careful tests name taken gone code", defaults=(None, False, False, None, "", None, ""))
# `homes` maps each path of a file with the change to the path that the file has behind the task.
Change = namedtuple("Change", "at row up homes repos dismissed")
Row = namedtuple("Row", "path how reason line names", defaults=(frozenset(),))


def is_test(name):
    base = posixpath.basename(name)
    return bool(PYTHON_TESTS.fullmatch(base) or SCRIPT_TESTS.fullmatch(base) or SETUP_RE.fullmatch(base) or TEST_FOLDER_RE.search(name))


def _typed(path):
    """A typed path without the quotes around it."""
    return path.strip().strip("`\"'").strip()


# ---- the files

class _Index:
    """The files of the repositories that a search reads. It reads each file of code once."""

    def __init__(self, root, config=None):
        self.root, self.config = Path(os.path.abspath(root)), config or {}
        self.reach, self.listed, self.texts, self.codes, self.paid = Reach(self.root), {}, {}, {}, {}
        self._bases, self._based_on = {}, None  # the names of the files, and the number of the listed folders that they come from

    def key(self, path):
        """The path of a file from the root."""
        path = os.path.expanduser(_typed(path).replace("\\", "/"))
        return pf._from_root(os.path.abspath(path), self.root) if os.path.isabs(path) else posixpath.normpath(path)

    def repository(self, name):
        return pf.repository_of(self.root / name)

    def files(self, folder):
        """The files that git tracks or does not ignore below a folder, as paths from the root, or None when git does not answer."""
        if folder not in self.listed:
            names = pf._git(folder, "ls-files", "-z", "-c", "-o", "--exclude-standard")
            above = pf._from_root(folder, self.root)
            inside = f"{self.root.relative_to(folder).as_posix()}/" if self.root != folder and self.root.is_relative_to(folder) else ""
            found = None if names is None else [name if above == "." else name[len(inside):] if inside and name.startswith(inside) else
                                                posixpath.relpath(f"/{name}", f"/{inside}") if inside else f"{above}/{name}" for name in dict.fromkeys(names)]
            self.listed[folder] = found
        return self.listed[folder]

    def walked(self, folder):
        names = []
        for above, below, files in os.walk(folder):
            below[:] = [name for name in below if name not in (".git", "node_modules", "__pycache__")]
            names += [pf._from_root(os.path.join(above, name), self.root) for name in files]
        return names

    def searched(self, repositories, spec):
        """Each file to search: those of the repositories and those below the plans folder, without the files of this plan."""
        names = {name: None for folder in repositories for name in self.files(folder) or ()}
        plans = self.config.get("_plans_dir")
        if plans and Path(plans).is_dir():
            plans = Path(os.path.abspath(plans))
            names.update(dict.fromkeys((self.files(plans) if pf.repository_of(plans) else None) or self.walked(plans)))
            place, own = pf._from_root(plans, self.root), str(spec.get("plan_name"))
            ours = (f"{place}/{own}", f"{place}/Plan-Build/{own}")
            return [name for name in names if not _covers(ours, name)]
        return list(names)

    def read(self, name):
        """The text of a file with plain line ends, or None for a file that is gone or holds no text."""
        try:
            data = (self.root / name).read_bytes()
        except OSError:
            return None
        if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
            return data.decode("utf-16", errors="replace").replace("\r\n", "\n")
        if b"\0" in data[:8000]:
            return None
        try:
            return data.decode("utf-8-sig").replace("\r\n", "\n")
        except UnicodeDecodeError:
            return data.decode("latin-1").replace("\r\n", "\n")

    def texts_of(self, names):
        """(the name, the text) of each file that holds a text. Several threads read, because the disk is the slow part."""
        with ThreadPoolExecutor(16) as pool:
            for k in range(0, len(names), 512):  # a part at a time, so that no call holds a whole repository in memory
                yield from ((name, text) for name, text in zip(names[k:k + 512], pool.map(self.read, names[k:k + 512]), strict=True) if text is not None)

    # -- code

    def code(self, near):
        """{name: (text, language)} of each test and script in the repository of the root and in that of a path."""
        from plan_program_texts import LANGUAGES, _language
        found = {}
        for folder in dict.fromkeys((self.repository(""), self.repository(near))):
            names = self.files(folder) if folder else None
            for name in names if names is not None else self.walked(folder or self.root):
                ending = posixpath.splitext(name)[1].lower()
                if name not in self.texts:
                    text = self.read(name) if ending in LANGUAGES or not ending else None
                    self.texts[name] = (text, _language(name, text)) if text else (None, "")
                if self.texts[name][1]:
                    found[name] = self.texts[name]
        return found

    def bases(self):
        """{the last part of a path: the paths} of all listed files."""
        count = sum(names is not None for names in self.listed.values())
        if self._based_on != count:
            self._bases, self._based_on = {}, count
            for name in dict.fromkeys(name for names in self.listed.values() for name in names or ()):
                self._bases.setdefault(posixpath.basename(name), []).append(name)
        return self._bases

    def form(self, path):
        """The pattern of a text that names a file: as many of its folders as tell it from the other files."""
        parts = [part for part in path.split("/") if part not in ("..", "")]
        others = [f"/{name}" for name in self.bases().get(parts[-1], ()) if name != path]
        size = next((k for k in range(1, len(parts) + 1) if not any(name.endswith("/" + "/".join(parts[-k:])) for name in others)), 0)
        front = r"(?<![\w.-])" if size else r"(?<![\w./\\-])"
        return front + JOINT.join(map(re.escape, parts[-size:] if size else parts)) + r"(?![\w-]|\.\w)"

    def module(self, name):
        """The `_Code` of a Python file, or None."""
        if name not in self.codes:
            text = self.texts[name][0] if name in self.texts else self.read(name)
            self.codes[name] = _Code(self, name, _parsed(text)) if text and _parsed(text) else None
        return self.codes[name]

    def spots(self, name, value):
        """The paths that a value of the code in a file can mean. A relative one starts at the root or at the top of the repository."""
        _kind, anchored, path = value
        if anchored:
            return [path]
        if os.path.isabs(path):
            return [self.key(path)]
        top = self.repository(posixpath.dirname(name))
        return [posixpath.normpath(path)] + ([posixpath.normpath(posixpath.join(pf._from_root(top, self.root), path))] if top else [])

    def pays(self, test):
        """`path:line` of a paid call that a test can run, or None."""
        if test not in self.paid:
            self.paid[test] = paid_call(test, reach=self.reach)
        return self.paid[test]


# ---- the readers of a file

def _line_at(text, at):
    """(the number, the text) of the line at a place in a text."""
    start = text.rfind("\n", 0, at) + 1
    return text.count("\n", 0, at) + 1, text[start:].split("\n", 1)[0].strip()


def _row(path, how, text, line, names=frozenset()):
    return Row(path, how, text.split("\n")[line - 1].strip(), line, frozenset(names))


def _import_line(index, name, text, language, path):
    """The number of the line that imports a file, or None."""
    from plan_program_texts import _imports, _modules_of
    stem = posixpath.splitext(posixpath.basename(path))[0]
    stem = posixpath.basename(posixpath.dirname(path)) if stem == "__init__" else stem
    if not stem or not re.search(rf"(?<!\w){re.escape(stem)}(?!\w)", text):
        return None
    if language == "python":
        if not path.endswith(".py"):
            return None
        tree, folder, bare = _parsed(text), posixpath.dirname(name), path.removesuffix(".py").removesuffix("/__init__")
        modules = [own for own in (dict.fromkeys(_imports(tree)) if tree else ()) if stem in own.split(".")]
        modules += re.findall(rf"import_module\(\s*[\"']((?:\w+\.)*{re.escape(stem)})[\"']", text)
        found = {own: [file for file in index.reach._imported(own, folder) if file] for own in modules}
        if not any(path in files or (not files and "." in own and f"/{bare}".endswith("/" + own.replace(".", "/"))) for own, files in found.items()):
            return None
        at = re.search(rf"^[ \t]*(?:from|import)\b[^\n]*(?<!\w){re.escape(stem)}(?!\w)", text, re.MULTILINE)
    else:
        if path not in _modules_of(name, text, ()):
            return None
        at = re.search(rf"[\"'][^\"'\n]*(?<!\w){re.escape(stem)}(?!\w)[^\"'\n]*[\"']", text)
    return _line_at(text, (at or re.search(rf"(?<!\w){re.escape(stem)}(?!\w)", text)).end() - 1)[0]


def _wild_line(text, language, path):
    """The number of the line with a typed pattern that names a folder of the path and matches it, or None."""
    from plan_program_texts import STRING_RE
    if "*" not in text:
        return None
    folders = set(path.split("/")[:-1])
    if not any(folder in text for folder in folders):
        return None
    found = WILD_RE.finditer(text) if language == "shell" else (own for part in STRING_RE.finditer(text) if "*" in part[0] for own in [re.compile(WILD_RE.pattern).fullmatch(text, part.start() + 1, part.end() - 1)] if own)
    for own in found:
        pattern = re.sub(r"\$?\{[^{}]*\}|\$\w+", "*", own[0].strip().replace("\\", "/")).removeprefix("./")
        fixed = [part for part in pattern.split("/")[:-1] if part and "*" not in part]
        if fixed and set(fixed) & folders and ".*" not in pattern.replace("/.*", "") and re.fullmatch(rf"(?:.*/)?{_glob_form(pattern.lstrip('*/') if pattern.startswith('*/') else pattern)}", path):
            return _line_at(text, own.start())[0]
    return None


def _family(index, path):
    """The other files beside a path that share its ending and the begin of its name."""
    folder, base = posixpath.split(path)
    ending = posixpath.splitext(base)[1]

    def begin(name):
        return posixpath.commonprefix([name, base]).removeprefix("test_")

    return {name for name, paths in index.bases().items() if name != base and posixpath.splitext(name)[1] == ending and len(begin(name)) > 2
            and any(posixpath.dirname(own) == folder for own in paths)}


def _pinned_line(text, base, family):
    """The number of the line with a list that holds two files of a family, whose common begin a new name shares, or None."""
    if sum(name in text for name in family) < 2 or not (tree := _parsed(text)):
        return None
    for node in ast.walk(tree):
        parts = node.keys if isinstance(node, ast.Dict) else node.elts if isinstance(node, (ast.List, ast.Tuple, ast.Set)) else ()
        names = [posixpath.basename(own.value) for own in parts if isinstance(own, ast.Constant) and isinstance(own.value, str)]
        held = [name for name in names if name in family]
        common = posixpath.commonprefix(held)
        if len(set(held)) > 1 and len(held) == len(names) and len(common.removeprefix("test_")) > 2 and base.startswith(common):
            return node.lineno
    return None


def _fixtures(tree):
    """{name: (the names of its parameters, whether each test uses it)} of the fixtures of a file."""
    found = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for own in node.decorator_list:
                if re.match(r"(?:\w+\.)?fixture\b", told := ast.unparse(own)):
                    named = re.search(r"\bname='(\w+)'", told)
                    found[named[1] if named else node.name] = ({one.arg for one in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)}, "autouse=True" in told)
    return found


def _with_needed(names, fixtures):
    """The fixtures of a file behind these names, and those that they need in their turn."""
    found, ahead = set(), [name for name in names if name in fixtures]
    while ahead:
        name = ahead.pop()
        if name not in found:
            found.add(name)
            ahead += [own for own in fixtures[name][0] if own in fixtures]
    return found


def _shared_rows(index, path, code):
    """A row for each test that uses the shared test code of a file. `names` holds what it uses of it."""
    if not is_test(path) or path not in code:
        return []
    text, language = code[path]
    folder, base, rows = posixpath.dirname(path), posixpath.basename(path), []
    if SETUP_RE.fullmatch(base):
        fixtures = _fixtures(_parsed(text)) if language == "python" and _parsed(text) else {}
        always = {name for name, (_needs, each) in fixtures.items() if each} | ({"*"} if language != "python" or re.search(r"^def pytest_", text, re.MULTILINE) else set())
        for name, (own, own_language) in code.items():
            if name == path or not is_test(name) or not (folder == "" or name.startswith(f"{folder}/")) or (own_language == "python") != (language == "python"):
                continue
            tree = _parsed(own) if own_language == "python" else None
            used, local = {}, _fixtures(tree) if tree else {}
            for node in ast.walk(tree) if tree else ():
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    used.update({one.arg: one.lineno for one in reversed([*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]) if one.arg not in used})
                elif isinstance(node, ast.Call) and _called(node) in ("usefixtures", "getfixturevalue"):
                    used.update({one.value: one.lineno for one in node.args if isinstance(one, ast.Constant) and one.value not in used})
            used = {key: line for key, line in used.items() if key in fixtures and key not in local}
            if used:
                rows.append(_row(name, "shared", own, min(used.values()), _with_needed([*used, *always], fixtures) | (always & {"*"})))
            elif always:
                rows.append(Row(name, "shared", f"{path} runs for each test below its folder", 1, frozenset(_with_needed(always, fixtures) | (always & {"*"}))))
        return rows
    for name, (own, own_language) in code.items():
        if name != path and is_test(name) and (line := _import_line(index, name, own, own_language, path)):
            tree = _parsed(own) if own_language == "python" else None
            stem = posixpath.splitext(base)[0]
            names = {one.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) for one in node.names} if tree else {"*"}
            aliases = {one.asname or one.name.split(".")[-1] for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom)) for one in node.names if one.name.split(".")[-1] == stem} if tree else set()
            names |= {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute) and ast.unparse(node.value).split(".")[-1] in aliases} if tree else set()
            rows.append(_row(name, "shared", own, line, names))
    return rows


def _readers(index, path, action, notes=None, hows=("names", "imports", "glob", "folder", "shared"), paid=False):
    code, rows = index.code(path), []
    folder, base = posixpath.split(path)
    named = re.compile(index.form(path))
    family = _family(index, path) if "folder" in hows and action != "edit" else ()
    for name, (text, language) in code.items():
        if name == path:
            continue
        if "names" in hows and base in text and (hit := named.search(text)):
            rows.append(_row(name, "names", text, _line_at(text, hit.start())[0]))
        if "imports" in hows and (line := _import_line(index, name, text, language, path)):
            rows.append(_row(name, "imports", text, line))
        if "glob" not in hows and ("folder" not in hows or action == "edit"):
            continue
        module = index.module(name) if language == "python" and LISTS_RE.search(text) else None
        listed = module.lists(path, folder) if module else None
        for spot in sorted(module.cut) if module and not listed else ():
            _note(notes, f"{name} lists a folder, and {spot} names more places than this search follows, so nobody knows whether it lists {path}. Read it by hand")
        if not listed and language in READS_DIR_RE and is_test(name) and folder and (hit := READS_DIR_RE[language].search(text)) and re.search(rf"[\"'/\\]{re.escape(posixpath.basename(folder))}[\"'/\\]", text):
            listed = _line_at(text, hit.start())[0], False
        wild = listed[0] if listed and listed[1] else _wild_line(text, language, path)
        if wild and "glob" in hows:
            rows.append(_row(name, "glob", text, wild))
        if "folder" in hows and action != "edit" and is_test(name) and (line := wild or (listed and listed[0]) or _pinned_line(text, base, family)):
            rows.append(_row(name, "folder", text, line))
    if "shared" in hows:
        rows += _shared_rows(index, path, code)
    kept = []
    for row in sorted(rows, key=lambda row: (row.path, row.how)):
        if not paid and is_test(row.path) and (spot := index.pays(row.path)):
            _note(notes, f"{row.path} reads {path} and reaches a paid program at {spot}, so no check runs this test. Run it by hand when its result matters")
        else:
            kept.append(row)
    return kept


def _note(notes, line):
    if notes is not None and line not in notes:
        notes.append(line)


def readers(path, *, root=None, action="edit", notes=None, index=None):
    """The tests and scripts that read a file: [{"path", "how", "reason"}]. `action` is that of the output."""
    index = index or _Index(root or Path.cwd())
    return [{"path": row.path, "how": row.how, "reason": row.reason} for row in _readers(index, index.key(path), action, notes)]


def ledgers(*paths, root=None, index=None, spec=None):
    """The pins of these files: [{"path", "file", "line", "value", "text"}], sorted by file and line."""
    index = index or _Index(root or Path.cwd())
    return pins(index, [index.key(path) for path in paths], spec or {})


# ---- the searches of a change

def _names_of(text):
    """{a name in a text: its pattern}: the names of files, the options, and the words that no plain sentence holds."""
    found = {name.replace("\\", "/"): rf"(?<![\w-]){re.escape(name)}(?![\w-])" for name in FILE_RE.findall(text)}
    rest = OPTION_RE.sub(" ", FILE_RE.sub(" ", text))
    found.update({name: rf"(?<![\w-]){re.escape(name)}(?![\w-])" for name in OPTION_RE.findall(text)})
    for hit in WORD_RE.finditer(rest):
        name = hit[0]
        if name not in dir(builtins) and not re.fullmatch(r"_+\w*__", name) and (re.search(SHAPED, name) or rest[hit.end():hit.end() + 1] == "("):
            found[name] = rf"\b{re.escape(name)}\b"
    return found


def _leaves(change, path):
    """A `move`, `split` or `merge` takes its text out of this file: `new` names another file, or the text has a second home."""
    own = {path, change.homes.get(path, path)}
    if named := [name.replace("\\", "/").removeprefix("./") for name in FILE_RE.findall(_said(change, "new"))]:
        return not any(f"/{one}".endswith(f"/{name}") for one in own for name in named)
    return any(home not in own and behind not in own and is_test(home) == is_test(path) for home, behind in change.homes.items())


def _rewritten(change):
    """`new` of a `split` or `merge` holds the text in its new form, and not only the place: most words of `old` stand in it."""
    words, new = re.findall(r"\w+", _said(change, "old").lower()), set(re.findall(r"\w+", _said(change, "new").lower()))
    return change.row.get("kind") in ("split", "merge") and 2 * sum(word in new for word in words) > len(words)


def _keeps(change):
    """The change leaves its text in the same file."""
    return change.row.get("kind") in RELOCATES and bool(change.homes) and not _rewritten(change) and not any(_leaves(change, home) for home in change.homes)


def _gone(change, old, new, index, changes):
    """{a name: (its pattern, whether it can stand elsewhere, the full name of its definition that goes or "")} for each name in `old` that `new` no
    longer holds."""
    kind, bare, symbol = change.row.get("kind"), old.strip().strip("`").strip(), symbol_in(old)
    if kind == "move" and _keeps(change):
        return {}
    names = {} if symbol and "." in symbol else _names_of(old if new and kind not in PLACES else bare if not re.search(r"\s", bare) else "")
    if re.fullmatch(r"(?!\d)[\w$]+", bare) and bare.lower() not in NO_NAMES:
        names.setdefault(bare, _whole(bare))
    texts = {home: index.read(home) or "" for home in change.homes}
    if kind in RENAMES:
        found = {name: (form, False, "") for name, form in names.items() if not re.search(form, new.replace("\\", "/"))}
        for own in sorted({own for home, text in texts.items() for own in renamed(text, home, old, name_in(old, home))}, reverse=True):
            owner, _dot, last = own.rpartition(".")
            if kind != "rename" or not re.search(_whole(last), new):
                found[last] = _behind_dot(last) if owner else _whole(last), True, own
        return found
    takes, full = {home: taken(text, home, old) for home, text in texts.items()}, {}
    for own in sorted({own for held in takes.values() for own in held}):
        owner, _dot, last = own.rpartition(".")
        plain = not re.search(SHAPED, last)
        if re.fullmatch(r"__\w+__", last) or last.lower() in NO_NAMES or (
                owner and not symbol and plain and any(owner in held for held in takes.values()) and not re.search(_whole(owner.rpartition(".")[2]), new)):
            if not symbol:
                names.pop(last, None)
            continue  # the search for a class finds the users of its methods too
        if owner and plain and not symbol:
            names[last] = _behind_dot(last)  # `def load(` in the text is no plain use of the word
        names.setdefault(last, _behind_dot(last) if owner and (not symbol or "." in symbol) else _whole(last))
        full.setdefault(last, own)
    beside = [other for other in changes if other is not change and other.up["task"] is change.up["task"] and set(other.homes) & set(change.homes)]
    found = {}
    for name, form in names.items():
        if re.search(_whole(name) if name in full else form, new.replace("\\", "/")):
            continue
        if own := full.get(name):
            stays = any(own in held.tops or own in held.members for home, text in texts.items() if own not in takes[home] for held in [names_of(text, home)]
                        if not any(own in taken(text, home, _said(other, "old")) for other in beside if other.row.get("kind") not in LEAVES_OLD))
            stays = stays or any(carriers(names_of(textwrap.dedent(_said(other, "new").strip("\n")), home), name) for other in beside for home in list(other.homes)[:1])
        else:
            left = sum(len(re.findall(form, text)) for text in texts.values())
            stays = left > sum(len(re.findall(form, _said(other, "old"))) - len(re.findall(form, _said(other, "new"))) for other in (change, *beside))
            stays = stays or (re.search(FILE_ENDING + "$", name) and (index.root / name).is_file() and name not in change.homes)
        if not stays:
            found[name] = form, True, own or ""
    return found


def _said(change, key):
    from scaffold_plan import _is_text
    return pf._plain(change.row[key], change.up) if _is_text(change.row.get(key)) else ""


def _described(spec, own):
    """{the id of a change: the patterns that an answer to `described-where` gives for it}."""
    from plan_question_types import answers_to, rows_of
    from plan_questions_omissions import described_in
    found, answers = {}, answers_to(spec, "described-where")
    for where, up, _id, _outputs in own if answers else ():
        for k, row in enumerate(rows_of(up["task"], "changes")):
            found[id(row)] = [pattern for _about, place, text in answers if place == f"{where}.changes[{k}]" for pattern in described_in(pf._plain(text, up))[0]]
    return found


def _jobs(change, index, changes, refuse, described=()):
    """The searches of one change. `described` holds the patterns of an answer. `refuse` takes a typed pattern that cannot run, its fault and where it stands."""
    from plan_search_words import _python_re
    old, new, kind = _said(change, "old"), _said(change, "new"), change.row.get("kind")
    jobs, search, gone = [], _said(change, "search"), _gone(change, old, new, index, changes) if old else {}
    defined, own = next(((name, own) for name, (_form, _elsewhere, own) in gone.items() if own and kind in RENAMES), (None, ""))
    for typed, place in dict([*((pattern, "the answer to `described-where`") for pattern in described), *([(search, "`search`")] if search else [])]).items():
        try:
            form = re.compile(_python_re(typed, {"P"}, "rg"), re.MULTILINE)
            re.compile(typed if "[:" not in typed else form.pattern)
            if form.search(""):
                refuse(typed, "it also matches an empty text, so it finds each line. Type a pattern that holds the old name", place)
            else:
                jobs.append(Job(change, typed, form, None, re.search(r"\(\?|\\[AZz]", typed) is not None, name=defined, taken=own))
        except (re.error, OverflowError) as exc:
            refuse(typed, f"it is no valid regular expression ({exc}). Put a backslash before each sign that stands for itself, such as `{_whole(typed).replace(chr(92) + 'b', '')}`", place)
    if not search and kind in RENAMES and old and not own:
        name = name_in(old, next(iter(change.homes), ""))
        jobs.append(Job(change, _whole(name), re.compile(_whole(name)), name if "\n" not in name else None))
    known = {job.shown for job in jobs}
    for name, (form, elsewhere, own) in gone.items():
        if form not in known:
            known.add(form)
            jobs.append(Job(change, form, re.compile(form), name, name=name if elsewhere else None, taken=own))
            home = next(iter(change.homes), "")
            if kind in RENAMES and "." in own and (code := _language(home, index.read(home) or "")):
                jobs.append(Job(change, without_dot(name), re.compile(without_dot(name)), name, name=name, taken=own, code=code))
    text = old.strip()
    if len(re.findall(r"[^\W\d_]", text)) > 2 and text.lower() not in NO_NAMES and not _keeps(change):
        parts = [re.escape(line.strip()).replace(r"\ ", " ").replace('"', r'\\?"').replace("'", r"\\?'") for line in text.split("\n") if line.strip()]
        form = (r"\b" if re.match(r"\w", text) else "") + LINE_ENDS.join(parts) + (r"\b" if re.search(r"\w$", text) else "")
        if form not in known and not re.search(form, new):
            jobs.append(Job(change, form, re.compile(form), None, tests=True))
    for home in change.homes:
        base = posixpath.basename(home)
        form = rf"(?<![\w.-]){re.escape(base)}(?::|#L|[\"'`]?\s*,\s*|[\"'`]?,?\s+(?:at\s+)?line\s+)\d+\b"
        if (index.root / home).is_file():
            jobs.append(Job(change, form, re.compile(form), base, tests=True))
    return jobs


def _hits(job, text):
    """[(the number, the text)] of the lines with a hit."""
    if job.gone and job.gone[2] and job.quick in text:  # a file that names the new place already is no user of the old one
        rows = text.split("\n")
        return [(k, rows[k - 1].strip()) for k, _line in _hits(job._replace(gone=None), re.sub(job.gone[2], lambda hit: hit[0] if hit[1] else re.sub(r"[^\n]", " ", hit[0]), text))]
    if (job.quick and job.quick not in text) or (not job.careful and not job.form.search(text)):
        return []
    if "\\n" in job.form.pattern:
        return list(dict.fromkeys(_line_at(text, hit.start()) for hit in job.form.finditer(text)))
    return [(k, line.strip()) for k, line in enumerate(text.split("\n"), 1) if job.form.search(line)]


def _entries(name, kind="dismiss"):
    entry = json.dumps({"path": name, "why": "<why it stays as it is>"}, ensure_ascii=False)
    out = json.dumps({"path": name, "action": "edit"}, ensure_ascii=False)
    return f"Add `{out}` to `outputs` and change the file in this task, or add `{entry}` to `dismiss` of the change"


def _shown(lines):
    told = [f"{number}: {text[:160]}" for number, text in lines[:20]]
    return "; ".join(told) + (f"; and the lines {', '.join(str(number) for number, _text in lines[20:])}" if len(lines) > 20 else "")


class _Tasks:
    """The tasks of the plan, and the files that each one names in its outputs."""

    def __init__(self, spec, config, root, index):
        import scaffold_plan as sp
        self.index, self.ups = index, []
        # The empty sprint at the end is the place after the last task, where each output of version 1 is known.
        walk = list(pf._walk({**spec, "sprints": [*sp._rows(spec, "sprints"), {"sessions": []}]}, config, root))
        for kind, where, up in walk:
            if kind == "task":
                self.ups.append((where, up, sp._numbered_id(up, up["task"]), self._outputs(up)))
        self.old = [(act.key, act.task) for act in walk[-1][2]["site"].acts if act.kind == "name"]

    def _outputs(self, up):
        """[(the path, the output)] with the old path of a move and the parts of a split."""
        import scaffold_plan as sp
        return [(self.key(path, up), out) for out in sp._rows(up["task"], "outputs") if sp._is_text(out.get("path"))
                for path in (out["path"], out.get("moved_from"), *sp._split_paths(out)) if sp._is_text(path)]

    def key(self, path, up):
        import scaffold_plan as sp
        return self.index.key(sp._file_key(_typed(pf._plain(path, up)), up))

    def changes(self, where, up, outputs):
        import scaffold_plan as sp
        for at, row in sp._located(up["task"], "changes", short(where)):
            named = {id(out) for out in sp._home_outputs(row, up["task"], up)}
            homes = {key: self.key(out["path"], up) if key == self.key(str(out.get("moved_from") or out["path"]), up) else key for key, out in outputs if id(out) in named}
            dismissed = [self.key(one["path"], up) for one in sp._rows(row, "dismiss") if sp._is_text(one.get("path"))]
            repos = list(dict.fromkeys(filter(None, (self.index.repository(name) for name in ("", *homes)))))
            yield Change(at, row, up, homes, repos, dismissed)

    def going(self, own, changes):
        """(the output, the change, the path, the verb, the pattern of `old_or_new` or None) of each file that a task deletes or moves."""
        import scaffold_plan as sp
        where, up, _id, outputs = own
        fields = {id(out): at for at, out in sp._located(up["task"], "outputs", short(where))}
        for path, out in outputs:
            action = out.get("action")
            if action == "delete" or (action == "move" and sp._is_text(out.get("moved_from")) and path == self.key(out["moved_from"], up)):
                homed = next((change for change in changes if path in change.homes), None)
                dismissed = [key for change in changes for key in change.dismissed]
                repos = list(dict.fromkeys(filter(None, (self.index.repository(name) for name in ("", path)))))
                change = Change(homed.at if homed else fields.get(id(out), short(where)), homed.row if homed else out, up, {path: path}, repos, dismissed)
                below = [name for names in self.index.listed.values() for name in names or () if name.startswith(f"{path}/")]
                for gone in dict.fromkeys(below or [path]):
                    place = f"{self.key(out['path'], up)}{gone[len(path):]}"
                    yield change, gone, f"{action}s", old_or_new(gone, place, JOINT) if action == "move" else None

    def owner(self, name, task):
        """The id of another task that has this file as an output, or None."""
        return next((own for _where, up, own, outputs in self.ups if up["task"] is not task and _covers([key for key, _out in outputs], name)),
                    next((own for key, own in self.old if _covers([key], name)), None))

    def planned(self):
        """(the path, the text, the id, the task) of each text that a task puts into a file."""
        import scaffold_plan as sp
        for where, up, own, outputs in self.ups:
            for change in self.changes(where, up, outputs):
                if text := _said(change, "new"):
                    yield from ((home, text, own, up["task"]) for home in change.homes)
            for key, out in outputs:
                yield from ((key, pf._plain(part["name"], up), own, up["task"]) for part in sp._rows(out, "holds") if sp._is_text(part.get("name")))


def search_changes(spec, session, *, root=None, notes=None):
    """The findings about the changes of one session. The docstring of the file names their form."""
    from scaffold_plan import _found_config
    if pf.version_of(spec, session) != 2:
        return []
    root = Path(os.path.abspath(root or Path.cwd()))
    config = _found_config(root)
    index = _Index(root, config)
    tasks = _Tasks(spec, config, root, index)
    own = [row for row in tasks.ups if row[1]["session"] is session] or [row for row in tasks.ups if row[1]["session"] == session]
    name = pf._session_id(own[0][1]["sprint"], session) if own else ""
    found = {}

    def add(check, change_at, file, lines, message, command=""):
        """One finding for a change and a file. A second reason for the same file joins the first."""
        key = (check, change_at, file, message if not file else "")
        if key in found:
            found[key]["message"] += f" {message[0].upper()}{message[1:]}"
            found[key]["line"] = min(found[key]["line"], *lines)
        else:
            found[key] = finding(check=check, severity=SEVERITY_ERROR, message=message, file=file, line=min(lines, default=1), command=command, field=change_at, session=name or "")

    changes = {id(row[1]["task"]): list(tasks.changes(*row[:2], row[3])) for row in own}
    folders = list(dict.fromkeys([index.repository(""), *(folder for rows in changes.values() for change in rows for folder in change.repos)]))
    if lost := next((folder or root for folder in folders if folder is None or index.files(folder) is None), None):
        add("old-name", "", "", [], f"git cannot list the files of {Path(lost).as_posix()}, so nobody searched the users of an old name. "
            + ("The folder lies in no git repository. Run `git init` there, or name the project folder" if folders[0] is None else "Run `git status` there, and settle what it reports"))
        return list(found.values())
    _old_names(index, tasks, spec, own, changes, add, notes)
    for row in own:
        _edited_tests(index, tasks, row, changes[id(row[1]["task"])], add, notes, lambda at, file: ("old-name", at, file, "") in found)
    pinned = warnings_of(ledgers(*edited_files(index, own), index=index, spec=spec), index, own, changes, name or "")
    return sorted([*found.values(), *pinned], key=lambda row: (row["file"], row["line"], row["field"]))


def _old_names(index, tasks, spec, own, changes, add, notes):
    """The findings `old-name`."""
    ids, outputs = {id(row[1]["task"]): row[2] for row in own}, {id(row[1]["task"]): [key for key, _out in row[3]] for row in own}
    jobs, described = [], _described(spec, own)
    for rows in changes.values():
        for change in rows:
            if change.row.get("kind") not in LEAVES_OLD:
                jobs += _jobs(change, index, rows, lambda typed, fault, place, at=change.at: add("old-name", at, "", [], f"{place} holds `{typed}`: {fault}", typed), described.get(id(change.row), ()))
    for row in own:
        for change, gone, told, place in tasks.going(row, changes[id(row[1]["task"])]):
            jobs.append(Job(change, index.form(gone), re.compile(index.form(gone)), posixpath.basename(gone), gone=(gone, told, place)))
    if not jobs:
        return
    places = {}  # the repositories of a file
    for folder in dict.fromkeys(folder for job in jobs for folder in job.change.repos):
        for name in index.searched([folder], spec):
            places.setdefault(name, set()).add(folder)
    hits, stays, uses = {}, set(), {}  # `stays` holds the searches for a name that only another file defines
    for name, text in index.texts_of(list(places)):
        folders = places[name]
        for k, job in enumerate(jobs):
            task = id(job.change.up["task"])
            if (job.tests and not is_test(name)) or (job.code and job.code != _language(name, text)) or folders.isdisjoint(job.change.repos) or _covers(outputs[task], name) or not (lines := _hits(job, text)):
                continue
            hits.setdefault((k, name), []).extend((number, line, "") for number, line in lines)
            if not job.name or posixpath.splitext(name)[1].lower() in DATA | DOCUMENTS:
                continue
            if job.taken:
                uses.setdefault(k, {})[name] = text, names_of(text, name)
            elif k not in stays and not is_test(name) and carriers(names_of(text, name), job.name):
                stays.add(k)
    doubts = {}  # {(a search, a file): the message about a name with two definitions}
    for k, held in uses.items():
        job, homes, owner = jobs[k], list(jobs[k].change.homes), jobs[k].taken.rpartition(".")[0].rpartition(".")[2]
        files = {name: names for at, rows in uses.items() if (jobs[at].change, jobs[at].name) == (job.change, job.name) for name, (_text, names) in rows.items()}
        kin = family(index, homes, owner) if owner and job.change.row.get("kind") in RENAMES else {}
        beside = {own for home in homes for own in beside_in(index.read(home) or "", home, _said(job.change, "old"), job.name)}
        others = {name: brings for name, names in files.items() if (brings := carriers(names, job.name) - kin.get(name, set()))}
        for name, (text, names) in held.items():
            means, free = meaning(index, (name, text, names), job.name, owner, homes, others, beside, kin)
            hits[(k, name)] = [row for row in hits[(k, name)] if row[0] not in free and not (means == "other" and job.name in row[1])]
            doubts[(k, name)] = means == ""
        for (at, name), lines in hits.items():
            if at == k and lines and others and doubts.get((k, name), True):
                doubts[(k, name)] = f"`{job.name}` has two definitions, in {homes[0]} and in {next(iter(others))}, and nobody can tell which one this file means"
    for name, text, other, task in tasks.planned():
        for k, job in enumerate(jobs):
            if task is not job.change.up["task"] and not (job.tests and not is_test(name)) and not _covers(outputs[id(job.change.up["task"])], name) and job.code in ("", _language(name, text)):
                free = free_in(index, name, text, job.name, job.taken, list(job.change.homes)) if job.code and job.name in text else ()
                hits.setdefault((k, name), []).extend((1, line, other) for number, line in _hits(job, text) if number not in free)
    merged = {}
    for (k, name), lines in sorted(hits.items()):
        job = jobs[k]
        if lines and k not in stays and not _covers(job.change.dismissed, name):
            _job, all_lines, said = merged.setdefault((id(job.change.row), name), (job, [], []))
            all_lines.extend(lines)
            said += [f"names {job.gone[0]}, which the task {job.gone[1]}"] if job.gone else []
            said += [text] if isinstance(text := doubts.get((k, name)), str) else []
    for (_change, name), (job, lines, said) in merged.items():
        change, task = job.change, job.change.up["task"]
        disk = sorted({(number, line) for number, line, other in lines if not other})
        planned = list(dict.fromkeys((other, line) for _number, line, other in lines if other))
        told = [f"holds what the change takes away: {_shown(disk)}"] if disk else []
        told += [f"gets it from the task {other}: {line[:160]}" for other, line in planned[:5]]
        told += dict.fromkeys(said)
        other = tasks.owner(name, task)
        if other and not is_test(name):
            _note(notes, f"{name} {' and '.join(told)}. It is an output of the task {other}, which has to update it for {change.at} of {ids[id(task)]}")
            continue
        late = f" The task {other} has it as an output, but a test has to change in the task that breaks it." if other else ""
        add("old-name", change.at, name, [number for number, _line in disk], f"{name} {' and '.join(told)}.{late} {_entries(name)}", job.shown)


def _edited_tests(index, tasks, own, changes, add, notes, is_told):
    """The findings `edited-test` for one task, and `old-name` for the code that imports a file which goes. A test that reaches a paid program breaks like
    each other one, so it counts here. `is_told(at, file)` says whether a change has a finding `old-name` for a file."""
    where, up, own_id, outputs = own
    task, named = up["task"], [key for key, _out in outputs]
    dismissed = [*named, *(key for change in changes for key in change.dismissed)]

    def refuse(at, path, row, told, check="edited-test"):
        if not _covers(dismissed, row.path):
            add(check, at, row.path, [row.line], f"{row.path} {told} (line {row.line}: {row.reason[:160]}). {_entries(row.path)}")

    for change, gone, told, _place in tasks.going(own, changes):
        for row in _readers(index, gone, "edit", hows=("imports",), paid=True):
            other = tasks.owner(row.path, task)
            if other and not is_test(row.path) and not _covers(dismissed, row.path):
                _note(notes, f"{row.path} imports {gone}, which the task {own_id} {told}. It is an output of the task {other}, which has to update it")
            else:
                refuse(change.at, gone, row, f"imports {gone}, which the task {told}", "old-name")
    from scaffold_plan import _located
    fields = {id(out): at for at, out in _located(task, "outputs", short(where))}
    for path, out in outputs:
        action, homed = out.get("action"), [change for change in changes if path in change.homes]
        at = homed[0].at if homed else fields.get(id(out), short(where))
        if action in ("create", "delete", "move"):
            told = {"create": "creates", "delete": "deletes", "move": "moves"}[action]
            for row in _readers(index, path, action, notes, hows=("folder",), paid=True):
                refuse(at, path, row, f"lists the folder of {path}, which the task {told}")
        if action in ("edit", "delete", "move") and is_test(path) and (index.root / path).is_file():
            rows = [row for row in _readers(index, path, "edit", hows=("shared",), paid=True) if not _covers(dismissed, row.path)]
            for change in homed if rows else ():
                labels = _altered(index, path, change)
                for row in rows if labels is None else [row for row in rows if row.names & (labels | {"*"})]:
                    shown = ", ".join(sorted(row.names & labels)) if labels else ""
                    refuse(change.at, path, row, f"uses {f'`{shown}` of ' if shown else ''}{path}, which the change alters")
        if action == "edit":
            _literals(index, tasks, path, at, task, changes, named, add, is_told)


def _altered(index, path, change):
    """The names of a file of shared test code that a change alters, or None when nobody can tell. An added name alters none."""
    text = index.read(path) or ""
    said = f"{_said(change, 'old')}\n{_said(change, 'new')}"
    tree = _parsed(text) if path.endswith(".py") else None
    if change.row.get("kind") == "add":
        return None if "autouse=True" in said else set()
    if tree is None:
        return None
    begin = text.find(_said(change, "old").strip()) if _said(change, "old").strip() else -1
    first = text.count("\n", 0, begin) + 1 if begin >= 0 else 0
    last = first + _said(change, "old").strip().count("\n")
    tops = [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
    around = {node.name for node in tops if first and min([node.lineno, *(own.lineno for own in node.decorator_list)]) <= last and first <= (node.end_lineno or node.lineno)}
    held = [names_of(textwrap.dedent(_said(change, key).strip("\n")), path) for key in ("old", "new")]
    defined = {name.rpartition(".")[2] for names in held for name in (*names.tops, *names.members)}
    names = around or {node.name for node in tops if node.name in defined or re.search(rf"(?<!\w){re.escape(node.name)}(?!\w)", said)
                       or (isinstance(node, ast.ClassDef) and any(getattr(own, "name", None) in defined for own in node.body))}
    fixtures = _fixtures(tree)
    names |= {name for name in fixtures if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", said)} if not around else set()
    return names or None


def _behind(text, change, path):
    """A text of a file as a change leaves it. One word, a path or `the whole file` in `old` says where the change works, so it takes no text out."""
    old, new, kind = _said(change, "old").strip(), _said(change, "new").strip(), change.row.get("kind")
    if kind in LEAVES_OLD or not re.search(r"\s", old) or re.fullmatch(r"the\s+(?:whole\s+)?file(?:\s+\S+)?", old):
        return text
    if kind in RELOCATES and not _rewritten(change):
        return taken_out(text, path, old) if _leaves(change, path) else text
    return taken_out(text, path, old, new, every=kind in RENAMES)


def _literals(index, tasks, path, at, task, changes, named, add, is_told):
    """Refuse a test that searches the edited file for a text which no file and no change holds, or which a change of the task takes out."""
    today = index.read(path)
    if today is None or any(key == path and out.get("made_by") for _where, _up, _id, outputs in tasks.ups for key, out in outputs):
        return  # a command writes the file, so nobody knows its text
    order = [id(row[1]["task"]) for row in tasks.ups]
    before = set(order[:order.index(id(task))])
    planned = [(text.replace("\r\n", "\n"), id(own) in before) for name, text, _id, own in tasks.planned() if name == path]
    # The text in front of this task, and behind each of its changes. What this task and the later ones write stands there in the end.
    states, later = [(None, [today, *(text for text, early in planned if early)])], [text for text, early in planned if not early]
    for change in changes:
        behind = [_behind(text, change, path) for text in states[-1][1]]
        if behind == states[-1][1] and change.row.get("kind") in RELOCATES and any(_leaves(change, home) for home in change.homes if home != path) and (
                path in change.homes or any(f"/{path}".endswith(f"/{name}") for name in FILE_RE.findall(_said(change, "new").replace("\\", "/")))):
            later.append(_said(change, "old"))  # the text arrives here
        if path in change.homes:
            states.append((change, behind))
    base = posixpath.basename(path)
    sources = [(name, at, index.module(name)) for name, (text, language) in index.code(path).items()
               if language == "python" and base in text and is_test(name) and not tasks.owner(name, None)]
    for change in changes:
        for home in change.homes if base in _said(change, "new") else ():
            tree = _parsed(textwrap.dedent(_said(change, "new"))) if is_test(home) and home.endswith(".py") else None
            sources += [(home, change.at, _Code(index, home, tree, index.module(home) if (index.root / home).is_file() else None))] if tree else []
    for name, field, code in sources:
        for literal, line in code.searches(path) if code else ():
            if any(literal in text for text in (*later, *states[-1][1])):
                continue
            taker = next((change for (_last, old), (change, new) in pairwise(states) if any(literal in text for text in old) and not any(literal in text for text in new)), None)
            if taker is None:
                number = line if name not in named else 1
                add("edited-test", field, name, [number], f"{name} searches {path} for `{literal[:160]}` (line {line}), and neither the file of today nor a change holds this text. "
                    f"Add the text to `new` of the change that writes it into {path}, or search a text that the file holds", literal)
            elif not _covers(taker.dismissed, name) and not is_told(taker.at, name):
                add("edited-test", taker.at, name, [line if name not in named else 1], f"{name} searches {path} for `{literal[:160]}` (line {line}), and the change takes this text out of the file. "
                    f"{_entries(name)}", literal)
