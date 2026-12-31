"""The verification commands of a task file: the typed checks, the gates of the config and the size gate.

`scaffold_render.py` puts the handlers of `TASK_CHECKS` into the list of the task file, in front of its own ones,
and offers each name of this module again. This module imports nothing from `scaffold_render`.

* `t_checks` writes the pair `checks` of a task of version 2: the folder and the shell of the task, and the Before and the After block.
  It declines without `criteria`. The pair takes the rows of each function in `CHECK_SOURCES`, in this order.
* A source is `fn(env, up)` and returns a list of `Row`. `up` is what `up_of` returns. Another script appends its own source to the list.
* `check_row(...)` makes the row of a command with its comment line, in the form that `lint_verification_gates.py` reads.
* `shell_word(path, env)` spells a path as one word of bash, and `rooted(command, row, env)` a command with each path of the session. Both write
  `Outputs/` below the run-time plan root, because a command runs from the project root.
* `typed_checks`, `config_gates`, `run_checks`, `scratch_checks` and `repository_checks` are the sources of this module. `config_gates` refuses
  a typed command that is an older form of a gate.
* `repository_checks` searches the outputs in a repository with `public: true` for private names, and runs the `sweep` of each repository. It
  refuses another value of `public`, and a new file in the shipped folder of a repository that no glob of `ships` holds.

No run record exists here, so each comment says that the runner measures the value before the work. `check_row` is the place that would show it.
"""

import os
import posixpath
import re
import shlex
import sys
from collections import Counter, namedtuple
from pathlib import Path

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from constants import OLD_BUILD_DEFAULT_PLACEHOLDER
from render_guards import (
    guard_checks,
)
from render_landed import (
    landed_checks,
)
from render_rows import (
    D,
    H,
    consume,
    is_outputs_path,
    output_entries,
    plan_text,
    printed_ids,
    read_pair,
    session_dir,
    sub_line,
    task_id,
)
from render_survival import (
    size_checks,
    survival_checks,
)
from render_waits import caller_checks, run_once, wait_checks
from token_saver_derived import _QUALIFIER_RE, plain_path
from token_saver_scan import _clean_file_cell

# The plan folder is known only at run time, so each derived path keeps the run-time plan root.
_PLAN_ROOT = "{run:plan_root}"


def _suite_command(config):
    """The `build_commands.test` value of a loaded config, or None when the config, the key or the value
    is missing or blank, or holds the old placeholder that the upgrade retires. `build_commands.default`
    is the build command, so the test command never falls back to it."""
    commands = config.get("build_commands") if isinstance(config, dict) else None
    value = commands.get("test") if isinstance(commands, dict) else None
    value = value.strip() if isinstance(value, str) else ""
    return value if value and value != OLD_BUILD_DEFAULT_PLACEHOLDER else None


def _renderable(command):
    """A configured command the render can place, or None. A command that holds `{` or `}` would read
    as a surviving placeholder in the rendered file, so its line keeps the FILL marker, as for no value."""
    return None if command is None or "{" in command or "}" in command else command


def lint_command(config):
    """The `build_commands.lint` value of a loaded config, or None when the config, the key or the value is missing or blank."""
    commands = config.get("build_commands") if isinstance(config, dict) else None
    value = commands.get("lint") if isinstance(commands, dict) else None
    return value.strip() if isinstance(value, str) and value.strip() else None


def _t_per_type_lint(lines, i, env):
    """The `.py` row of Per-File-Type Commands, with the lint command from config `build_commands.lint`.

    With no config, no key, a blank value or a value that holds a brace, the handler declines, so the
    row renders as before: the command is an author FILL marker. The path stays a run-time name either way.
    """
    value = _renderable(lint_command(env.config))
    if value is None:
        return None
    return ([sub_line(lines[i], env, {"per_type_lint_cmd": D(value)})], 1)


def _t_size_gate(lines, i, env):
    """The measured output-size gate, with the task's markdown Outputs as its paths.

    The template gives the heading, a blank line and one row. A session `Outputs/` path is
    written from the run-time plan root, because the gate runs from the project root. A task
    that writes no markdown file gets no section: the three lines and the blank line after
    them are dropped. A template with another layout is declined, so no other line is lost.
    """
    if i + 2 >= len(lines) or "{size_gate_files}" not in lines[i + 2]:
        return None
    folder = _session_folder(env)
    paths = []
    for output in (entry["path"] for entry in output_entries(env.task)):
        text = plain_path(_clean_file_cell(output))
        while m := _QUALIFIER_RE.search(text):
            text = text[:m.start()].rstrip("/")
        if text.lower().endswith(".md"):
            path = f"{folder}/{text}" if is_outputs_path(output) else text
            # The shell must expand a glob, and the script does not, so a glob goes unquoted.
            paths.append(path if set("*?[") & set(path) else f'"{path}"' if env.version == 1 else shell_word(text, env))
    if not paths:
        consume(env, lines, i, 3, "inert")
        return ([], 4 if i + 3 < len(lines) and not lines[i + 3].strip() else 3)
    files = " ".join(paths)
    return ([lines[i], lines[i + 1], sub_line(lines[i + 2], env, {"size_gate_files": D(files)})], 3)


# ---------------------------------------------------------------- the paths of a command

def _session_folder(env):
    return f"{_PLAN_ROOT}/{session_dir(env.sprint, env.session)}"


def shell_word(path, env, bare=False):
    """A path as one word of bash, from the project root. It stands between quotes, or with `bare` only when it needs them."""
    path = path.replace("\\", "/")
    front = f"{_session_folder(env)}/" if is_outputs_path(path) else ""
    if re.match(r"~(?:/|$)", path):  # a shell expands no `~` between quotes
        front, path = "$HOME", path[1:]
    if bare and not front and shlex.quote(path) == path:
        return path
    if not re.search(r'["$`]', path):
        return f'"{front}{path}"'
    return (f'"{front}"' if front else "") + shlex.quote(path)


def _quote_at(text, end):
    """The quote that stands open in front of a place of a command, or ""."""
    is_open, k = "", 0
    while k < end:
        if text[k] == "\\" and is_open != "'":
            k += 1
        elif text[k] in ("'", '"') and is_open in ("", text[k]):
            is_open = "" if is_open else text[k]
        k += 1
    return is_open


def _with_path(command, path, env):
    """The command of a gate with a path in place of `{path}`. Within a quoted text the signs of the path stay protected."""
    word = shell_word(path, env, bare=True)
    out, last = [], 0
    for m in re.finditer(r"""(["'])\{path\}\1|\{path\}""", command):
        around = _quote_at(command, m.start())
        shown = word.replace("'", "'\\''") if around == "'" else re.sub(r'(["$`\\])', r"\\\1", word) if around else word
        out += [command[last:m.start()], shown]
        last = m.end()
    return "".join((*out, command[last:]))


# `Outputs` or a path below it at the start of a word, or behind an option, a redirect or a quote. The path has no `./` in front.
_OUTPUTS_RE = re.compile(r"""(?<![^\s"'=<>(])(?:\.[/\\]+)*(?P<path>Outputs(?=[/\\\s"'<>|;&)]|$)[^\s"'<>|;&()$`*?\[\]{}]*)""")


def rooted(command, row, env):
    """A typed command with each `Outputs/` path of the session as the project root reaches it, when it runs there. A searched pattern stays."""
    import scaffold_plan as sp
    from plan_search_words import _patterns
    folder = next((obj["folder"] for obj in (row, env.typed_task or {}) if sp._is_text(obj.get("folder"))), ".")
    if posixpath.normpath(folder.strip().replace("\\", "/")) != "." or not _OUTPUTS_RE.search(command):
        return command
    kept = []
    for part in sp._scan(command, sp._is_powershell(row, env.typed_task)).parts:
        if part.folder not in ("", ".") and any(_OUTPUTS_RE.match(word) for word in map(str, part.typed)):
            return command  # the path starts at the folder of a `cd`
        words = sp._launched(list(part.bare))
        kind = "git" if words[:2] == ["git", "grep"] else words[0] if words[:1] == ["rg"] else "grep"
        if words and (kind == "git" or words[0] in sp._SEARCHES):
            for text in filter(None, map(str, _patterns(words[2 if kind == "git" else 1:], kind)[0])):
                at = command.find(text)
                kept.append((at, at + len(text)))
    front, out, last = _session_folder(env), [], 0
    for m in _OUTPUTS_RE.finditer(command):
        if any(start <= m.start() < end for start, end in kept):
            continue
        ends = m.end() == len(command) or command[m.end()] not in "$`*?[{\"'"
        shown = f"{front}/{m['path']}" if _quote_at(command, m.start()) else f'"{front}/{m["path"]}"' if ends else f'"{front}/"{m["path"]}'
        out += [command[last:m.start()], shown]
        last = m.end()
    return "".join((*out, command[last:]))


# ---------------------------------------------------------------- the rows of the two blocks

# `command` stands in the fence of a block with its comment line below it, and None leaves it out of that block. A row without a command has
# the text of a line below the fence instead.
Row = namedtuple("Row", "command before after")
MEASURED = "before: the runner measures it"
_NUMBER_RE = re.compile(r"(>=|<=|=)\s*(.+)", re.DOTALL)


def up_of(env):
    """What the rules of the plan scripts take as `up`, for the document of `env`."""
    import scaffold_plan as sp
    root = Path(os.path.abspath(env.project_root))
    config = env.config if isinstance(env.config, dict) else sp._found_config(root)
    return {"config": config, "plan": env.typed_plan, "sprint": env.typed_sprint, "session": env.typed_session,
            "task": env.typed_task, "folder": None, "site": sp.Site(root, sp._plan_folder(env.typed_plan, config), [])}


def _line(text):
    """A text on one line."""
    return " ".join(str(text).split())


def _expected(forms, spoken=False):
    """The entries of `expect`, the number first, because the gate linter reads the first one. `spoken` writes a number that it does not read."""
    numbers, others = [], []
    for form in map(str.strip, forms):
        if found := _NUMBER_RE.fullmatch(form):
            sign, number = found[1], _line(found[2])
            words = {"=": "", ">=": "at least ", "<=": "at most "} if spoken else {"=": "== ", ">=": ">= ", "<=": "<= "}
            numbers.append(f"{words[sign]}{number}")
        else:
            others.append(_line(form))
    return ", ".join(numbers + others) or "exit 0"


def _tail(fails, more, measured):
    sample = "\\n".join(str(fails).splitlines()) if fails else ""
    parts = [f"fails on {sample}" if sample else "", *(f"{name}: {_line(value)}" for name, value in more if _line(value)), MEASURED if measured else ""]
    return "".join(f"; {part}" for part in parts if part)


def check_row(name, command, expect, *, owner="runner", kind="invariant", fails="", more=(), before=True, measured=True):
    """The `Row` of a command. `expect` holds the forms of the plan, `more` pairs of a name and a value, and `before=False` leaves it out of the Before block.

    A check of the kind `work` fails on the tree that the task receives. The gate linter reads an expected value of the Before block as one that
    holds today, so there the comment says that the check fails first. The mark `invariant:` tells it that a value may hold before and after.
    """
    front, end = f"# {name} · {owner} · {'invariant:' if kind == 'invariant' else kind} → expect", _tail(fails, more, measured)
    after = f"{front} {_expected(expect)}{end}"
    early = f"{front} a failure before the work, and {_expected(expect, spoken=True)} after it{end}" if kind == "work" else after
    return Row(command, early if before else None, after)


def _placed(row, place, env):
    """The pairs `folder` and `shell` of a command that has its own. A folder of the session starts at the run-time plan root."""
    found = [(key, plan_text(row[key], env.typed_plan, f"{place}: `{key}`", env.project_root, task=env.typed_task))
             for key in ("folder", "shell") if isinstance(row.get(key), str) and row[key].strip()]
    return [(key, f"{_session_folder(env)}/{value.strip()}" if key == "folder" and is_outputs_path(value) else value) for key, value in found]


def _built_place(env):
    """The pairs `folder` and `shell` of a command that the build adds, when the task runs elsewhere. It runs from the project root in bash."""
    from scaffold_plan import _is_text
    folder, shell = (env.typed_task.get(key) for key in ("folder", "shell"))
    return [*([("folder", ".")] if _is_text(folder) and posixpath.normpath(folder.strip()) != "." else []),
            *([("shell", "bash")] if _is_text(shell) and shell.strip() != "bash" else [])]


def _own_command(row, env, place, text=None):
    """The command of a step or a check as its folder needs it, with its values."""
    return _command(rooted(row["command"] if text is None else text, row, env), env, place)


def _config_command(text, env, place):
    """A command of the config, which runs from the project root, with its values."""
    return _command(rooted(text, {"folder": ".", "shell": "bash"}, env), env, place)


def _command(text, env, place):
    """A command with its values. In a Meta plan it searches an id as the plan files hold it."""
    return printed_ids(plan_text(text, env.typed_plan, place, env.project_root, True, env.typed_task), env.typed_plan).strip()


def _typed(env, up):
    """(place, id, check, the command as typed or None) of each check of the task. A claim in `expect` can give the command."""
    import scaffold_plan as sp
    from plan_output_rules import _check_ids
    own = task_id(env.spec, env.sprint, env.session, env.task)
    return [(f"{own}, check {name}", name, check, check["command"] if sp._is_text(check.get("command")) else sp._claimed_command(check, up))
            for criterion in sp._rows(env.typed_task, "criteria")
            for name, check in zip(_check_ids(criterion, env.typed_task), sp._rows(criterion, "checks"), strict=True)]


def typed_checks(env, up):
    """The rows of the typed checks. One with a `method` is an item below the fence."""
    from scaffold_plan import _has, _is_text, _spec_strings
    rows = []
    for place, name, check, command in _typed(env, up):
        def told(key, place=place, check=check):
            return [plan_text(text, env.typed_plan, f"{place}, `{key}`", env.project_root, task=env.typed_task) for text in _spec_strings(check.get(key))]

        def pair(key, told=told, check=check):
            return (key, ", ".join(told(key)) or (str(check[key]) if _has(check, key) and not isinstance(check[key], (str, list, dict)) else ""))

        base = pair("base")
        if not base[1] and command and re.search(r"(?<!\{)\{base\}(?!\})", command):
            base = ("base", f"the base commit of {_base_of(command, up, check)}")
        expect, fails = told("expect"), "".join(told("fails_on")).strip()
        owner, kind = check["owner"] if _is_text(check.get("owner")) else "runner", "work" if fails == "today" else "invariant"
        more = [base, *(pair(key) for key in ("exempt", "repeats", "record_rule", "tool"))]
        if command:
            rows.append(check_row(name, _own_command(check, env, f"{place}, `command`", command), expect, owner=owner, kind=kind, fails=fails,
                                  more=[*more, pair("reads"), *_placed(check, place, env)]))
            continue
        if not _is_text(check.get("method")):
            raise ValueError(f"{place}: nothing settles the check. Type `command` or `method`, or cite a claim with a command in `expect`")
        reads = told("reads")
        seen = ", ".join(re.sub(r'^seen "(.*)"$', r"\1", _line(text)) for text in expect)
        parts = [_line(told("method")[0]).removesuffix("."), f"Reads {'no file' if reads == ['none'] else ', '.join(reads)}" if reads else "", f"Expect {seen}"]
        text = f"- {name} · {owner} · {kind}: {'. '.join(filter(None, parts))}{_tail(fails, [*more, *_placed(check, place, env)], True)}"
        rows.append(Row(None, text, text))
    return rows


def run_checks(env, _up):
    """The After rows of the runs with a typed `expect`. Of a step with an effect the runner reads the record, and starts nothing again."""
    from scaffold_plan import _is_text, _rows, _spec_strings
    acting, rows, own = {effect.get("step") for effect in _rows(env.typed_task, "effects") if isinstance(effect.get("step"), int)}, [], task_id(env.spec, env.sprint, env.session, env.task)
    for n, step in enumerate(_rows(env.typed_task, "steps"), 1):
        runs = _rows(step, "runs")
        for k, run in enumerate(runs, 1):
            place = f"{own}, step {n}, run {k}"
            expect = [plan_text(text, env.typed_plan, f"{place}, `expect`", env.project_root, task=env.typed_task) for text in _spec_strings(run.get("expect"))]
            if not expect or not _is_text(run.get("command")):
                continue
            name, command = f"step {n}{f' run {k}' if len(runs) > 1 else ''}", _own_command(run, env, f"{place}, `command`")
            if n in acting:
                from render_tables import code
                rows.append(Row(None, None, f"- {name} · runner · run: Read the record of {code(_line(command))}, and do not run it again, because the step "
                                            f"has an effect. Expect {_expected(expect)}"))
            else:
                rows.append(check_row(name, command, expect, kind="run", more=_placed(run, place, env), before=False, measured=False))
    return rows


def scratch_checks(env, _up):
    """Each scratch folder of the task is gone after the work."""
    from scaffold_plan import _is_text, _rows
    names = [take["name"] for take in _rows(env.typed_task, "takes") if take.get("kind") == "scratch" and _is_text(take.get("name"))]
    place, rows = f"{task_id(env.spec, env.sprint, env.session, env.task)}, `takes`", []
    for n, name in enumerate(names, 1):
        name = plan_text(name, env.typed_plan, place, env.project_root, True, env.typed_task).strip().replace("\\", "/")
        # A name may hold a variable of the shell, so a `$` keeps its meaning.
        folder = f'"{_session_folder(env)}/{name}"' if is_outputs_path(name) else '"' + re.sub(r"^~(?=/|$)", "$HOME", name) + '"'
        # `test` expands no glob between quotes. A name with a bracket may also stand on the disk as it is.
        command = f"test -e {folder} || compgen -G {folder}" if "[" in name else f"compgen -G {folder}" if set("*?") & set(name) else f"test -e {folder}"
        rows.append(check_row(f"scratch {n}", command, ["exit 1"], fails="a folder that still stands", more=_built_place(env), before=False, measured=False))
    return rows


# ---------------------------------------------------------------- the gates of the config

def _gates_of(config):
    """(number of the entry, entry, place, gate) for each gate of `repos` with a command."""
    from scaffold_plan import _is_text, _located
    return [(int(at[13:-1]), entry, place, gate) for at, entry in _located(config or {}, "repos", "config") if _is_text(entry.get("path"))
            for place, gate in _located(entry, "gates", at) if _is_text(gate.get("command"))]


def _programs(command, up, row):
    """The programs that a command starts, without their folder. A script stands for its interpreter."""
    from plan_output_rules import _name_of, _parts, _started
    return [_name_of([program]) for part in _parts(command, up, row) for program, _rest in _started(part)[-1:]]


SPLITS = "the task splits the file"


def _code_targets(task, up):
    """(path, path that the globs of a gate match, the text for a message, conditions, new) of each code file that a task writes and does not delete.
    The disk does not hold a new one before the work."""
    import scaffold_plan as sp
    from plan_fields import _plain
    found = []
    for out in sp._rows(task, "outputs"):
        if not sp._is_text(out.get("path")) or out.get("action") == "delete":
            continue
        path = _plain(out["path"], up).strip()
        for name in dict.fromkeys([path, *sp._split_paths({**out, "path": path})]):
            conditions, is_new = [out["when"]] if sp._is_text(out.get("when")) else [], out.get("action") in ("create", "move") or name != path
            conditions += [SPLITS] if name != path else []
            if sp.path_kind(name) == "code":
                found.append((name, name, name, conditions, is_new))
            elif sp.path_kind(name) == "folder":
                endings = ["" if ending == "none" else ending for ending in sp._spec_strings(out.get("endings"))]
                found += [(name, f"{name}x{ending}", f"{name}*{ending}", conditions, is_new) for ending in endings if sp.path_kind(f"x{ending}") == "code"]
    return found


def _matches(gate, number, path, up):
    """The globs of a gate hold a path. A gate without `paths` holds each file of its repository."""
    from plan_derive_rules import _from_repo, _glob_re
    from scaffold_plan import _file_key, _spec_strings
    name, globs = _from_repo(_file_key(path, up), up, number), _spec_strings(gate.get("paths"))
    return name is not None and ("paths" not in gate or any(_glob_re(pattern).fullmatch(name) for pattern in globs))


def config_gates(env, up):
    """The lint and the test command of each code output, or a line that says why none applies. A command stands once, with the conditions of all its outputs."""
    from plan_output_rules import _reads
    from scaffold_plan import _spec_strings
    typed, gates, found_rows, told = _typed(env, up), _gates_of(up["config"]), {}, []
    for place, _name, check, command in typed:
        if command:
            _refuse_older_script(place, check, command, gates, up)
            _refuse_older_search(place, check, command, gates, up)
    held, swept = _held(env, typed), {" ".join(command.split()) for command in _sweeps(env, up)}
    defaults = {"lint": lint_command(up["config"]), "test": _suite_command(up["config"])}
    for kind, default in defaults.items():
        for path, matched, shown, conditions, is_new in _code_targets(env.typed_task, up):
            found = [(place, _with_path(gate["command"], path, env), gate) for n, _entry, place, gate in gates if gate.get("kind") == kind and _matches(gate, n, matched, up)]
            found = [(_config_command(command, env, f"{place}.command"), gate) for place, command, gate in found] or ([(_with_path(default, path, env), {"command": default})] if default else [])
            if not found:
                told.append(f"{kind.capitalize()} gate: not applicable, because no {kind} gate of repos and no build_commands.{kind} matches {shown}")
            for command, gate in found:
                key = " ".join(command.split())
                if key in held or any(
                        check.get("exempt") and own and set(_programs(own, up, check)) & set(_programs(command, {**up, "task": {}}, {})) - {"cd"}
                        and _reads(check, [path], None, (), up) for _place, _name, check, own in typed):
                    continue
                condition = " and ".join(plan_text(when, env.typed_plan, "`outputs`, `when`", env.project_root, task=env.typed_task) for when in conditions)
                found_rows.setdefault(key, (kind, command, gate, is_new and "{path}" in gate["command"], []))[4].append("" if key in swept else condition)
    rows, numbers = [], Counter()
    for kind, command, gate, is_absent, conditions in found_rows.values():
        numbers[kind] += 1
        rows.append(check_row(f"{kind} {numbers[kind]}", command, _spec_strings(gate.get("expect")) or ["exit 0"], fails=str(gate.get("fails_on") or ""),
                              more=[("when", "" if "" in conditions else " or ".join(dict.fromkeys(conditions))), ("tool", gate.get("version") or ""), *_built_place(env)],
                              before=not is_absent, measured=not is_absent))
    return rows + [Row(None, None, line) for line in dict.fromkeys(told)]


def _held(env, typed):
    """The typed commands of the task that run from the project root in bash, as the build runs its own ones."""
    return {" ".join(_own_command(check, env, place, command).split()) for place, _name, check, command in typed
            if command and all(str(value).strip() == ("." if key == "folder" else "bash") for key, value in _placed({**_only(env.typed_task), **_only(check)}, place, env))}


def _only(row):
    return {key: row[key] for key in ("folder", "shell") if isinstance(row.get(key), str) and row[key].strip()}


def _scripts_of(command, up, row):
    """(key of the script, the words behind it) for each script that a command starts."""
    import scaffold_plan as sp
    from plan_output_rules import _folder, _parts, _started
    base = _folder(row, up)

    def apart(words):
        """`--most=3` as the two words `--most` and `3`."""
        return [piece for word in map(str, words) for piece in (word.split("=", 1) if re.match(r"--[\w-]+=", word) else [word])]

    return [(sp._file_key(sp._in_folder(sp._in_folder(base, part.folder), str(program)), up), apart(rest))
            for part in _parts(command, up, row) for program, rest in _started(part)[-1:] if sp._is_path_word(str(program))]


def _refuse_older_script(place, check, command, gates, up):
    """A check that runs the script of a lint gate or of another gate with other options raises a ValueError. The script belongs to the repository of the gate."""
    from scaffold_plan import _is_path_word, _repo_of
    root, faults = up["site"].root, {}

    def is_operand(word):
        return not word.startswith("-") and (_is_path_word(word) or (root / word).exists())

    for script, words in _scripts_of(command, up, check):
        for number, _entry, at, gate in gates:
            if gate.get("kind") not in ("lint", "other"):
                continue
            for own, wanted in _scripts_of(gate["command"].replace("{path}", "x/path"), {**up, "task": {}}, {}):
                if own != script or {".venv", "venv", "node_modules"} & set(own.split("/")) or (_repo_of(own, up) or (None,))[0] != number:
                    continue
                verb, given = (rows[0] if rows and not rows[0].startswith("-") and not is_operand(rows[0]) else None for rows in (wanted, words))
                if verb != given:
                    continue  # another job of one script
                same = all(word in words for word in wanted if not is_operand(word)) and not any(word.startswith("-") and word not in wanted for word in words)
                faults.setdefault(script, []).append(None if same else (at, gate["command"]))
    for script, found in faults.items():
        if None not in found:
            at, wanted = found[0]
            raise ValueError(f"{place}, `command`: it runs {script} with other options than {at}. Remove the check, because the build writes the gate, or take its command: {wanted}")


def _refuse_older_search(place, check, command, gates, up):
    """A search for the private names of the plan that does not cite `{fact:own_ids}` raises a ValueError, when a gate of the searched repository cites it."""
    import scaffold_plan as sp
    from plan_output_rules import _folder, _name_of, _words_of
    from plan_search_words import _searches
    citing = {number: (at, gate["command"]) for number, _entry, at, gate in reversed(gates) if "{fact:own_ids}" in gate["command"]}
    if not citing or "{fact:own_ids}" in command:
        return
    plan, folder, home = up["plan"], _folder(check, up), up["site"].folder
    own = sp._numbered_id(up, up["task"])
    names = [str(plan.get("abbrev")), own, own.rpartition("-")[0], printed_ids(own, plan), *(str(item["id"]) for item in sp._rows(plan, "items") if sp._is_text(item.get("id")))]
    # A pattern that also hits one of these ordinary texts searches something else.
    ordinary = ("", "x", "Rows 12", "load_rows(path)", "LIMIT = 4", "a-b/c.md: UTF-8")
    for search in _searches({**check, "command": command}, up, folder):
        if search.wanted == "present" or not search.form or any(map(search.form.search, ordinary)) or not any(map(search.form.search, names)):
            continue
        files = search.files or ([folder or "."] if any(_name_of(_words_of(tool)) == "git" for tool in search.tools or ()) else [])
        for file in files:
            key = sp._file_key(str(file), up)
            if is_outputs_path(str(file)) or re.match(r"Sprint-\d+-", key) or (home and Path(os.path.realpath(up["site"].root / key)).is_relative_to(os.path.realpath(home))):
                continue  # the files of the plan hold its ids
            if gate := citing.get((sp._repo_of(key, up) or (None,))[0]):
                raise ValueError(f"{place}, `command`: the pattern {search.shown} searches an id of the plan and does not cite {{fact:own_ids}}, so a new id escapes it. "
                                 f"Remove the check, because {gate[0]} searches all of them, or take its command: {gate[1]}")


# ---------------------------------------------------------------- the private names and the shipped files of a repository

def _written_in(env, up):
    """{number of a `repos` entry: (entry, [(output, its path, the parts of its split)])} for the outputs of the task, in the order of the config."""
    import scaffold_plan as sp
    from plan_fields import _plain
    found = {}
    for out in sp._rows(env.typed_task, "outputs"):
        if sp._is_text(out.get("path")):
            path = _plain(out["path"], up).strip()
            if entry := sp._repo_of(sp._file_key(path, up), up):
                parts = [_plain(part, up).strip() for part in sp._split_paths({**out, "path": path})]
                found.setdefault(entry[0], (entry[1], []))[1].append((out, path, parts))
    return dict(sorted(found.items()))


def _repository_name(path, up, entry=None):
    """The repository that holds a path, as the comment of a base commit names it. Without its folder on the disk the path of the `repos` entry stands for it."""
    import scaffold_plan as sp
    from plan_fields import _from_root, repository_of
    root = up["site"].root
    own, found = repository_of(root), repository_of(root / os.path.expanduser(sp._file_key(path, up)))
    return "the session" if found == own else _from_root(found, root) if found else str((entry or {}).get("path") or "the session")


def _base_of(command, up, row):
    """The repository of the base commit that a typed command takes: that of the folder in which its git runs."""
    import scaffold_plan as sp
    from plan_output_rules import _folder, _parts
    base = _folder(row, up)
    names = {_repository_name(sp._in_folder(base, part.folder) or ".", up) for part in _parts(command, up, row) if any("{base}" in word for word in map(str, part.typed))}
    return names.pop() if len(names) == 1 else "the session"


def _refuse_unshipped(env, up, number, entry, written):
    """A new file in a shipped folder that no glob of `ships` holds raises a ValueError. The folder is the path in front of the first wildcard of a glob.

    A glob without such a folder names none, as `*.md`. One without `**` ships only the files that stand directly in its folder."""
    from plan_derive_rules import _from_repo, _glob_re
    from scaffold_plan import _file_key, _spec_strings
    globs = [glob.strip().replace("\\", "/") for glob in _spec_strings(entry.get("ships")) if glob.strip()]
    folders = {(posixpath.normpath(re.split(r"[*?]", glob)[0].rpartition("/")[0] or "."), "**" in glob) for glob in globs if re.search(r"[*?]", glob)}
    for out, path, parts in written:
        if out.get("action") not in ("create", "move"):
            continue
        endings = ["" if ending == "none" else ending for ending in _spec_strings(out.get("endings"))]
        names = [(f"{path}x{ending}", f"{path}*{ending}") for ending in endings] if path.endswith("/") else [(name, name) for name in (path, *parts)]
        for name, shown in names:
            own = _from_repo(_file_key(name, up), up, number)
            if own is None or not any(
                    folder != "." and (own.startswith(f"{folder}/") if deep else posixpath.dirname(own) == folder) for folder, deep in folders) or any(_glob_re(glob).fullmatch(own) for glob in globs):
                continue
            raise ValueError(f"{task_id(env.spec, env.sprint, env.session, env.task)}, `outputs`: the task creates {shown} in a folder that users receive, and no glob of "
                             f"config.repos[{number}], `ships`, holds it. Write the file outside that folder, or add a glob for it to `ships`")


def _sweeps(env, up):
    """The `sweep` of each repository with an output of the task."""
    from scaffold_plan import _is_text
    return [_config_command(entry["sweep"], env, f"config.repos[{number}].sweep") for number, (entry, _written) in _written_in(env, up).items() if _is_text(entry.get("sweep"))]


def repository_checks(env, up):
    """The After rows of each repository with an output of the task: the search for private names, and behind all of them the sweeps."""
    from scaffold_plan import _is_text, _located
    place = task_id(env.spec, env.sprint, env.session, env.task)
    for at, entry in _located(up["config"] or {}, "repos", "config"):
        if "public" in entry and not isinstance(entry["public"], bool):
            raise ValueError(f"{at}, `public`: the value must be true or false, got {entry['public']!r}. Write true when no file there may hold a private name")
    searches = []
    for number, (entry, written) in _written_in(env, up).items():
        _refuse_unshipped(env, up, number, entry, written)
        # The search stops on a path that is neither on the disk nor in the change, so a file that the task may leave out has a command of its own.
        groups = {}
        for out, path, parts in written if entry.get("public") is True else ():
            when = plan_text(out["when"], env.typed_plan, f"{place}, `outputs`, `when`", env.project_root, task=env.typed_task) if _is_text(out.get("when")) else ""
            for name in (path, *parts):
                condition = when if name == path else " and ".join(filter(None, (when, SPLITS)))
                groups.setdefault((condition, _repository_name(name, up, entry)), []).append(name)
        for (when, repository), paths in sorted(groups.items(), key=lambda row: bool(row[0][0])):
            files = " ".join(shell_word(path, env) for path in dict.fromkeys(paths))
            searches.append((f'python -B "{{plugin_root}}/scripts/check_identifier_leaks.py" --diff {{base}} {files}', when, repository))
    more = _built_place(env)
    rows = [check_row(f"private names {n}", command, ["exit 0"], fails="a line with an id of a plan", before=False, measured=False,
                      more=[("base", f"the base commit of {repository}"), ("when", when), *more]) for n, (command, when, repository) in enumerate(searches, 1)]
    held = _held(env, _typed(env, up)) | {" ".join(row.command.split()) for row in config_gates(env, up) if row.command}
    left = {" ".join(command.split()): command for command in _sweeps(env, up)}
    return rows + [check_row(f"sweep {n}", command, ["exit 0"], fails="a file that must not stay there", before=False, measured=False,
                             more=[("record", "the number of files that it saw"), *more]) for n, command in enumerate((command for key, command in left.items() if key not in held), 1)]


# ---------------------------------------------------------------- the pair

# Each source of rows, in the order in which the blocks show them.
CHECK_SOURCES = [run_once(typed_checks), config_gates, run_once(run_checks), scratch_checks, caller_checks, landed_checks, guard_checks, size_checks, survival_checks,
                 repository_checks, wait_checks]


def _block(label, rows):
    """One block: its fence with each command and the comment line below it, and the lines below the fence."""
    inside = [line for row, note in rows if row.command is not None for line in (*row.command.split("\n"), note)]
    fence = "`" * max(3, 1 + max((len(run) for run in re.findall(r"`+", "\n".join(inside))), default=0))
    out = [f"**{label}:**", *([fence, *inside, fence] if inside else [])]
    last = None
    for row, note in rows:
        if row.command is None:
            is_item = note.startswith("- ")
            out += [note] if is_item and last else ["", note]
            last = is_item
    return out if len(out) > 1 else [*out, "", "No command."]


def t_checks(lines, i, env):
    """The Before and the After block of a task with typed checks."""
    from scaffold_plan import _rows
    if env.version == 1 or not _rows(env.typed_task or {}, "criteria"):
        return None
    inner, count = read_pair(lines, i)
    consume(env, lines, i, count, "derived")
    up = up_of(env)
    rows = [row for source in CHECK_SOURCES for row in source(env, up)]
    place = {"folder": ".", "shell": "bash", **dict(_placed(env.typed_task, task_id(env.spec, env.sprint, env.session, env.task), env))}
    told = f"**Working directory:** `{_line(place['folder'])}`{' (the project root)' if place['folder'] == '.' else ''}. **Shell:** `{_line(place['shell'])}`"
    body = ["[!verify] Before / After Commands", *_block("Before", [(row, row.before) for row in rows if row.before is not None]), "",
            *_block("After", [(row, row.after) for row in rows if row.after is not None])]
    # The rule on the verdict of a gate is for the runner, so the text of the template stays.
    rule = next((k for k, line in enumerate(inner) if line.startswith("> Every After gate")), len(inner))
    kept = [">", *inner[rule:]] if rule < len(inner) else []
    return [lines[i], told, "", *(f"> {line}".rstrip() for line in body), *kept, lines[i + count - 1]], count


# The handlers of version 2, each with the opening comment of its pair.
TASK_CHECKS = [H(r"<!-- from: checks -->", t_checks)]
