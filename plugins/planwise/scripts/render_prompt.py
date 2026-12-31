"""The spawn-prompt skeleton of an Orchestration, which `process` of `scaffold_render.py` hands over line by line.

* `skel_line(line, env)` writes one line. In version 1 it fills the names of the session and leaves each other brace. In version 2 it
  also fills the slots `{prompt:output_dir}` and `{prompt:environment}` when one value holds for the whole session, and keeps each
  other `{prompt:<name>}`, because the dispatch fills it. Any other brace is an error of the template and raises a ValueError.
* Three places of the skeleton hold braces that are no slot: the resume clause, a code span of constraint 5, and the filler line of the
  ceiling notice. The place decides, never the name, and the text comes out as the template writes it.
* `output_folder(env)` and `environment_lines(env)` give the two values, or None when the dispatch has to fill the slot.
* `r_prompt_values` is a handler of the Recovery file. It names the base commit, and for a session of the mode DELEGATED it says which values a
  runner receives, from the same functions.

This module imports nothing from `scaffold_render`.
"""

import json
import os
import posixpath
import re
import sys
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from render_rows import RUNTIME_NAME_RE, brace_spans, brace_sub, norm, session_dir
from render_rules import from_home

NAMES = ("Abbrev", "XX", "YY")
_ENVIRONMENT_LINE_RE = re.compile(r"\{prompt:environment\}(?:  \(omit when [^()\r\n]*\))?")
_CODE_SPAN_RE = re.compile(r"(`[^`\r\n]+`)")


def skel_line(line, env):
    if getattr(env, "version", 1) == 2 and env.tmpl == "orchestration":
        return _slot_line(line, env)
    keep = {k: env.vals[k] for k in NAMES if k in env.vals}

    def repl(inner, whole):
        name = norm(inner)
        if name in keep:
            env.rec.add(env.tmpl, name, keep[name][0])
            return str(keep[name][1])
        env.rec.add(env.tmpl, name, "inert")
        return whole

    return brace_sub(line, repl)


# ---------------------------------------------------------------- the braces of version 2

def _step(line, env):
    """The place of this line in the skeleton. It stands on `env` between two lines and goes with the closing fence."""
    place = getattr(env, "skeleton_place", None)
    if place is None:
        place = env.skeleton_place = SimpleNamespace(section="", item="", resume=False)
    if line.strip() == "```":
        env.skeleton_place = None
    elif line.startswith("Resume clause ("):
        place.resume = True
    elif line.startswith("## "):
        place.section, place.item = line[3:].strip(), ""
    elif numbered := re.match(r"(\d+)\. ", line):
        place.item = numbered[1]
    return place


def _slot_line(line, env):
    place = _step(line, env)
    constraint = place.item if place.section.startswith("HARD CONSTRAINTS") else ""
    if place.resume or (place.section.startswith("Operational Ceiling Notice") and line.startswith("Filler line")):
        env.rec.names(env.tmpl, line, "inert")
        return line
    if _ENVIRONMENT_LINE_RE.fullmatch(line) and (lines := environment_lines(env)):
        env.rec.add(env.tmpl, "prompt:environment", "derived")
        return "\n".join(lines)

    def refuse(brace):
        where = f"constraint {constraint}" if constraint else f"the section `{place.section}`" if place.section else "the lines above its first section"
        raise ValueError(f"the template orchestration.md, spawn prompt, {where}, line {line.strip()!r}: nothing gives a value for {brace}. "
                         f"Write the value itself, or name a slot of the dispatch as {{prompt:<name>}}. The build fills only {{Abbrev}}, {{XX}} and {{YY}}")

    def repl(inner, whole):
        name = norm(inner)
        if name in NAMES and name in env.vals:
            kind, value = env.vals[name]
        elif not (name.startswith("prompt:") and RUNTIME_NAME_RE.fullmatch(name)):
            refuse(whole)
        elif name == "prompt:output_dir" and (folder := output_folder(env)):
            kind, value = "derived", f"{{prompt:project_root}}/{folder}"
        else:
            kind, value = "inert", f"{{{name}}}"
        env.rec.add(env.tmpl, name, kind)
        return str(value)

    def filled(text):
        left = text
        for start, end, _inner in reversed(brace_spans(text)):
            left = left[:start] + left[end:]
        if "{" in left:
            refuse("the brace that never closes on its line")
        return brace_sub(text, repl)

    if constraint != "5":
        return filled(line)
    parts = _CODE_SPAN_RE.split(line)
    for span in parts[1::2]:
        env.rec.names(env.tmpl, span, "inert")
    return "".join(part if k % 2 else filled(part) for k, part in enumerate(parts))


# ---------------------------------------------------------------- the values of the session

def output_folder(env):
    """The `Outputs` folder of the session from the project root, or None when the plan has no folder below the root."""
    if not env.plan_dir:
        return None
    root, plan = Path(env.project_root).resolve(), Path(env.plan_dir).resolve()
    return f"{(plan / session_dir(env.sprint, env.session)).relative_to(root).as_posix()}/Outputs" if plan.is_relative_to(root) else None


def _commands(task):
    """Each run and each check of a task."""
    import scaffold_plan as sp
    return [row for key, inner in (("steps", "runs"), ("criteria", "checks")) for above in sp._rows(task, key) for row in sp._rows(above, inner)]


def _spelled(path, root=None):
    """One spelling for each folder or program: with `/`, without the name of the user, and below `root` as a path from there."""
    text = path.replace("\\", "/")
    full, home = Path(os.path.expanduser(text)), Path(os.path.expanduser("~"))
    if root and full.is_absolute() and full.is_relative_to(root):
        return full.relative_to(root).as_posix()
    if full.is_absolute() and full.is_relative_to(home):
        text = f"{home.as_posix()}/{full.relative_to(home).as_posix()}"
    return posixpath.normpath(from_home(text))


def _interpreters(row, up):
    """The programs of a command that run a script and are no shell, with their folders, as the command names them. A program that only the run knows keeps its brace."""
    import scaffold_plan as sp
    from plan_output_rules import _parts, _words_of
    from plan_program_texts import INTERPRETERS
    found = set()
    for part in _parts(row["command"], up, row) if sp._is_text(row.get("command")) else ():
        program = str(next(iter(_words_of(part)), ""))
        name = re.split(r"[\\/]", program)[-1].lower().removesuffix(".exe")
        if re.search(r"\{(?:fact|claim|census):", program) or re.fullmatch(r"py(?:thon)?[\d.]*", name) or INTERPRETERS.get(name) in ("script", "lua"):
            found.add(_spelled(program) if re.search(r"[\\/]", program.removeprefix("./")) else program)
    return found


def _tools(task, plan):
    """The programs with their versions that the runs, the checks, the claims and the cited facts of a task name."""
    import scaffold_plan as sp
    cited = [sp._cited(f"fact:{name}", {"plan": plan}, task) for name in re.findall(r"\{fact:\s*([^{}]+?)\s*\}", json.dumps(task, ensure_ascii=False, default=str))]
    return {" ".join(row["tool"].split()) for row in (*_commands(task), *sp._rows(task, "claims"), *cited) if row and sp._is_text(row.get("tool"))}


def _one(sets):
    """The one set of names that the tasks share, or None when two tasks name different ones. A task that names nothing agrees with each."""
    named = {frozenset(names) for names in sets if names}
    return sorted(next(iter(named), ())) if len(named) < 2 else None


def _environment(env):
    """(what to do from which folder in which shell, the interpreter or "", the tools), or None when the values depend on the task."""
    import scaffold_plan as sp
    from plan_fields import _plain
    tasks, root = sp._rows(env.typed_session, "tasks"), Path(os.path.abspath(env.project_root))
    places = set()
    for task in tasks:
        for row in (task, *_commands(task)):
            folder, shell = (next((obj[key].strip() for obj in (row, task) if sp._is_text(obj.get(key))), default)
                             for key, default in (("folder", "."), ("shell", "bash")))
            places.add((_spelled(_plain(folder, {"plan": env.typed_plan, "task": task}), root), shell))
    tools = _one(_tools(task, env.typed_plan) for task in tasks)
    venv = next((name for name in (".venv/Scripts/python.exe", ".venv/bin/python") if (Path(env.project_root) / name).is_file()), None)
    named = [] if venv else _one(set().union(*(_interpreters(row, {"plan": env.typed_plan, "task": task}) for row in _commands(task))) for task in tasks)
    if len(places) != 1 or tools is None or named is None:
        return None
    folder, shell = places.pop()
    if folder == ".":
        place = "the project root"
    else:
        place = f"`{folder}`" if re.match(r"[\\/~$]|[A-Za-z]:", folder) else f"`{folder}`, relative to the project root,"
    interpreter = f"`{venv}`, from the project root" if venv else f"{', '.join(f'`{name}`' for name in named)}, as the commands name it" if named else ""
    found = f"run each command from {place} in `{shell}`", interpreter, ", ".join(f"`{tool}`" for tool in tools)
    return None if any("{" in text for text in found) else found


def environment_lines(env):
    """The lines in place of the slot `environment`, or None when a value depends on the task or only the run knows it."""
    found = _environment(env)
    return found and [f"{label:<18}{text}" for label, text in zip(("Environment:", "Interpreter:", "Tools:"), found, strict=True) if text]


# ---------------------------------------------------------------- the Recovery file

def r_prompt_values(lines, i, env):
    """The line on the base commit of the session with its name, and in a session of the mode DELEGATED what each runner receives below it."""
    if env.version == 1:
        return None
    base = f"`{env.vals['Abbrev'][1]}_S{env.vals['XX'][1]}_BASE`"
    line = lines[i].replace("`BASE`", base)
    if env.typed_session.get("mode") != "DELEGATED":
        return [line], 1
    folder, found = output_folder(env), _environment(env)
    output = f"the output folder `{folder}` below the project root" if folder else "the output folder that the dispatch names"
    if found:
        about, interpreter, tools = found
        environment = "; ".join(filter(None, (f"this environment: {about}", interpreter and f"interpreter {interpreter}", tools and f"tools {tools}")))
    else:
        environment = "the environment of its own task"
    return [line, "",
            f"*Each runner receives these values in its prompt: the base commit as {base}, {output}, and {environment}.*"], 1
