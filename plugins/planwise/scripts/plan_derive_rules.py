#!/usr/bin/env python3
"""Compute the values of a merged spec that nobody types: the rules behind `derive` of `plan_fields.py`.

`DERIVE` lists the rules in their order. A name of `DERIVE` that is not in this list has no rule yet:

1. repeated text: each command gets the text of the `text` facts that it cites, and `{plugin_root}` for an installed path of the
   plugin. Two forms of one program of the repository give a note.
2. deliverable scope: the smallest of plan, sprint and session that holds the tasks of a deliverable.
3. short names: a file name alone in `reads`, `home` or `wired_at` becomes the path of the one file with this name,
   on the disk or in an output of a task up to this one. An output of the own task comes first, for `home` before every other file.
4. design cases: a change that names a design part gets the cases of this part, without a test. When several changes name one part, each
   of them keeps the cases that it types. The `given` of a typed case says which design case it is.
5. dependency tasks: the tasks that read, run or cite what another plan delivers.
6. generated files: a task that edits a source of a `generated` entry of `repos`, or runs its command, gets the files that the command
   writes, the command as its last step, and the check of the entry.
7. numbers: a step has the number of its place, and a criterion, a check and a claim get an id.
8. references: `home`, `step`, `criterion` and `freed_in`, when exactly one target is possible.
9. kept members: `keeps` of a move or a cut gets each heading, rule label and section number that stands outside `old`. The author drops one
   with `<member> dropped because <reason>`, and the reason goes into the key `because` of the change.
10. check kinds: `work` for a check that fails today, else `invariant`, and what a check takes from its claim.
11. shared things: this rule stands in `plan_take_rules.py`.
12. producers, samples and growth: these rules stand in `plan_producer_rules.py`.

The rule `resolved items` behind the second one stands in `plan_cover_rules.py`, `drift words` and `git bases` behind the shared things in
`plan_moving_rules.py`, `copied statements` and `split documents` in `plan_source_rules.py`, `session modes` in
`plan_mode_rules.py`, and `own ids`, the last one, in `plan_private_ids.py`.

A typed value beside another computed one needs `<value> because <reason>`, by `_settle`.

What it cannot see: whether a word behind a flag of a repository program is its value, which it infers from the other commands.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import json
import os
import posixpath
import re
from collections import namedtuple
from pathlib import Path

from plan_cover_rules import resolved_items
from plan_fields import (
    CITATION_RE,
    PLACE_RE,
    STEP_RE,
    _files,
    _git,
    _objects,
    _plain,
    _wires_a_file,
    caller_of,
    repository_of,
)
from plan_mode_rules import session_modes
from plan_moving_rules import drift_words, git_bases
from plan_private_ids import own_ids
from plan_producer_rules import growth, producers, samples
from plan_source_rules import copied_statements, split_documents
from plan_take_rules import _shared_things

BECAUSE_RE = re.compile(r"\s*(\S.*?)\s+because\s+([^\s{<].*)", re.DOTALL)
# The folder of an installed plugin of any version, with all that stands in front of it. Between quotes a folder name can hold a blank.
INSTALLED_RE = re.compile(
    r"""(?:(?<=["'])(?:[A-Za-z]:|[/~$%])(?:[^\s"'`;|&<>()=,:]|\x20(?![/~$%.-]|[A-Za-z]:))*?|"""
    r"""(?:"[^"\s]*"|'[^'\s]*')?(?:(?<!\w)[A-Za-z]:|\$env:)?(?:[^\s"'`;|&<>()=,:]|\\\x20)*?)"""
    r"""[/\\]plugins[/\\]cache[/\\][^/\\\s"']+[/\\]planwise[/\\]\d+(?:\.\d+)+[\w.+-]*(?=[/\\"'`\s;|&)]|$)""")
# The keys beside `command` whose text can be a command or a name in one, by the kind of object.
COMMAND_TEXTS = {"output": ("made_by",), "part": ("from",), "take": ("name",), "criterion": ("items_from",), "check": ("fails_on",),
                 "item check": ("fails_on",), "change": ("keeps_from",), "effect": ("before", "undo", "control"), "verdict": ("recompute",)}


def _settle(obj, kind, key, computed, where, errors, same=None):
    """Write a computed value into an object, or test the value that somebody typed there. Every rule of `derive` calls this one.

    A typed value that differs needs `<value> because <reason>`. The object then keeps the bare value, and its key `because`
    the reason, so a second call finds it. `computed` is None when nobody can compute the value. `same` compares the two.
    """
    from scaffold_plan import SCHEMA_2, _has, _quoted
    typed = obj.get(key)
    rows = typed if isinstance(typed, list) else [typed]
    form = BECAUSE_RE.fullmatch(rows[-1]) if rows and isinstance(rows[-1], str) else None
    if form:
        number = SCHEMA_2[kind][key][0] in ("int", "amount") and re.fullmatch(r"\d+", form[1])
        value = int(form[1]) if number else form[1]
        obj[key] = typed = [*rows[:-1], value] if isinstance(typed, list) else value
        obj["because"] = {**(obj["because"] if isinstance(obj.get("because"), dict) else {}), key: form[2]}
    if computed is None:
        return
    if not _has(obj, key):
        obj[key] = computed
    elif not (same(typed, computed) if same else typed == computed) and key not in (obj.get("because") or {}):
        shown = [str(v) if isinstance(v, (str, int)) else _quoted(v) for v in (typed, computed)]
        last = str(rows[-1]) if isinstance(typed, list) and rows else shown[0]
        errors.append(f"{where}: '{key}' is {shown[0]}, and the build computes {shown[1]}. Remove the typed value, or give its reason"
                      f"{' behind the last entry' if isinstance(typed, list) else ''}: `{last.partition(' because')[0]} because <reason>`")


def _version_2_tasks(tasks):
    return [(where, up, up["task"]) for kind, where, up in tasks if kind == "task"]


def _repeated_text(spec, _config, root, tasks, _last, errors, notes):
    """The value of each `text` fact in place of its citation in a command, and one form for each installed path of the plugin."""
    import scaffold_plan as sp
    facts = {fact["id"]: (at, fact) for at, fact in sp._located(spec, "facts", "plan")
             if fact.get("kind") == "text" and sp._is_text(fact.get("id")) and sp._is_text(fact.get("value"))}

    def short(text):
        return INSTALLED_RE.sub("{plugin_root}", text)

    def cited(name):
        return [other for kind, other in CITATION_RE.findall(facts[name][1]["value"]) if kind == "fact" and other in facts]

    def in_circle(name):
        seen, ahead = set(), cited(name)
        while ahead:
            other = ahead.pop()
            if other not in seen:
                seen.add(other)
                ahead += cited(other)
        return name in seen

    circles = [name for name in facts if in_circle(name)]
    errors.extend(f"{facts[name][0]}: 'value' cites itself, so no command can hold its text. Write the text of {name} without the citation" for name in circles)
    texts = {name: fact["value"] for name, (_at, fact) in facts.items() if name not in circles}

    def full(text):
        """The text with each value, also of a fact that another one cites."""
        while (longer := CITATION_RE.sub(lambda m: texts.get(m[2], m[0]) if m[1] == "fact" else m[0], text)) != text:
            text = longer
        return short(text)

    for name, value in list(texts.items()):
        facts[name][1]["value"] = texts[name] = full(value)
    commands = []
    for where, kind, obj, up in _objects(spec, "plan", "plan"):
        for key in ("command", *COMMAND_TEXTS.get(kind, ())):
            if isinstance(obj.get(key), str):
                obj[key] = full(obj[key])
            elif isinstance(obj.get(key), list):
                obj[key] = [full(text) if isinstance(text, str) else text for text in obj[key]]
        if sp._is_text(obj.get("command")):
            commands.append((where, obj, up))
    if root and tasks:
        _two_forms(commands, list(texts.values()), root, tasks, notes)


# One start of a program of the repository: the variables in front of it; its flags, each with True when no value can follow;
# the number of its other words, or None behind a `text` fact; and its first word when that is a verb such as `show`.
Start = namedtuple("Start", "where variables flags operands verb")


def _two_forms(commands, texts, root, tasks, notes):
    """Note each variable and each flag without a value that one start of a program has and another one lacks."""
    import scaffold_plan as sp
    around, first = {id(task): up for _where, up, task in _version_2_tasks(tasks)}, tasks[0][2]
    programs = {}
    for where, row, above in commands:
        up, task = around.get(id(above.get("task")), first), above.get("task") or {}
        powershell, plain = sp._is_powershell(row, task), _plain(row["command"], {**above, "task": task})
        folder = next((_plain(obj["folder"], {**above, "task": task}) for obj in (row, task) if sp._is_text(obj.get("folder"))), "")
        shared = {}
        for text in (_plain(text, above) for text in texts):
            if re.search((r"(?<![\w./-])" if text[0].isalnum() else "") + re.escape(text) + (r"(?![\w./-])" if text[-1].isalnum() else ""), plain):
                shared.update(_starts("", text, powershell, folder, root, up))
        for program, start in _starts(where, plain, powershell, folder, root, up):
            held = shared.get(program)
            programs.setdefault(program, []).append(start._replace(variables=held.variables, flags=held.flags, operands=None) if held else start)
    for program, starts in programs.items():
        for key in ("variables", "flags"):
            for name in dict.fromkeys(name for start in starts for name in getattr(start, key)):
                having = [start for start in starts if name in getattr(start, key)]
                pairs = [(a, b) for a in having for b in starts if name not in getattr(b, key) and (key == "variables" or not (a.verb and b.verb) or a.verb == b.verb)]
                sure = [start.flags[name] for start in having] if key == "flags" else [True]
                if None in sure or not pairs or not (True in sure or any(a.operands == b.operands is not None for a, b in pairs)):
                    continue
                lacking = ", ".join(dict.fromkeys(b.where for _a, b in pairs))
                line = (f"{pairs[0][0].where}: 'command' starts {program} with the {key[:-1]} {name}, and these commands start it without: {lacking}. "
                        "Use one form, or hold the common form in a fact of the kind `text`")
                if line not in notes:
                    notes.append(line)


def _starts(where, command, powershell, folder, root, up):
    """[(the path of a program of the repository, `Start`)] for each one that a command starts."""
    import scaffold_plan as sp
    exported, found = set(), []
    for part in sp._scan(command, powershell).parts:
        outer = re.match(r"\$env:(\w+)\s*=", " ".join(part.words[:2]), re.IGNORECASE) if powershell else None
        if outer or part.bare[:1] == ["export"]:
            exported |= {outer[1]} if outer else {word.split("=")[0] for word in part.bare[1:] if not word.startswith("-")}
        if outer or not part.bare:
            continue
        at, words = len(part.words) - len(part.bare), sp._launched(list(part.bare))
        words = part.words[at:] if words == part.bare else words
        flags, k = {}, 0
        python = re.fullmatch(r"py(?:thon)?[\d.]*(?:\.exe)?", os.path.basename(words[0]) if words else "") is not None
        if python or (words and words[0] in sp.SYNTAX_ONLY):
            k = 1
            while k < len(words) and words[k].startswith("-") and words[k] not in ("-c", "-m"):
                valued = python and sp.PYTHON_VALUES.fullmatch(words[k])
                flags.update({} if valued else {words[k]: True})
                k += 2 if valued else 1
        module = words[k:k + 1] == ["-m"]
        script = "".join(words[k + module:k + module + 1])
        script = f"{script.replace('.', '/')}.py" if module else script
        key = sp._file_key(sp._in_folder(folder, sp._in_folder(part.folder, script)), up)
        written = any(act.key == key and act.kind != "remove" for act in up["site"].acts)
        if not script or "{" in key or os.path.isabs(key) or key.startswith("../") or not (written or (root / key).is_file()):
            continue
        rest = list(words[k + module + 1:])
        rest = rest[:rest.index("--")] if "--" in rest else rest
        options = [n for n, word in enumerate(rest) if re.match(r"-\D", word)]
        for n in options:
            name, equals, _value = rest[n].partition("=")
            flags[name] = None if equals else n + 1 == len(rest) or n + 1 in options
        verb = rest[0] if rest and re.fullmatch(r"[a-z][a-z-]*", rest[0]) and not (root / rest[0]).exists() else None
        variables = {m[1]: True for word in part.words[:at] if (m := sp.ASSIGN_RE.match(word))}
        found.append((key, Start(where, {**dict.fromkeys(sorted(exported), True), **variables}, flags, len(rest) - len(options), verb)))
    return found


def _scopes(spec, _config, _root, tasks, _last, errors, _notes):
    """The scope of a deliverable: the smallest of plan, sprint and session that holds its tasks."""
    import scaffold_plan as sp
    acts, up = (tasks[-1][2]["site"].acts, tasks[0][2]) if tasks else ([], None)

    def numbers(name):
        """The ids of the tasks that an entry of `tasks` stands for."""
        folder = re.fullmatch(r"writes:\s*(\S.*)", name.strip(), re.DOTALL)
        if not folder:
            return [name]
        key = sp._file_key(_plain(folder[1], {"plan": spec}), up) if up else None
        return [act.task for act in acts if sp._below(act.key, key) is not None] if key else []

    for at, item in sp._located(spec, "items", "plan"):
        if item.get("kind") != "deliverable" or not sp._is_texts(item.get("tasks")):
            continue
        forms = [PLACE_RE.fullmatch(name.strip()) for entry in item["tasks"] for name in numbers(entry)]
        places = {(int(form[2]), int(form[3])) for form in forms if form and form[4]}
        if places and all(form and form[4] for form in forms):
            sprints = {sprint for sprint, _session in places}
            scope = "S{:02d}-{:02d}".format(*min(places)) if len(places) == 1 else f"S{min(sprints):02d}" if len(sprints) == 1 else "plan"
            _settle(item, "item", "scope", scope, at, errors, lambda a, b: sp._item_scope({"scope": a}) == sp._item_scope({"scope": b}))


def _short_names(_spec, config, root, tasks, _last, errors, _notes):
    """The full path of each file name alone in `reads`, `home` or `wired_at`."""
    import scaffold_plan as sp
    by_name, by_id = {}, {sp._numbered_id(up, task): task for _where, up, task in _version_2_tasks(tasks)}

    def matches(name, writers, up, field="wired_at"):
        """The path of each file with this name, as its output spells it or from the project root. An author writes the `Outputs/` of another
        session with its session, so it does not count beside one of the own session. `home` holds an output of the own task, and `wired_at` can name another task."""
        found = {}
        for around, out in ((around, out) for around, task in writers for out in sp._rows(task, "outputs") if sp._is_text(out.get("path"))):
            for path in (_plain(out["path"], around), *sp._split_paths(out)):
                if os.path.basename(path.replace("\\", "/").rstrip("/")) == name:
                    key = sp._file_key(path, around)
                    found.setdefault(key, path if key == sp._file_key(path, up) else key)  # the `Outputs/` of another session
        if root and not by_name:
            for path in _files(config, root):
                by_name.setdefault(os.path.basename(path), []).append(path)
        for path in by_name.get(name, []):
            if (root / path).is_file():
                found.setdefault(sp._file_key(path, up), path)
        for key in list(found):  # an earlier task deletes or moves a file or a folder above it, and a later one may write it again
            acts = [act for act in up["before"].acts if sp._below(key, act.key) is not None]
            if acts and acts[-1].kind == "remove" and not any(sp._below(key, act.key) is not None for act in up["site"].acts[len(up["before"].acts):]):
                del found[key]
        own = {sp._file_key(_plain(path, up), up) for out in sp._rows(up["task"], "outputs") if sp._is_text(out.get("path")) for path in (out["path"], *sp._split_paths(out))}
        if field == "home" and own & set(found):
            return sorted(path for key, path in found.items() if key in own)
        here = posixpath.dirname(sp._file_key("Outputs/x", up))
        if field != "wired_at" and any(key in own or sp._below(key, here) is not None for key in found):
            found = {key: path for key, path in found.items() if sp._below(key, here) is not None or not re.search(r"(?:^|/)Session-\d+[^/]*/Outputs/", key)}
        return sorted(found.values())

    def full(where, key, text, change, up):
        """The text with the full path in place of the name in front. `change` is that of a caller, and None for a path alone."""
        typed, writers = _plain(text.strip(), up), [*earlier, (up, up["task"])]
        name, at = typed.rstrip(":,"), 0
        if change:
            task = (caller_of(typed) or (None,))[0]
            writers += [(up, by_id[task])] if task in by_id else []
            caller = caller_of(typed, lambda start: bool(matches(start, writers, up)))
            if not _wires_a_file(caller, change.get("kind") == "design"):
                return text
            name, at = caller.path, len(task or "")
        if not name or re.search(r"[/\\{*]", name):
            return text
        found = matches(name, writers, up, key)
        if len(found) == 1:
            return typed[:at] + typed[at:].replace(name, found[0], 1)
        if root and (found or not (root / name).exists()) and up["pending"]:
            told = f"which {len(found)} files hold: {', '.join(found)}" if found else "and no output of the task and no file of the repository has this name"
            errors.append(f"{where}: '{key}' names {name}, {told}. Type the full path, or `./` in front of a file at the root")
        return text

    earlier = []
    for where, up, task in _version_2_tasks(tasks):
        for at, step in sp._located(task, "steps", where):
            for spot, read in sp._located(step, "reads", at):
                if sp._is_text(read.get("path")):
                    read["path"] = full(spot, "path", read["path"], None, up)
        for at, criterion in sp._located(task, "criteria", where):
            for spot, check in sp._located(criterion, "checks", at):
                if sp._is_texts(check.get("reads")):
                    check["reads"] = [path if path.strip() == "none" else full(spot, "reads", path, None, up) for path in check["reads"]]
        for at, change in sp._located(task, "changes", where):
            if sp._is_texts(change.get("home")):
                change["home"] = [full(at, "home", path, None, up) for path in change["home"]]
            if sp._is_texts(change.get("wired_at")):
                change["wired_at"] = [full(at, "wired_at", text, change, up) for text in change["wired_at"]]
        earlier.append((up, task))


def _design_cases(spec, _config, root, tasks, _last, errors, _notes):
    """The cases of the design part that a change names. The author adds the test of each one."""
    import scaffold_plan as sp
    from plan_case_rules import case_key, design_cases, design_parts, parts_named
    changes = [(at, change) for where, _up, task in _version_2_tasks(tasks) for at, change in sp._located(task, "changes", where)
               if sp._is_text(change.get("design"))]
    parts = design_parts(spec, root) if root and changes else []
    named = [(at, change, found[0][1]) for at, change in changes if len(found := parts_named(change, parts, root)) == 1]
    for at, change, part in named:
        alone, added = sum(other is part for _at, _change, other in named) == 1, []
        typed = {case_key(case["given"]): (spot, case) for spot, case in sp._located(change, "cases", at) if sp._is_text(case.get("given"))}
        for case in design_cases(part):
            spot, own = typed.get(case_key(case["given"]), (None, None))
            if own is None:
                added += [case] if alone else []
                continue
            _settle(own, "case", "kind", case.get("kind"), spot, errors)
            # A result may hold the word because itself, so equal words are no typed reason.
            if not sp._is_text(own.get("result")) or case_key(own["result"]) != case_key(case["result"]):
                _settle(own, "case", "result", case["result"], spot, errors)
        if added and isinstance(change.get("cases", []), list):
            change["cases"] = [*change.get("cases", []), *added]


def _dependency_tasks(spec, _config, _root, tasks, _last, errors, _notes):
    """The tasks that need the state of another plan: each one that reads, runs or cites the artifact."""
    import scaffold_plan as sp
    for at, row in sp._located(spec, "dependencies", "plan"):
        if not sp._is_text(row.get("artifact")):
            continue
        found = [sp._numbered_id(up, task) for _where, up, task in _version_2_tasks(tasks) if _uses(task, _plain(row["artifact"], up), up)]
        if found or sp._has(row, "tasks"):
            _settle(row, "dependency", "tasks", found, at, errors,
                    lambda typed, ids: sp._is_texts(typed) and {name.strip() for name in typed} == set(ids))


def _uses(task, artifact, up):
    """A text of the task, or of a fact that it cites, names the artifact: by its path, or by its words when it holds no path."""
    import scaffold_plan as sp
    texts, seen = list(sp._spec_strings(task, skip=None)), set()
    for text in texts:  # the list grows by the texts of each cited fact
        for kind, name in CITATION_RE.findall(text):
            if kind == "fact" and name not in seen:
                seen.add(name)
                texts += sp._spec_strings(sp._cited(f"fact:{name}", up, task) or {}, skip=None)
    path = next((word for word in sp._words_of(artifact) if sp._is_path_word(word)), None)
    if not path:
        words = re.sub(r"[`\"']", " ", artifact).split()
        words = words[1:] if len(words) > 1 and words[0].lower() in ("the", "a", "an") else words
        pieces = r"\s+".join(map(re.escape, words))
        form = re.compile(rf"(?<![\w-]){pieces}(?![\w-])", re.IGNORECASE)
        return bool(words) and any(form.search(re.sub(r"[`\"']", " ", text)) for text in texts)
    key = sp._file_key(path, up)
    # A step that reads a folder reads each file below it. The whole project says nothing about one file.
    for read in (read for step in sp._rows(task, "steps") for read in sp._rows(step, "reads") if sp._is_text(read.get("path"))):
        folder = sp._file_key(_plain(read["path"], up), up)
        if folder != "." and sp._below(key, folder) is not None:
            return True
    named = (re.sub(r":\d.*$|[.:]+$", "", word) for text in texts for word in sp._words_of(_plain(text, up)))
    return any(sp._same_file(word, path, up) or sp._below(sp._file_key(word, up), key) is not None for word in named if sp._is_path_word(word))


def _glob_re(pattern):
    """A glob of a config entry. `*` stays in its folder, `**` does not, and a folder stands for all that it holds."""
    text = re.sub(r"\*\*/|\*\*|\*|\?|[^*?]+", lambda m: {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}.get(m[0]) or re.escape(m[0]),
                  posixpath.normpath(pattern.replace("\\", "/")))
    return re.compile(rf"{text}(?:/.*)?", re.DOTALL)


def _commands_of(text, powershell=False):
    """The words of each command of a text, without the wrappers in front."""
    import scaffold_plan as sp
    return [list(map(str, part.bare)) for part in sp._scan(text, powershell).parts if part.bare]


def _starts_command(text, command, powershell):
    """A text runs a whole command, with the same words and no other one."""
    words, wanted = _commands_of(text, powershell), _commands_of(command)
    return bool(wanted) and any(words[k:k + len(wanted)] == wanted for k in range(len(words)))


def _generated_files(_spec, config, root, tasks, last, errors, _notes):
    """The files that a command of the config writes from an output of the task, that command, and its check."""
    import scaffold_plan as sp
    repos = (config or {}).get("repos")
    entries = [(k, repo, entry) for k, repo in enumerate(repos if isinstance(repos, list) else []) if isinstance(repo, dict) and sp._is_text(repo.get("path"))
               for entry in sp._rows(repo, "generated") if sp._is_texts(entry.get("from")) and sp._is_texts(entry.get("writes")) and sp._is_text(entry.get("command"))]
    rows, before = _version_2_tasks(tasks), {}
    for where, up, task in rows if entries and root else ():
        waiting = list(entries)
        while waiting:  # a generated file can be the source of another one
            found = next((row for row in waiting if _makes_generated(row, up, task)), None)
            if not found:
                break
            waiting.remove(found)
            _add_generated(found, where, up, task, root, before, last, errors)
        for out in sp._rows(task, "outputs"):
            if sp._is_text(out.get("path")):
                before.setdefault(sp._file_key(_plain(out["path"], up), up), out)
    written = [(sp._file_key(_plain(out["path"], up), up), out) for _where, up, task in rows for out in sp._rows(task, "outputs") if sp._is_text(out.get("path"))]
    for key, out in written:
        name = next((part["name"] for part in sp._rows(out, "holds") if sp._is_text(part.get("name"))), None)
        if name and sp._has(out, "made_by") and not sp._has(out, "section") and any(other == key and row is not out for other, row in written):
            out["section"] = name  # the command writes the file from its first part on


def _from_repo(path, up, number):
    """A path as the globs of one `repos` entry spell it, or None for a file of another repository."""
    import scaffold_plan as sp
    found = sp._repo_of(path, up)
    if not found or found[0] != number:
        return None
    base = up["site"].root / os.path.expanduser(found[1]["path"])
    return posixpath.normpath(os.path.relpath(up["site"].root / os.path.expanduser(path), base).replace(os.sep, "/"))


def _makes_generated(row, up, task):
    """The task changes a source of a `generated` entry, or a step runs its command."""
    import scaffold_plan as sp
    number, _repo, entry = row
    sources, writes = ([_glob_re(pattern) for pattern in entry[key]] for key in ("from", "writes"))
    for out in sp._rows(task, "outputs"):
        if not sp._is_text(out.get("path")) or (sp._has(out, "made_by") and str(out["made_by"]).split() == entry["command"].split()):
            continue
        paths = [_plain(path, up) for path in (out["path"], out.get("moved_from"), *sp._split_paths(out)) if sp._is_text(path)]
        if out["path"].endswith("/"):  # a file with each ending that the task writes into the folder
            paths = [f"{paths[0]}x{'' if ending == 'none' else ending}" for ending in sp._spec_strings(out.get("endings"))]
        names = [name for path in paths if (name := _from_repo(sp._file_key(path, up), up, number))]
        if any(source.fullmatch(name) for name in names for source in sources) and not any(form.fullmatch(name) for name in names for form in writes):
            return True
    return _generating_step(entry, up, task) is not None


def _generating_step(entry, up, task):
    """The number of the last step that runs the command of an entry, or None."""
    import scaffold_plan as sp
    return next((k for k, step in reversed(list(enumerate(sp._rows(task, "steps"), 1))) for run in sp._rows(step, "runs") if sp._is_text(run.get("command"))
                 and _starts_command(_plain(run["command"], up), entry["command"], sp._is_powershell(run, task))), None)


def _add_generated(row, where, up, task, root, before, last, errors):
    """Add to a task what a `generated` entry says and the author did not type."""
    import scaffold_plan as sp
    _number, repo, entry = row
    command, folder = entry["command"], posixpath.normpath(repo["path"].replace("\\", "/"))
    base, held, added = root / os.path.expanduser(folder), [], []
    for out in sp._rows(task, "outputs"):
        if sp._is_text(out.get("path")):
            held.append((sp._file_key(_plain(out["path"], up), up), out))
    for name in entry["writes"]:
        if re.search(r"[*?]", name) or (base / name).is_dir():
            form = _glob_re(name)
            files = sorted(path for path in _files({}, base) if form.fullmatch(path))
        else:
            files = [posixpath.normpath(name.replace("\\", "/"))]
        for path in files:
            key = sp._file_key(posixpath.join(folder, path), up)
            typed = next((out for other, out in held if sp._below(key, other) is not None), None)
            first = _first_part(root / key) or next(({k: v for k, v in part.items() if k in ("name", "kind")} for part in sp._rows(before.get(key, {}), "holds")), None)
            if typed:
                if not typed["path"].endswith("/") and not sp._has(typed, "made_by") and typed.get("action") in ("create", "edit") and (
                        len(held) == 1 or typed not in [out for change in sp._rows(task, "changes") for out in sp._home_outputs(change, task, up)]):
                    typed["made_by"] = command
            elif first:
                added.append((key, first))
            elif up["pending"]:  # behind the start of the task the disk is not the one that it received
                errors.append(f"{where}: `{command}` of the config writes {key}, which does not exist yet, so the build cannot say what it holds. "
                              "Add the file to `outputs`, with its `holds` and its `adds_bytes`")
    if not isinstance(task.setdefault("steps", []), list) or not isinstance(task.setdefault("outputs", []), list) or not isinstance(task.setdefault("criteria", []), list):
        return  # the lint reports the wrong type
    outputs = [out for out in sp._rows(task, "outputs") if sp._is_text(out.get("path"))]
    for change in sp._rows(task, "changes") if added and len(outputs) == 1 else ():
        if not sp._has(change, "home"):
            change["home"] = [outputs[0]["path"]]  # the only output, before the task gets a second one
    number = _generating_step(entry, up, task)
    if number is None and (added or held):
        elsewhere = {} if folder == "." and not sp._is_text(task.get("folder")) else {"folder": folder}
        shell = {"shell": "bash"} if sp._is_text(task.get("shell")) and sp._is_powershell({}, task) else {}
        task["steps"].append({"text": f"Run the command that writes {', '.join(key for key, _first in added) or 'the generated files'} again.",
                              "runs": [{"command": command, **elsewhere, **shell}],
                              "if_fails": "Keep the sources, restore the generated files, and report what the command printed"})
        number = len(task["steps"])
    for key, _first in added:
        step = sp._rows(task, "steps")[number - 1]
        step["reads"] = [*(step.get("reads") or []), {"path": key, "use": "run", "for": "The file that the command writes again"}]
    check = entry.get("check")
    checked = any(_starts_command(_plain(row["command"], up), check, sp._is_powershell(row, task)) for criterion in sp._rows(task, "criteria")
                  for row in sp._rows(criterion, "checks") if sp._is_text(row.get("command"))) if sp._is_text(check) else True
    criterion = None
    if not checked or added:
        criterion = _open_criteria(task, up, last)
    if not checked:
        criterion = next(f"C{n}" for n in range(1, 999) if f"C{n}" not in {str(c.get("id")) for c in sp._rows(task, "criteria")})
        paths = [key for key, _first in added] or [out["path"] for key, out in held if any(sp._below(key, sp._file_key(posixpath.join(folder, name), up)) is not None
                                                                                          for name in entry["writes"])]
        elsewhere = {} if folder == "." and not sp._is_text(task.get("folder")) else {"folder": folder}
        task["criteria"].append({"id": criterion, "text": "The generated files agree with their sources.", "checks": [
            {"command": check, **elsewhere, "expect": ["exit 0"], "fails_on": f"a copy with a changed source and without a new run of `{command}`",
             "fails_with": "an exit code other than 0", **({"proves": paths} if paths else {})}]})
    for key, first in added:
        out = {"path": key, "action": "edit", "made_by": command, "adds_bytes": 0,
               "holds": [{**first, "from": f"step {number}: {command}", **({"criterion": criterion} if criterion else {})}]}
        task["outputs"].append(out)
        _record(out, key, up, task)


def _first_part(path):
    """The first heading of a text file, or else its first line with a word, as a part of an output. A file without a line of text has its name as its part."""
    from scaffold_plan import fenced_lines, path_kind
    if not path.is_file():
        return None
    data = b"" if path_kind(path.name) == "media" else path.read_bytes()
    lines = [] if b"\0" in data else data.decode("utf-8-sig", errors="replace").splitlines()
    fenced = fenced_lines(lines)
    heading = next((line.strip() for k, line in enumerate(lines) if k not in fenced and re.match(r"#{1,6}\s+\S", line)), None) if path_kind(path.name) == "text" else None
    line = heading or next((line.strip() for line in lines if re.search(r"\w", line)), None)
    return {"name": line} if line and line.startswith("#") else {"name": line or path.name, "kind": "item"}


def _open_criteria(task, up, last):
    """The id of the only criterion, written into each part and change that means it, before the task gets a second one."""
    import scaffold_plan as sp
    criteria = sp._rows(task, "criteria")
    if len(criteria) != 1:
        return sp._criterion_id(criteria[-1], task) if criteria else None
    if not sp._has(criteria[0], "id"):
        former = [row for row in sp._rows(_last_task(last, up), "criteria") if sp._is_text(row.get("text"))]
        criteria[0]["id"] = next((row["id"] for row in former if row["text"].split() == str(criteria[0].get("text")).split() and sp._is_text(row.get("id"))), "C1")
    for row in (*sp._rows(task, "changes"), *(part for out in sp._rows(task, "outputs") for part in sp._rows(out, "holds"))):
        if not sp._has(row, "criterion"):
            row["criterion"] = criteria[0]["id"]
    return criteria[0]["id"]


def _record(out, key, up, task):
    """Tell the walk that the task writes one more file."""
    import scaffold_plan as sp
    name = sp._numbered_id(up, task)
    up["site"].acts.append(sp.Act("write", key, name, out, None, any(act.done for act in up["site"].acts if act.task == name)))


def _last_task(last, up):
    """The task in the last fields copy of its session: the one with the same name, else the one with the same number, else an empty one."""
    from scaffold_plan import _rows
    for old in last:
        parts = [old.get(key) if isinstance(old.get(key), dict) else {} for key in ("sprint", "session")]
        if [part.get("number") for part in parts] == [up["sprint"].get("number"), up["session"].get("number")]:
            rows = _rows(parts[1], "tasks")
            return next((row for key in ("name", "number") for row in rows if row.get(key) == up["task"].get(key)), {})
    return {}


def _numbers(spec, _config, _root, tasks, last, _errors, _notes):
    """The number of each step, and the id of each criterion, check and claim that has none.

    A step has the number of its place. Another entry keeps the id that its text or command had in the last fields copy. Else it
    takes the id of its place, or the lowest free one. An entry whose place a field names stays without an id, so that the lint
    asks for it: the field means that entry, and only its author can say so.
    """
    import scaffold_plan as sp
    shared = {row["id"] for _where, kind, row, _up in _objects(spec, "plan", "plan") if kind in ("fact", "item", "gate") and sp._is_text(row.get("id"))}

    def signs(row, *keys):
        """What an entry can be known by, the best sign first."""
        found = [(key, " ".join(row[key].split())) for key in keys if sp._is_text(row.get(key))]
        return found or [("expect", json.dumps(row.get("expect")))] if "method" in keys else found

    def give(rows, old, prefix, keys, held, cited):
        """Give an id to each row without one. `held` has the ids that nobody else may take."""
        held |= {row["id"] for row in rows if sp._is_text(row.get("id"))}
        open_rows = [(k, row) for k, row in enumerate(rows, 1) if not sp._has(row, "id") and f"{prefix}{k}" not in cited]
        former = [(signs(row, *keys) + ([("expect", json.dumps(row.get("expect")))] if "method" in keys else []), row["id"]) for row in old
                  if sp._is_text(row.get("id")) and re.fullmatch(rf"{re.escape(prefix)}\d+", row["id"])]
        for rank in range(len(keys)):
            for _k, row in open_rows:
                sign = signs(row, *keys)[rank:rank + 1]
                name = next((name for known, name in former if sign and sign[0] in known and name not in held | cited), None)
                if name and not sp._has(row, "id"):
                    row["id"] = name
                    held.add(name)
        for k, row in open_rows:
            if not sp._has(row, "id"):
                row["id"] = next(name for n in (k, *range(1, len(rows) + len(held) + len(cited) + 2)) if (name := f"{prefix}{n}") not in held | cited)
                held.add(row["id"])

    for _where, up, task in _version_2_tasks(tasks):
        old, criteria = _last_task(last, up), sp._rows(task, "criteria")
        for k, step in enumerate(sp._rows(task, "steps"), 1):
            if not sp._has(step, "number"):
                step["number"] = k
        typed = {row["id"] for c in criteria for row in (c, *sp._rows(c, "checks")) if sp._is_text(row.get("id"))}
        cited = sp._criterion_refs(task) - typed
        give(criteria, sp._rows(old, "criteria"), "C", ("text",), set(), cited)
        former = [check for c in sp._rows(old, "criteria") for check in sp._rows(c, "checks")]
        for criterion in criteria:
            give(sp._rows(criterion, "checks"), former, f"{sp._criterion_id(criterion, task)}.", ("command", "method"), set(typed), cited)
        claims = sp._rows(task, "claims")
        named = {name for text in sp._spec_strings(task, skip=None) for kind, name in CITATION_RE.findall(text) if kind == "claim"}
        give(claims, sp._rows(old, "claims"), "K", ("statement", "command"), set(shared), named - {row.get("id") for row in claims if sp._is_text(row.get("id"))})


def _references(_spec, _config, _root, tasks, _last, errors, _notes):
    """Each reference with exactly one possible target: `home`, `step`, `criterion` and `freed_in`."""
    import scaffold_plan as sp
    for where, up, task in _version_2_tasks(tasks):
        outputs, steps, criteria = ([row for row in sp._rows(task, key)] for key in ("outputs", "steps", "criteria"))
        only = sp._criterion_id(criteria[0], task) if len(criteria) == 1 else None

        def same(one, other, up=up):
            return sp._is_text(one) and sp._is_text(other) and sp._same_file(_plain(one, up), _plain(other, up), up)

        for at, change in sp._located(task, "changes", where):
            path = outputs[0].get("path") if len(outputs) == 1 else None
            names = [path, outputs[0].get("moved_from"), *sp._split_paths(outputs[0])] if sp._is_text(path) else []
            _settle(change, "change", "home", [path] if names else None, at, errors,
                    lambda typed, _one, names=names: isinstance(typed, list) and all(any(same(t, n) for n in names) for t in typed))
            homes = [out["path"] for out in sp._home_outputs(change, task, up)]
            readers = [k for k, step in enumerate(steps, 1) if homes and all(any(same(read.get("path"), h) for read in sp._rows(step, "reads")) for h in homes)]
            _settle(change, "change", "step", readers[0] if len(readers) == 1 else None, at, errors)
            _settle(change, "change", "criterion", only, at, errors)
        for at, out in sp._located(task, "outputs", where):
            for spot, part in sp._located(out, "holds", at):
                _settle(part, "part", "criterion", only, spot, errors)
        for at, take in sp._located(task, "takes", where):
            if take.get("kind") == "scratch" and sp._is_text(take.get("name")):
                freed = [k for k, step in enumerate(steps, 1) if any(sp._removes(run, take["name"], up) for run in sp._rows(step, "runs"))]
                _settle(take, "take", "freed_in", freed[0] if len(freed) == 1 else None, at, errors,
                        lambda typed, step: (form := STEP_RE.match(str(typed))) is not None and int(form[1]) == step)


KEPT = ("copy", "move", "split", "merge", "shorten", "remove")
DROPPED_RE = re.compile(r"(.*?\S)\s+dropped(?:\s+because(?:\s+([^\s{<].*)|\b.*))?", re.DOTALL)


def _kept_members(_spec, _config, root, tasks, last, errors, _notes):
    """Each heading, rule label and section number outside `old` in `keeps` of a change that moves or cuts text."""
    import scaffold_plan as sp
    from plan_change_rules import _norm
    earlier = []

    def bare(member):
        """A member without the place behind its last arrow."""
        form = re.fullmatch(r"(.*\S)\s*(?:->|\u2192)\s*(\S+)", member, re.DOTALL)
        return form[1] if form and (form[2] == "stays" or sp._is_path_word(form[2])) else member

    def spelled(entry, up, known=frozenset()):
        """The spellings of the member that an entry means. A heading can hold an arrow, so the longest text that is a member counts."""
        text = _plain(entry, up)
        fronts = [text, *(text[:arrow.start()] for arrow in reversed(list(re.finditer(r"\s*(?:->|\u2192)", text))))]
        # A number in front of a heading typed without its marks reads as that of a list.
        forms = [{_norm(name), _norm(f"# {name.lstrip('# ')}")} for name in fronts]
        return next((form for form in forms if form & known), forms[-1])

    for where, up, task in _version_2_tasks(tasks) if root else ():
        changes = [(at, change) for at, change in sp._located(task, "changes", where) if sp._is_text(change.get("old"))]
        for at, change in changes:
            if change.get("kind") not in KEPT or not (sp._is_texts(change.get("keeps")) or not sp._has(change, "keeps")):
                continue
            typed, dropped, because = [], set(), change.get("because") if isinstance(change.get("because"), dict) else {}
            source = None if any(re.match(r"none\s*,\s*\S", entry) for entry in change.get("keeps") or []) else _old_text(change, task, up, last)
            path, members = source if source else (None, [])
            known = {_norm(name) for member in members for name in (bare(member), f"# {bare(member).lstrip('# ')}")}
            for entry in change.get("keeps") or []:
                form = DROPPED_RE.fullmatch(entry.strip())
                # A heading can hold the word itself. Without the state before the task, nobody can say whether a bare one does.
                if not form or spelled(entry, up, known) & known or not (form[2] or up["pending"]):
                    typed.append(entry)
                elif form[2]:
                    because = {**because, f"keeps {form[1]}": form[2]}
                else:
                    dropped.add(_norm(form[1]))
                    errors.append(f"{at}: 'keeps' drops {form[1]} without a reason. Write `{form[1]} dropped because <reason>`")
            dropped |= {_norm(key[6:]) for key in because if key.startswith("keeps ")}
            others = [_plain(other["old"], other_up) for other_up, other in [*earlier, *((up, row) for _at, row in changes if row is not change)]
                      if _touch_one_file(other, other_up, path, up)]
            listed = set().union(dropped, *(spelled(entry, up, known) for entry in typed))
            for member in members:
                name = _norm(bare(member))
                if name not in listed and not any(name and name in {_norm(line) for line in old.splitlines()} for old in others):
                    typed.append(member)
                    listed.add(name)
            if because:
                change["because"] = because
            if typed:
                change["keeps"] = typed
                if path and not sp._has(change, "keeps_from"):
                    change["keeps_from"] = path if " at " in path else f"{path} headings at base"
            elif "keeps" in change:
                del change["keeps"]
        earlier += [(up, change) for _at, change in changes] if up["pending"] else []


def _touch_one_file(change, own, path, up):
    """A change of a task is made in a file that another one names."""
    import scaffold_plan as sp
    names = [name for out in sp._home_outputs(change, own["task"], own) for name in (out["path"], out.get("moved_from")) if sp._is_text(name)]
    return bool(path) and any(sp._file_key(_plain(name, own), own) == sp._file_key(path.split(" ")[0], up) for name in names)


def _old_text(change, task, up, last):
    """(the path of the file from which a change takes text, the members outside `old`), or None when nobody can say.

    A task that has started takes both from the last fields copy. `old` holds a text letter for letter, or it names a file or a heading.
    A removed section goes with all below its heading. A named section that moves keeps what it holds, so the headings below it count too.
    """
    import scaffold_plan as sp
    from plan_change_rules import _lines_at, _lines_before, _norm, _source
    if not up["pending"]:
        same = [row for row in sp._rows(_last_task(last, up), "changes") if (row.get("kind"), row.get("old")) == (change["kind"], change["old"])]
        return (same[0].get("keeps_from"), same[0]["keeps"]) if len(same) == 1 and sp._is_texts(same[0].get("keeps")) and same[0]["keeps"] else None
    old = _plain(change["old"], up).strip()
    typed = _plain(change["keeps_from"], up).split() if sp._is_text(change.get("keeps_from")) else []
    homes = [_plain(name, up) for out in sp._home_outputs(change, task, up) if (name := out.get("moved_from") if out.get("action") == "move" else out["path"])
             and out.get("action") != "create" and sp._is_text(name)]
    words = [word.strip("`\"'") for word in old.split()[:1]]
    named = [word for word in words if sp._is_path_word(word) and not word.startswith("#")
             and (change["kind"] == "copy" or any(sp._same_file(word, home, up) for home in homes))]
    path = (named or typed[:1] or (homes if len(homes) == 1 else [None]))[0]
    if not path or "{" in path or not Path(path).suffix.lower() in (".md", ".markdown", ".mdx", ".txt"):
        return None
    root = up["site"].root
    path = path if (root / sp._file_key(path, up)).exists() else next((home for home in homes if sp._same_file(path, home, up)), path)
    commit = _git(repository_of(root / sp._file_key(path, up)) or root, "log", "-1", "-z", "--format=%H")
    lines = _lines_at(path, commit[0].strip(), up) if commit else None
    if lines is None:
        return None
    rest = old.split(None, 1)[1].strip() if named and len(old.split()) > 1 else "" if named else old
    whole = named and not rest
    if whole and change["kind"] == "remove":
        return None
    part = _source(change, up) if typed else None
    limit = {_norm(line) for line in part[1]} if isinstance(part, tuple) else None
    today = _lines_before({"path": path}, up)
    today = None if today is None else _norm(" ".join(re.sub(r"^\s*#{1,6}\s+", "", line) for line in today))
    inside, below, left = _span(lines, rest, change["kind"]) if rest else (set(), set(), lines)
    stays = (change["kind"] in ("move", "split", "merge") and not whole and len(sp._own_files({"outputs": sp._home_outputs(change, task, up)})) > 1
             and any(out.get("action") == "edit" and sp._same_file(path, _plain(out["path"], up), up) for out in sp._home_outputs(change, task, up)))
    found, shown = [], ""
    for k, member in _tokens(lines, left):
        if k in inside or (change["kind"] == "copy" and rest and k not in below) or (limit is not None and _norm(lines[k]) not in limit):
            continue
        # A number that a listed heading or label holds needs no entry of its own.
        if (today is not None and _norm(member) not in today) or (member.startswith("§") and re.search(rf"{re.escape(member)}(?![\w.])", shown)):
            continue
        found.append(f"{member} -> stays" if stays and k not in below else member)
        shown += f"{member}\n"
    return path, list(dict.fromkeys(found))


def _tokens(lines, left):
    """(line, member as the file spells it) for each heading, rule label and section number of a text. `left` holds the lines without `old`."""
    from conservation_check import LABEL_RE, SECTION_TOKEN_RE, extract_tokens
    held = extract_tokens("\n".join(lines))
    found = [(k - 1, 0, lines[k - 1].split("<!--")[0].strip()) for _text, k in held["heading"]]
    for _key, k in held["label"]:
        label = LABEL_RE.match(lines[k - 1])
        found.append((k - 1, 1, lines[k - 1][label.start(1) if label[1] else label.start(2):].strip()))
    # A number counts at each place, because one of them may stand inside the text that goes.
    found += [(k, 2, m[0]) for k, line in enumerate(left) for m in SECTION_TOKEN_RE.finditer(line)]
    return [(k, member) for k, _rank, member in sorted(found, key=lambda row: row[1])]


def _span(lines, old, kind):
    """(the lines that `old` holds, the lines below a heading that it names, the lines without the text of `old`)."""
    from plan_change_rules import HEADING_RE, _headings, _norm
    from scaffold_plan import fenced_lines
    if not lines:
        return set(), set(), []
    text, titles = "\n".join(lines), _headings(lines, fenced_lines(lines))
    pieces = r"\s+".join(map(re.escape, old.split()))
    left = re.sub(rf"(?<!\S){pieces}(?!\S)", lambda m: "\n" * m[0].count("\n"), text).split("\n")
    inside, below = {k for k, line in enumerate(left) if _norm(lines[k]) and not re.search(r"\w", line)}, set()
    form = HEADING_RE.fullmatch(old)
    wanted = _norm(f"# {form[2] if form else old}")
    hits = [(k, level) for k, level, words in titles if _norm(f"# {words}") == wanted and (not form or level == len(form[1]))]
    for start, level in hits[:1]:
        end = next((k for k, other, _words in titles if k > start and other <= level), len(lines))
        inside.add(start)
        below = set(range(start + 1, end))
        inside |= below if kind == "remove" else set()
    return inside, below, left


def _check_kinds(_spec, _config, _root, tasks, _last, errors, _notes):
    """The kind of each check, and the command, the tool and the exempted findings of one that has the result of a claim."""
    import scaffold_plan as sp
    for where, up, task in _version_2_tasks(tasks):
        for at, criterion in sp._located(task, "criteria", where):
            for spot, check in sp._located(criterion, "checks", at):
                if sp._is_text(check.get("fails_on")):
                    check["kind"] = "work" if check["fails_on"] == "today" else "invariant"
                _from_claim(check, spot, up, errors)


def _from_claim(check, where, up, errors):
    """Fill a check from the first claim with a command that its `expect` cites. A list `same as` that claim exempts its findings too."""
    import scaffold_plan as sp
    cited = [(text, name) for text in sp._spec_strings(check.get("expect")) for kind, name in CITATION_RE.findall(text) if kind == "claim"]
    claims = [(text, name, sp._cited(f"claim:{name}", up, up["task"]) or {}) for text, name in cited]
    text, name, claim = next((row for row in claims if sp._is_text(row[2].get("command"))), (None, None, None))
    if not claim or sp._has(check, "method"):
        return
    if not sp._has(check, "command"):
        check["command"] = claim["command"]
        _settle(check, "check", "tool", claim.get("tool"), where, errors)
    if text.strip().startswith("same as") and check["command"].split() == claim["command"].split():
        _settle(check, "check", "exempt", f"{{claim:{name}}}", where, errors)


# The steps of `derive`, in their order, because a later one reads what an earlier one wrote. Each rule takes the spec, the
# config, the project root, the walk over the tasks, the last fields copies, and the lists of errors and notes. A name with
# None is the place of a step that has no rule yet.
DERIVE = (
    ("repeated text", _repeated_text),
    ("copied statements", copied_statements),
    ("deliverable scope", _scopes),
    ("resolved items", resolved_items),
    ("short names", _short_names),
    ("design cases", _design_cases),
    ("dependency tasks", _dependency_tasks),
    ("split documents", split_documents),
    ("generated files", _generated_files),
    ("numbers", _numbers),
    ("references", _references),
    ("kept members", _kept_members),
    ("check kinds", _check_kinds),
    ("shared things", _shared_things),
    ("drift words", drift_words),
    ("git bases", git_bases),
    ("claim values", None),
    ("expected numbers", None),
    ("producers", producers),
    ("samples", samples),
    ("growth", growth),
    ("session modes", session_modes),
    ("own ids", own_ids),
)
