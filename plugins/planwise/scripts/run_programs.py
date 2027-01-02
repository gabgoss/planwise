#!/usr/bin/env python3
"""Run one typed command in a copy of the repositories, and say why it cannot run there.

* `run_one(command, folder, shell, *, copies, minutes=None, long=False, pipefail=False)`: the result of one run. `folder` is a path from the
  project root or a full path in a repository, and the command runs at the same place of the copy.
* `run_native(call, *, folder, copies)`: the same for a call of the `Grep` or the `Glob` tool. `run_one` sends each such call here.

A result is a dict. `output` and `errors` hold the texts as the program printed them, so they name the folder of the copy. `exit` is the exit code
or None. `bytes` counts the output, `seconds` the time. `program` is the first program of the command and `version` the line in which it names its
version, or None. `refusal` is None, or why the run proves nothing. Its first words name the cause:

| First words | Cause |
|---|---|
| `MISSING` | a file or a folder that the command names is absent |
| `no program`, `a program cannot start` | exit 127, exit 126, or the same told by the shell behind a pipe |
| `wrong usage` | a program refuses its arguments |
| `nothing sets the variable` | a variable without a value, in `bash`, `sh`, `zsh` and `dash` |
| `OVER` | the command reached its limit and was stopped |
| `CUT` | the tool would cut the list, and the text holds the full number |

The limit is twice `minutes`, from 60 to 480 seconds. With `long` it is twice `minutes`, and at least an hour. `cache["until"]` of the copies, a reading
of `time.monotonic`, ends each run earlier, and `CallOver` then says that the run tells nothing about its command. At the limit, and at the end of a
command too, each program that it started is stopped. The real path of a repository in a command becomes that of the copy. A program in a folder
that git ignores is absent there, so it runs from its real place.

What nobody can see here: on Linux a program that starts a session of its own lives on. A `Glob` call lists no file that git ignores, because the
copy has none. A folder name with a space reads as the repository when the first word of it does.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import contextlib
import locale
import math
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path

from run_commands import (
    _forbidden,
    _gate_programs,
    _interpreters,
    _is_native,
    _is_python,
    _Reading,
    _typed,
    _words,
)
from run_copies import CopyError, _inside, child_environment, git

SHORTEST, LONGEST, HOUR = 60, 480, 3600
MOST_BYTES = 64 * 1024 * 1024  # a longer output is no output of a check
GREP_LINES = 250  # the lines that the Grep tool shows without `head_limit`
MISSING, OVER, CUT = "a file is missing", "it did not end", "the tool cuts its list"
STOPPED = 3  # the seconds in which a stopped program has to go

MISSING_RE = re.compile(r"no such file or directory|cannot find (?:the )?(?:path|file)|can't open file|file or directory not found|cannot access|no such file:", re.IGNORECASE)
USAGE_RE = re.compile(r"unrecogni[sz]ed (?:argument|option)|(?:invalid|unknown|illegal|no such|unexpected) (?:option|argument|switch)|arguments? (?:is|are) required|requires an argument|unmatched [\[({)]|invalid regular expression", re.IGNORECASE)
ABSENT_RE = re.compile(r"command not found|: not found$|is not recognized as", re.IGNORECASE)
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
# What may stand in front of a program in a command line.
IN_FRONT_RE = re.compile(r"(?:^|[\n;&|({`])\s*(?:(?:then|do|else|elif|if|while|until|!|&|time|exec|env|command|nohup|timeout\s+\S+)\s+|[A-Za-z_]\w*=\S*\s+)*[\"']?$")


def _start(words, **more):
    """Each process of this file starts here."""
    return subprocess.Popen(words, **more)


def _shell_file(shell):
    from spawn_clauses import shell_file
    return shell_file(shell)


def _result(refusal=None, **more):
    return {"output": "", "errors": "", "exit": None, "bytes": 0, "seconds": 0.0, "program": None, "version": None, "refusal": refusal, **more}


def _is_powershell(shell):
    return str(shell).strip().lower().removesuffix(".exe") in ("pwsh", "powershell")


# ---- the place and the text of a run

def _work_folder(folder, copies):
    """(the folder of the copy, None), or (None, why no command can run there)."""
    typed = str(folder or ".").replace("\\", "/") if os.name == "nt" else str(folder or ".")
    place = copies.place(Path(copies.root, typed))
    if place is None or not any(place.is_relative_to(copy) for copy in copies.values()):
        return None, f"the folder `{typed}` lies in no repository that has a copy"
    try:
        _inside(place, copies.scratch)
    except (CopyError, ValueError) as exc:
        return None, f"the folder `{typed}` is not free: {exc}"
    if not place.is_dir():
        return None, f"{MISSING}: the folder `{typed}` is not in the copy"
    return place, None


def _quoted(path, before, powershell):
    """A path as it has to stand behind the text `before`, which may have opened a quote."""
    escape = "`" if powershell else "\\"
    rest = re.sub(r"`.|'[^']*'|\"(?:`.|[^\"`])*\"" if powershell else r"\\.|'[^']*'|\"(?:\\.|[^\"\\])*\"", "", before, flags=re.DOTALL)
    opened = re.search(r"[\"']", rest)
    if opened is None:
        return re.sub(r"[^\w/\\:.,+@%=~-]", lambda sign: escape + sign[0], path)
    if opened[0] == "'":
        return path.replace("'", "''" if powershell else "'\\''")
    return re.sub(r"[$`\"]", lambda sign: escape + sign[0], path)


def _in_copies(text, copies, powershell=False):
    """A command with the path of the copy for each real path of a repository, in the spelling in which it was typed."""
    def letters(name):
        return "".join(sign if sign.isalnum() else r"\\?" + re.escape(sign) for sign in name)

    forms, found = [], {}
    for k, repo in enumerate(sorted(copies, key=lambda repo: -len(repo.parts))):
        gap = r"[\\/]+" if os.name == "nt" else "/+"
        front = rf"(?:{repo.drive[0]}:|(?P<m{k}>/{repo.drive[0]}))" if re.fullmatch(r"[A-Za-z]:", repo.drive) else letters(repo.drive)
        forms.append(rf"(?P<r{k}>{front}{''.join(gap + letters(part) for part in repo.parts[1:])})")
        found[f"r{k}"] = copies[repo]
    if not forms:
        return text

    def swap(match):
        name = match.lastgroup if match.lastgroup in found else next(key for key in found if match[key])
        path, typed = Path(found[name]).as_posix(), match[0]
        if match.groupdict().get("m" + name[1:]):
            path = f"/{path[0].lower()}{path[2:]}" if path[1:2] == ":" else path
        elif os.name == "nt" and "/" not in typed:
            path = path.replace("/", "\\\\" if "\\\\" in typed else "\\")
        return _quoted(path, match.string[:match.start()], powershell)
    # Behind a letter only an option such as `-I` may stand in front of a path.
    return re.sub(rf"(?:(?<![\w./\\-])|(?<=\s-\w))(?:{'|'.join(forms)})(?![\w-]|\.\w)", swap, text, flags=re.IGNORECASE if os.name == "nt" else 0)


def _real_programs(text, read, copies):
    """A command with the real path of each program that git ignores, because the copy lacks it."""
    for part in read.parts:
        words = _words(part)
        typed = _typed(part, words) if words else ""
        place = copies.place(full) if re.search(r"[/\\]", typed) and (full := read.full(typed, read.where(part) or "")) else None
        above = [(repo, copy) for repo, copy in copies.items() if place is not None and place.is_relative_to(copy)]
        if not above or _file_of(place):
            continue
        own = max(above, key=lambda pair: len(pair[1].parts))
        real = _file_of(own[0] / place.relative_to(own[1]))
        if real is None or git(own[0], "check-ignore", "-q", "--", str(real), fails=False) is None:
            continue

        def swap(match, real=real):
            before = match.string[:match.start()]
            return _quoted(real.as_posix(), before, read.powershell) if IN_FRONT_RE.search(before) else match[0]
        text = re.sub(rf"(?<![\w./\\-]){re.escape(typed)}(?![\w./\\-])", swap, text)
    return text


def _file_of(path):
    """The file of a program, which Windows also finds without its ending, or None."""
    if path.is_file():
        return path
    found = shutil.which(str(path))
    return Path(found) if found else None


# ---- one process with all that it starts

class _Group:
    """The programs of one command. `stop` ends each of them, also behind a command that ended."""

    def __init__(self, child):
        self.child, self.job = child, None
        if os.name != "nt":
            return
        import ctypes
        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        self.api.CreateJobObjectW.restype = ctypes.c_void_p
        self.job = self.api.CreateJobObjectW(None, None)
        # Windows ends the programs of a job with the last handle of it, so none outlives this process.
        limits = ctypes.create_string_buffer(144 if ctypes.sizeof(ctypes.c_void_p) == 8 else 112)
        limits[16:20] = (0x2000).to_bytes(4, "little")
        self.job = ctypes.c_void_p(self.job)
        self.api.SetInformationJobObject(self.job, 9, limits, len(limits))
        self.api.AssignProcessToJobObject(self.job, ctypes.c_void_p(int(child._handle)))

    def stop(self):
        if self.job is None:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(self.child.pid, signal.SIGKILL)
        else:
            self.api.TerminateJobObject(self.job, 1)
            self.api.CloseHandle(self.job)
        if self.child.poll() is None:
            with contextlib.suppress(OSError):
                self.child.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.child.wait(STOPPED)


def _execute(words, folder, limit, copies):
    """(the output, the errors, the exit code or None, the seconds, why it was stopped or None) of one process without an input."""
    env = {key: value for key, value in child_environment(copies).items() if key.upper() not in ("BASH_ENV", "ENV", "SHELLOPTS", "BASHOPTS", "PWD", "OLDPWD")}
    own = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
    held = _inside(copies.scratch / "shell", copies.scratch)
    told = None
    # A file and no pipe, because a program that lives on can hold a pipe open.
    with tempfile.TemporaryFile(dir=held) as out, tempfile.TemporaryFile(dir=held) as err:
        began = time.monotonic()
        child = _start(words, cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=err, **own)
        group = _Group(child)
        try:
            while True:
                left = limit - (time.monotonic() - began)
                try:
                    child.wait(max(0.01, min(0.25, left)))
                    break
                except subprocess.TimeoutExpired:
                    if left <= 0:
                        told = f"{OVER} within {limit:g} seconds, so it was stopped"
                    elif max(os.fstat(out.fileno()).st_size, os.fstat(err.fileno()).st_size) > MOST_BYTES:
                        told = f"it prints more than {MOST_BYTES} bytes, so it was stopped"
                    if told:
                        break
        finally:
            group.stop()
        seconds = time.monotonic() - began
        data = []
        for file in (out, err):
            file.seek(0)
            data.append(file.read(MOST_BYTES))
    return data[0], data[1], None if told else child.returncode, seconds, told


def _text(data):
    """The text of an output: UTF-8, or the code page of this machine, in which many programs of Windows print."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode(locale.getpreferredencoding(False), errors="replace")


def _shell_words(text, file, shell, copies, pipefail=False):
    """(the words that start a shell on a command, the name of the file that holds the command)."""
    held = _inside(copies.scratch / "shell", copies.scratch)
    held.mkdir(exist_ok=True)
    powershell = _is_powershell(shell)
    text = text.replace("\r\n", "\n")
    if powershell:
        text = f"[Console]::OutputEncoding = [Text.Encoding]::UTF8; $OutputEncoding = [Text.Encoding]::UTF8; $global:LASTEXITCODE = 0\n{text}\n$planOk = $?; if ($LASTEXITCODE) {{ exit $LASTEXITCODE }}; if (-not $planOk) {{ exit 1 }}"
    # A file and no argument, because a shell of Git for Windows changes the signs of an argument.
    handle, name = tempfile.mkstemp(prefix="command-", suffix=".ps1" if powershell else ".sh", dir=held)
    with os.fdopen(handle, "wb") as script:
        script.write(text.encode("utf-8-sig" if powershell else "utf-8", errors="surrogateescape") + b"\n")
    if powershell:
        return [file, "-NoProfile", "-NonInteractive", *(["-ExecutionPolicy", "Bypass"] if os.name == "nt" else []), "-File", name], Path(name).name
    strict = ["-o", "pipefail"] if pipefail and Path(file).stem.lower() in ("bash", "zsh") else []
    return [file, "-u", *strict, Path(name).as_posix()], Path(name).name


# ---- one run

def _limit(minutes, long=False):
    """The seconds that a command may take."""
    if isinstance(minutes, str):
        found = re.search(r"\d+(?:\.\d+)?", minutes)
        minutes = float(found[0]) if found else 0
    given = 0 if type(minutes) not in (int, float) or math.isnan(minutes) or minutes < 0 else minutes * 120
    return max(HOUR, given) if long else min(LONGEST, max(SHORTEST, given))


class CallOver(Exception):
    """The time of the call ended before a command did, so the command is open and its run says nothing."""


def run_one(command, folder, shell, *, copies, minutes=None, long=False, pipefail=False):
    """Run a command in the copies and return its result. A command that never runs starts nothing, and `refusal` says why. Raises `CallOver`."""
    if told := _forbidden(command, copies=copies, folder=str(folder or ""), shell=shell):
        return _result(told)
    if _is_native(command):
        return run_native(command, folder=folder, copies=copies)
    place, told = _work_folder(folder, copies)
    if told:
        return _result(told)
    file = _shell_file(str(shell).strip())
    if file is None:
        return _result(f"the shell `{shell}` is not on this machine")
    try:
        text = _in_copies(command, copies, _is_powershell(shell))
        read = _Reading(text, copies, str(folder or ""), shell)
        text = _real_programs(text, read, copies)
        program = _program(read, shell)
        words, name = _shell_words(text, file, shell, copies, pipefail)
        limit, left = _limit(minutes, long), copies.cache.get("until", math.inf) - time.monotonic()
        if left <= 0:
            raise CallOver
        output, errors, code, seconds, told = _execute(words, place, min(limit, left), copies)
        if told and told.startswith(OVER) and left < limit:
            raise CallOver
        version = _version(program, read, file, shell, place, copies)
    except (OSError, CopyError, ValueError, subprocess.SubprocessError) as exc:
        return _result(f"it did not start: {exc}")
    done = _result(told, output=_text(output), errors=_text(errors), exit=code, bytes=len(output), seconds=round(seconds, 3), program=program[1], version=version)
    if told is None:
        done["refusal"] = _fault(done, name, {str(_words(part)[0]) for part in read.parts if _words(part)})
    return done


def _speaker(line):
    """The program that an error line names in front."""
    return re.split(r"[:\s]", line)[0].rpartition("/")[2].removesuffix(".exe")


def _fault(done, name, programs):
    """Why a run proves nothing: a program, a file, a variable or an argument that is wrong there. None for a run that did its work."""
    lines = [line.strip() for line in ANSI_RE.sub("", done["errors"]).splitlines() if line.strip()]
    own = [found[1] for line in lines if name.endswith(".sh") and (found := re.match(rf".*{re.escape(name)}: ?(?:line )?\d+: ?(.*)", line))]  # the words of the shell itself
    for line in own:
        if found := re.match(r"(\w+): (?:unbound variable|parameter not set)", line):
            return f"nothing sets the variable `{found[1]}`"
        if ABSENT_RE.search(line):
            return f"no program: {line}"
        if MISSING_RE.search(line) and done["exit"] not in (126, 127):
            return f"{MISSING}: {line}"
    first = next(iter(own or lines), f"exit {done['exit']}")
    if name.endswith(".ps1") and (line := next((line for line in lines if ABSENT_RE.search(line)), None)):
        return f"no program: {line}"
    if done["exit"] in (126, 127):
        return f"{'no program' if done['exit'] == 127 else 'a program cannot start'}: {first}"
    if own:
        # A program inside `$( )` that lacks its file prints nothing, and the shell then stops at the empty text.
        if line := next((line for line in lines if name not in line and MISSING_RE.search(line) and _speaker(line) in programs), None):
            return f"{MISSING}: {line}"
        return f"the shell stops at it: {first}"
    # Behind a pipe the exit code is 0, and there only the words of a program of the command count.
    heard = lines if done["exit"] else [line for line in lines if _speaker(line) in programs]
    if line := next((line for line in heard if MISSING_RE.search(line)), None):
        return f"{MISSING}: {line}"
    if line := next((line for line in heard if USAGE_RE.search(line)), None):
        return f"wrong usage: {line}"
    if done["exit"] and (line := next((line for line in heard if re.match(r"usage:", line, re.IGNORECASE)), None)):
        return f"wrong usage: {line}"
    return None


def _program(read, shell):
    """(the part of the first program, its name). A command of builtins only belongs to its shell."""
    import scaffold_plan as sp
    from plan_lint_rules import KEEP_NOTHING
    for part in read.parts:
        words = _words(part)
        if words and not re.match(r"\(\(|[\[$`]|\.\w", words[0]) and str(words[0]).lower() not in sp.SHELL_WORDS | sp.GOES_TO | sp.GOES_BACK | set(sp.SETTERS) | KEEP_NOTHING:
            return part, str(words[0])
    return None, str(shell).strip()


def _version(program, read, file, shell, place, copies):
    """The line in which a program names its version, or None. Only a program that is known to answer `--version` is asked."""
    import scaffold_plan as sp
    from plan_output_rules import TEXT_READERS, _name_of
    from plan_reach import TEST_RUNNERS
    part, name = program
    if part is None and _is_powershell(shell):
        return None
    plain = _name_of([name])
    known = {"git", *sp.READERS, *TEXT_READERS, *TEST_RUNNERS, *_interpreters(), *_gate_programs(read.config)}
    if part is not None and not (plain in known or _is_python(plain)):
        return None
    typed = name if part is None else _typed(part, _words(part))
    if not re.fullmatch(r"[\w./:+-]+", typed):
        return None
    held = copies.cache.setdefault("versions", {})
    key = (str(shell), typed, str(place) if "/" in typed else "")
    if key not in held:
        words = [file, "--version"] if part is None else _shell_words(_real_programs(f"{typed} --version", _Reading(f"{typed} --version", copies, place.as_posix(), shell), copies), file, shell, copies)[0]
        output, _errors, code, _seconds, _told = _execute(words, place, 20, copies)
        held[key] = next((line.strip() for line in _text(output).splitlines() if re.search(r"\d", line)), None) if code == 0 else None
    return held[key]


# ---- a call of a native tool

def run_native(call, *, folder, copies):
    """Answer a call of the `Grep` or the `Glob` tool with the readers of the plan linter. It starts no shell."""
    import lint_gate_glob_tool as glob_tool
    import lint_gate_grep_tool as grep_tool
    from lint_verification_gates import resolve_argv
    began, tool = time.monotonic(), "Glob" if call.lstrip().startswith("Glob") else "Grep"
    done = _result(program=tool)
    place, told = _work_folder(folder, copies)
    words, unread = resolve_argv(_in_copies(call, copies))
    if re.match(r"\s*\w+\s*\(", call):
        unread = f"the {tool} call holds parentheses, and its arguments must be written name=value behind the name of the tool"
    if told or unread:
        return {**done, "refusal": told or unread}
    limit, words, told = _head_limit(tool, words)
    params, unread = (None, told) if told else (glob_tool.parse_glob_call if tool == "Glob" else grep_tool.parse_grep_call)(words)
    if params is None:
        return {**done, "refusal": unread}
    # Both readers look for a relative path in each folder above too, so it has to stand in the copy first.
    path = params["path"] or "."
    target = Path(os.path.abspath(place / path))
    if not any(target.is_relative_to(copy) for copy in copies.values()):
        return {**done, "refusal": f"the {tool} path {path!r} leads out of the copies"}
    try:
        _inside(target, copies.scratch)
        if not target.exists():
            return {**done, "refusal": f"{MISSING}: the {tool} path {path!r} is not in the copy"}
        if tool == "Glob":
            found, told = glob_tool.run_glob_call(params, cwd=place, limit=None)
        else:
            found, told = grep_tool.run_grep_call(params, cwd=place)
    except (CopyError, OSError, ValueError, RecursionError) as exc:
        found, told = None, str(exc)
    if found is None:
        return {**done, "refusal": told}
    count = found["stdout"].count("\n")
    if grep_tool.saw_no_file(found):
        told = f"the {tool} call read no file, so its empty list says nothing"
    elif limit is not None and count > limit:
        told = f"{CUT}: it has {count} {'files' if tool == 'Glob' else 'lines'}, and the {tool} tool shows {limit} here"
    return {**done, "output": found["stdout"], "errors": found["stderr"], "exit": found["returncode"], "bytes": len(found["stdout"].encode("utf-8", errors="replace")),
            "seconds": round(time.monotonic() - began, 3), "refusal": told}


def _head_limit(tool, words):
    """(the entries that the tool shows or None for all, the call without `head_limit`, why the call is refused or None)."""
    from lint_gate_glob_tool import RESULT_LIMIT
    if tool == "Glob":
        return RESULT_LIMIT, words, None
    typed = [word.partition("=")[2] for word in words if word.startswith("head_limit=")]
    words = [word for word in words if not word.startswith("head_limit=")]
    if len(typed) > 1 or any(not re.fullmatch(r"[0-9]{1,9}", text) for text in typed):
        return None, words, f"`head_limit` needs one number, got {', '.join(typed)}"
    limit = int(typed[0]) if typed else GREP_LINES
    return limit or None, words, None
