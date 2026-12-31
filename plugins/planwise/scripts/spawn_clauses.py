"""The clauses of the spawn prompt that depend on the commands, the gates and the stops of a task, for `spawn_slots.py`.

`CLAUSES` maps a slot to a function of the `call` that `spawn_slots.py` describes. It returns the text or "", and it raises `EmptySlot` when a value is absent.

| Slot | Source |
|---|---|
| `environment` | `folder` and `shell` of the task, its runs and its checks, each command that departs from the rest, the interpreter, and each `tool` with the path that the shell of its command finds. The first command of the runner prints each path and version again. A task with `runs_in` gets this text alone, as the first lines of the sheet of a person |
| `first_dispatch` | the first-spawn diagnostic of `handlers/run.md`, while no row of the Recovery file has a Dispatch ID and `--dispatch` is not above 1 |
| `long_runs` | each run and check with `minutes`: its timeout by `timeout_of`, and above five minutes the recipe of `wait_lines` |
| `ceiling` | the edits, the context and the turns, when one count of `_is_heavy` passes its limit |
| `write_by` | 80 percent of the turn limit of the runner |
| `approval` | each answer of the user in the Recovery file for each gate before the task, its `then`, and for each effect the lowest one of the typed cap and the caps that `amounts` of `spawn_slots.py` reads. The words of a cell with caps stand beside the answer. An answer names a typed outcome that allows the task, without a word of `taken_back` behind it, or holds a cap and nothing else |
| `stop` | the lines of `stop_lines`, with `--dispatch` those of this dispatch and the steps that it does |
| `branches` | `if_fails` of the steps, and `outcomes` of the criteria |
| `permitted` | for each step its runs and checks, the outputs that it writes, and the target of each effect |
| `read_list` | for a blind task: the reads of `task_lists` that its task file names and that the runner opens itself |
| `blind` | the block of `handlers/run.md`, with the entries of the task and the withheld paths that the blind check prints |

* `ask_shell(name, folder, shell)`: the path of a program as this shell prints it from this folder, or None. `shell_file(shell)` is the file of the shell.
* `closed(call, slot, text)`: why a text may not stand in the prompt, or "". A blind task must not see a withheld value, and no task the answer of a control row.

A blind prompt holds the words of the task file or of the run handler where they exist, because the blind check knows their source.

What it cannot see: the version that a program prints now, which only the first command shows, a cap in words such as "half of it", a condition behind an allowed answer,
and a withheld value in other words.
"""

from __future__ import annotations

import copy
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections import namedtuple
from decimal import Decimal
from pathlib import Path

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from dispatch_preflight import (
    _short_number,
    _whole_token,
    blind_findings,
    prompt_sources,
    section_lines,
)
from markdown_parser import split_row_cells
from render_tables import code
from spawn_slots import (
    PENDING,
    EmptySlot,
    _written,
    amounts,
    blind_rows,
    is_blind,
    recovery_values,
    session_path,
    taken_back,
    withheld_names,
)

# A program with a version: the text of `tool`, the word that starts it, the words between it and its options, such as `-m pytest`, the shell, and the path.
Program = namedtuple("Program", "tool word args shell path")
_VERSION_RE = re.compile(r"\s+[vV]?\d[\w.+-]*")
_CITED_RE = re.compile(r"(?<!\{)\{(?:fact|census):\s*([^{}]+?)\s*\}(?!\})")
_URL_RE = re.compile(r"https?://[^\s\"'`<>|;)]+")
_PYTHON_RE = re.compile(r"py(?:thon)?[\d.]*")
# Words of a shell that are no program, or whose `--version` says nothing.
_BUILTIN_RE = re.compile(r"cd|echo|test|\[|\[\[|export|set|unset|printf|true|false|exit|read|pwd|source|\.|:|for|if|while|do|done|then|fi|else|wait|sleep|time|eval|"
                         r"exec|command|type|trap|return|local|shift|foreach|switch|try|function|throw|param|pushd|popd|dirs|shopt|let|mapfile|readarray|declare|typeset|readonly|"
                         r"alias|unalias|bind|builtin|caller|comp\w+|disown|enable|fc|fg|bg|jobs|getopts|hash|help|history|kill|umask|ulimit|suspend|times|logout|break|continue|"
                         r"until|case|esac|select|elif|\]\]")
# The words that `cmd` runs itself, so `where` finds no file of them.
_OF_CMD_RE = re.compile(r"assoc|call|chdir|cls|color|copy|date|del|dir|erase|goto|md|mkdir|mklink|move|path|pause|popd|pushd|rd|rem|ren|rename|rmdir|start|title|ver|"
                        r"vol")
_NO_ANSWER = {"", "-", "pending", "deferred", "no answer", "none", "n/a"}
# What this script writes itself: the number of a step, a try, a dispatch, a line or a duration, and a `none`.
_OWN_NUMBERS_RE = re.compile(r"\bsteps? \d+(?: (?:to|run) \d+)*|\btry \d+ more times|\bdispatch \d+|\blines \d+-\d+|\babout [\d.]+ minutes|\btimeout \d+ ms|\b(?:launches|writes|fetches) none\b", re.IGNORECASE)


def _told(call, text, place, commands=""):
    """A text of the plan on one line with its values, as the task file shows it."""
    from render_tables import _told as told
    return told(text, call.job.env.typed_plan, f"{call.job.task_id}, {place}", call.job.root, call.job.typed, commands)


def _around(call):
    """(what the handlers of a task file take, their `up`)."""
    from render_checks import up_of
    env = copy.copy(call.job.env)
    env.tmpl, env.typed_task, env.task = "task", call.job.typed, call.job.own
    return env, up_of(env)


def _own_checks(call):
    """[(id, check, command or None)] of the checks that the runner runs."""
    from render_checks import _typed
    return [(name, check, command) for _place, name, check, command in _typed(*_around(call)) if check.get("owner") != "orchestrator"]


def _short(command):
    """A command as a code span. One of several lines shows its first one."""
    first, *rest = command.strip().splitlines() or [""]
    return f"{code(first.strip())}{' and the lines below it' if rest else ''}"


# ---------------------------------------------------------------- the environment

def _valued(call, text):
    """A text with each fact. A value that moves comes from the Recovery file."""
    from plan_fields import _plain
    from scaffold_plan import _cited, _has

    def value(match):
        fact = _cited(f"fact:{match[1]}", call.job.up, call.job.typed) or {}
        found = next((row.value for row in recovery_values(call.recovered) if row.name == match[1] and not row.row), None)
        if found is None and fact.get("value") not in (None, "", []) and not _has(fact, "on_drift"):
            return match[0]  # a value that nothing moves
        return _written(found, call, f"the fact {match[1]}, which the environment cites", any(_has(fact, key) for key in ("made_by", "command")))
    return _CITED_RE.sub(value, _plain(_CITED_RE.sub(value, text), call.job.up))


def _with_place(call, row):
    """A command with its folder and its shell, or those of the task, each with the value of its facts."""
    from scaffold_plan import _is_text
    return {**row, **{key: _valued(call, text) for key in ("folder", "shell") if _is_text(text := row.get(key) or call.job.typed.get(key))}}


def _place(row, task, root):
    """(the spelled folder, the shell, the folder itself) of a command."""
    from render_prompt import _spelled
    from scaffold_plan import _is_text
    folder, shell = (next((obj[key].strip() for obj in (row, task) if _is_text(obj.get(key))), default) for key, default in (("folder", "."), ("shell", "bash")))
    return _spelled(folder, root), shell, Path(os.path.abspath(root / os.path.expanduser(folder.replace("\\", "/"))))


def shell_file(shell):
    """The file of a shell, or None. On Windows a `bash` of the system folder starts another system, so the one beside git comes first."""
    found = shutil.which(shell)
    if os.name == "nt" and shell.lower() == "bash" and (found is None or "system32" in found.lower() or "windowsapps" in found.lower()):
        git = shutil.which("git")
        beside = [folder / "bin" / "bash.exe" for folder in Path(git).parents[:3]] if git else []
        return next((str(path) for path in beside if path.is_file()), None)
    return found


def _kind(shell):
    """The name of a shell without its folder and its ending: `cmd`, `powershell` for each PowerShell, or a name such as `bash`."""
    name = _base(shell.strip())
    return "powershell" if name in ("powershell", "pwsh") else name


_PS_TYPES = "Application,ExternalScript"  # a program, or a script such as `x.ps1`


def ask_shell(name, folder, shell):
    """The path of a program as `shell` prints it from `folder`, or None when it finds no file of this name."""
    file, kind = shell_file(shell), _kind(shell)
    if file is None or (kind == "cmd" and not re.fullmatch(r"[\w.+-]+", name)):
        return None
    if kind == "powershell":
        words = [file, "-NoProfile", "-Command", ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
                 f"(Get-Command -Name {_quoted(name, shell)} -CommandType {_PS_TYPES} -ErrorAction SilentlyContinue | Select-Object -First 1).Source")]
    elif kind == "cmd":
        words = [file, "/d", "/c", f"chcp 65001>nul & where {name}"]
    else:
        words = [file, "-c", 'type -P -- "$1"' if kind == "bash" else 'command -v -- "$1"', "_", name]
    try:
        done = subprocess.run(words, capture_output=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=60, check=False,
                              cwd=folder if Path(folder).is_dir() else None, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))  # its own console keeps the code page of the caller
    except (OSError, subprocess.SubprocessError):
        return None
    line = next(iter(done.stdout.splitlines()), "").strip("\ufeff \t")
    return line if done.returncode == 0 and re.search(r"[\\/]", line) else None


def _venv(root):
    """The interpreter of the project from its root, or None."""
    return next((name for name in (".venv/Scripts/python.exe", ".venv/bin/python") if (root / name).is_file()), None)


def _full(path, folder):
    """The whole path of a file that a text names from a folder, for a comparison."""
    return os.path.normcase(os.path.abspath(Path(folder) / os.path.expanduser(path.strip().replace("\\", "/"))))


def _file_of(word, folder):
    """The full path of a program that a command names with its folder, or None."""
    full = Path(os.path.abspath(folder / os.path.expanduser(word.replace("\\", "/"))))
    files = [full, *(full.with_name(full.name + ending) for ending in ((".exe", ".cmd", ".bat") if os.name == "nt" else ()))]
    return next((path.as_posix() for path in files if path.is_file() and os.access(path, os.X_OK)), None)


def _base(word):
    return re.sub(r"\.(?:exe|cmd|bat)$", "", re.split(r"[\\/]", word)[-1].lower())


def _starting(command, row, up):
    """[(the words of a program with its folder, how many of them belong to a launcher such as `uv run`)] of each program that a command starts."""
    from plan_output_rules import _parts, _words_of
    found = []
    for part in _parts(command, up, row):
        bare = list(map(str, part.bare))
        if bare:  # which leaves out the folder of a program, and the options of git in front of its verb
            program = next((word for word in map(str, part.words) if _base(word) == _base(bare[0])), bare[0])
            found.append(([program, *bare[1:]], max(len(bare) - len(_words_of(part)), 0)))
    return found


def _launch(command, row, names, up):
    """(the word that starts one of these programs, the words between it and the options of the program). A name that the command does not show starts by itself."""
    def is_named(word):
        return not {word := _base(word).partition("@")[0], re.sub(r"[\d.]+$", "", word)}.isdisjoint(names)

    for words, front in _starting(command, row, up):
        at = words.index("-m", front) + 1 if "-m" in words[front:] else len(words)
        if at < len(words) and words[at].lower() in names:
            return words[0], tuple(words[1 if front else at - 1:at + 1])
        if is_named(words[0]):
            return words[0], ()
        if front and is_named(words[front]):
            return words[0], (*words[1:front + 1], *(["--"] if words[0] == "npm" and "--" not in words[:front] else []))  # npm takes the option itself
    return names[-1], ()


def _own_copy(root, venv, word):
    """The program of the project that a bare word names, from the root: the interpreter, or a tool beside it. Else None."""
    if not venv or not re.fullmatch(r"[.+-]*\w[\w.+-]*", word):
        return None
    if _PYTHON_RE.fullmatch(name := _base(word)):
        return venv
    beside = Path(venv).with_name(name + Path(venv).suffix)
    return beside.as_posix() if (root / beside).is_file() else None


def _with_tools(call, task):
    """[(tool, command, row, task or {})] of each run, check, claim and cited fact that names a program with its version and gives a command."""
    from render_checks import _typed
    from render_prompt import _commands
    from scaffold_plan import _is_text, _rows
    from spawn_slots import _cited_facts
    commands = {id(check): command for _place_of, _name, check, command in _typed(*_around(call))}
    found = [(row["tool"], row.get("command") or commands.get(id(old)), row, task) for row, old in zip(_commands(task), _commands(call.job.typed), strict=True) if _is_text(row.get("tool"))]
    found += [(row["tool"], row.get("command"), row, task) for row in _rows(task, "claims") if _is_text(row.get("tool"))]
    found += [(_valued(call, row["tool"]), row.get("command"), {}, {}) for row in _cited_facts(call).values() if _is_text(row.get("tool"))]
    return [entry for entry in found if _is_text(entry[1])]


def _programs(call, task):
    """[Program] of the tools of a task, each copy once."""
    root, venv, found, ask = call.job.root, _venv(call.job.root), {}, getattr(call, "ask", None) or ask_shell
    for text, command, row, around in _with_tools(call, task):
        spelled, shell, folder = _place(row, around, root)
        if call.dry_run and re.search(rf"\b{PENDING}\b", f"{spelled} {shell}"):
            continue  # only the run knows this place
        for tool in filter(None, (" ".join(part.split()) for part in re.split(r"[,;]|\s\+\s|\bwith\b|\band\b", text))):
            if call.dry_run and re.search(rf"\b{PENDING}\b", tool):
                continue  # only the run knows this version
            version = _VERSION_RE.search(tool)
            if not version:
                raise EmptySlot(f"the tool `{tool}` names no version. Type the program and its version in `tool`")
            word, args = _launch(command, row, tool[:version.start()].lower().split(), call.job.up)
            if own := _own_copy(root, venv, word):
                word = (root / own).as_posix()
            has_folder = bool(re.search(r"[\\/]", word))
            path = _file_of(word, folder) if has_folder else ask(word, folder, shell)
            if path is None and not (call.dry_run and has_folder):  # an earlier task can still write a program of the project
                raise EmptySlot(f"no file of the program `{word}` ({tool}) from the folder {folder.as_posix()} in `{shell}`. Install it, or correct `tool`, `folder` or `shell`")
            if has_folder and path and os.name == "nt" and _kind(shell) in ("cmd", "powershell"):
                path = path.replace("/", "\\")  # as this shell prints it
            found.setdefault((tool, path, args, shell), Program(tool, path if has_folder else word, args, shell, path))
    return list(found.values())


def _quoted(word, shell):
    kind = _kind(shell)
    return "'" + word.replace("'", "''") + "'" if kind == "powershell" else f'"{word}"' if kind == "cmd" else shlex.quote(word)


def _start(word, shell):
    """A program as the first word of a command. `cmd` reads a slash in a bare word as the start of an option."""
    kind = _kind(shell)
    if re.fullmatch({"cmd": r"[\w.+\\:~-]+", "powershell": r"[\w.+/\\:~-]+"}.get(kind, r"[\w.+/:~-]+"), word):
        return word
    return f"{'& ' if kind == 'powershell' else ''}{_quoted(word, shell)}"


def _finds(word, shell):
    """The command that prints the path of a program in a shell."""
    shown = _quoted(word, shell) if re.search(r"[^\w.+-]", word) else word
    kind = _kind(shell)
    if kind == "powershell":
        return f"(Get-Command {shown} -CommandType {_PS_TYPES} | Select-Object -First 1).Source"
    if kind == "cmd" and (folder := re.fullmatch(r"(.*)[\\/]([^\\/]+)", word)):
        shown = f'"{folder[1]}:{folder[2]}"'  # `where` takes a folder only in this form
    return f"{'where' if kind == 'cmd' else 'type -P' if kind == 'bash' else 'command -v'} {shown}"


def _prints(program):
    """The command that prints the path and the version of a program."""
    word, shell = program.word, program.shell
    shown = _quoted(word, shell) if re.search(r"[^\w.+-]", word) else word
    version = " ".join([shown, *(_quoted(arg, shell) if re.search(r"[^\w.+-]", arg) else arg for arg in program.args), "--version"])
    if _kind(shell) == "powershell":
        return f"{_finds(word, shell)}; {'& ' if shown != word else ''}{version}"
    return f"{_finds(word, shell)} && {version}"


def _labelled(label, text):
    return f"{label:<18}{text}"


def _environment(call):
    from render_prompt import _commands, environment_lines
    from scaffold_plan import _is_text, _rows
    job, task = call.job, copy.deepcopy(call.job.typed)
    for row in (task, *_commands(task), *_rows(task, "claims")):
        for key in ("folder", "shell", "tool"):
            if _is_text(row.get(key)):
                row[key] = _valued(call, row[key])
    for row in _commands(task):
        if row.get("owner") == "orchestrator":  # the runner never starts it
            for key in ("folder", "shell", "tool"):
                row.pop(key, None)
    programs, home, departs = _programs(call, task), _place({}, task, job.root), []
    for row, (_step, command) in zip(_commands(task), _shown_commands(call), strict=True):
        if (place := _place(row, task, job.root))[:2] != home[:2]:
            folder = "the project root" if place[0] == "." else f"the folder {code(place[0])}"
            departs.append(_labelled("Departs:", f"{command} runs from {folder} in `{place[1]}`"))
            row.pop("folder", None)
            row.pop("shell", None)
    env = copy.copy(job.env)
    env.typed_session = {"tasks": [task]}
    # A fact that the task cites keeps its citation in the plan, so the plan here holds the values.
    env.typed_plan = {**env.typed_plan, "facts": [{**fact, "tool": _valued(call, fact["tool"])} if _is_text(fact.get("tool")) and f"{{fact:{fact.get('id')}}}" in str(task) else fact
                                                  for fact in _rows(env.typed_plan, "facts")]}
    lines = environment_lines(env)
    if lines is None:
        raise EmptySlot("a folder, a shell, a tool or an interpreter of the task holds a name that no field and no line of the Recovery file gives")
    if is_blind(call) and (venv := _venv(job.root)):  # the words of the run handler
        lines = [f"  interpreter:  {venv}" if line.startswith("Interpreter:") else line for line in lines]
    lines += dict.fromkeys(departs)
    if programs:
        lines += [_labelled("Programs:", f"`{program.tool}` at `{program.path or 'pending'}`") for program in programs]
        for shell in dict.fromkeys(program.shell for program in programs):
            command = (" & " if _kind(shell) == "cmd" else "; ").join(dict.fromkeys(_prints(program) for program in programs if program.shell == shell and program.path))
            lines += [_labelled("First command:", f"in `{shell}`, before step 1: {code(command)}")] if command else []
        lines.append("It prints the path and the version of each program again. HALT and report when one of them differs from its line `Programs:`.")
    if _is_text(task.get("runs_in")):
        return "\n".join([f"No runner gets {job.task_id}, because it runs in the {_told(call, task['runs_in'], '`runs_in`')}. Do these lines first, in the terminal in which you work:",
                          "", *lines])
    return "\n".join(lines)


def _shown_commands(call):
    """[(step or None, the command as a code span)] in the order of `_commands` of `render_prompt.py`."""
    from render_checks import _own_command, _typed
    from scaffold_plan import _is_text, _rows
    env, up = _around(call)
    found = [(n, _short(_own_command(run, env, f"{call.job.task_id}, step {n}")) if _is_text(run.get("command")) else "a run without a command")
             for n, step in enumerate(_rows(call.job.typed, "steps"), 1) for run in _rows(step, "runs")]
    return found + [(None, _short(_own_command(check, env, place, command)) if command else f"check {name}") for place, name, check, command in _typed(env, up)]


# ---------------------------------------------------------------- the first dispatch

def _has_dispatch(text):
    """A row of a table of the Recovery file has a Dispatch ID."""
    at = None
    for line in text.splitlines():
        if not line.lstrip().startswith("|"):
            at = None
            continue
        cells = [cell.strip(" `*") for cell in split_row_cells(line)]
        if at is None:
            at = cells.index("Dispatch ID") if "Dispatch ID" in cells else -1
        elif 0 <= at < len(cells) and cells[at].lower() not in ("", "-", "–", "—", "none", "n/a", "pending") and not re.fullmatch(r":?-+:?|\{.*\}", cells[at]):
            return True
    return False


def _probes(call, venv):
    """One command for each program of the runner. A script of the project, a paid program and each command of `cmd` or PowerShell are only looked up: `mkdir --version` makes a folder there."""
    from plan_output_rules import _paid_programs
    from render_prompt import _commands
    from scaffold_plan import _is_text, _rows
    up, found = call.job.up, {}
    made = {_full(out["path"], call.job.root) for task in _rows(call.job.env.typed_session, "tasks") for out in _rows(task, "outputs") if _is_text(out.get("path"))}
    root, (_spelled, home, start) = call.job.root, _place(_with_place(call, {}), {}, call.job.root)

    def whole(path, folder=root):
        """A path that the probe finds from the folder in which the runner starts it."""
        return path if start == Path(os.path.abspath(folder)) else Path(os.path.abspath(folder / path)).as_posix()
    asks = '-c "import sys; print(sys.executable)"'
    for row, command in [(row, row.get("command")) for row in _commands(call.job.typed)] + [(check, command) for _name, check, command in _own_checks(call)]:
        if not isinstance(command, str) or row.get("owner") == "orchestrator":
            continue
        row = _with_place(call, row)
        paid, (_spelled, shell, folder) = bool(_paid_programs(command, row, call.config, up)), _place(row, {}, root)
        for words, _front in _starting(command, row, up):
            name, own, in_folder = _base(words[0]), _own_copy(root, venv, words[0]), bool(re.search(r"[\\/]", words[0]))
            key = name, _kind(shell)
            if _PYTHON_RE.fullmatch(name):
                found.setdefault("python", (shell, f"{_start(whole(own) if own else words[0], shell)} {asks}"))
            elif _BUILTIN_RE.fullmatch(name) or (_kind(shell) == "cmd" and _OF_CMD_RE.fullmatch(name)) or not re.fullmatch(r"[\w.+/\\:~-]+", words[0]):
                continue
            elif in_folder and (file := _full(words[0], folder)) in made and not Path(file).exists():
                continue  # a step writes it first
            elif own:
                found.setdefault(key, (shell, f"{_start(whole(own), shell)} --version"))
            elif in_folder:
                found.setdefault(key, (shell, _finds(whole(os.path.expanduser(words[0]).replace("\\", "/"), folder), shell)))
            elif _kind(shell) == "powershell":
                found.setdefault(key, (shell, f"Get-Command {words[0]}"))
            else:
                found.setdefault(key, (shell, _finds(words[0], shell) if paid or _kind(shell) == "cmd" else f"{words[0]} --version"))
    if venv:
        found = {**found, "python": (home, f"{_start(whole(venv), home)} {asks}")}
    return [f"  {line}" if _kind(shell) == _kind(home) else f"  in `{shell}`: {line}" for shell, line in found.values()]


def _first_dispatch(call):
    if (call.dispatch or 1) > 1 or _has_dispatch(call.recovered):
        return ""
    block, venv = prompt_sources(None)["environment"], _venv(call.job.root)
    start = next((k for k, line in enumerate(block) if line.startswith("First-spawn diagnostic")), len(block))
    head = [line for line in block[start:] if not line.startswith("  ")]
    if not head:
        raise EmptySlot("handlers/run.md holds no first-spawn diagnostic")
    probes = _probes(call, venv)
    if is_blind(call):
        probes = [line for line in probes if "sys.executable" in line]
        return "\n".join([*head, *probes] if venv else head[:1])
    return "\n".join([*(head if venv else [head[0], "HALT if a probe is denied, or if a program is not there:"]), *probes] if probes else head[:1])


# ---------------------------------------------------------------- the long commands

def _long_runs(call):
    from render_checks import _own_command, _typed
    from render_waits import (
        MOST_MS,
        long_commands,
        minutes_of,
        timeout_of,
        wait_lines,
    )
    from scaffold_plan import _is_text, _rows
    env, up = _around(call)
    rows = [(f"step {n}{f' run {k}' if len(_rows(step, 'runs')) > 1 else ''}", run, run["command"]) for n, step in enumerate(_rows(call.job.typed, "steps"), 1)
            for k, run in enumerate(_rows(step, "runs"), 1) if _is_text(run.get("command"))]
    entries = []
    for name, row, command in [*rows, *_own_checks(call)]:
        if command and (minutes := minutes_of(row.get("minutes"), up)) > 0:
            way = "run it in the foreground" if minutes * 60_000 < MOST_MS else "the foreground ends before it does, so start it in the background and poll it"
            entries.append(f"- {name}, {_short(_own_command(row, env, name, command))}: {way}, about {minutes:g} minutes, timeout {timeout_of(minutes)} ms")
    theirs = {name for _place_of, name, check, _command in _typed(env, up) if check.get("owner") == "orchestrator"}
    longs = {place: long._replace(reads=None) if long.reads in theirs else long for place, long in long_commands(env, up).items() if place[1] not in theirs}
    recipe = wait_lines(longs) if longs else []
    if is_blind(call):  # constraint 8 of the skeleton holds the rule for the shorter ones
        known = {line.strip() for line in call.job.file.read_text(encoding="utf-8-sig").splitlines()}
        return "\n".join(next((shown for shown in (line, f"> {line}") if shown in known), line) for line in recipe)
    return "\n".join([*(["Long commands. Give each one its timeout, and wait for it:"] if entries else []), *entries, *recipe])


# ---------------------------------------------------------------- the ceiling notice

def price_of(call):
    """The addends and the total of the estimate of the task."""
    from plan_fields import price
    found = price(call.job.env.typed_plan, call.job.env.typed_session, call.job.typed, root=call.job.root, config=call.job.env.config)
    if found is None:
        raise EmptySlot("nothing gives a size for this task")
    return found


def _limit():
    from turn_estimate import turn_limit
    limit = turn_limit(Path(__file__).resolve().parent.parent)
    if not limit:
        raise EmptySlot("the agent file of the runner holds no turn limit")
    return limit


def _is_heavy(call, edits, size):
    """The task passes one of the five limits: the edited outputs, the commands with a URL, the context of its reads and rules, the estimate, the checks."""
    from render_prompt import _commands
    from turn_estimate import _times
    links = sum(_times(row, "times") for row in _commands(call.job.typed) if _URL_RE.search(str(row.get("command") or "")))
    return (edits > 25 or links > 30 or size["addends"]["reads"] + size["addends"]["rules"] > 100_000 or size["total"] > 80_000 or len(_own_checks(call)) > 8)


def _ceiling(call):
    from scaffold_plan import _rows
    from turn_estimate import estimate, fields_of
    edits, size = sum(out.get("action") in ("create", "edit") for out in _rows(call.job.typed, "outputs")), price_of(call)
    if not _is_heavy(call, edits, size):
        return ""
    turns = estimate(call.job.file.read_text(encoding="utf-8-sig").splitlines(), fields_of(call.job.file))
    return "\n".join([f"- **Edit ceiling:** ~{edits} file edits expected (ceiling: 25 per dispatch)",
                      f"- **Context ceiling:** ~{round(size['total'] / 1000)}K expected context load",
                      f"- **Turn ceiling:** ~{turns.total} tool calls expected ({turns.per_dispatch} per dispatch); harness limit {_limit()} turns"])


# ---------------------------------------------------------------- the gate

def _gate_rows(call, gate):
    """(the rows of the gate as dicts, the last answer of each of its questions) in the Recovery file."""
    rows, answers, header = [], {}, None
    for line in section_lines(call.recovered, "User-Action Gate", level=2) or []:
        if not line.lstrip().startswith("|"):
            header = None
            continue
        cells = split_row_cells(line)
        if header is None:
            header = [cell.strip(" *").lower() for cell in cells]
        elif cells and cells[0].strip(" `*") == gate:
            found = dict(zip(header, cells))
            if "status" in header:
                rows.append(found)
            elif "question" in header:
                answers[" ".join(found["question"].lower().split()) or len(answers)] = found.get("answer", "")
    return rows, list(answers.values())


def _outcome(answer, gate):
    """The typed outcome that the answer of the user names with its first words, or None."""
    from scaffold_plan import _is_text, _rows
    said = " ".join(answer.strip(" `*\"'").lower().split())
    named = [row for row in _rows(gate, "outcomes") if _is_text(row.get("value"))
             and re.match(rf"{re.escape(' '.join(row['value'].lower().split()))}(?!\w)", said)]
    return max(named, key=lambda row: len(row["value"]), default=None)


def _units(effects):
    """The units of the typed costs, without a repeat."""
    from scaffold_plan import _cost_unit
    return list(dict.fromkeys(unit for effect in effects for key in ("cost_total", "cost_per_launch") if (unit := _cost_unit(effect.get(key)))))


def _is_cap(answer, effects, where):
    """The answer holds an amount in the typed unit and nothing else."""
    for unit in _units(effects):
        try:
            if amounts(answer, unit, where, others=[other for other in _units(effects) if other != unit])[2]:
                return True
        except EmptySlot:
            continue  # `_caps` reads the answer again and says so
    return False


def _caps(call, effects, texts):
    """One line for each effect behind a gate, and one for all of them when they share a cost. `texts` holds (text of the user, its place, the typed outcome that opens it)."""
    from scaffold_plan import _cost_unit
    lines, sums = [], []
    for effect in effects:
        launch, total = (_told(call, effect.get(key), f"`effects`: `{key}`") for key in ("cost_per_launch", "cost_total"))
        name = f"step {effect.get('step')}, {effect.get('kind')}, {_told(call, effect.get('target'), '`effects`: `target`')}"
        if not (unit := _cost_unit(total) or _cost_unit(launch)):
            lines.append(f"- {name}")
            continue
        typed = [Decimal(text.split()[0]) if _cost_unit(text) else None for text in (launch, total)]
        limits = [amounts(text, unit, where, known, [other for other in _units(effects) if other != unit]) for text, where, known in texts]
        whole = min(number for number in (typed[1], typed[0] if typed[1] is None else None, *(limit[1] for limit in limits)) if number is not None)
        one = min(number for number in (typed[0], whole, *(limit[0] for limit in limits)) if number is not None)
        lines.append(f"- {name}: at most {one:f} {unit} per launch and {whole:f} {unit} in total")
        sums.append((whole, unit, min((limit[1] for limit in limits if limit[1] is not None), default=None)))
    if len(sums) > 1 and len({unit for _whole, unit, _cap in sums}) == 1:
        caps = [cap for _whole, _unit, cap in sums if cap is not None]
        lines.append(f"- together at most {min([sum(whole for whole, _unit, _cap in sums), *caps]):f} {sums[0][1]}")
    return lines


def _approval(call):
    from scaffold_plan import _numbered_id, _rows
    job, out = call.job, []
    effects = [effect for effect in _rows(job.typed, "effects") if str(effect.get("approval") or "").strip()]
    gates = {str(gate.get("id")).strip(): gate for gate in _rows(job.env.typed_session, "gates")}
    own = _numbered_id(job.up, job.typed)
    named = [name for name, gate in gates.items() if str(gate.get("before")).strip() in (own, job.task_id)] + [str(effect["approval"]).strip() for effect in effects]
    for name in dict.fromkeys(named):
        rows, answers = _gate_rows(call, name)
        behind = [effect for effect in effects if str(effect["approval"]).strip() == name]
        if name not in gates:
            raise EmptySlot(f"an effect waits for the gate {name}, and the session has no gate of this name")
        statuses, own_answers, recorded = ([row.get(key, "").strip(" `*") for row in rows] for key in ("status", "answer", "approved caps"))
        points = [text for text in own_answers if re.match(r"see\b", text, re.IGNORECASE)]
        given = list(dict.fromkeys(text.strip(" `*") for text in [text for text in own_answers if text not in points] + answers))
        status = next((status for status in statuses if status != "RATIFIED"), "RATIFIED" if rows else "")
        is_open = not given or any(text.strip(" `*").lower() in _NO_ANSWER or re.fullmatch(r"\{.*\}", text.strip()) for text in given)
        if call.dry_run and (not rows or is_open or status == "OPEN"):
            out.append(f"Approval {name}: pending")
            continue
        if status != "RATIFIED":
            raise EmptySlot(f"the Recovery file has {f'the status {status or None} for' if rows else 'no row for'} the gate {name}. The task starts only behind an answer of the user")
        if is_open:
            raise EmptySlot(f"the gate {name} has no answer of the user in the Recovery file")
        where = f"the cell Answer of the gate {name} in the Recovery file"
        outcomes = [None if _is_cap(text, behind, where) else _outcome(text, gates[name]) for text in given]
        if not any(outcomes) or any(outcome is None and not _is_cap(text, behind, where) for text, outcome in zip(given, outcomes, strict=True)):
            raise EmptySlot(f"an answer to the gate {name} opens with none of the allowed answers of the plan, and it is no cap alone. When the user allows the task, write the allowed answer "
                            "in front of the words of the user. When not, do not start the task")
        if any(outcome and outcome.get("allows") != "yes" for outcome in outcomes):
            raise EmptySlot(f"the answer of the user to the gate {name} does not allow this task")
        pairs = [(text, outcome["value"]) for text, outcome in zip(given, outcomes, strict=True) if outcome] + [(text, "") for text in points]
        if word := next(filter(None, (taken_back(*pair) for pair in pairs)), ""):
            raise EmptySlot(f"an answer to the gate {name} holds the word `{word}`, which can take the yes back. Ask the user whether the task may start now, and write that answer without such a word")
        then = "; ".join(dict.fromkeys(filter(None, (_told(call, outcome.get("then"), f"gate {name}: `then`") for outcome in outcomes if outcome))))
        words = dict.fromkeys(" ".join(text.split()) for text in (*points, *recorded) if text not in ("", "-"))
        beside = f" Beside it stands: \"{'; '.join(words)}\"." if words else ""
        out.append(f"Approval {name}: the user answered \"{'; '.join(' '.join(text.split()) for text in given)}\".{beside}{f' After this answer: {then}' if then else ''}")
        texts = [(text, where, outcome["value"] if outcome else "") for text, outcome in zip(given, outcomes, strict=True)] + [(text, where, "") for text in points]
        out += _caps(call, behind, [*texts, *((text, f"the cell Approved Caps of the gate {name} in the Recovery file", "") for text in recorded if text not in ("", "-"))])
    if out and effects:
        out.append("Do nothing paid, live or outside the repository beyond these lines, and stop before a launch that can pass a cap.")
    return "\n".join(out)


# ---------------------------------------------------------------- the stops, the branches and the permitted commands

def _stop(call):
    from render_tables import stop_lines
    from scaffold_plan import _rows
    lines, k = stop_lines(call.job.typed, call.job.env.typed_plan, call.job.task_id, call.job.root), call.dispatch
    if k is None or not lines:
        return "\n".join(lines)
    ends = [int(re.search(r"\d+", line)[0]) for line in lines]
    first, last = ends[k - 2] + 1 if k > 1 else 1, ends[k - 1] if k <= len(ends) else len(_rows(call.job.typed, "steps"))
    head = f"Planned stop:     this is dispatch {k} of {len(lines) + 1}. Do steps {first} to {last} and no other step."
    if k <= len(ends):
        head += f" Then end your turn with `TASK_STATUS: PARTIAL`, and leave what the line of step {last} names."
    shown = lines[max(k - 2, 0):k]
    return "\n".join(shown if is_blind(call) else [head, *shown])


def _answers(call):
    """[(the item, the answer, whether the answer is a word of the closed list of its verdict)] of the control rows."""
    from scaffold_plan import _is_text, _plain_words, _rows, _word_list
    return [(str(row.get("item") or "").strip(), row["answer"].strip(), row["answer"].strip() in _plain_words(_word_list(verdict, call.job.up)))
            for verdict in _rows(call.job.typed, "verdicts") for row in _rows(verdict, "controls") if _is_text(row.get("answer"))]


def _branches(call):
    from render_steps import failure, failure_line
    from scaffold_plan import _criterion_id, _is_text, _rows
    env, up = _around(call)
    found = [failure_line(env)]
    for n, step in enumerate(_rows(call.job.typed, "steps"), 1):
        found += [f"step {n}: {text}" for text in failure(env, up, n, step)]
    known = {answer for _item, answer, _is_word in _answers(call)}
    for row in _rows(call.job.typed, "criteria"):
        name, outcomes = _criterion_id(row, call.job.typed), [one for one in _rows(row, "outcomes") if _is_text(one.get("value"))]
        if any(one["value"].strip() in known for one in outcomes):
            found.append(f"{name}: its line `Accepted outcomes` in the task file")
            continue
        found += [f"{name} {code(_told(call, one['value'], f'{name}: `outcomes`'))}: {_told(call, one.get('then') or '-', f'{name}: `outcomes`')}" for one in outcomes]
    return "; ".join(text.strip().removesuffix(".") for text in found)


def _permitted(call):
    from plan_output_rules import _written_by
    from render_steps import step_checks
    from scaffold_plan import RUN_KINDS, _is_text, _rows
    env, up = _around(call)
    task, entries = call.job.typed, []
    steps, commands, writes = _rows(task, "steps"), _shown_commands(call), []
    for out in _rows(task, "outputs"):
        if _is_text(out.get("path")):
            numbers = set().union(*(found for _name, found in _written_by(out, task, up)))
            writes.append((code(_told(call, out["path"], "`outputs`")), numbers or set(range(1, len(steps) + 1))))
    for n, step in enumerate(steps, 1):
        starts = [command for number, command in commands if number == n]
        for line in step_checks(env, up, n, step):
            if line.startswith(("check ", "checks ")):
                starts += [f"check {name}" for name in line.partition(" ")[2].split(", ")]
        if n == len(steps) and _own_checks(call):
            starts.append("each command of the Verification Commands")
        effects = [(effect, f"{_told(call, effect.get('target'), '`effects`: `target`', 'spans')} ({effect.get('kind')})") for effect in _rows(task, "effects") if effect.get("step") == n]
        links = [link for run in _rows(step, "runs") for link in _URL_RE.findall(_told(call, run.get("command"), "`runs`", "all"))]
        written = [path for path, numbers in writes if n in numbers] + [text for effect, text in effects if effect.get("kind") not in RUN_KINDS]
        fetched = [text for effect, text in effects if effect.get("kind") in RUN_KINDS] + [code(link) for link in links]
        entries.append(f"Step {n}: " + ", ".join(f"{word} {', '.join(dict.fromkeys(texts)) or 'none'}" for word, texts in (("launches", starts), ("writes", written), ("fetches", fetched))))
    return "; ".join(entries) or "no step"


# ---------------------------------------------------------------- the blind task

def _blind(call):
    if not (entries := blind_rows(call)):
        return ""
    report = blind_findings(call.job.file, call.recovery, blind_to=", ".join(entry.text for entry in entries))
    paths = next((line.partition(": ")[2] for line in report if line.startswith("withheld paths: ")), None)
    if paths is None:
        raise EmptySlot(f"the blind check names no withheld paths: {report[-1]}")
    block = prompt_sources(None)["blind"]
    end = next((k for k, line in enumerate(block) if k and line.startswith("## ")), len(block))
    text = "\n".join(block[:end]).strip()
    for token, value in (("{entries}", ", ".join(entry.text for entry in entries)), ("{the withheld paths the blind check prints, or none}", paths),
                         ("{the file the ENVIRONMENT DISCIPLINE paths came from, or none}", "none")):
        if token not in text:
            raise EmptySlot(f"the blind block of handlers/run.md does not hold {token}")
        text = text.replace(token, value)
    return text


def _withheld_paths(text):
    line = next((line for line in text.splitlines() if line.startswith("Withheld paths: ")), "")
    return [path.strip().rstrip("/").lower() for path in line.partition(": ")[2].split(", ") if path.strip() not in ("", "none")]


def _blind_reads(call):
    """The reads that the task file names, each as the file spells it, without a withheld file, a folder that holds one, and the fields copy, which holds each typed value."""
    text, kept = call.job.file.read_text(encoding="utf-8-sig").lower(), []
    hidden, own = _withheld_paths(_blind(call)), session_path(call.job)
    values = {value for _entry, value in withheld_values(call)}
    for entry in call.lists["read"]:
        if entry["opened_by"] == "command":
            continue  # the blind check takes a plain list of paths
        path = entry["path"]
        bare = path.rstrip("/").lower()
        if bare.endswith(("-fields.json", "-recovery.md")) or bare in ("", ".") or any(f"{name}/".startswith(f"{bare}/") or f"{bare}/".startswith(f"{name}/") for name in hidden):
            continue
        shown = next((name for name in (path, path.rstrip("/"), path.removeprefix(own)) if name.lower() in text), None)
        if shown and "," not in shown:
            places = [entry["lines"], *entry["again"]] if entry["lines"] else []
            is_open = places and not {str(number) for place in places for number in place} & values
            kept += [f"`{shown}:{first}-{last}`" for first, last in places] if is_open else [f"`{shown}`"]
    return ", ".join(dict.fromkeys(kept))


def withheld_values(call):
    """[(entry, value)] of each value that the entries of a blind task name, and of each value that a withheld task makes."""
    from scaffold_plan import _cited
    found = []
    for name, entry in withheld_names(call).items():
        given = (_cited(f"fact:{name}", call.job.up, call.job.typed) or _cited(f"claim:{name}", call.job.up, call.job.typed) or {}).get("value")
        texts = [*map(str, given), ", ".join(map(str, given))] if isinstance(given, list) else [str(given)] if given not in (None, "") and not isinstance(given, bool) else []
        texts += [row.value for row in recovery_values(call.recovered) if name in (row.name, f"{row.row} {row.name}") and row.value != PENDING]
        texts += [number[0] for text in texts if (number := re.match(r"\d[\d.,]*(?=\s)", text))]
        found += [(entry, " ".join(text.split())) for text in dict.fromkeys(texts) if text.strip()]
    return found


def closed(call, slot, text):
    """Why this text of a slot may not stand in the prompt, or "". The reason never names the value.

    A number of one or two digits and the word `none` count only apart from the ones that the script writes, and as the answer of a control only beside the item."""
    def bare(value):
        return " ".join(value.replace("`", "").split())

    if not text or slot in ("task_id", "task_file", "plugin_root", "project_root", "output_dir", "recovery_file", "next_task", "dispatched_with"):
        return ""  # the ids and the paths of the call come from no field
    flat = bare(text)
    typed = "" if slot in ("ceiling", "write_by", "read_list", "blind") else _OWN_NUMBERS_RE.sub(" ", flat)
    for item, answer, is_word in _answers(call):
        is_short = _short_number(answer := bare(answer))
        if answer and _whole_token(answer, typed if is_short else flat) and (not (is_word or is_short) or _whole_token(bare(item), flat)):
            return "this text holds the answer of a control row, which the runner must not see. Reword the field"
    if is_blind(call):
        for entry, value in withheld_values(call):
            value = bare(value)
            if value and _whole_token(value, typed if _short_number(value) else flat) and slot != "write_by":
                return f"this text holds the value of {entry}, which the task must not see. Reword the field, or take the value out of it"
    return ""


CLAUSES = {
    "environment": _environment,
    "first_dispatch": _first_dispatch,
    "long_runs": _long_runs,
    "ceiling": _ceiling,
    "write_by": lambda _call: str(4 * _limit() // 5),
    "approval": _approval,
    "stop": _stop,
    "branches": _branches,
    "permitted": _permitted,
    "blind": _blind,
    "read_list": _blind_reads,
}
