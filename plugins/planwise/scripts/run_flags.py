#!/usr/bin/env python3
"""Read the code of a script that a typed command starts: what it reaches, and which flags it knows.

* `arguments(command, *, copies, folder="", shell="bash", config=None, made=None, notes=None, allow=None)`: one text per call of a script of a
  repository with an unknown flag or without a required one. It reads the help text that the script prints in the copy. `made` is {path: signature}
  of the scripts that an earlier task writes. A script that nobody can ask gives a line in `notes`. `allow` is asked before each start of a script,
  and when it returns False (no time is left) or a text (the reason), no script starts.
* `_file_reaches(file)`, `_python_reaches(code)`: the program or the HTTP call by which a script or a Python code reaches another machine, or None.

A script starts for its help text only when the command may run and the code of the script reads `--help`: a parser of `argparse`, `click`, `typer`
or `getopt` in Python, a `case` or `getopts` in a shell script. Else the code of an `argparse` parser serves.

What nobody can see here: a request of an imported module, work that a script does before it reads its flags, and the flags that another module adds.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import ast
import os
import re
import shlex
from pathlib import Path

from run_commands import (
    GIT_REMOTE,
    REMOTE,
    _installs,
    _interpreters,
    _is_native,
    _is_python,
    _Reading,
    _script,
    _typed,
    _words,
    may_run,
)

# ---- what a script reaches

# What Python code calls to reach another machine, and to start a program.
HTTP_RE = re.compile(r"(?:urllib\.request|urllib2)\.(?:urlopen|urlretrieve)|(?:requests|httpx)\.(?:get|post|put|patch|delete|head|options|request|stream|Session|Client|AsyncClient)(?:\.\w+)*|"
                     r"aiohttp\.(?:ClientSession|request)|urllib3\.(?:PoolManager|request)|http\.client\.HTTPS?Connection|socket\.create_connection|smtplib\.SMTP\w*|ftplib\.FTP\w*")
STARTS_RE = re.compile(r"subprocess\.(?:run|Popen|call|check_call|check_output|getoutput|getstatusoutput)|os\.(?:system|popen|startfile|exec\w+|spawn\w+|posix_spawnp?)|asyncio\.create_subprocess_(?:exec|shell)|pty\.spawn")


def _file_reaches(file):
    """What a shell script or a Python script calls itself to reach another machine, or None. It follows no import."""
    from plan_program_texts import _language
    try:
        text = file.read_bytes().decode("utf-8", errors="replace").replace("\r\n", "\n")
    except OSError:
        return None  # the run itself names a file that nobody can read
    language = _language(file.name, text)
    return _python_reaches(text) if language == "python" else _shell_reaches(text, language == "powershell") if language in ("shell", "powershell") else None


def _shell_reaches(text, powershell=False):
    """The program that stands at the place of a command in a shell text and reaches another machine, or None."""
    import scaffold_plan as sp
    from plan_output_rules import _name_of
    for part in sp._scan(text, powershell).parts:
        for words in (list(part.bare), _words(part)):
            name, rest = _name_of(words), [str(word) for word in words[1:]]
            if name in REMOTE:
                return f"`{name}`"
            if name == "git" and rest and (rest[0] in GIT_REMOTE or rest[:2] == ["remote", "update"]):
                return f"`git {rest[0]}`"
            if words and _installs(words):
                return f"`{' '.join([name, *rest[:3]])}`"
    return None


def _python_reaches(code):
    """The HTTP call of Python code, or the program that it starts and that reaches another machine, or None."""
    from plan_program_texts import _tree
    tree = _tree(code, "python")
    if tree is None:
        return None
    calls, nodes, given = _calls(tree), list(ast.walk(tree)), {}
    for node in nodes:
        for target in node.targets if isinstance(node, ast.Assign) else ():
            if isinstance(target, ast.Name):
                given.setdefault(target.id, []).append(node.value)

    def texts(node, depth=0):
        """The commands that an argument can name, with `x` for a word that nobody can read."""
        if isinstance(node, ast.Constant):
            return [node.value] if isinstance(node.value, str) else []
        if isinstance(node, ast.JoinedStr):
            return ["".join(own.value if isinstance(own, ast.Constant) else "x" for own in node.values)]
        if isinstance(node, (ast.List, ast.Tuple)):
            return [" ".join((texts(own, depth + 1) or ["x"])[0] for own in node.elts)]
        if isinstance(node, ast.BinOp):
            return texts(node.left, depth + 1)
        return [text for value in given.get(node.id, ()) for text in texts(value, depth + 1)] if isinstance(node, ast.Name) and depth < 4 else []

    for name, _call in calls:
        if HTTP_RE.fullmatch(name):
            return f"`{name}`"
    functions = [(node.name, {id(call) for call in ast.walk(node) if isinstance(call, ast.Call)}) for node in nodes if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
    own = set()
    while True:  # a function of the code that starts a program does so for its callers
        starts = [(call, name.rpartition(".")[2].lstrip("?") if name.startswith("?") else "") for name, call in calls if STARTS_RE.fullmatch(name) or (name.startswith("?") and name.rpartition(".")[2].lstrip("?") in own)]
        more = {name for name, inside in functions if inside & {id(call) for call, _name in starts}} - own
        if not more:
            break
        own |= more
    # The functions that put `git` in front of the words that they get.
    of_git = {name for name, inside in functions for call, _name in starts if id(call) in inside and call.args and any(text.split()[:1] == ["git"] for text in texts(call.args[0]))}
    for call, function in starts:
        values = [*call.args, *(word.value for word in call.keywords if word.arg in ("args", "cmd", "command"))]
        found = [text for value in values for text in texts(value)]
        for text in (*found, " ".join(["git", *found] if function in of_git else found)):
            if told := _shell_reaches(text):
                return told
    return None


# ---- the flags of a script call

# What the code of a Python script calls to read `--help`.
PARSERS_RE = re.compile(r"argparse\.ArgumentParser|click\.(?:command|group)|typer\.(?:run|Typer)|getopt\.(?:gnu_)?getopt")
CASE_RE = re.compile(r"\bcase\b[^\n]*?\sin\b(.*?)\besac\b", re.DOTALL)
CASE_HELP_RE = re.compile(r"(?:^|\n|;;)\s*\(?(?:[^\s|()]+\s*\|\s*)*[\"']?(?:--help|-h)[\"']?\s*(?:\|[^()\n]*)?\)")
FLAG_RE = re.compile(r"(?<![\w-])--?[A-Za-z][\w-]*")
ADDED_RE = re.compile(r"add_argument\(([^()]*(?:\([^()]*\)[^()]*)*)\)")


class _Help:
    """What a help text, a usage line or the code of a parser says: the known flags, the groups of which one flag is owed, and the verbs."""

    def __init__(self, text):
        self.flags, self.owed, self.verbs, self.usage, self.rest = set(), [], set(), "", False
        if text is None:
            return
        alike = []  # the names of one flag, which stand in one row
        if added := ADDED_RE.findall(text):
            for call in added:
                names = re.findall(r"[\"'](--?[A-Za-z][\w-]*)[\"']", call)
                self.flags.update(names)
                if names and re.search(r"required\s*=\s*True", call):
                    self.owed.append(names)
            self.usage = f"its parser knows {', '.join(sorted(self.flags))}"
            return
        found = re.search(r"usage:.*?(?=\n[^\S\n]*\n|\Z)", text, re.IGNORECASE | re.DOTALL)
        usage = re.sub(r"\s+", " ", found[0] if found else text if FLAG_RE.search(text) and "\n\n" not in text.strip() else "").strip()
        self.usage = usage
        # The options of the list below the usage: a line opens with them, and two blanks end them.
        rows = re.split(r"\n(?=[^\S\n]+-)", text)
        for row in rows[1:]:
            head = re.split(r"\s{2,}|\n", row.strip())[0]
            names = FLAG_RE.findall(head)
            self.flags.update(names)
            alike.append(names)
            if names and "[required]" in row:
                self.owed.append(names)
        self.flags.update(FLAG_RE.findall(usage))
        plain = usage
        while (shorter := re.sub(r"\[[^\[\]]*\]", " ", plain)) != plain:
            plain = shorter
        if verbs := re.search(r"(?<!\S)\{([\w,-]+)\}", plain):
            self.verbs = set(verbs[1].split(","))
            plain = plain[:verbs.start()]
        self.rest = "..." in plain and not self.verbs
        for group in re.findall(r"\(([^()]*)\)", plain):
            if names := FLAG_RE.findall(group):
                self.owed.append(names)
        self.owed += [[name] for name in FLAG_RE.findall(re.sub(r"\([^()]*\)", " ", plain))]
        self.owed = [[*names, *(other for row in alike if set(row) & set(names) for other in row if other not in names)] for names in self.owed]


def _flag_faults(told, rest, shortens):
    """(the faults of the words behind a script, the first word that is a verb of it or None, the words behind that verb)."""
    faults, given, verb, behind = [], set(), None, []
    for k, word in enumerate(rest):
        if word == "--":
            break
        if not word.startswith("-") or not re.match(r"--?[A-Za-z]", word):
            if word in told.verbs:
                verb, behind = word, rest[k + 1:]
                break
            if told.rest and not (k and rest[k - 1].startswith("-")):
                break
            continue
        name = word.partition("=")[0]
        if name not in told.flags:
            near = [flag for flag in told.flags if flag.startswith(name)] if shortens and name.startswith("--") else []
            if not near and not name.startswith("--"):
                near = [name[:2]] if name[:2] in told.flags else []  # `-n5` and `-xv`
            if len(near) != 1:
                faults.append(f"it knows no `{name}`" if not near else f"`{name}` can mean {' and '.join(sorted(near))}")
                continue
            name = near[0]
        given.add(name)
    faults += [f"it needs {' or '.join(f'`{name}`' for name in names)}" for names in told.owed if not given & set(names)]
    return faults, verb, behind


def arguments(command, *, copies, folder="", shell="bash", config=None, made=None, notes=None, allow=None):
    """One text per call of a script that the script would refuse for a flag. The command itself does not run."""
    notes = [] if notes is None else notes
    if not isinstance(command, str) or not command.strip() or _is_native(command):
        return []
    try:
        read = _Reading(command, copies, folder, shell, config)
    except (ValueError, RecursionError, OverflowError) as exc:
        notes.append(f"`{command}`: nobody can read its flags: {exc}")
        return []
    signatures = {read.copies.place(path): "\n".join([text] if isinstance(text, str) else map(str, text or ())) for name, text in (made or {}).items() if (path := read.from_root(name))}
    faults, refused = [], []

    def ask(typed, folder):
        """Why a script may not start for its help text, or None."""
        if not refused:
            refused.append(may_run(command, {}, copies=copies, config=config, row={"folder": read.folder, "shell": shell}))
        if told := refused[0] or may_run(typed, {}, copies=copies, config=config, row={"folder": folder, "shell": shell}):
            return told
        answer = allow is None or allow()
        return answer if isinstance(answer, str) else None if answer else "the time of this call is over"

    for part in read.parts:
        words = _words(part)
        if words and (found := _called(read, part, words)):
            script, file, rest = found
            if not {"--help", "-h"} & set(rest):
                faults += [f"`{command}`: {text}" for text in _call_faults(read, part, script, file, rest, signatures.get(file), shell, ask, notes)]
    return faults


def _called(read, part, words):
    """(the words that start a script of a repository, its file in the copy, the words behind it), or None."""
    from plan_reach import Reach
    typed, name = _typed(part, words), str(words[0]).lower()
    if name in _interpreters() or _is_python(name):
        script, is_module = _script(words)
        if script is None or script not in words:
            return None
        k = [str(word) for word in words].index(script)
        front, rest = [typed, *map(str, words[1:k + 1])], words[k + 1:]
        if is_module:
            files = Reach(read.copies.root).scripts(script, read.folder)
            path = files[-1] if files else None
        else:
            path = read.full(script, read.where(part) or "")
    elif re.search(r"[/\\]", typed):
        front, rest, path = [typed], words[1:], read.full(typed, read.where(part) or "")
    else:
        return None
    path = None if path is None else Path(os.path.abspath(Path(read.copies.root, path)))
    place = None if path is None else read.copies.place(path)
    return None if place is None else (front, place, [str(word) for word in rest])


def _readable(faults, name, part, rest, notes):
    """The faults without those for a missing flag, when a variable or `xargs` can give the call more words."""
    hidden = "xargs" in part.front or any(word[:1] in ("$", "`") and not (k and rest[k - 1].startswith("-")) for k, word in enumerate(rest))
    if hidden and (owed := [text for text in faults if text.startswith("it needs")]):
        notes.append(f"`{name}`: {'. '.join(owed)}, and nobody can read each word of this call")
        return [text for text in faults if text not in owed]
    return faults


def _call_faults(read, part, script, file, rest, signature, shell, ask, notes):
    """The faults of one call, by the signature or else by the help text of the script, and by that of each verb."""
    name = script[-1]
    if signature is not None:
        told = _Help(signature)
        if not told.flags:
            notes.append(f"`{name}`: its signature names no flag, so nobody compared this call with it")
            return []
        faults = _readable(_flag_faults(told, rest, True)[0], name, part, rest, notes)
        return [f"`{name}` is wrong: {text}. {told.usage}" for text in faults]
    try:
        code = file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []  # the run itself names a file that is absent
    faults, asked = [], []
    for _depth in range(4):
        told, why = _help_of([*script, *asked], code, file, read, part, shell, ask)
        if told is None:
            own = None if asked else _parser_in(code, file)
            if own is None or why.endswith("is over"):
                notes.append(f"`{' '.join([name, *asked])}` {why}, so nobody compared the flags of this call" if own is None else f"`{name}` {why}, so only its code was read")
            if own is None:
                break
            told = own
        found, verb, behind = _flag_faults(told, rest, "allow_abbrev=False" not in code and re.search(r"argparse|optparse|getopt\b", code) is not None)
        if "parse_known_args" in code and (loose := [text for text in found if "knows no" in text]):
            notes.append(f"`{name}`: {'. '.join(loose)}, and it lets an unknown flag pass")
            found = [text for text in found if text not in loose]
        faults += [f"`{name}` is wrong: {text}. {told.usage}" for text in _readable(found, name, part, rest, notes)]
        if verb is None:
            break
        asked, rest = [*asked, verb], behind
    return faults


def _reads_help(code, file):
    """The syntax of a script shows that it reads `--help`. A comment or a text that names the flag is none."""
    import plan_program_texts as texts
    language = texts._language(file.name, code)
    if language == "python":
        return any(PARSERS_RE.fullmatch(name) for name, _call in _calls(texts._tree(code, language)))
    if language != "shell":
        return False
    # A text with a blank is none of the patterns of a `case`.
    plain = re.sub(r"<<-?[^\S\n]*([\"']?)(\w+)\1[^\n]*\n.*?^\s*\2[^\S\n]*$", "", texts._uncommented(code, language), flags=re.DOTALL | re.MULTILINE)
    plain = re.sub(r"\"[^\"\n]*\s[^\"\n]*\"|'[^'\n]*\s[^'\n]*'", "x", plain)
    return re.search(r"\bgetopts\s+[\"']?[\w:]*h", plain) is not None or any(CASE_HELP_RE.search(body) for body in CASE_RE.findall(plain))


def _calls(tree):
    """[(the full name by the imports, the call)] of each call of Python code. A name that no import brings has a `?` in front."""
    names, found, nodes = {}, [], list(ast.walk(tree)) if tree is not None else []
    for node in nodes:
        if isinstance(node, ast.Import):
            names.update({one.asname or one.name.partition(".")[0]: one.name if one.asname else one.name.partition(".")[0] for one in node.names})
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.update({one.asname or one.name: f"{node.module}.{one.name}" for one in node.names})
    for node in nodes:
        if isinstance(node, ast.Call):
            parts, func = [], node.func
            while isinstance(func, ast.Attribute):
                parts.insert(0, func.attr)
                func = func.value
            found.append((".".join([names.get(func.id, f"?{func.id}") if isinstance(func, ast.Name) else "?", *parts]), node))
    return found


def _parser_in(code, file):
    """The flags that the code of an `argparse` parser names, or None when the code does not show them all."""
    if file.suffix != ".py":
        return None
    from plan_program_texts import _tree
    told, calls = _Help(None), _calls(_tree(code, "python"))
    parsers = [call for name, call in calls if name == "argparse.ArgumentParser"]
    added = [call for name, call in calls if name.endswith(".add_argument")]
    # Another function can add flags to a parser or a group that it gets, by its name or as the call that makes it.
    makers = [*parsers, *(call for name, call in calls if re.search(r"\.add_(?:parser|subparsers|argument_group|mutually_exclusive_group)$", name))]
    given = {ast.unparse(target) for node in ast.walk(_tree(code, "python") or ast.Module([], [])) if isinstance(node, ast.Assign) for target in node.targets if ast.unparse(node.value) in set(map(ast.unparse, makers))}
    given |= set(map(ast.unparse, makers))
    shared = any(ast.unparse(value) in given for _name, call in calls for value in (*call.args, *(word.value for word in call.keywords)))
    if len(parsers) != 1 or not added or shared or re.search(r"\bparents\s*=|fromfile_prefix_chars|prefix_chars", code):
        return None
    for call in added:
        names = [own.value for own in call.args if isinstance(own, ast.Constant) and isinstance(own.value, str)]
        hidden = any(word.arg is None or (word.arg == "action" and not (isinstance(word.value, ast.Constant) and isinstance(word.value.value, str))) for word in call.keywords)
        if len(names) != len(call.args) or not names or hidden:
            return None
        flags = [name for name in names if name.startswith("-")]
        told.flags.update(flags)
        if flags and any(word.arg == "required" and isinstance(word.value, ast.Constant) and word.value.value is True for word in call.keywords):
            told.owed.append(flags)
    if "add_subparsers" in code:
        told.owed = []  # nobody knows here which verb owes a flag
    told.usage = f"its parser knows {', '.join(sorted(told.flags))}"
    told.flags |= {"-h", "--help"}
    return told


def _help_of(words, code, file, read, part, shell, ask):
    """(what a script prints for `--help`, None), or (None, why nobody can ask it)."""
    import scaffold_plan as sp
    from run_programs import run_one
    if not _reads_help(code, file):
        return None, "has no code that reads `--help`"
    if any("$" in word or "`" in word for word in words):
        return None, "has a name that nobody can read"
    command = " ".join(f"'{word}'" if read.powershell else shlex.quote(word) for word in [*words, "--help"])
    command = f"& {command}" if read.powershell else command
    folder = sp._in_folder(read.folder, part.folder) or "."
    held = read.copies.cache.setdefault("helps", {})
    key = (command, folder, shell, code)
    if key not in held:
        if told := ask(command, folder):
            return None, f"is not asked for its help text, because {told}"
        held[key] = run_one(command, folder, shell, copies=read.copies)
    done = held[key]
    told = _Help(done["output"].replace("\r\n", "\n")) if done["exit"] == 0 and not done["refusal"] else None
    return (told, None) if told and (told.flags or told.verbs) else (None, "prints no help text")
