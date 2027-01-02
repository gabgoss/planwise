#!/usr/bin/env python3
"""The checks of `plan_checks.py` on what a typed command spends, writes and needs.

Each check reads the typed commands of the plan and warns:

* hidden-spend: a command, or a file that it starts, matches `PAID_COMMANDS`, and the command is neither the run of a paid or live effect
  nor a rehearsal of one. A rehearsal that is the paid run itself is an error. The first two patterns name the program `claude`, so in a
  command they count when it starts this program. The others mark a call of any program, and they count unless the program only searches,
  by the list of `lint_verification_gates.py`. Code on the command line and a file count for each pattern, but not the comments and docstrings
  of a Python file.
* hidden-write: a command, or a file that it starts, writes to the home folder, which also holds the user settings and the plugin cache,
  and no `effects` entry and no `scratch` covers it. In an installed skill, agent, workflow or hook each write counts, because its text
  does not say where it goes. With a dry run flag in the command a write is excused when the condition around it, or the paragraph of a
  text, names the flag.
* withheld-tool: a step, a rule or a command of a task without `runs_in` needs a tool that `agents/task-runner.md` withholds. The main
  session runs the tasks of a DIRECT session itself, so they are left out.
* denied-command: a `permissions.deny` entry of the settings files matches a part of a command, or no `permissions.allow` entry matches one
  that a runner runs. A variable in front of the program is a part of the command. Programs that the host runs without a question are left out.

`paid_commands_of(plan, task)` gives the runs of the paid and live effects of a task and the commands of their rehearsals.

`plan_reach.py` finds the files that a command starts. What nobody can see here: what that file cannot see, a write to a path from a parameter,
a write by a program that neither `_targets` of `plan_output_rules.py` nor `_other_writes` knows, and whether a session runs unattended.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import ast
import io
import json
import os
import re
import tokenize
from itertools import pairwise
from pathlib import Path

import plan_fields as pf
from lint_verification_gates import (
    _NATIVE_TOOLS,
    ALLOWED_EXECUTABLES,
    SEVERITY_ERROR,
    SEVERITY_WARNING,
    _argv_refusal,
)
from plan_reach import (
    PAID_COMMANDS,
    PLUGIN,
    PROGRAM_PATTERNS,
    Reach,
    _base,
    _started,
    reachable,
)
from plan_texts import sentences

__all__ = ["CHECKS", "PAID_COMMANDS", "paid_commands_of", "reachable"]

CODE_OPTIONS = {"-c", "-e", "--eval", "-p"}


# ---- hidden-spend

def _parts(command, up):
    from plan_output_rules import _parts as parts
    return parts(command.text, up, command.row)


def _as_typed(text, command):
    """A part of a command for a message: the citation of each list in place of its members."""
    for cited in dict.fromkeys(form[0] for form in pf.CITATION_RE.finditer(command.text)):
        members = pf._spread(cited, command.up)
        if members and pf._plain(cited, command.up) == cited:
            text = re.sub(rf"(?<!\S){re.escape(members)}(?!\S)", lambda _form, cited=cited: cited, text)
    return text


def _spent(command):
    """The first text of a command that matches a pattern where it counts, or None."""
    from scaffold_plan import _script_of
    calls = PAID_COMMANDS[PROGRAM_PATTERNS:]
    for part in _parts(command, command.up):
        for program, rest in _started(part):
            words = " ".join(["claude", *(re.sub(r"[|;&\s]+", " ", word) for word in rest)])
            if _base(program) == "claude" and re.search(PAID_COMMANDS[0], words):
                return words
        if not part.bare or _script_of(part.bare)[0] is not None:
            continue  # the scan holds the commands of its script too
        words = [word.outer for word in (part.bare if part.bare[0] == "find" else part.words)] + [target for sign, target in part.redirects if "<<" in sign]
        name = str(part.bare[0])
        code = next((words[k + 1] for k, word in enumerate(words[:-1]) if word in CODE_OPTIONS), "") if re.match(r"py(?:thon)?[\d.]*$|node$|deno$|bun$|ruby$|perl$", name) else ""
        found = next((hit[0] for pattern in PAID_COMMANDS if (hit := re.search(pattern, code))), None)
        if name in _NATIVE_TOOLS or (name in ALLOWED_EXECUTABLES and _argv_refusal(list(map(str, part.bare))) is None):
            continue
        if found := found or next((hit[0] for pattern in calls if (hit := re.search(pattern, " ".join(words)))), None):
            return found
    return None


def _without_notes(text):
    """Python code with a blank in place of each comment and each docstring, line by line. Code that cannot be parsed stays as it is."""
    try:
        spans = [(row.start, row.end) for row in tokenize.generate_tokens(io.StringIO(text).readline) if row.type == tokenize.COMMENT]
        lines = text.split("\n")
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                # The tree counts the bytes of a line, and the tokens count its signs.
                first, last = (len(lines[line - 1].encode("utf-8")[:at].decode("utf-8")) for line, at in ((node.lineno, node.col_offset), (node.end_lineno, node.end_col_offset)))
                spans.append(((node.lineno, first), (node.end_lineno, last)))
    except (SyntaxError, ValueError, IndexError, RecursionError, tokenize.TokenError):
        return text
    for (first, start), (last, end) in sorted(spans, reverse=True):
        for k in range(first, last + 1):
            line = lines[k - 1]
            lines[k - 1] = (line[:start] if k == first else "") + (line[end:] if k == last else "")
    return "\n".join(lines)


def _spent_in(reach, files):
    """`path:line` of the first hit in each file. A comment or a docstring of Python code is no hit."""
    def hit(text):
        return next((k for k, line in enumerate(text.split("\n"), 1) if any(re.search(pattern, line) for pattern in PAID_COMMANDS)), None)
    found = []
    for name in files:
        text = reach.text(name)
        line = hit(text)
        if line and name.endswith((".py", ".pyw")):
            line = hit(_without_notes(text))
        found += [f"{name}:{line}"] if line else []
    return found


def _spends(task):
    from scaffold_plan import _rows
    return {row.get("step") for row in _rows(task, "effects") if row.get("kind") in ("paid", "live")}


def _hidden_spend(plan):
    from plan_output_rules import _rehearsals, _words
    reach, rehearsals = Reach(plan.root), _rehearsals(plan.tasks)
    for command in plan.commands:
        task = command.up["task"]
        if command.step and command.step in _spends(task):
            continue
        runs = [rehearsals[place] for place in ((id(task), command.step), (id(task), None)) if place in rehearsals] if command.step else []
        same = _words(command.text, command.row, command.up) in [words for held in runs for words in held]
        if runs and not same:
            continue
        direct = _spent(command)
        files = _spent_in(reach, _reached(reach, command)) if not direct else []
        if not direct and not files:
            continue
        told = f"holds `{_as_typed(direct, command)}`" if direct else f"starts {_listed(files)}, which calls a paid program or service"
        if runs:
            yield _at(plan, command, f"the rehearsal {told}, and it has the text of the paid run itself, so it is not free. Give it another text, such as one with "
                      "`--dry-run`", severity=SEVERITY_ERROR)
        else:
            remedy = (f"Add an entry of the kind paid to `effects` with `step` {command.step}, or name the step behind `rehearsal:` in `before` of the effect that it rehearses"
                      if command.kind == "run" else "Type it in `runs` of a step with an entry of the kind paid in `effects`, and test what it wrote")
            yield _at(plan, command, f"the command {told}, and no paid or live effect covers it. {remedy}")


def _reached(reach, command):
    from plan_output_rules import _folder
    from scaffold_plan import _is_powershell
    return reach.all(pf._spread(command.text, command.up), _folder(command.row, command.up), _is_powershell(command.row, command.up["task"]))


def _listed(names):
    return ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")


def _at(plan, command, message, **more):
    """A finding about a typed command. A gate stands in the config, so it has no place in the plan."""
    place = {} if command.kind == "gate" else plan.place(command.session, command.text)
    return plan.finding(message, command=command.text, field=command.field, session=command.session, **place, **more)


def paid_commands_of(plan, task):
    """[("run" or "rehearsal", command)] for the paid and live effects of a task."""
    from plan_output_rules import _rehearsals
    from scaffold_plan import _is_text, _rows
    steps = _rows(task, "steps")
    found = [("run", run["command"]) for step in sorted(n for n in _spends(task) if isinstance(n, int) and 1 <= n <= len(steps))
             for run in _rows(steps[step - 1], "runs") if _is_text(run.get("command"))]
    # Only the effects of this task count, so the other tasks stand without theirs.
    tasks = [(where, up, own if own is task else {key: value for key, value in own.items() if key != "effects"}) for where, up, own in plan.tasks]
    paid = {**task, "effects": [row for row in _rows(task, "effects") if row.get("kind") in ("paid", "live")]}
    tasks = [(where, up, paid if own is task else own) for where, up, own in tasks]
    places = _rehearsals(tasks)
    for _where, _up, own in tasks:
        found += [("rehearsal", run["command"]) for n, step in enumerate(_rows(own, "steps"), 1) if (id(own), n) in places or (id(own), None) in places
                  for run in _rows(step, "runs") if _is_text(run.get("command")) and not (own is paid and n in _spends(task))]
    return found


# ---- hidden-write

HOME_RE = re.compile(r"expanduser|Path\.home\(|homedir\(|\$\{?HOME\b|[\"']HOME[\"']|USERPROFILE|CLAUDE_CONFIG_DIR|(?:^|[\"'`\s=(])~[/\\]|plugins[/\\]cache\b")
CODE_WRITE_RE = re.compile(r"\.(?:write_text|write_bytes|touch|mkdir|unlink|rename|rmdir)\(|\bopen\([^\n]*[\"'][rb+t]*[wax][b+t]*[\"']|\.open\([\"'][wax]|\b(?:makedirs|rmtree|copyfile|copy2|copytree|"
                           r"(?:write|append|copy)File(?:Sync)?|createWriteStream|(?:mk|rm|cp|unlink|rename)(?:dir)?Sync)\(|\bshutil\.(?:copy|move)\(|\bos\.(?:remove|replace|rename|unlink)\(")
SHELL_WRITE_RE = re.compile(r"(?:^|[\s;&|(])(?:tee|cp|mv|rm|mkdir|touch|ln)\s+\S|(?:^|[\s;&|(])(?:sed|perl)\s(?:[^\n;&|]*\s)?-(?:[abEFlnprsuwz0]*i(?![A-Za-z])|-in-place)|"
                            r"(?:^|[\s;&|(])dd\s(?:[^\n;&|]*\s)?of=|(?:^|[;&|(])\s*(?:sudo\s+)?install\s+\S|(?<![-=<>&\d])>>?\s*(?!/dev/null|&)[\w./~$\"'{]")
TEXT_WRITE_RE = re.compile(r"(?<![\w/.-])(?:write|save|create|append|overwrite|edit|delete|remove|move|copy)s?\s(?=[^.\n]*(?:\bfiles?\b|[\w~}/-]\.(?:md|json|txt|ya?ml|toml|csv|html|py|js|ts)\b))", re.IGNORECASE)
NOT_RE = re.compile(r"\b(?:not|never|no|without|don't)\b[^.!?;\n]*$", re.IGNORECASE)
SETS_RE = re.compile(r"\s*(?:(?:const|let|var|local|export)\s+)?\$?(\w+)\s*(?::[^=\n]+)?=(?!=)")
DRY_RE = re.compile(r"(?<![\w-])-{0,2}(dry[-_ ]?run|what-?if|check|simulate|preview|no-write)\b", re.IGNORECASE)
CONDITION_RE = re.compile(r"\b(?:if|elif|else|unless|when|while|switch|case)\b|\?|&&|\|\|", re.IGNORECASE)
LEAVES_RE = re.compile(r"\b(?:return|exit|continue|throw|raise|break)\b")
# Programs that write their settings to the home folder.
HOME_PROGRAMS = (("git", re.compile(r"config\b.*--global\b.*\s\S+\s+\S")), ("claude", re.compile(r"(?:plugins?|mcp)\s+(?:marketplace\s+)?(?:install|uninstall|update|enable|disable|add|remove)\b")))
WRITING_KINDS = ("outside write", "settings", "hook", "delete")


def _flag_of(text):
    """The pattern of the dry run flag of a command as a text or code names it, or None."""
    found = DRY_RE.search(text)
    return re.compile(r"[-_ ]?".join(map(re.escape, re.split(r"[-_ ]", re.sub(r"(?i)dry-?run", "dry-run", found[1])))), re.IGNORECASE) if found else None


def _excused(lines, k, flag, prose):
    """The condition around line `k`, or the paragraph of a text, names the flag."""
    def indent(line):
        return len(line) - len(line.lstrip())

    if prose:
        above, below = k, k
        while above and lines[above - 1].strip():
            above -= 1
        while below + 1 < len(lines) and lines[below + 1].strip():
            below += 1
        return flag.search("\n".join(lines[above:below + 1])) is not None
    if flag.search(lines[k]) and CONDITION_RE.search(lines[k]):
        return True
    depth, branch = indent(lines[k]), False
    for at in range(k - 1, -1, -1):
        line = lines[at]
        if not line.strip() or indent(line) > depth:
            continue
        around = indent(line) < depth
        if flag.search(line) and CONDITION_RE.search(line) and (around or branch or LEAVES_RE.search(line) or (
                at + 1 < k and indent(lines[at + 1]) > indent(line) and LEAVES_RE.search(lines[at + 1]))):
            return True
        if around or branch:
            branch = re.match(r"\s*\}?\s*else\b", line) is not None
        depth = min(depth, indent(line))
    return False


def _writes_in(name, text, installed, flag, covered):
    """The number and the text of the first line of a file that writes to the home folder, or anywhere for an installed text."""
    import plan_program_texts as texts
    prose = name.endswith(".md")
    # The prompts of a workflow and the text of a skill tell an agent to write, in plain words.
    language = "" if prose or name.endswith((".js", ".mjs", ".ts")) else texts._language(name, text)
    shell = language == "shell"
    lines, held, fenced = text.split("\n"), {}, ""  # `held` maps each name of a path at home to the indent of its line
    for k, line in enumerate(lines):
        mark = line.lstrip()[:3] if prose else ""
        if mark in ("```", "~~~") and fenced in ("", mark):
            fenced = "" if fenced else mark
            continue
        if not prose and re.match(r"\s*(?:#|//|\*|/\*)", line):
            continue
        sets = None if prose else SETS_RE.match(line)
        used = line[sets.end():] if sets else line
        at_home = HOME_RE.search(line) or any(re.search(rf"(?<![\w.]){re.escape(own)}(?!\w)", used) for own in held)
        depth = len(line) - len(line.lstrip())
        if re.match(r"\s*(?:(?:async|export|def|function|class)\b)", line):  # the names of another function end here
            held = {own: at for own, at in held.items() if at <= depth}
        if sets:
            held.pop(sets[1], None)
            held.update({sets[1]: depth} if at_home else {})
        pattern = SHELL_WRITE_RE if shell or (prose and fenced) else CODE_WRITE_RE
        hit = pattern.search(line) if at_home or installed else None
        if hit and shell and not installed:  # `cp ~/a b` reads the home folder
            begin = hit.end() - 1 if hit[0].endswith("of=") else hit.start()
            hit = HOME_RE.search(line, begin) if not re.match(r"[\s;&|(]*(?:sudo\s+)?(?:cp|ln|install)\b", hit[0]) else HOME_RE.search(line.split()[-1])
        if not hit and installed and not language:
            hit = next((own for own in TEXT_WRITE_RE.finditer(line) if not NOT_RE.search(line[:own.start()])), None)
        if hit and not (flag and _excused(lines, k, flag, prose)) and not any(own in line.replace("\\", "/") for own in covered):
            return k + 1, line.strip()
    return None


def _operands(words, valued):
    """The words that are neither an option nor the value of one. `valued` is the pattern of an option with a value behind it."""
    found, rest = [], iter(words)
    for word in rest:
        if word == "--":
            return [*found, *rest]
        if not re.match(r"-.", word):
            found.append(word)
        elif valued.fullmatch(word):
            next(rest, None)
    return found


# Programs that write each of their operands, those that write their last one, and those that write where an option says. The first two name
# the options with a value behind them.
WRITE_ALL = {"touch": r"-[^\Wdrt]*[drt]|--(?:date|reference|time)", "mkdir": r"-[^\Wm]*m|--mode", **dict.fromkeys(("new-item", "ni", "md"), r"(?i:-(?:itemtype|type|value|name|target))")}
WRITE_LAST = {"ln": r"-[^\WSt]*[St]|--(?:suffix|target-directory)", "install": r"-[^\WgmoSt]*[gmoSt]|--(?:group|mode|owner|suffix|target-directory)"}
WRITE_BEHIND = {"curl": r"-[A-Za-z]*o|--output(?:-dir)?", "wget": r"-[A-Za-z]*[OP]|--(?:output-document|directory-prefix)", "sort": r"-[A-Za-z]*o|--output", "unzip": r"-[A-Za-z]*d",
                "tar": r"-C|--directory"}


def _fed(part, roots):
    """A function that gives the operands of a program behind `xargs`: the paths of the `find` in front of it stand at the end, or in place of the
    sign of `-I`."""
    front = list(map(str, part.front))
    behind = front[front.index("xargs") + 1:]
    sign = next((word[2:] or (behind[k + 1] if word == "-I" and k + 1 < len(behind) else "{}") if word[:2] in ("-I", "-i") else word.partition("=")[2] or "{}"
                 for k, word in enumerate(behind) if re.match(r"-[Ii]|--replace(?:=|$)", word)), None)
    return lambda names: [*names, *roots] if sign is None else [own for name in names for own in ([name.replace(sign, root) for root in roots] if sign in name else [name])]


def _other_writes(command, row, up):
    """Each path that a command writes by a program which `_targets` leaves out: an edit in place, a new file, folder or link, a target behind an option,
    and what a program behind `xargs` writes to the paths of a `find` in the same pipe."""
    import scaffold_plan as sp
    from plan_output_rules import (
        COPIERS,
        FILE_WRITERS,
        OTHER_VALUES,
        _copies,
        _folder,
        _name_of,
    )
    from plan_output_rules import _parts as parts
    roots, pipe, base = [], None, _folder(row, up)
    for part in parts(command, up, row):
        words, folder = sp._listed(sp._launched(list(part.bare))), sp._in_folder(base, part.folder)
        program, rest, names = _name_of(words), [str(word) for word in words[1:]], []
        if pipe != (part.list, part.place):
            roots, pipe = [], (part.list, part.place)
        piped = part.before in sp.PIPES and "xargs" in part.front
        fed = _fed(part, roots) if piped and roots else list
        if program == "find":
            roots = _operands(rest[:next((k for k, word in enumerate(rest) if re.match(r"-(?![HLP]$)|[(!]$", word)), len(rest))], re.compile("$^")) or ["."]
        elif program in sp.IN_PLACE:
            valued, switch = sp.IN_PLACE[program]
            names = fed(_operands(rest, valued)) if any(switch.match(word) for word in sp._options(rest, valued, mixed=program == "sed")) else []
        elif program in WRITE_ALL:
            names = fed(_operands(rest, re.compile(WRITE_ALL[program])))
        elif piped and roots and program in sp.DELETERS | FILE_WRITERS:
            names = fed(_operands(rest, re.compile("$^")))
        elif piped and roots and program in COPIERS:
            names = fed(_operands(rest, re.compile("|".join(map(re.escape, OTHER_VALUES.get(program, ()))) or "$^")))
            yield from (path for _verb, paths, _others in _copies(program, rest, names, folder, up) for path in paths)
            continue
        elif program in WRITE_LAST:
            names = fed(_operands(rest, re.compile(WRITE_LAST[program])))
            if program != "install" or not any(re.fullmatch(r"-[^\WgmoSt]*d\w*|--directory", word) for word in rest):
                yield from (path for _verb, paths, _others in _copies(program, rest, names, folder, up) for path in paths)
                continue
        elif program == "dd":
            names = [word[3:] for word in rest if word.startswith("of=")]
        elif program == "git" and rest[:1] == ["clone"]:
            names = _operands(rest[1:], re.compile(r"-[bcjou]|--(?:branch|config|depth|jobs|origin|reference|upload-pack)"))[1:]
        elif program in WRITE_BEHIND and (program != "tar" or re.match(r"-?[A-Za-z]*x", " ".join(rest[:1])) or any(re.match(r"-[A-Za-z]*x|--(?:extract|get)$", word) for word in rest)):
            names = [word for option, word in pairwise(rest) if re.fullmatch(WRITE_BEHIND[program], option)]
            names += [word.partition("=")[2] for word in rest if "=" in word and re.fullmatch(WRITE_BEHIND[program], word.partition("=")[0])]
        yield from (sp._in_folder(folder, name) for word in names for name in (roots if word == "{}" else [word]) if name)


def _hidden_write(plan):
    from install_check import default_config_dir
    from plan_output_rules import _covering, _is_covered, _list, _targets
    from scaffold_plan import _file_key, _is_text, _rows
    reach = Reach(plan.root)
    homes = [f"{Path(os.path.abspath(own)).as_posix()}/".lower() for own in (os.path.expanduser("~"), default_config_dir())]

    def is_home(path, up):
        """A path below the home folder, but not in the project, which can lie there too."""
        key = _file_key(path, up)
        return key.startswith("~") or (f"{key}/".lower().startswith(tuple(homes)) and not Path(key).is_relative_to(plan.root))

    for command in plan.commands:
        up, task = command.up, command.up["task"]
        keys = _covering(task, up)
        if command.step and any(row.get("step") == command.step and row.get("kind") in WRITING_KINDS and not _is_text(row.get("target")) for row in _rows(task, "effects")):
            continue
        written = [*(path for _verb, paths, _others in _targets(command.text, command.row, up) for path in paths), *_other_writes(command.text, command.row, up)]
        lost = [path for path in written if is_home(path, up) and not _is_covered(path, keys, up)]
        effect = any(row.get("step") == command.step and row.get("kind") in WRITING_KINDS for row in _rows(task, "effects")) if command.step else False
        told = f"writes to {_list(list(dict.fromkeys(lost)))}" if lost else None
        if not told and not effect:
            changed = next((f"{name} {' '.join(rest)}" for part in _parts(command, up) for program, rest in _started(part) for name, pattern in HOME_PROGRAMS
                            if _base(program) == name and pattern.match(" ".join(rest))), None)
            told = f"changes the settings of the user by `{_as_typed(changed, command)}`" if changed else None
        if not told and not effect:
            covered = [row["name"].replace("\\", "/").rstrip("/") for row in _rows(task, "takes") if row.get("kind") == "scratch" and _is_text(row.get("name"))]
            flag = _flag_of(command.text)
            for name, installed in _reached(reach, command).items():
                if hit := _writes_in(name, reach.text(name), installed, flag, covered):
                    told = f"starts {name}:{hit[0]}, which writes " + ("a file" if installed else "to the home folder") + f" (`{hit[1][:120]}`)"
                    if flag:
                        told += ", and no condition there names the dry run flag"
                    break
        if told:
            yield _at(plan, command, f"the command {told}, and no entry of `effects` or `takes` covers it. Add an entry to `effects`" + (
                f" with `step` {command.step} and the kind outside write" if command.step else " of the step that runs it") + ", or take the folder as `scratch` in `takes`")


# ---- withheld-tool

def _withheld():
    """The names that `disallowedTools` of the installed task-runner lists."""
    from frontmatter_parser import parse_frontmatter_map, split_frontmatter_block
    block = split_frontmatter_block((PLUGIN / "agents" / "task-runner.md").read_bytes().decode("utf-8").replace("\r\n", "\n"))
    names = re.findall(r"\w+", (parse_frontmatter_map(block[0]) or {}).get("disallowedTools", "")) if block else []
    if not names:
        raise ValueError("agents/task-runner.md lists no `disallowedTools`")
    return names


def _needs(text, name):
    """A text tells its reader to use a tool. A name such as `Agent` is a plain word too, so it needs a sign of a tool beside it."""
    signs = [rf"`{name}(?:\([^`]*\))?`", rf"\b{name}\(", rf"\b{name} tool\b", rf"\b(?i:use|call|start|launch|invoke|with|through|via) (?:the |an? )?`?{name}\b`?(?=\s*(?:[.,;:)]|$|(?:tool|for|to|on|in|with|and|or|once|again|per|at|when)\b))"]
    if re.fullmatch(r"(?:[A-Z][a-z]+){2,}", name):
        signs.append(rf"(?<![\w./`-]){name}(?![\w./-])")

    def is_refused(found):
        """A `not` stands in front of the tool in its clause. A comma ends the clause when a verb follows it, and not in a list of tools."""
        before = text[:found.start()]
        return NOT_RE.search(before) and not (re.search(r",\s*$", before) and re.match(r"[a-z]", found[0], re.IGNORECASE) and " " in found[0])

    return any(not is_refused(found) for found in re.finditer("|".join(signs), text))


def _withheld_tool(plan):
    from scaffold_plan import _is_text, _located, _rows
    names = _withheld()
    for where, up, task in plan.tasks:
        if _is_text(task.get("runs_in")) or up["session"].get("mode") == "DIRECT":
            continue
        at = where.rsplit(".", 1)[-1]
        session, own = plan.session_of(up), plan.task_id(up)
        texts = [(f"{spot}.text", row["text"], "step") for spot, row in _located(task, "steps", at) if _is_text(row.get("text"))]
        texts += [(f"items[{row.get('id')}].statement", row["statement"], "rule") for row in _rows(plan.spec, "items")
                  if row.get("kind") == "rule" and isinstance(row.get("tasks"), list) and own in row["tasks"] and _is_text(row.get("statement"))]
        texts += [(command.field, command.text, "command") for command in plan.commands if command.up["task"] is task and command.kind in ("run", "check")]
        for field, text, word in texts:
            found = [name for name in names if (re.match(rf"\s*{name}\b\s*[({{]", text) if word == "command" else _needs(text, name))]
            if found:
                yield plan.finding(f"the {word} needs the tool {', '.join(found)}, which the task-runner lacks. Add `runs_in` to the task {own}, such as "
                                   "`main session, because step 1 starts agents`, or do the work with a tool that it has",
                                   command=text if word == "command" else next((one for _at, one in sentences(text) if any(_needs(one, name) for name in names)), text),
                                   field=field, session=session, **plan.place(session, text))


# ---- denied-command

# The host starts these without a question.
UNASKED = {"cat", "cd", "diff", "du", "echo", "head", "pwd", "stat", "tail", "true", "which"}
NO_QUESTION_MODES = ("bypassPermissions", "auto")


def _matches(rule, tool, texts):
    """An entry such as `Bash(git log *)` or `Bash(git log:*)` matches one of the spellings of a command."""
    found = re.fullmatch(r"(\w+)(?:\((.*)\))?", rule.strip(), re.DOTALL) if isinstance(rule, str) else None
    if not found or found[1] != tool:
        return False
    if found[2] is None:
        return True
    form = re.escape(re.sub(r":\*$", " *", found[2])).replace(r"\*", ".*")
    form = re.sub(r"\\ \.\*$", r"(?:\\s.*)?", form)
    return any(re.fullmatch(form, text, re.DOTALL) for text in texts)


def _denied_command(plan):
    from auto_run import read_settings_permissions, settings_paths
    from plan_output_rules import _words_of
    from scaffold_plan import _is_powershell, _is_text
    allow, deny, mode = [], [], None
    for path in settings_paths({"_project_root": plan.root}):
        held = read_settings_permissions(path) or {}
        shown = path.relative_to(plan.root).as_posix() if path.is_relative_to(plan.root) else path.as_posix()
        allow += held["allow"] if isinstance(held.get("allow"), list) else []
        deny += [(rule, shown) for rule in (held["deny"] if isinstance(held.get("deny"), list) else [])]
        mode = held.get("defaultMode", mode)
    for command in plan.commands:
        task, tool = command.up["task"], "PowerShell" if _is_powershell(command.row, command.up["task"]) else "Bash"
        parts = [part for part in _parts(command, command.up) if part.bare]
        whole = [pf._spread(command.text, command.up).strip()] if len(parts) == 1 else []
        spelled = [(part, {*whole, " ".join(part.words), " ".join(part.typed)}) for part in parts]
        refused = next(((rule, shown) for part, texts in spelled for rule, shown in deny if _matches(rule, tool, {*texts, " ".join(_words_of(part))})), None)
        if refused:
            yield _at(plan, command, f"the entry `{refused[0]}` in permissions.deny of {refused[1]} refuses the command. Type a command that no entry refuses, or ask the "
                      "user to change the entry")
            continue
        runner = command.up["session"].get("mode") != "DIRECT" and not _is_text(task.get("runs_in"))
        if not runner or mode in NO_QUESTION_MODES or not (command.kind == "run" or (command.kind == "check" and command.row.get("owner") in (None, "runner"))):
            continue
        asked = next((part for part, texts in spelled if not part.script and not part.nested and part.bare[0] not in _NATIVE_TOOLS and not (
            part.words[:1] == part.bare[:1] and (part.bare[0] in UNASKED or (part.bare[0] in ALLOWED_EXECUTABLES and _argv_refusal(list(map(str, part.bare))) is None)))
            and not any(_matches(rule, tool, texts) for rule in allow)), None)
        if asked:
            yield _at(plan, command, f"no entry of permissions.allow matches `{_as_typed(' '.join(asked.words), command)}`, and nobody answers the question of the host for a runner. Add an entry such as "
                      f"`{tool}({' '.join(asked.words[:len(asked.words) - len(asked.bare) + min(2, len(asked.bare))])} *)` to .claude/settings.json")


# ---- the list

SAMPLE_FOLDER = f"Sprint-{1:02d}-One/Session-{1:02d}-One"


def _sample(*tasks, files=None):
    """A plan with one session, and project files."""
    data = {"plan": {"spec_version": 2, "plan_name": "One", "abbrev": "ABC"}, "sprint": {"number": 1, "name": "One"}, "session": {
        "number": 1, "name": "One", "mode": "DELEGATED", "tasks": [{"number": n, "name": "One", "outputs": [], **task} for n, task in enumerate(tasks, 1)]}}
    return {"tree": {f"{SAMPLE_FOLDER}/ABC-S01-01-Fields.json": json.dumps(data, indent=1)}, "files": files or {}}


def _step(command, text="Rate the page."):
    return {"steps": [{"text": text, "runs": [{"command": command}]}]}


# In one piece this text matches `PAID_COMMANDS`, and `paid_call` then takes each test that runs this module for a paid one.
_PAID_TEXT = "client = Anthropic" + "()\n"
_SETTINGS = {".claude/settings.json": json.dumps({"permissions": {"allow": ["Bash(python tools/*)"], "deny": ["Bash(rm *)"]}})}

CHECKS = tuple({"id": name, "versions": (2,), "moments": ("lint", "build", "dispatch"), "severity": SEVERITY_WARNING, "run": run, "bad": bad, "good": good} for name, run, bad, good in (
    ("hidden-spend", _hidden_spend, _sample(_step("python tools/rate.py"), files={"tools/rate.py": _PAID_TEXT}),
     _sample(_step("python tools/rate.py"), files={"tools/rate.py": "print(1)\n"})),
    ("hidden-write", _hidden_write, _sample(_step("cp page.md ~/page.md")), _sample(_step("cp page.md docs/page.md"))),
    ("withheld-tool", _withheld_tool, _sample(_step("wc -l page.md", "Review the page with the Agent tool.")), _sample(_step("wc -l page.md", "Review the page with the Grep tool."))),
    ("denied-command", _denied_command, _sample(_step("rm page.md"), files=_SETTINGS), _sample(_step("python tools/rate.py"), files=_SETTINGS)),
))
