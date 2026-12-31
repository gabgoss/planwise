#!/usr/bin/env python3
"""The files that a command starts.

`reachable(command, *, root=None, folder="", powershell=False)` gives the files that a command starts, as paths from `root`: the scripts,
the test files, the `conftest.py` and setup files above each test file, and what these files import or start in their turn. A skill, an
agent, a workflow or a hook that `claude` or a typed tool call starts gives its installed text and the scripts that this text names. A file
outside `root` has its full path. Python code behind `-c`, in a here-document or in a here-string counts like a file, and a module behind `-m`
brings the `__init__.py` of each package above it. No command runs.

A folder, a glob and a script name are searched in the repository of `root` only. A file elsewhere counts when a command names it directly.

What nobody can see here: code that a pipe hands to Python, code of another language on the command line, the targets of `make` and the scripts of `package.json`, a name that a program builds when it runs, a command that
several lines put together, a plugin that the settings of a test runner load, and a module that code picks at run time and no text names.

`plan_paid_calls.py` says whether a test can start a paid program.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import ast
import glob
import itertools
import os
import posixpath
import re
import shlex
from itertools import pairwise
from pathlib import Path

import plan_fields as pf

PAID_COMMANDS = (
    r"\bclaude(\.exe)?\s[^|;&]*(-p|--print|--bg)(\s|$)",
    r"""["']claude(\.exe)?["']\s*,.*["'](-p|--print|--bg)["']""",
    r"--max-budget-usd\b",
    r"\b(Async)?(Anthropic|OpenAI)\(",
    r"\bapi\.(anthropic|openai)\.com\b",
    r"\bbedrock-runtime\b",
)
PROGRAM_PATTERNS = 2  # the number of patterns at the front that name a program

PLUGIN = Path(__file__).resolve().parent.parent
PYTEST_VALUES = {"-c", "-k", "-m", "-p", "-o", "-n", "-W", "--rootdir", "--confcutdir", "--ignore", "--ignore-glob", "--deselect", "--basetemp", "--junitxml", "--maxfail",
                 "--timeout", "--cov", "--dist", "--tb", "--durations", "--config-file", "--import-mode", "--log-file", "--log-level"}
PYTHON_TESTS = re.compile(r"test_.*\.py|.*_test\.py")
SCRIPT_TESTS = re.compile(r".*\.(?:test|spec)\.[cm]?[jt]sx?")
TEST_RUNNERS = {"pytest": PYTHON_TESTS, "py.test": PYTHON_TESTS, "unittest": PYTHON_TESTS, **dict.fromkeys(("jest", "vitest", "mocha", "playwright", "ava"), SCRIPT_TESTS)}
SETUP_RE = re.compile(r"conftest\.py|(?:jest|vitest|playwright)\.(?:config|setup)\.\w+|setupTests\.\w+")
SKIPPED_FOLDERS = {"node_modules", "__pycache__", "venv"}  # and each one whose name begins with a point
SCRIPT_NAME_RE = re.compile(r"[\w./\\~:${}-]*\w\.(?:py|sh|bash|zsh|ps1|js|mjs|cjs|ts|rb|pl|bat|cmd)")
STARTS_RE = re.compile(rf"{SCRIPT_NAME_RE.pattern}|\b(?:pytest|unittest|jest|vitest|mocha|claude)\b")
PLUGIN_ROOT_RE = re.compile(r"^(?:\$\{?CLAUDE_PLUGIN_ROOT\}?|\{plugin_root\}|\{\{PLUGIN_ROOT\}\})[/\\]")
OWN_FOLDER_RE = re.compile(r"^\$\{?CLAUDE_SKILL_DIR\}?[/\\]")

SLASH_RE = re.compile(r"(?:^|(?<=\s))/([A-Za-z][\w-]*(?::[\w-]+)?)(?=\s|$)")
CALL_RE = re.compile(r"\s*(?:Skill|Workflow|Agent|Task)\b\s*[({\s]")
CALLED_RE = re.compile(r"\b(?:name|skill|subagent_type|workflow|scriptPath)[\"']?\s*[:=]\s*[\"']?([\w:./\\-]+)")
# The places of an installed text below a plugin or a `.claude` folder.
INSTALLED = ("skills/{}/SKILL.md", "commands/{}.md", "agents/{}.md", *(f"workflows/{{}}.{end}" for end in ("js", "mjs", "ts")),
             *(f"hooks/{{}}.{end}" for end in ("py", "sh", "js", "mjs", "ts")))


class Reach:
    """The files that commands start, below one project root. It reads each file, walks each folder and scans each command once.

    A text such as `pytest ..` can name a folder far above the project, so no walk leaves the repository of the root.
    """

    def __init__(self, root):
        self.root, self.texts, self.names, self.next = Path(os.path.abspath(root)), {}, {}, {}
        self.walks, self.started, self.modules, self.codes, self.users = {}, {}, {}, {}, {}
        self.top = pf.repository_of(self.root) or self.root

    def text(self, name):
        if name not in self.texts:
            try:
                self.texts[name] = (self.root / name).read_bytes().decode("utf-8", errors="replace").replace("\r\n", "\n")
            except OSError:
                self.texts[name] = ""
        return self.texts[name]

    def name(self, path):
        """The path of a file from the root, or its full path when it lies elsewhere."""
        full = Path(os.path.abspath(path))
        return full.relative_to(self.root).as_posix() if full.is_relative_to(self.root) else full.as_posix()

    def find(self, word, *folders):
        """The first file that a word names, seen from one of the folders."""
        word = os.path.expanduser(word.replace("\\", "/"))
        word = PLUGIN_ROOT_RE.sub(lambda _m: f"{PLUGIN.as_posix()}/", word)
        for folder in folders:
            path = self.root / folder / OWN_FOLDER_RE.sub("", word)
            if path.is_file():
                return self.name(path)
        return None

    def by_name(self, base, beside):
        """The one file of a repository with this name, or None when it holds none or several."""
        repository = pf.repository_of(self.root / beside) or self.root
        if not repository.is_relative_to(self.top):
            return None
        if repository not in self.names:
            listed = pf._git(repository, "ls-files", "-z", "-c", "-o", "--exclude-standard") if (repository / ".git").exists() else None
            paths = [repository / name for name in listed] if listed is not None else list(self.walk(repository))
            self.names[repository] = {}
            for path in paths:
                self.names[repository].setdefault(path.name, []).append(path)
        found = self.names[repository].get(base, [])
        return self.name(found[0]) if len(found) == 1 and found[0].is_file() else None

    def walk(self, folder):
        """The files below a folder, and none for a folder outside the repository."""
        folder = Path(os.path.abspath(folder))
        if folder not in self.walks:
            self.walks[folder] = []
            for above, below, files in os.walk(folder) if folder.is_relative_to(self.top) else ():
                below[:] = sorted(name for name in below if name not in SKIPPED_FOLDERS and not name.startswith("."))
                self.walks[folder] += [Path(above) / name for name in sorted(files)]
        return self.walks[folder]

    def globbed(self, path):
        """The files and folders that a pattern matches, and none for a pattern that leaves the repository."""
        fixed = list(itertools.takewhile(lambda part: not glob.has_magic(part), path.parts))
        inside = Path(os.path.abspath(Path(*fixed))).is_relative_to(self.top) and ".." not in path.parts[len(fixed):]
        return [Path(found) for found in sorted(glob.glob(str(path), recursive=True))] if inside else []

    # -- one command

    def starts(self, command, folder="", powershell=False, typed=True):
        """{the path of a file: whether an installed text brings it} for each file that the command itself starts.

        A test runner without a path runs the whole folder. In a text of a file that is `typed=False`, because `pytest` is a plain word there.
        """
        key = (command, folder, powershell, typed)
        if key not in self.started:
            self.started[key] = self._starts(*key)
        return self.started[key]

    def _starts(self, command, folder, powershell, typed):
        import scaffold_plan as sp
        found = {}
        for part in sp._scan(command, powershell).parts:
            at = sp._in_folder(folder, part.folder)
            started = _started(part)
            for k, (program, rest) in enumerate(started):
                if k or re.search(r"[/\\]", program) or SCRIPT_NAME_RE.fullmatch(program):
                    found.update((path, False) for path in self.scripts(program, at) if path not in found)
                if (code := _python_code(part, program, rest)) is not None:
                    found.update((path, False) for path in self._python(posixpath.join(at, "-.py"), code) if path and path not in found)
                name = _base(program)
                if name in TEST_RUNNERS:
                    found.update(dict.fromkeys(self.tests(name, rest, at, typed), False))
                elif name == "claude":
                    called = [text for word in rest for text in SLASH_RE.findall(word)]
                    called += [word for option, word in pairwise(rest) if option == "--agent"]
                    called += [word.partition("=")[2] for word in rest if word.startswith("--agent=")]
                    found.update((path, True) for text in called for path in self.installed(text))
        if CALL_RE.match(command):
            for text in CALLED_RE.findall(command):
                direct = self.find(text, folder) if re.search(r"[/\\]", text) else None
                found.update((path, True) for path in ([direct] if direct else self.installed(text)))
        return found

    def scripts(self, program, folder):
        """The file of a script, or the file of a module behind the `__init__.py` of each package above it."""
        if direct := self.find(program, folder):
            return [direct]
        parts = program.split(".") if re.fullmatch(r"\w+(?:\.\w+)*", program) else []
        for end, above in ((".py", parts[:-1]), ("/__main__.py", parts)) if parts else ():
            if found := self.find(f"{'/'.join(parts)}{end}", folder):
                return [*filter(None, (self.find(f"{'/'.join(above[:n])}/__init__.py", folder) for n in range(1, len(above) + 1))), found]
        return []

    def tests(self, runner, rest, folder, whole=True):
        """The test files that a test runner starts, each with the setup files in the folders above it."""
        pattern, operands, k = TEST_RUNNERS[runner], [], 0
        while k < len(rest):
            if rest[k] == "--pyargs" or (runner == "unittest" and rest[k] in ("discover", "-s", "--start-directory")):
                k += 1
            elif rest[k].startswith("-"):
                k += 2 if rest[k] in (PYTEST_VALUES if pattern is PYTHON_TESTS else ("-c", "--config", "-t")) else 1
            else:
                operands.append(rest[k])
                k += 1
        base, files = self.root / os.path.expanduser(folder), []
        for operand in operands or (["."] if whole else []):
            word = operand.split("::")[0].replace("\\", "/")
            paths = [base / word] if (base / word).exists() else self.globbed(base / word)
            if not paths and runner == "unittest":  # a dotted name can end in a class and a method
                parts = word.split(".")
                paths = next(([path] for n in range(len(parts), 0, -1) if (path := base.joinpath(*parts[:n]).with_suffix(".py")).is_file()), [])
            for path in paths:
                files += [path] if path.is_file() else [one for one in self.walk(path) if pattern.fullmatch(one.name)]
        found = []
        for path in dict.fromkeys(files):
            above = [own for own in Path(os.path.abspath(path)).parents if own.is_relative_to(self.root)]
            found += [self.name(path), *(self.name(one) for own in above for one in self.setups(own))]
        return list(dict.fromkeys(found))

    def setups(self, folder):
        key = ("setup", folder)
        if key not in self.names:
            self.names[key] = sorted(one for one in folder.iterdir() if SETUP_RE.fullmatch(one.name) and one.is_file())
        return self.names[key]

    def installed(self, called):
        """The installed texts with this name. `plugin:name` names one of a plugin."""
        from install_check import default_config_dir
        plugin, _colon, name = called.rpartition(":")
        home, folders = default_config_dir(), []
        if not plugin:
            folders = [self.root / ".claude", home]
        for place in sorted(home.glob(f"plugins/cache/*/{plugin or name}")):
            versions = [own for own in place.iterdir() if own.is_dir()]
            folders += [max(versions, key=lambda own: [int(n) for n in re.findall(r"\d+", own.name)])] if versions else []
        if (plugin or name) == "planwise":
            folders.append(PLUGIN)
        found = [folder / form.format(name) for folder in folders for form in INSTALLED if (folder / form.format(name)).is_file()]
        return [self.name(path) for path in found[:1]]

    # -- the files behind a file

    def behind(self, name):
        """The files that a file imports or starts."""
        if name not in self.next:
            self.next[name] = [path for path in dict.fromkeys(self._behind(name)) if path and path != name]
        return self.next[name]

    def _behind(self, name):
        import plan_program_texts as texts
        text, folder = self.text(name), posixpath.dirname(name)
        if name.endswith(".md"):
            for command in re.findall(r"`([^`\n]+)`", text) + [found[1] for found in re.findall(r"^(```|~~~)[^\n]*\n(.*?)^\1", text, re.DOTALL | re.MULTILINE)]:
                yield from self._named(command, folder)
            return
        language = texts._language(name, text)
        if language == "shell":
            yield from self.starts(text, "", typed=False)
            yield from self.starts(text, folder, typed=False)
            return
        if language == "python":
            yield from self._python(name, text)
            return
        yield from (self.find(path, "") for path in texts._modules_of(name, text, ()))
        for found in texts.STRING_RE.findall(texts._uncommented(text, language)):
            yield from self._named(found[1:-1], folder)

    def _python(self, name, text):
        """The files that Python code imports or starts. `name` ends in `.py`, and its folder is the first one that an import searches."""
        import plan_program_texts as texts
        tree, folder = texts._tree(text, "python"), posixpath.dirname(name)
        if tree is None:
            return
        for module in texts._imports(tree):
            yield from self._imported(module, folder)
        for command in _python_commands(tree):
            yield from self._named(command, folder)
        yield from (self.find(path, "") for path in texts._modules_of(name, text, ()) if path.endswith("/__init__.py"))

    def _imported(self, module, folder):
        if (module, folder) not in self.modules:
            self.modules[(module, folder)] = self._module(module, folder)
        return self.modules[(module, folder)]

    def _module(self, module, folder):
        path = module.strip(".").replace(".", "/")
        places = [f"{path}{end}" for end in (".py", "/__init__.py")]
        found = next(filter(None, (self.find(place, folder, posixpath.dirname(folder), "", "src") for place in places)), None)
        if found or "/" in path or not path or path in sys.stdlib_module_names:
            return [found]
        return [self.by_name(f"{path}.py", folder)]

    def _named(self, text, folder):
        """The files that a text of a program starts: the text is the name of a script, or a command."""
        if len(text) > 2000 or not STARTS_RE.search(text):
            return []
        if SCRIPT_NAME_RE.fullmatch(text):
            return [self.find(text, folder, "", posixpath.dirname(folder)) or (None if "/" in text else self.by_name(text, folder))]
        return [*self.starts(text, "", typed=False), *self.starts(text, folder, typed=False)] if re.search(r"\s", text) else []

    def all(self, command, folder="", powershell=False):
        """{the path of a file: whether an installed text brings it} for each file that the command reaches."""
        found, ahead = {}, list(self.starts(command, folder, powershell).items())
        while ahead:
            name, installed = ahead.pop(0)
            if name not in found:
                found[name] = installed
                ahead += [(path, installed) for path in self.behind(name)]
        return found

    # -- the code of a file

    def code(self, name):
        """The `_Parts` of a Python file, or None for another file and for code that nobody can parse."""
        import plan_program_texts as texts
        from plan_paid_calls import _parsed, _Parts
        if name not in self.codes:
            text = self.text(name)
            tree = _parsed(text) if texts._language(name, text) == "python" else None
            self.codes[name] = code = _Parts(tree) if tree is not None else None
            for part in code.parts if code else ():
                for word in part.words:
                    self.users.setdefault(word, []).append((name, part))
        return self.codes[name]

    def links(self, name, part):
        """The `_Links` of a part of a file."""
        from plan_paid_calls import _Links
        if part.links is None:
            part.links = _Links(self, name, part.facts.names)
        return part.links

    def is_outside(self, module, folder):
        """Whether an imported module that no file was found for lies outside the repository. Any file with its name leaves a doubt."""
        parts = module.split(".")
        if parts[0] in sys.stdlib_module_names:
            return True
        self.by_name("", folder)  # it reads the names of the repository
        names = self.names.get(pf.repository_of(self.root / folder) or self.root)
        return names is not None and bool(parts[0]) and not any(f"{word}.py" in names for word in parts) and all(path.parent.name != parts[0] for path in names.get("__init__.py", ()))

    def modules_of(self, names, folder):
        """The files of these modules, with the `__init__.py` of each package above them."""
        above = dict.fromkeys(".".join(parts[:n]) for name in names if (parts := name.strip(".").split(".")) for n in range(1, len(parts) + 1))
        return list(dict.fromkeys(path for name in above for path in self._imported(name, folder) if path))


def _python_commands(tree):
    """The texts of Python code that may be a command: each text that is no docstring, and each list of words as one command."""
    docs = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            yield node.value
        elif isinstance(node, (ast.List, ast.Tuple)) and len(node.elts) > 1:
            words = [own.value if isinstance(own, ast.Constant) and isinstance(own.value, str) else
                     "python" if isinstance(own, ast.Attribute) and own.attr == "executable" else None for own in node.elts]
            if words[0]:
                yield shlex.join([word or "x" for word in words])


def _python_code(part, program, rest):
    """The code that a start of Python takes from its command: the text behind `-c`, or its here-document or here-string. None for each other start."""
    if not re.fullmatch(r"py(?:thon)?[\d.]*", _base(program)):
        return None
    k = 0
    while k < len(rest) and re.match(r"-.", rest[k]):
        option = re.fullmatch(r"-[bBdEhiIOPqRsSuvVx]*([cmWX])(.*)", rest[k], re.DOTALL)
        if option and option[1] == "m":
            return None
        if option and option[1] == "c":
            return option[2] or next(iter(rest[k + 1:]), None)
        k += 2 if option and not option[2] else 1
    if rest[k:] and rest[k] != "-":
        return None
    sign, text = next((pair for pair in reversed(part.redirects) if "<<" in pair[0]), ("", None))
    return re.sub(r"^\t+", "", text, flags=re.MULTILINE) if sign.endswith("<<-") else text


def reachable(command, *, root=None, folder="", powershell=False):
    """The path of each file that a command starts, from `root`, which is the working folder when it is absent."""
    return list(Reach(root or Path.cwd()).all(command, folder, powershell))


def _base(program):
    return posixpath.basename(str(program).replace("\\", "/")).lower().removesuffix(".exe").removesuffix(".cmd")


def _started(part):
    """The starts of `plan_output_rules`, with the program behind `coverage run` too."""
    from plan_output_rules import _interpreted
    from plan_output_rules import _started as started
    found = started(part)
    for name, rest in list(found):
        if _base(name) == "coverage" and rest[:1] == ["run"]:
            k = next((k for k, word in enumerate(rest) if k and (word == "-m" or not word.startswith("-"))), len(rest))
            found += _interpreted(["python", *rest[k:]])[1:]
    return found
