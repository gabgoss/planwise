#!/usr/bin/env python3
"""Say whether a typed command may run in a copy, check the form of one that does not run, and compare an output with what the plan expects.

* `may_run(command, task, *, copies, config=None, row=None, step=None)`: None, or the reason why the command does not run. `row` is the typed
  row with its own `folder` and `shell`, and `step` the number of its step.
* `_forbidden(command, *, copies, folder="", shell="bash", config=None)`: the same for the rules that need no task.
* `owes_minutes(command, task, *, copies, row=None, step=None)`: why a command that does not run owes `minutes`, or None.
* `syntax_only(command, *, copies, folder="", shell="bash")`: the faults of a command that does not run. It starts `bash -n` only.
* `unset_names(command, *, copies, shell="bash")`: the variables that a command reads and that nothing sets.
* `judge(expect, result, *, values=None, must_print=False)`: one text per condition that the result of a run does not meet. `values` holds `items`,
  `base`, `fact:<id>` and `claim:<id>`. `must_print` is for a search or a claim, which proves nothing when it prints nothing.

Never run: a command of a step with an effect; a paid program or service in the command or in a file that it starts, and an entry of
`repos[].paid`; git with a remote or with a command of its own; `gh`, `curl` and their kin, also in a shell script or a Python script that the
command or such a shell script starts; an HTTP call of such Python code; an install of a package; a write, a link or a git call outside the copies; a path
outside the copies in the words or the program text of a program that does more than read; an entry of `permissions.deny`; and a command that
nobody can read. Run: the programs that read, compare or change text, git, an interpreter or a test runner on files of the repositories, and each
program that a gate in `repos` names, with the subcommand or the target of that gate. `Grep` and `Glob` start no program. Any other program does
not run.

What nobody can see here: a write inside a script, a program that a script starts by a built name, what `run_writes.py` names, a command in
the program text of `sed`, a subcommand that an option such as `--push` names, and what the modules, the tests, the targets, a script of
`package.json` (an install of browsers too) and the scripts in another language behind a command do. `child_environment` closes the network for
the programs that follow the proxy variables, and for no other one.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import os
import re
import shutil
import subprocess
from collections import Counter
from decimal import Decimal
from itertools import takewhile
from pathlib import Path
from types import SimpleNamespace

from run_copies import CopyError, _inside, child_environment

NATIVE_RE = re.compile(r"\s*(?:Grep|Glob)(?=[\s(]|$)")
# Programs that reach another machine.
REMOTE = {"gh", "glab", "curl", "wget", "ssh", "scp", "sftp", "ftp", "telnet", "nc", "ncat", "invoke-webrequest", "invoke-restmethod", "iwr", "irm", "start-bitstransfer"}
GIT_REMOTE = {"push", "fetch", "pull", "clone", "ls-remote", "send-email", "request-pull", "svn", "p4", "lfs", "credential", "fetch-pack", "send-pack", "imap-send", "daemon"}
# The calls of `claude` that start no model.
FREE_CLAUDE = re.compile(r"(?:--version|-v|--help|-h)|plugin (?:validate|list)\b.*")
# Programs that fetch the program behind them when it is absent, with the words that keep them from it.
FETCHERS = {"npx": {"--no", "--no-install"}, "bunx": set(), "uvx": {"--offline"}}
FETCHING = {("pnpm", "dlx"), ("yarn", "dlx"), ("pipx", "run"), ("uv", "run"), ("uv", "tool"), ("hatch", "run"), ("npm", "exec"), ("npm", "x")}
OUTPUT_RE = re.compile(r"(-o|--(?:out|output|dest|destination|target|log|report|junit|html)[\w-]*)(?:=(.*))?", re.DOTALL)
GIT_OUTPUT_RE = re.compile(r"(-o|--output(?:-directory)?|--prefix)(?:=(.*))?", re.DOTALL)
# The variables that name a folder in which a program writes.
FOLDER_NAMES = re.compile(r"HOME|USERPROFILE|TE?MP|TMPDIR|CLAUDE_CONFIG_DIR|XDG_\w+|GIT_(?:DIR|WORK_TREE|INDEX_FILE|OBJECT_DIRECTORY|COMMON_DIR)")
VARIABLE_RE = re.compile(r"\$(?:\{(?:env:)?(\w+)\}|(?:env:)?(\w+))", re.IGNORECASE)
MADE_TEMP_RE = re.compile(r"(?:\$\(|`)\s*mktemp(?:\s+-d)?\s*(?:\)|`)")
BUILDERS = {"make", "gmake", "cmake", "ninja", "msbuild", "gradle", "gradlew", "mvn", "docker", "podman", "bazel", "webpack", "vite", "tsc"}
BUILD_WORDS = {"build", "compile", "bundle", "rebuild"}
SYNTAX_SECONDS = 30
GIT_READS = {"diff", "status", "grep", "blame", "ls-files", "check-ignore", "check-attr", "hash-object", "diff-index", "diff-files", "log", "show", "rev-parse", "rev-list", "cat-file", "ls-tree", "diff-tree", "shortlog"}
# Programs whose words name targets or scripts, and the words that no gate of another word admits.
MAKERS = {"make", "gmake", "ninja", "just", "rake", "gradle", "gradlew", "mvn", "task", "nox", "invoke", "gulp", "grunt"}
PACKAGERS = {"npm", "pnpm", "yarn", "bun"}
SENDS = {"publish", "push", "deploy", "upload", "release", "apply", "destroy", "delete"}
# The options with a value behind them, beside those that most programs share. The word behind any other option is a subcommand or a target.
OWN_VALUES = {name: set(options.split()) for names, options in {
    "make gmake": "-C -f -I -o -W --file --makefile --include-dir --old-file --new-file --assume-old --assume-new --what-if --eval", "ninja": "-C -f",
    "gradle gradlew": "-x -b -c -g -p -I --exclude-task --tests --build-file --settings-file --gradle-user-home --project-dir --init-script --console --max-workers --warning-mode",
    "mvn": "-f -pl -rf -P -T -s -gs -l --file --projects --resume-from --activate-profiles --threads --settings --log-file", "just": "-f -d --justfile --working-directory",
    "rake": "-f -I -r --rakefile", "task": "-d -t --taskfile", "nox": "-f --noxfile", "invoke": "-c -r -f --collection --search-root", "gulp grunt": "-f --gulpfile --gruntfile --base",
    "npm": "-w --workspace", "pnpm": "-C -F", "yarn bun": "",
    "cargo": "-C -p -F -j --package --features --target --bin --test --example --bench --profile --exclude --color", "go": "-C -run -skip -bench -tags -timeout -count -coverprofile -covermode -o",
    "dotnet": "-c -f -r -v -l -s -o -a --configuration --framework --runtime --verbosity --logger --settings --collect --output --arch --results-directory",
    "docker podman": "-c -f -p --file --project-name --profile --env-file --context", "kubectl": "-n -o -l -f --namespace --context --cluster --output --selector --filename", "aws": "--profile --region --output --query --endpoint-url",
}.items() for name in names.split()}
# The options of an interpreter with a value behind them, which is no script.
CODE_VALUES = {"node": re.compile(r"-r|-C|--(?:require|import|loader|experimental-loader|conditions|input-type|title)"), "perl": re.compile("-I"), "ruby": re.compile("-[IrCE]"), "php": re.compile("-[dczt]")}
LINE_END_RE = re.compile(r"^warning: (?:in the working copy of [^\n]*, )?(?:LF|CRLF) will be replaced by (?:LF|CRLF)[^\n]*\n?(?:The file will have its original line endings in your working directory[^\n]*\n?)?", re.MULTILINE)

_start = subprocess.run  # each process of this file starts here


def _is_native(command):
    return NATIVE_RE.match(command) is not None


# ---- reading a command

class _Reading:
    """A command with its parts, its folder and the variables whose values the text gives."""

    def __init__(self, command, copies, folder="", shell="bash", config=None, task=None):
        import scaffold_plan as sp
        from plan_output_rules import _parts
        self.copies, self.folder = copies, str(folder or "").replace("\\", "/")
        self.row = {"command": command, "folder": self.folder, "shell": shell}
        self.config = _config(copies, config)
        self.up = {"config": self.config, "plan": {}, "sprint": {}, "session": {}, "task": {}, "folder": None, "measured": {}, "site": sp.Site(copies.root, None, [])}
        self.text, self.task = command, task or {}
        self.powershell = sp._is_powershell(self.row)
        self.scan = sp._scan(command, self.powershell)
        self.parts = _parts(command, self.up, self.row)
        self.values, self.moved = self._values()
        self.base = self.full(".")
        self.given = None  # `_given` of `run_writes.py` fills it

    def _values(self):
        """({a variable: its one value}, [(variable, value or None)] for each one that names a folder)."""
        import scaffold_plan as sp
        from shell_scan import _names_set
        home, temp = self.copies.home.as_posix(), self.copies.temp.as_posix()
        values, given, lost, moved = {**dict.fromkeys(("HOME", "USERPROFILE"), home), **dict.fromkeys(("TEMP", "TMP", "TMPDIR"), temp)}, {}, set(), []
        for part in self.parts:
            own = {}
            for word in part.words:
                if found := sp.ASSIGN_RE.match(word):
                    own[found[1]] = MADE_TEMP_RE.sub(lambda _made: f"{temp}/made", str(word)[found.end():])
            for name, value in own.items():
                given.setdefault(name, set()).add(value)
            lost |= _names_set(part) - set(own)
        self.values = values
        for name, texts in given.items():
            value = self._filled(next(iter(texts))) if len(texts) == 1 and name not in lost else None
            value = None if value is None else value.replace("\0", "")
            values.pop(name, None)
            if value is not None:
                values[name] = value
            if FOLDER_NAMES.fullmatch(name):
                moved.append((name, value))
        for name in lost:
            values.pop(name, None)
        return values, moved

    def _filled(self, text):
        """A text with the value of each variable behind a NUL byte, or None when one has no known value."""
        known = True

        def value(match):
            nonlocal known
            name = match[1] or match[2]
            found = self.values.get(name, self.values.get(name.upper()) if self.powershell else None)
            known = known and found is not None
            return f"\0{found}"
        text = VARIABLE_RE.sub(value, text)
        return text if known and not re.search(r"[$`]", text) else None

    def full(self, text, folder=None):
        """The full path that a text names, seen from the folder of the command. For a pattern it is the folder in front of it. None: nobody can read it."""
        from plan_output_rules import GLOB_RE
        text = self._filled(str(text).replace("\\", "/"))
        if text is None:
            return None
        *_front, last = text.split("\0")
        text = last if "\0" in text and (os.path.isabs(last) or re.match(r"[A-Za-z]:", last)) else text.replace("\0", "")
        if glob := GLOB_RE.search(text):
            if ".." in text[glob.start():].split("/"):
                return None
            text = text[:glob.start()].rpartition("/")[0] or ("/" if text.startswith("/") else ".")
        if text.startswith("~"):
            if not re.match(r"~(?:/|$)", text):
                return None
            text = self.copies.home.as_posix() + text[1:]
        if os.name == "nt":
            text = re.sub(r"^/([A-Za-z])(?=/|$)", r"\1:/", text)
        if text == "{}":
            return None
        try:
            return Path(os.path.abspath(Path(self.copies.root, self.folder if folder is None else folder, text)))
        except ValueError:
            return None

    def from_root(self, text):
        """`full` for a path that already holds the folder of the command."""
        return self.full(text, "")

    def where(self, part):
        """The folder in which a part works."""
        import scaffold_plan as sp
        return self.from_root(sp._in_folder(self.folder, part.folder) or ".")

    def refuses(self, path, text, verb):
        """Why a command may not write to a path, or None."""
        if path is None:
            return f"nobody can read which path it {verb}: `{text}`"
        place = self.copies.place(path)
        if place is None:
            return f"it {verb} {path.as_posix()}, which lies outside of every copy"
        try:
            _inside(place, self.copies.scratch)
        except CopyError as exc:
            return f"it {verb} {path.as_posix()}, and {exc}"
        return None


def _config(copies, config):
    if config is not None:
        return config
    if "config" not in copies.cache:
        from scaffold_plan import _found_config
        copies.cache["config"] = _found_config(copies.root) or {}
    return copies.cache["config"]


def _words(part):
    """The words of a part from its program on, behind a launcher such as `poetry run`."""
    import scaffold_plan as sp
    return sp._listed(sp._launched(list(part.bare)))


def _typed(part, words):
    """The program as it was typed, with its folder."""
    from plan_output_rules import _name_of
    return next((str(word) for word in part.words if _name_of([word]) == _name_of(words)), str(words[0]))


def _is_python(name):
    return re.fullmatch(r"py(?:thon)?[\d.]*", name) is not None


def _installs(words):
    """The words install, change or remove a package. A browser of `playwright` is one, because it goes into the real folder."""
    import scaffold_plan as sp
    from plan_output_rules import _name_of
    script, is_module = _script(words) if words and _is_python(_name_of(words)) else (None, False)
    own = words[words.index(script):] if is_module else words
    verb = next((str(word) for word in own[1:] if not word.startswith("-")), "")
    return sp._installed(words) is not None or (_name_of(own) == "playwright" and re.fullmatch(r"(?:un)?install(?:-deps)?", verb) is not None)


def _interpreters():
    import scaffold_plan as sp
    from plan_program_texts import INTERPRETERS
    return {*INTERPRETERS, *sp.SYNTAX_ONLY}


def _code_of(words, part):
    """The code that an interpreter takes from its own words or from a here-document, or None. An option behind a script or a module holds none."""
    import scaffold_plan as sp
    from plan_output_rules import _name_of
    from shell_scan import SHELLS
    name, rest = _name_of(words), [str(word) for word in words[1:]]
    python = _is_python(name)
    sign = r"(?i:-[a-z]*c|-command)" if name in SHELLS or python else r"-r" if name == "php" else r"-(?![IMmr])[A-Za-z0-9]*[eE]|--eval|--print" + ("|-p" if name == "node" else "")
    valued, k = CODE_VALUES.get(name) or (sp.PYTHON_VALUES if python else sp.SHELL_VALUES if name in SHELLS else re.compile("$^")), 0
    while rest[k + 1:] and rest[k].startswith("-") and len(rest[k]) > 1:
        if re.fullmatch(sign, rest[k]):
            return rest[k + 1]
        k += 2 if valued.fullmatch(rest[k]) else 1
    return None if part is None or _script(words)[0] else next((text for sign, text in part.redirects if "<<" in sign), None)


def _script(words):
    """(the script or the module that an interpreter runs or None, whether it is a module)."""
    from plan_output_rules import _interpreted, _name_of
    if valued := CODE_VALUES.get(_name_of(words)):
        if _code_of(words, None) is not None:
            return None, False
        k = 1
        while k < len(words) and words[k].startswith("-"):
            if valued.fullmatch(words[k]):
                words = [*words[:k], *words[k + 2:]]
            else:
                k += 1
    found = _interpreted([str(word) for word in words])
    if len(found) < 2 or found[1][0] == "-":
        return None, False
    k = words.index(found[1][0]) if found[1][0] in words else 0
    return found[1][0], k > 0 and words[k - 1] == "-m"


# ---- what never runs

def _forbidden(command, *, copies, folder="", shell="bash", config=None):
    """Why a command never runs, by the rules that need no task, or None. The caller of a run asks this again before it starts anything."""
    if not isinstance(command, str) or not command.strip():
        return "it holds no command"
    if _is_native(command):
        return None
    try:
        from run_writes import _written
        read = _Reading(command, copies, folder, shell, config)
        return next(filter(None, (rule(read) for rule in (_unreadable, _paid, _remote, _written, _denied))), None)
    except (ValueError, RecursionError, OverflowError) as exc:
        return f"nobody can read it: {exc}"


def _unreadable(read):
    from lint_gate_notes import shell_stages
    from shell_scan import SHELLS
    if str(read.row["shell"]).strip().lower().removesuffix(".exe") not in SHELLS:
        return f"nobody here reads the shell `{read.row['shell']}`"
    if read.scan.left_open or (not read.powershell and "<<" not in read.text and shell_stages(read.text) is None):
        return "a quote or a parenthesis of it stays open"
    for part in read.parts:
        words = _words(part)
        if not words:
            continue
        name = str(words[0]).lower()
        if {"sudo", "doas"} & set(part.front):
            return "it asks for the rights of another user"
        if name in ("pwsh", "powershell") and any(re.fullmatch(r"-e(?:c|nc\w*)?", word.lower()) for word in words[1:]):
            return "nobody can read its encoded text"
        if (name in _interpreters() or _is_python(name)) and _script(words)[0] is None and _code_of(words, part) is None:
            informs = len(words) > 1 and all(word.startswith("-") and len(word) > 1 for word in words[1:])
            if not informs and (part.before in ("|", "|&") or any(sign.endswith("<") for sign, _target in part.redirects)):
                return f"`{words[0]}` runs a text that a pipe or a file gives it, and nobody can read that here"
    return None


def _paid(read):
    from plan_checks import Command
    from plan_output_rules import _paid_programs, _perhaps_paid
    from plan_reach import Reach, _base, _started
    from plan_spend_checks import _spent, _spent_in
    if held := _spent(Command(read.text, read.row, read.up, "gate", "", "", None)):
        return f"it is paid: it holds `{held}`"
    for part in read.parts:
        for program, rest in _started(part):
            if _base(program) == "claude" and not FREE_CLAUDE.fullmatch(" ".join(rest)):
                return "it is paid: it starts `claude`"
    for entries in (_paid_programs, _perhaps_paid):
        if found := entries(read.text, read.row, read.config, read.up):
            return f"it is paid: `{found[0]}` stands in `paid` of a `repos` entry"
    # The files of today, and those of the copy, which an earlier command may have changed.
    roots = [(read.copies.root, read.folder)]
    if (place := read.copies.place(read.copies.root)) is not None:
        own = read.copies.place(read.base) if read.base else None
        roots.append((place, own.as_posix() if own else read.folder))
    for root, folder in roots:
        reach = read.copies.cache.setdefault("reach", Reach(root)) if root == read.copies.root else Reach(root)
        if hits := _spent_in(reach, reach.all(read.text, folder, read.powershell)):
            return f"it is paid: it starts {hits[0]}, which calls a paid program or service"
    return None


def _remote(read):
    from plan_output_rules import GIT_RUNS, _name_of
    from plan_reach import _started
    from run_flags import _file_reaches, _python_reaches
    if re.search(r"/dev/(?:tcp|udp)/", read.text):
        return "it opens a connection to another machine"
    for part in read.parts:
        for words in (list(part.bare), _words(part)):
            if not words:
                continue
            name, rest = _name_of(words), [str(word) for word in words[1:]]
            if name in REMOTE:
                return f"`{name}` reaches another machine"
            if name in ("kill", "pkill", "killall", "taskkill", "stop-process"):
                return f"`{name}` stops a process that may be real"
            if name == "git" and (told := _git_refusal(read, part, rest, GIT_RUNS)):
                return told
            if _installs(words):
                return "it installs, changes or removes a package"
            if (name in FETCHERS and not FETCHERS[name] & set(rest)) or (name, next((word for word in rest if not word.startswith("-")), "")) in FETCHING:
                return f"`{name}` installs a program that is absent"
            if name in _interpreters() or _is_python(name):
                code = _code_of(words, part) or ""
                if _is_python(name) and (found := _python_reaches(code)):
                    return f"its code calls {found}, which reaches another machine"
                if found := re.search(r"[\"'\s](gh|curl|wget)[\"'\s]|[\"'\s]git[\"',\s]+(push|fetch|pull|clone|ls-remote)\b", code):
                    return f"its code starts `{found[1] or 'git ' + found[2]}`, which reaches another machine"
        for program, _rest in _started(part):
            if _name_of([program]) in REMOTE:
                return f"`{program}` reaches another machine"
        for file in _script_files(read, part):
            if found := _file_reaches(file):
                return f"it starts {file.name}, which calls {found} and so reaches another machine"
    return None


def _script_files(read, part):
    """The scripts that a part starts, as they are today and as an earlier command left them in the copy, and those behind a shell script. A test file is none."""
    from plan_reach import TEST_RUNNERS, Reach, _base, _started
    found = []
    for k, (program, _rest) in enumerate(_started(part)):
        if _base(program) in TEST_RUNNERS or not (k or re.search(r"[/\\]", program)):
            continue
        path = read.full(program, read.where(part) or "")
        if path is None or not (path.is_file() or ((place := read.copies.place(path)) is not None and place.is_file())):
            names = Reach(read.copies.root).scripts(str(program), read.folder)
            path = Path(read.copies.root, names[-1]) if names else None
        found += [one for one in (path, path and read.copies.place(path)) if one is not None and one.is_file()]
    found = list(dict.fromkeys(found))
    for file in found:  # it grows
        found += [one for one in dict.fromkeys(_behind_shell(read, file)) if one not in found]
    return found


def _behind_shell(read, file):
    """The scripts that a shell script starts, seen from its own folder and from the root. A variable in front of a path counts as one of these."""
    import scaffold_plan as sp
    from plan_program_texts import _language
    from plan_reach import TEST_RUNNERS, Reach, _base, _started
    copied = read.copies.place(read.copies.root)
    reach = Reach(copied if copied and file.is_relative_to(copied) else read.copies.root)
    text = reach.text(str(file))
    for part in sp._scan(text).parts if _language(file.name, text) == "shell" else ():
        for k, (program, _rest) in enumerate(_started(part)):
            if _base(program) not in TEST_RUNNERS and (k or re.search(r"[/\\]", program)):
                name = re.sub(r"^\$(?:\(.*\)|\{[^}]*\}|\w+)/", "", str(program))
                yield from (Path(reach.root, names[-1]) for folder in (file.parent.as_posix(), "") if (names := reach.scripts(name, folder)))


def _git_refusal(read, part, rest, runs):
    """Why a call of git does not run, or None."""
    verb = rest[0] if rest else ""
    front = [str(word) for word in part.front]
    if any(re.match(r"alias\.", word, re.IGNORECASE) for word in front):
        return "it gives git a command by an alias"
    if verb in GIT_REMOTE or (verb == "remote" and rest[1:] and rest[1] not in ("-v", "--verbose", "get-url")) or any(word.startswith("--remote") for word in rest):
        return f"`git {verb}` works with a remote"
    if verb in runs:
        return f"`git {verb}` can run a command of its own"
    if verb == "config" and "--system" in rest:
        return "it changes the git config of the machine"
    places = [read.where(part)]
    for k, word in enumerate(front):
        if named := re.fullmatch(r"(--git-dir|--work-tree)(?:=(.*))?", word):
            places.append(read.full(named[2] if named[2] is not None else front[k + 1] if k + 1 < len(front) else "$"))
    for place in places:
        if place is None or read.copies.place(place) is None:
            return f"git works in {place.as_posix() if place else 'a folder that nobody can read'}, which has no copy"
    names = [word for word in rest[1:] if not word.startswith("-")]
    targets = {"worktree": names[1:2] if names[:1] == ["add"] else [], "init": names[:1], "bundle": names[1:2] if names[:1] == ["create"] else []}.get(verb, [])
    for k, word in enumerate(rest):
        if named := GIT_OUTPUT_RE.fullmatch(word):
            targets += [named[2]] if named[2] is not None else rest[k + 1:k + 2] if verb != "grep" else []
    folder = read.where(part)
    if told := next(filter(None, (read.refuses(read.full(target, folder), target, "writes") for target in targets)), None):
        return told
    spoken = [word for word in front if re.match(r"[\w.]+\.[\w.-]+=", word)]
    if verb not in GIT_READS:
        spoken += [word for k, word in enumerate(rest[1:]) if not word.startswith((":", "--message=")) and not re.fullmatch(r"-[A-Za-z]*m|--message", rest[k])]
    from run_writes import _strays
    return _strays(read, spoken, folder)


def _denied(read):
    """What `denied-command` of the plan checks says of a deny entry."""
    from plan_checks import Command
    from plan_spend_checks import _denied_command
    command = Command(read.text, read.row, read.up, "gate", "", "", None)
    return next(iter(_denied_command(SimpleNamespace(root=read.copies.root, commands=[command], finding=lambda message, **_more: message))), None)


# ---- what runs

def _place_of(task, row):
    """(the folder, the shell) of a typed row, or those of its task."""
    from scaffold_plan import _is_text
    return tuple(next((obj[key].strip() for obj in (row or {}, task or {}) if _is_text(obj.get(key))), usual) for key, usual in (("folder", ""), ("shell", "bash")))


def _effect_of(command, task, step, row=None):
    """The effect of the step that holds a command, or None. `row` holds the command as the author typed it, with each name in place of its value."""
    from scaffold_plan import _is_text, _rows
    steps = _rows(task or {}, "steps")
    same = {command.strip(), str((row or {}).get("command") or command).strip()}
    for effect in _rows(task or {}, "effects"):
        n = effect.get("step")
        runs = _rows(steps[n - 1], "runs") if type(n) is int and 1 <= n <= len(steps) else []
        if (step is not None and n == step) or any(_is_text(run.get("command")) and run["command"].strip() in same for run in runs):
            return effect
    return None


def _gate_programs(config):
    """{a program that the gates of `repos` name: the words behind it in each gate}."""
    import scaffold_plan as sp
    from plan_reach import _base, _started
    found = {}
    for gate in (gate for repo in sp._rows(config or {}, "repos") for gate in sp._rows(repo, "gates") if sp._is_text(gate.get("command"))):
        for part in sp._scan(gate["command"]).parts:
            for program, rest in _started(part):
                found.setdefault(_base(program), []).append([str(word) for word in rest])
    return found


def _verbs(name, rest):
    """(the plain words behind a program, those that can be its subcommand or a target, those that no option or path parts from the first one)."""
    import scaffold_plan as sp
    valued, words, lead, ended = sp.FRONT_VALUES - {"-C"} | {"--file", "--config"} | OWN_VALUES.get(name, {"-C", "-c", "-f"}), [], [], False
    for front, word in zip(["", *rest], rest, strict=False):
        if word == "--":
            break
        if front in valued:
            continue
        if re.search(r"^-|[/\\=]|^\.|^[0-9]+$", word):
            ended = ended or (bool(words) and word not in valued)
        else:
            words.append(word)
            lead += [] if ended else [word]
    targets = words[:1] if name == "just" else words
    if name in PACKAGERS:
        # `npm publish` is no script, and `npm run publish` is one.
        runs = words[:1] in (["run"], ["run-script"])
        targets = [" ".join(["run", *words[1:2]]) if name == "npm" and words[1:2] not in (["test"], ["start"]) else " ".join(words[1:2])] if runs else words[:1]
    return words, targets, lead


def _other_verb(read, name, rest, gates, folder):
    """Why no gate admits a program with these words: it has another subcommand or target than each gate of the program. None when one does."""
    if rest in gates:
        return None
    place, typed = read.copies.place(folder) if folder else None, [_verbs(name, gate) for gate in gates]
    words, targets, _lead = _verbs(name, rest)
    named = {word for own in typed for word in own[0]}
    sends = [word for word in words if word not in named and SENDS & set(re.split(r"[^a-z]+", word.lower()))]
    if name in MAKERS | PACKAGERS:
        admitted = {word for own in typed for word in own[1]}
        if admitted and not targets:
            return f"no gate in `repos` names `{name}` without a target"
        lost = (sorted(set(targets) - admitted) if admitted else []) + sends
    else:  # as many words as a gate types behind each other. A gate without a plain word admits all but those that send
        def is_path(word):
            return place is not None and (place / word).exists()
        leads = [list(takewhile(lambda word: not is_path(word), own[2])) for own in typed]
        if any(lead and len(words) >= len(lead) and all(own == word or (k and is_path(own)) for k, (own, word) in enumerate(zip(words, lead, strict=False))) for lead in leads):
            lost = [word for word in sends if word.lower() in SENDS and not is_path(word)]
        else:
            lost = [word for word in sends if word in words[:2]] or ([] if [] in leads or not words or is_path(words[0]) else [" ".join(words[:max(map(len, leads))])])
    return f"no gate in `repos` names `{name}` with `{lost[0]}`" if lost else None


def may_run(command, task, *, copies, config=None, row=None, step=None):
    """None when a command may run in the copies, or the reason why it does not."""
    folder, shell = _place_of(task, row)
    if told := _forbidden(command, copies=copies, folder=folder, shell=shell, config=config):
        return told
    if effect := _effect_of(command, task, step, row):
        return f"step {effect.get('step')} has an effect of the kind {effect.get('kind')}"
    if _is_native(command):
        return None
    read = _Reading(command, copies, folder, shell, config, task)
    gates = _gate_programs(read.config)
    return next(filter(None, (_stranger(read, part, gates) for part in read.parts)), None)


def _stranger(read, part, gates):
    """Why the program of a part is not one that runs here, or None."""
    import scaffold_plan as sp
    from plan_lint_rules import KEEP_NOTHING
    from plan_output_rules import (
        COPIERS,
        FILE_WRITERS,
        TEXT_READERS,
        _name_of,
        _only_names,
    )
    from plan_reach import TEST_RUNNERS, Reach
    from run_writes import _awk_code
    words = _words(part)
    if not words or str(words[0]).startswith("(("):
        return None
    typed = _typed(part, words)
    if "$" in typed or "`" in typed:
        filled = read._filled(typed)
        if filled is None:
            return f"nobody can read which program `{typed}` is"
        typed = filled.replace("\0", "")
        words = [sp.Word(typed), *words[1:]]
    name, folder = _name_of(words), read.where(part)
    if name in ("awk", "gawk") and not _only_names(part) and any(re.search(r"\bsystem\s*\(|\bgetline\b|\bprintf?\b[^;}\n]*(?<!\|)\|(?!\|)", _awk_code(str(word))[0]) for word in words[1:]):
        return "its `awk` text can start a program"
    if name in sp.READERS | TEXT_READERS | COPIERS | sp.DELETERS | FILE_WRITERS | (KEEP_NOTHING - {"kill", "chown"}) | {"source", ".", "git", "mktemp", "basename", "dirname", "seq", "ln", "mapfile", "readarray"}:
        return None
    if re.search(rf"(?:^|[\s;&|(]){re.escape(name)}\s*\(\s*\)", read.text):  # a function of the command itself
        return None
    if name in TEST_RUNNERS or name == "coverage":
        return None
    if name in gates and name not in _interpreters() and not _is_python(name):
        return _other_verb(read, name, [str(word) for word in words[1:]], gates[name], folder)
    if name in _interpreters() or _is_python(name):
        script, is_module = _script(words)
        if script is None:
            return None
        if is_module:
            if script.lower() in {*TEST_RUNNERS, "coverage", *sp.READERS}:
                return None
            if script in gates:
                return _other_verb(read, script, [str(word) for word in words[words.index(script) + 1:]], gates[script], folder)
            return None if Reach(read.copies.root).scripts(script, read.folder) else f"no repository holds the module `{script}`, and no gate in `repos` names it"
        if "://" in script:
            return f"`{script}` comes from another machine"
        return None if _is_ours(read, script, folder) else f"`{script}` is no file of a repository of this session"
    if re.search(r"[/\\]", typed) and _is_ours(read, typed, folder):
        return None
    return f"`{typed}` is no program that runs here, and no gate in `repos` names it"


def _is_ours(read, script, folder):
    """A script stands in a copied repository or in an installed plugin."""
    path = read.full(script, folder or "")
    return path is not None and (read.copies.place(path) is not None or _of_plugin(path))


def _of_plugin(path):
    from install_check import default_config_dir
    from plan_reach import PLUGIN
    return any(path.is_relative_to(above) for above in (PLUGIN, default_config_dir() / "plugins" / "cache"))


# ---- a command that does not run

def owes_minutes(command, task, *, copies, row=None, step=None):
    """Why a command that does not run owes `minutes`: it builds, reads the whole tree or stands in an effect. None when it owes none or has them."""
    import scaffold_plan as sp
    from plan_output_rules import TEXT_READERS, _name_of
    from plan_reach import TEST_RUNNERS
    given = (row or {}).get("minutes")
    if (type(given) in (int, float) and given > 0) or (isinstance(given, str) and re.search(r"[1-9]", given)):
        return None
    if effect := _effect_of(command, task, step, row):
        return f"it stands in step {effect.get('step')}, which has an effect of the kind {effect.get('kind')}"
    _folder, shell = _place_of(task, row)
    for part in sp._scan(command, sp._is_powershell({"shell": shell})).parts if not _is_native(command) else ():
        words = _words(part)
        script, is_module = _script(words) if words and _is_python(_name_of(words)) else (None, False)
        if is_module:
            words = words[words.index(script):]
        name, rest = _name_of(words), [str(word) for word in words[1:]]
        names = [word for word in rest if not word.startswith("-")]
        if name in BUILDERS or BUILD_WORDS & set(names):
            return "it builds"
        whole = {".", "./"} & set(names) or (name in TEST_RUNNERS and not names)
        if whole and (name not in TEXT_READERS | sp.SHELL_WORDS | sp.GOES_TO | {"ls", "dir", "git"} or name == "rg" or any(re.fullmatch(r"-[A-Za-z]*[rR][A-Za-z]*|--recursive", word) for word in rest)):
            return "it reads the whole tree"
    return None


def unset_names(command, *, copies, shell="bash"):
    """The variables that a command reads and that neither the command, the shell nor the environment of a copy sets."""
    import scaffold_plan as sp
    from shell_scan import HOST_NAME_RE, SHELL_NAME_RE
    if _is_native(command):
        return []
    scan = sp._scan(command, sp._is_powershell({"shell": shell}))
    known = {name.upper() if os.name == "nt" else name for name in child_environment(copies)}
    return [name for name in dict.fromkeys(scan.uses) if name not in scan.names and not SHELL_NAME_RE.fullmatch(name) and not HOST_NAME_RE.fullmatch(name)
            and (name.upper() if os.name == "nt" else name) not in known]


def syntax_only(command, *, copies, folder="", shell="bash"):
    """One text per fault of a command that does not run: its syntax, a program that this machine lacks, and a variable that nothing sets."""
    import scaffold_plan as sp
    from spawn_clauses import shell_file
    if _is_native(command):
        return []
    if "\0" in f"{command}{folder}{shell}":
        return ["no shell takes it, because it holds a NUL byte"]
    powershell = sp._is_powershell({"shell": shell})
    scan, faults, file = sp._scan(command, powershell), [], shell_file(shell)
    if file is None:
        faults.append(f"the shell `{shell}` is not on this machine")
    elif powershell:
        faults += ["a quote or a parenthesis stays open"] if scan.left_open else []
    else:
        try:
            done = _start([file, "-n"], input=command.replace("\r\n", "\n").encode("utf-8") + b"\n", capture_output=True, timeout=SYNTAX_SECONDS, check=False,
                          cwd=copies.scratch, env=child_environment(copies))
            lines = done.stderr.decode("utf-8", errors="replace").strip().splitlines()
            if done.returncode or any("here-document" in line for line in lines):
                faults.append(f"the shell refuses its syntax: {lines[0] if lines else f'exit {done.returncode}'}")
        except (OSError, subprocess.SubprocessError) as exc:
            faults.append(f"its syntax could not be tested: {exc}")
    return faults + _absent(command, scan, copies, folder, file) + [f"nothing sets the variable `{name}`" for name in unset_names(command, copies=copies, shell=shell)]


def _absent(command, scan, copies, folder, file):
    """A text for each program that neither the shell, the PATH nor a repository holds."""
    import scaffold_plan as sp
    from plan_lint_rules import KEEP_NOTHING
    from plan_output_rules import _name_of
    # Git Bash finds its own tools without the PATH of Windows.
    beside = [str(above / name) for above in list(Path(file).parents)[:3] for name in (".", "bin", "usr/bin")] if file and os.name == "nt" else []
    path, found = os.pathsep.join([os.environ.get("PATH", ""), *beside]), []
    for part in scan.parts:
        if not part.bare or re.search(r"[$`]|^\(\(|^[.:\[]$|^\[\[$", part.bare[0]) or any(word.startswith("`") for word in part.bare[:1]):
            continue
        typed, name = _typed(part, list(part.bare)), _name_of(list(part.bare))
        if name in sp.SHELL_WORDS | sp.GOES_TO | sp.GOES_BACK | set(sp.SETTERS) | set(sp.SHELL_WRAPPERS) | KEEP_NOTHING | {"eval", "source", "return", "shift", "trap", "break", "continue", "pushd", "popd", "mapfile", "readarray"}:
            continue
        if re.search(rf"(?:^|[\s;&|(]){re.escape(name)}\s*\(\s*\)", command) or (sp._is_powershell({"shell": Path(file).name}) if file else False):
            continue
        if re.search(r"[/\\]", typed):
            full = Path(os.path.abspath(Path(copies.root, folder, part.folder, typed.replace("\\", "/"))))
            held = any(shutil.which(str(one)) or one.is_file() for one in filter(None, (full, copies.place(full))))
        else:
            held = shutil.which(typed, path=path) is not None
        if not held:
            found.append(f"no program `{typed}` is on this machine")
    return list(dict.fromkeys(found))


# ---- an output and what the plan expects

def _shown(text, most=160):
    """The start of a text on one line, for a message."""
    lines = [line.strip() for line in str(text).strip().splitlines()]
    line = lines[0] if lines else ""
    more = f" and {len(lines) - 1} more lines" if len(lines) > 1 else ""
    return f"`{line[:most]}{'...' if len(line) > most else ''}`{more}" if line else "nothing"


def _number(text):
    """The number that a text consists of, or None."""
    text = str(text).strip()
    return Decimal(text) if re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?", text) else None


def _cited(name, values):
    """The value of `{fact:x}`, `{claim:x}`, `items` or `base`, or None."""
    return (values or {}).get(name.strip("{}"))


def judge(expect, result, *, values=None, must_print=False):
    """One text per entry of `expect` that the result of a run does not meet, and an empty list when each holds."""
    if not isinstance(result, dict):
        return ["the command did not run"]
    if result.get("refusal"):
        return [f"the command proves nothing: {result['refusal']}"]
    output, errors = (str(result.get(key) or "").replace("\r\n", "\n") for key in ("output", "errors"))
    errors = LINE_END_RE.sub("", errors)  # git says this of any changed file, so it decides nothing
    if must_print and not output.strip():
        return [f"the search printed nothing and ended with exit {result.get('exit')}, so it found nothing to rely on"]
    entries = [expect] if isinstance(expect, str) else expect or []
    return [told for entry in entries if (told := _unmet(entry, output, errors, result.get("exit"), values))]


def _unmet(entry, output, errors, code, values):
    """Why an output does not meet one entry, or None."""
    text = entry.strip() if isinstance(entry, str) else ""
    if form := re.fullmatch(r"exit ([0-9]+)", text):
        return None if code is not None and code == int(form[1]) else f"expected `{text}`, and it ended with exit {code}"
    if form := re.fullmatch(r"(=|>=|<=) (\S.*)", text, re.DOTALL):
        wanted = _number(_cited(form[2], values) if form[2].startswith("{") else form[2])
        if wanted is None:
            return f"`{text}` names no number here"
        printed = _number(output)
        if printed is None:
            return f"expected `{text}`, which needs exactly one number, and it printed {_shown(output)}"
        met = {"=": printed == wanted, ">=": printed >= wanted, "<=": printed <= wanted}[form[1]]
        return None if met else f"expected `{text}`, and it printed {_shown(output)}"
    if text == "empty":
        return f"expected no output, and it printed {_shown(output)}" if output.strip() else None
    if form := re.fullmatch(r"(has|not) \"(.+)\"", text, re.DOTALL):
        held = any(form[2].replace("\r\n", "\n") in printed for printed in (output, errors))
        return None if held == (form[1] == "has") else f"expected {_shown(text)}, and it printed {_shown(output if output.strip() else errors)}"
    if form := re.fullmatch(r"same as (items|base|\{(?:fact|claim):[^{}]+\})", text):
        value = _cited(form[1], values)
        if value is None:
            return f"`{text}` names a value that nobody gave"
        return _differs(text, output, value)
    return f"`{entry}` is no form of `expect` that an output can meet"


def _differs(text, output, value):
    """Why an output is not the same as a list, in any order, or as a text. None when it is."""
    if isinstance(value, list | tuple | set):
        printed, wanted = Counter(line.strip() for line in output.split("\n") if line.strip()), Counter(str(one).strip() for one in value)
        lacks, more = sorted((wanted - printed).elements()), sorted((printed - wanted).elements())
        parts = [f"{what} {', '.join(names[:5])}{' and others' if len(names) > 5 else ''}" for what, names in (("it lacks", lacks), ("it has too much:", more)) if names]
        return f"expected `{text}`, and {' and '.join(_shown(part, 400).strip('`') for part in parts)}" if parts else None
    same = [line.rstrip() for line in output.strip().split("\n")] == [line.rstrip() for line in str(value).replace("\r\n", "\n").strip().split("\n")]
    return None if same else f"expected `{text}`, which is {_shown(value)}, and it printed {_shown(output)}"
