"""The steps that accept each finished task, and the execution strategy of a session.

`scaffold_render.py` puts the handlers of `ORCH_ACCEPTANCE` into the list of the Orchestration.

* `o_acceptance` writes one group of steps for each task: into the pair `acceptance` of a DELEGATED session, and into the pair
  `direct_acceptance` of a DIRECT one. It declines on the pair of the other mode, and in a session of version 1.
* A source of steps is `fn(env, up)` and returns the texts of its steps for the task in `up`, which is what `up_of` of `render_checks.py`
  returns. `ACCEPTANCE_SOURCES` holds the sources in their order, and another script appends its own one.
  `verdict_steps` computes each verdict again, with the folder and the shell of a command, `control_steps` compares the known answers, and `output_steps` compares each output with its fields.
* `acceptance_group(title, steps, when)` makes the lines of one group. A step has one line, and a fence below it keeps its lines.
* `rule_checks(env)` gives a `RuleCheck` for each rule of the plan with a command and a writer in the session. A task writes in the scope of a rule when `tasks`
  names it, when it writes below a folder or a glob of `writes: <folder>`, or, without such a folder, when the command can read what it writes. A
  command that names no file counts for each task that writes. `o_acceptance` prints the check behind each layer with such a task.
* `o_commits` writes the pair `commits`: the rule checks and the sweeps of the repositories as the last commands before the commit, and the paths of the session.
* `o_exit` writes the pair `exit_criteria` in the last session of a sprint: what `closing_rows` of `render_criteria.py` gives, and in the last session of
  the plan each item whose statement departs from its source. It returns None in every other session.
* `session_commands(env)` gives (kind, name, the names around a task, the command) for each command that `o_commits` and `o_exit` print.
* `o_strategy` writes the mode, its reason, the triggers that hold and the agent of each task.

The Orchestration is the only file with the answer of a control, because no runner reads it.
"""

import os
import re
import shlex
import sys
import textwrap
from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from render_checks import (
    _command,
    _expected,
    _placed,
    _scripts_of,
    _written_in,
    rooted,
    up_of,
)
from render_rows import (
    H,
    consume,
    item_part,
    item_statement,
    output_growth,
    plan_text,
    printed_ids,
    read_pair,
    sub_line,
    task_id,
    typed_objects,
)
from render_rules import _by_repository, _gone, from_home
from render_steps import _indented, shown_command
from render_tables import _id_order, _joined, _told, code


def _kept(env, key, make):
    """A value that each document of one render shares, because a document renders several times."""
    kept = vars(env.rec).setdefault("kept", {})
    if key not in kept:
        kept[key] = make()
    return kept[key]


def _teller(env, up):
    """`_told` for the texts of one task."""
    name = task_id(env.spec, env.sprint, env.session, up["task"])
    return lambda key, text, commands="": _told(text, up["plan"], f"{name}: `{key}`", env.project_root, up["task"], commands)


# ---------------------------------------------------------------- a verdict and its controls

def _holders(verdict, up):
    """The outputs that hold a verdict or a column of its evidence, as code spans."""
    from plan_fields import _plain
    from scaffold_plan import _is_text, _rows, _spec_strings
    wanted = {text.strip() for text in (verdict.get("name"), *_spec_strings(verdict.get("evidence"))) if _is_text(text)}
    return [code(_plain(out["path"], up).strip()) for out in _rows(up["task"], "outputs") if _is_text(out.get("path"))
            and any(str(part.get("name")).strip() in wanted for part in _rows(out, "holds"))]


def verdict_steps(env, up):
    """One step for each verdict: its evidence, its rule and what follows each word."""
    from plan_references import _word
    from plan_resolve_rules import _is_command
    from scaffold_plan import _is_text, _rows, _spec_strings, _word_list
    own_place = {key: up["task"][key] for key in ("folder", "shell") if _is_text(up["task"].get(key))}
    placed = "".join(f", in the {key} {code(value)}" for key, value in _placed(own_place, task_id(env.spec, env.sprint, env.session, up["task"]), env))
    tell, steps = _teller(env, up), []
    for verdict in _rows(up["task"], "verdicts"):
        if not _is_text(verdict.get("name")):
            continue
        columns = [code(tell("evidence", text)) for text in _spec_strings(verdict.get("evidence")) if text.strip()]
        shown = f"the column{'s' if len(columns) > 1 else ''} {_joined(columns)}" if columns else "the evidence"
        rule = verdict.get("recompute")
        is_command = _is_text(rule) and _is_command(rule, up)
        rule = rooted(rule.strip().strip("`"), own_place, env) if is_command else rule
        block = ""
        if is_command and "\n" in rule.strip():
            place = f"{task_id(env.spec, env.sprint, env.session, up['task'])}: `recompute`"
            by, _line, block = shown_command(plan_text(rule, up["plan"], place, env.project_root, True, up["task"]).strip(), ", by ").partition("\n")
        else:
            rule = tell("recompute", rule, "all" if is_command else "spans")
            by = f", by this command: {code(rule)}" if is_command else f", by this rule: {rule.removesuffix('.')}" if rule else ""
        by += placed if is_command else ""
        branches = []
        for word, _exit, then in map(_word, _rows(_word_list(verdict, up), "outcomes")):
            branches.append(f"{tell('outcomes', word)}: {tell('outcomes', then)}")
        follow = f" Then follow the branch of its word. {'; '.join(branches).removesuffix('.')}." if branches else ""
        steps.append(f"Recompute the verdict {code(tell('name', verdict['name']))} from {shown} of {_joined(_holders(verdict, up) or ['its output'])}{by}. When the "
                     f"recompute contradicts the verdict of the task, log both in Recovery and act on the recomputed one. A contradicted verdict is never PASS.{follow}{block and chr(10) + block}")
    return steps


def control_steps(env, up):
    """One step for each item with a known answer. A DIRECT session has none, because it would read the answers."""
    from scaffold_plan import _is_text, _rows
    if env.session["mode"] != "DELEGATED":
        return []
    tell, steps = _teller(env, up), []
    for verdict in _rows(up["task"], "verdicts"):
        for control in _rows(verdict, "controls"):
            if _is_text(control.get("item")) and _is_text(control.get("answer")):
                steps.append(f"Control of the verdict {code(tell('name', verdict.get('name')))}: read the table in {_joined(_holders(verdict, up) or ['the output'])} on the disk "
                             f"before the next task starts. The row of {code(tell('controls', control['item']))} must read {code(tell('controls', control['answer']))}. With "
                             "another word the rest of the table is unproven, so do not accept the task. Never write this answer into a message to a runner.")
    return steps


# ---------------------------------------------------------------- an output

def _names_output(text, task, up):
    """The outputs of a task that the words of a text name: the file itself, a part of its split, or a file in its folder."""
    from plan_fields import _plain
    from scaffold_plan import (
        _below,
        _file_key,
        _is_text,
        _rows,
        _same_file,
        _split_paths,
    )
    words = [word for word in re.split(r"[\s,;`\"']+", text) if word]
    return [out for out in _rows(task, "outputs") if _is_text(out.get("path")) and any(
        _same_file(word, path, up) or _below(_file_key(word, up), _file_key(path, up)) is not None
        for path in (_plain(name, up) for name in (out["path"], out.get("moved_from"), *_split_paths(out)) if _is_text(name)) for word in words)]


def _taken(change, out, homes, up):
    """The members that a `move`, a `split`, a `merge` or a `copy` leaves in one of its files: those that `keeps` sends there, and the one that `old` names."""
    from plan_change_rules import RELOCATES, _goals
    from plan_definitions import symbol_in
    from plan_fields import _plain
    from scaffold_plan import _file_key, _is_text, _is_texts, _split_paths
    old, new, source = (_plain(change[key], up) if _is_text(change.get(key)) else "" for key in ("old", "new", "keeps_from"))
    task, found = up["task"], []
    # `old` and `keeps_from` name the files that give the text, and `new` names the one that takes it.
    givers, takers = ([home for home in homes if any(home is one for one in _names_output(text, task, up))] for text in (f"{old} {source}", new))
    goals = takers or [home for home in homes if not any(home is giver for giver in givers)] or homes
    if len(goals) == 1 and goals[0] is out:
        if new and not takers:
            found.append(new)
        elif change["kind"] in ("move", "copy") and (name := symbol_in(" ".join(word for word in old.split() if "/" not in word and not _names_output(word, task, up)))):
            found.append(name)
    if change["kind"] in RELOCATES and _is_texts(change.get("keeps")):
        own = {_file_key(_plain(path, up), up) for path in (out["path"], *_split_paths(out))}
        for member, places in _goals("", change, task, set(), [], up)[1].values():
            if own & set(places) or ("stays" in places and len(givers) == 1 and givers[0] is out):
                found.append(member.strip("`"))
    return found


def _new_names(change, out, up):
    """What a code file must hold after a change, each entry on one line: a new text of several lines stands with the names that it defines, or with its first line."""
    from plan_definitions import names_of
    from plan_fields import _plain
    from scaffold_plan import _home_outputs, _is_text
    homes = _home_outputs(change, up["task"], up)
    if change.get("kind") == "design" or not any(home is out for home in homes):
        return []
    if change.get("kind") in ("move", "split", "merge", "copy"):
        texts = _taken(change, out, homes, up)
    else:
        texts = [_plain(change["new"], up)] if _is_text(change.get("new")) else []
        if change.get("kind") == "rename" and _names_output("".join(texts), up["task"], up):
            texts = []  # the file has a new name
    found = []
    for text in texts:
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        found += [text] if len(lines) < 2 else list(names_of(textwrap.dedent(text.strip("\n")), _plain(out["path"], up)).tops) or lines[:1]
    return found


def _size(env, up, out, tell):
    """What the size of a file must be, or "" when no field says it."""
    from plan_fields import ceiling
    growth, limit = tell("adds_bytes", output_growth(out)), _kept(env, ("ceiling", id(out)), lambda: ceiling(up["plan"], out, env.project_root, up["config"]))
    plain = re.fullmatch(r"(-?)(\d+(?:\.\d+)?) bytes", growth)
    amount = f"{float(plain[2]):,.0f} bytes" if plain else growth
    if out.get("action") == "create":
        told = f"about {amount}, because the task creates it" if growth else ""
    else:
        told = f"its size before the task {'minus' if plain and plain[1] else 'plus'} {amount}" if growth else ""
    most = f"at most {limit[0]:,} {limit[1]}" if limit else ""
    return f"Measure it with `measure_files.py`: {', and '.join(filter(None, (told, most)))}." if told or most else ""


def _parts(env, up, out, tell):
    """The parts that an output must hold: the names of `holds`, and in code what each change puts there, as code spans."""
    from scaffold_plan import _is_text, _rows, file_kinds
    found = {}
    for part in _rows(out, "holds"):
        if _is_text(part.get("name")):
            name = code(tell("holds", part["name"]))
            found[name if part["name"].strip().startswith("#") or not _is_text(part.get("kind")) else f"the {part['kind']} {name}"] = None
    if "code" in file_kinds(out):
        for change in _rows(up["task"], "changes"):
            found.update({code(tell("changes", name)): None for name in _new_names(change, out, up)})
    return list(found)


def _looks(up, path):
    """The ids of the checks with a `method` that look at a file."""
    from plan_output_rules import _check_ids, _reads
    from scaffold_plan import _is_text, _rows
    return [name for criterion in _rows(up["task"], "criteria") for name, check in zip(_check_ids(criterion, up["task"]), _rows(criterion, "checks"), strict=True)
            if _is_text(check.get("method")) and _reads(check, [path], None, (), up)]


def _must_not_shrink(up, out, kinds):
    """An edited text of which no change takes text away and whose growth is no cut."""
    from plan_change_rules import CUTS
    from scaffold_plan import _home_outputs, _rows
    return out.get("action") in ("edit", "move") and "text" in kinds and not output_growth(out).startswith("-") and not any(
        change.get("kind") in CUTS and any(home is out for home in _home_outputs(change, up["task"], up)) for change in _rows(up["task"], "changes"))


def output_steps(env, up):
    """One step for each output, which compares the file on the disk with its fields."""
    from plan_fields import _plain
    from scaffold_plan import (
        _is_text,
        _rows,
        _spec_strings,
        _split_paths,
        file_kinds,
        path_kind,
    )
    tell, steps = _teller(env, up), []
    for out in _rows(up["task"], "outputs"):
        if not _is_text(out.get("path")):
            continue
        path = " ".join(_plain(out["path"], up).split())
        when = tell("when", out.get("when"))
        front = f"Output {code(path)}{f', only when {when}' if when else ''}: "
        if out.get("action") == "delete":
            steps.append(f"{front}It no longer stands on the disk.")
            continue
        kinds, folder, parts, told = file_kinds(out), path_kind(path) == "folder", _parts(env, up, out, tell), [_size(env, up, out, tell)]
        if pieces := [code(" ".join(_plain(part, up).split())) for part in _split_paths({**out, "path": path})]:
            told.insert(0, f"When the task splits it, each part stands on the disk too: {_joined(pieces)}. Size, headings and rows then count over all parts, "
                           "and a limit holds for each file alone.")
        if parts:
            told.append(f"{'Each file in it' if folder else 'It'} holds {_joined(parts)}.")
        if any(part.startswith("`#") for part in parts):
            told.append("Report a heading that has no text below it, or only the text of its template.")
        if rows := [code(tell("rows", text)) for text in _spec_strings(out.get("rows")) if text.strip()]:
            told.append(f"Count the rows of each table{' in each file' if folder else ''}: {_joined(rows)}.")
        if "media" in kinds:
            looks = _looks(up, path)
            told.append(f"The check{'s' if len(looks) > 1 else ''} {_joined(looks)} looked at the file." if looks else "No check of the task looks at the file, so look at it now.")
        if _must_not_shrink(up, out, kinds):
            told.append(f"{'No text file in it' if folder else 'It'} is {'' if folder else 'not '}smaller than before the task, because no change removes text.")
        if out.get("action") == "move" and _is_text(out.get("moved_from")):
            told.append(f"{code(' '.join(_plain(out['moved_from'], up).split()))} no longer stands on the disk.")
        steps.append(f"{front}{' '.join(filter(None, told)) or 'It stands on the disk.'} Record each miss in Recovery{'' if env.session['mode'] == 'DIRECT' else ' before the next dispatch'}.")
    return steps


# ---------------------------------------------------------------- the rules of the plan

# `item` is the rule, `command` its command as typed, `tasks` the numbers of the writers, and `repositories` those that hold what they write.
RuleCheck = namedtuple("RuleCheck", "item command tasks repositories")
AT_ROOT = {"folder": ".", "shell": "bash"}  # where the build runs a command that belongs to no task


def _session_ups(env):
    """[(number of a task, the names around it)] for each task of the session of version 2."""
    rows = [(task, typed_objects(env.typed_plan, env.sprint, env.session, task)[3]) for task in env.session["tasks"]]
    ups = [(task["number"], up_of(_task_env(env, task, typed))) for task, typed in rows if typed is not None]
    return [(number, {**up, "before": up["site"]}) for number, up in ups]  # the work is done when these commands run


def _written_paths(up):
    """[(path, endings)] of each path that a task writes, moves away or deletes. The endings of a file are None, and a folder that takes each file has none."""
    from plan_fields import _plain
    from scaffold_plan import _file_key, _is_text, _rows, _spec_strings, _split_paths
    found = []
    for out in _rows(up["task"], "outputs"):
        if not _is_text(out.get("path")):
            continue
        endings = list(_spec_strings(out.get("endings")))
        for path, takes in ((out["path"], endings), (out.get("moved_from"), endings), *((part, []) for part in _split_paths(out))):
            if _is_text(path):
                path = _plain(path, up).strip()
                is_folder = takes or path.endswith(("/", "\\")) or (up["site"].root / _file_key(path, up)).is_dir()
                found.append((path, takes if is_folder else None))
    return found


def _takes_name(glob, ending):
    """A name with this ending can match the last part of a glob. `none` stands for no ending, as in `Makefile` and `.env`."""
    last = re.split(r"/|\*\*", glob)[-1]
    if "." not in last:  # also the name of a folder, which holds files with each ending
        return True
    if ending == "none":
        return last.rfind(".") == 0
    for have, want in zip(reversed(last), reversed(ending), strict=False):
        if have == "*":
            return True
        if have not in ("?", want):
            return False
    return len(last) >= len(ending) or glob.endswith(f"**{last}")


def _meets(key, scope, endings=None):
    """A written path lies in a folder, a file or a glob, or it is a folder that can hold one of them. `endings` is None for a file, and [] for a folder that takes each file."""
    from plan_derive_rules import _glob_re
    from scaffold_plan import _below
    front = re.split(r"[*?\[]", scope)[0]
    if front == scope or scope == ".":
        return scope == "." or key == "." or _below(scope, key) is not None or _below(key, scope) is not None
    if _glob_re(scope).fullmatch(key):
        return True
    front = front.rpartition("/")[0] or "."
    if key != "." and _below(front, key) is None:
        # A file below a folder can match when the folder with its slash matches a front part of the glob.
        forms = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}
        words = [forms.get(word) or re.escape(word) for word in re.findall(r"\*\*/?|(?s:.)", scope)]
        if endings is None or not any(re.fullmatch("".join(words[:k]), f"{key}/", re.DOTALL) for k in range(1, len(words) + 1)):
            return False
    return not endings or any(_takes_name(scope, ending) for ending in endings)


def _scope_of(item, command, up):
    """The folders, files and globs whose change can break a rule. An empty list stands for the whole tree."""
    from plan_fields import _plain
    from render_readers import _searched
    from scaffold_plan import _file_key, _spec_strings
    forms = [re.fullmatch(r"writes:\s*(\S.*)", _plain(entry, up).strip(), re.DOTALL) for entry in _spec_strings(item.get("tasks"))]
    if folders := [_file_key(form[1], up) for form in forms if form]:
        return folders
    row = {**AT_ROOT, "command": _plain(command, up)}
    scripts = {script for script, _words in _scripts_of(row["command"], up, row)}
    return [key for key in (_file_key(path, up) for path in _searched(row, up)) if key not in scripts]


def _binds(env, item):
    """The scope of an item holds the session. An item of a fields file without a scope belongs to its session."""
    from plan_fields import SESSION_PREFIX_RE
    from scaffold_plan import _has, _item_scope
    scope, place = _item_scope(item) or (), (env.sprint["number"], env.session["number"])
    if not _has(item, "scope") and (own := SESSION_PREFIX_RE.match(str(item.get("id")).strip())):
        scope = tuple(map(int, re.findall(r"\d+", own[0])))[:2]
    return scope == place[:len(scope)]


def rule_checks(env):
    """[RuleCheck] for each rule that a task of the session can break, in the order of the ids."""
    return _kept(env, ("rules", env.sprint["number"], env.session["number"]), lambda: _rule_checks(env))


def _rule_checks(env):
    from scaffold_plan import (
        _file_key,
        _is_text,
        _numbered_id,
        _outside,
        _rows,
        _spec_strings,
    )
    found, ups = [], _session_ups(env)
    for item in sorted(_rows(env.typed_plan, "items"), key=_id_order):
        check = item["check"] if isinstance(item.get("check"), dict) else {}
        if item.get("kind") != "rule" or not _is_text(check.get("command")) or not _binds(env, item):
            continue
        writers, repositories = [], {}
        for number, up in ups:
            paths, scope = _written_paths(up), _scope_of(item, check["command"], up)
            if _numbered_id(up, up["task"]) not in [entry.strip() for entry in _spec_strings(item.get("tasks"))] and scope:
                paths = [(path, endings) for path, endings in paths if any(_meets(_file_key(path, up), one, endings) for one in scope)]
            if paths := [path for path, _endings in paths]:
                writers.append(number)
                repositories.update(dict.fromkeys(_by_repository(paths, up)))
                if any(not _outside(path, up) for path in paths):
                    repositories["."] = None
        if writers:
            found.append(RuleCheck(item, check["command"], writers, list(repositories)))
    return found


def _built_command(env, command, place):
    """A command of the plan or the config from the project root, with its values."""
    env = SimpleNamespace(**{**vars(env), "typed_task": {}})
    return _command(rooted(command, AT_ROOT, env), env, place)


def _rule_texts(env, rule, key):
    """The texts of one key of the check of a rule, with their values."""
    from scaffold_plan import _spec_strings
    return [plan_text(text, env.typed_plan, _rule_place(rule), env.project_root) for text in _spec_strings(rule.item["check"].get(key))]


def _rule_place(rule):
    return f"item {str(rule.item['id']).strip()}, `check`"


def _rule_step(env, rules, before=""):
    """The text that runs the one check of these rules: its command, what it must return, and what each rule says."""
    first = rules[0]
    base = ", with the base commit of the session" if re.search(r"(?<!\{)\{base\}(?!\})", first.command) else ""
    fails = dict.fromkeys(code(" ".join(text.split())) for rule in rules for text in _rule_texts(env, rule, "fails_on")[:1] if text.strip())
    says = _joined([f"{str(rule.item['id']).strip()} ({item_statement(rule.item, env.typed_plan, env.project_root).rstrip('.')})" for rule in rules])
    return shown_command(_built_command(env, first.command, _rule_place(first)), f"{before}Rule{'s' if len(rules) > 1 else ''} {says}: ",
                         f"{base} → expect {_expected(_rule_texts(env, first, 'expect'))}{f'. It fails on {_joined(list(fails))}' if fails else ''}")


def _layer_group(env, layer, members, is_last):
    """The group behind a layer of the dispatch, with the check of each rule that one of its tasks can break."""
    steps = [_rule_step(env, [rule]) for rule in rule_checks(env) if set(rule.tasks) & set(members)]
    if not steps:
        return []
    when = "before the session closes" if is_last else "before the next layer starts"
    if env.session["mode"] == "DIRECT":
        numbers = _joined([f"{number:02d}" for number in members])
        when = f"as soon as task{'s' if len(members) > 1 else ''} {numbers} ha{'ve' if len(members) > 1 else 's'} ended{'' if is_last else ', and before the next task starts'}"
    return acceptance_group(f"Check the rules of the plan behind layer L{layer}", steps, when)


# ---------------------------------------------------------------- the commit

def _sweeps(env):
    """[(the repository, the path of its config entry, the command)] for each repository with an output of the session, in the order of the config."""
    from render_checks import _repository_name
    from scaffold_plan import _is_text
    found = {}
    for _number, up in _session_ups(env):
        own = SimpleNamespace(**{**vars(env), "typed_task": up["task"]})
        for number, (entry, written) in _written_in(own, up).items():
            if _is_text(entry.get("sweep")):
                name = _repository_name(written[0][1], up, entry)
                found.setdefault(number, ("." if name == "the session" else name, str(entry["path"]), entry["sweep"]))
    return [found[number] for number in sorted(found)]


def _commit_paths(env):
    """{repository or ".": {path in it}} for what the session writes, what it moves away or deletes, and what its close changes."""
    from plan_fields import _from_root, repository_of
    from render_readers import ORCHESTRATOR, session_readers
    from scaffold_plan import _file_key
    root, found = Path(os.path.abspath(env.project_root)), {}
    paths = [read.path for reads in session_readers(env).values() for read in reads if (read.kind, read.use) == ("output", "write")]
    paths += [_file_key(path, up) for _number, up in _session_ups(env) for path in _gone(up)]
    paths += [read.path for read in session_readers(env)[ORCHESTRATOR] if read.kind == "plan" and not read.task]
    own = repository_of(root)
    for path in paths:
        full = Path(os.path.abspath(root / os.path.expanduser(path)))
        repository = repository_of(full)
        is_own = repository in (None, own)
        found.setdefault("." if is_own else _from_root(repository, root), {})[from_home(path) if is_own else _from_root(full, repository)] = None
    return dict(sorted(found.items(), key=lambda row: row[0] == "."))


def _commit_steps(env, repositories):
    """The texts of the last commands before the commit: the checks of the rules, and behind them the sweeps. Equal commands with one expectation are one text."""
    found = {}  # {(the command, what it must return): ({repository}, [rule])}

    def add(command, place, expected, names):
        held, rules = found.setdefault((_built_command(env, command, place).strip(), expected), ({}, []))
        held.update(dict.fromkeys(names))
        return rules

    for rule in rule_checks(env):
        add(rule.command, _rule_place(rule), _expected(_rule_texts(env, rule, "expect")), rule.repositories).append(rule)
    for repository, path, command in _sweeps(env):
        add(command, f"the `sweep` of {path}", "exit 0", [repository])
    several = len(repositories) > 1

    def front(names):
        return f"Before the commit in {_joined([code(name) if name != '.' else 'the repository of the plan' for name in names])}: " if several and names else ""
    return [_rule_step(env, rules, front(names)) if rules else shown_command(command, front(names), f" → expect {expected}")
            for (command, expected), (names, rules) in found.items()]


def o_commits(lines, i, env):
    """The commit item with its last commands and the paths of the session. Without such a command the step on them goes."""
    if env.version == 1:
        return None
    inner, count = read_pair(lines, i)
    consume(env, lines, i, count, "derived")
    paths = _commit_paths(env)
    steps, out, number = _commit_steps(env, paths), [], 0
    for line in inner:
        if "{run:sweep_commands}" in line and not steps:
            continue
        if step := re.match(r"  \d+\. ", line):
            number += 1
            line = f"  {number}. {line[step.end():]}"
        if "{run:sweep_commands}" in line:
            out.append(f"  {number}. Run these commands from the project root in `bash`, in this order. They are the last commands before the commit, and each one must give its result.")
            for text in steps:
                first, *rest = text.split("\n")
                out += [f"     - {first}", *_indented(rest, "       ")]
            continue
        out.append(sub_line(line, env))
        if "{run:commit_paths}" in line:
            out.append("     The paths of this session. Leave out one that it did not change:")
            out += [f"     - {code(name) if name != '.' else 'The repository of the plan'}: {', '.join(code(shlex.quote(path)) for path in held)}" for name, held in paths.items()]
    return [lines[i], *out, lines[i + count - 1]], count


# ---------------------------------------------------------------- the exit criteria

def _ends(env):
    """(the session is the last one of its sprint, and the last one of the plan), in the order of the spec."""
    ends_sprint = env.sprint["sessions"][-1]["number"] == env.session["number"]
    return ends_sprint, ends_sprint and env.spec["sprints"][-1]["number"] == env.sprint["number"]


def _same_words(one, other):
    return " ".join(one.split()).strip(" .\"'`").casefold() == " ".join(other.split()).strip(" .\"'`").casefold()


def departures(env):
    """One text for each item with a reason whose statement differs from the words that it quotes, and that its source does not hold."""
    from plan_fields import _plain
    from plan_part_rules import _words, text_lines
    from plan_source_rules import _quote_of, _undoubled
    from scaffold_plan import _file_key, _is_text, _rows
    found, up = [], up_of(SimpleNamespace(**{**vars(env), "typed_task": {}}))
    for item in sorted(_rows(env.typed_plan, "items"), key=_id_order):
        source = item["source"] if isinstance(item.get("source"), dict) else {}
        if not all(map(_is_text, (item.get("id"), item.get("reason"), item.get("statement"), source.get("path"), source.get("part")))):
            continue
        path, quote = _plain(source["path"], up).strip(), " ".join(_plain(_quote_of(source), up).split())
        says = item_statement(item, env.typed_plan, env.project_root)
        file = up["site"].root / os.path.expanduser(_file_key(path, up))
        # Without a typed statement the build copies the paragraph around the quoted words, so this text stands in the source.
        if not quote or _same_words(quote, says) or (file.is_file() and _words(text_lines(file) or [], _undoubled(item["statement"], up))):
            continue
        found.append(f'{item["id"]} departs from {code(from_home(path))}. The source says: "{quote}" The plan says: "{says}" Reason: {item_part(item, "reason", env.typed_plan, env.project_root)}')
    return found


def o_exit(lines, i, env):
    """The exit criteria that the last session of a sprint tests, and at the end of the plan the items that depart from their source."""
    from render_criteria import closing_rows, criteria_lines
    ends_sprint, ends_plan = _ends(env) if env.version != 1 else (False, False)
    out = []
    if ends_sprint and (rows := closing_rows(env)):
        head = (f"- [ ] **Test the exit criteria of the sprint{' and of the plan' if ends_plan else ''}**. Run each command below on the finished tree, from the project root in `bash` "
                "when it names no other folder and no other shell. Check an item only when its result is the expected one")
        out += [head, *criteria_lines(rows)]
    if ends_plan and (texts := departures(env)):
        out += ["- [ ] **Name each departure from a source**. The closing evidence of the backlog item quotes these lines", *(f"- [ ] {text}" for text in texts)]
    if not out:
        return None
    _inner, count = read_pair(lines, i)
    consume(env, lines, i, count, "derived")
    return [lines[i], *out, lines[i + count - 1]], count


def session_commands(env):
    """[(kind, name, the names around a task, a row with the command, its folder and its shell)] of what the commit and the exit criteria run."""
    from render_criteria import closing_commands
    ups = _session_ups(env)
    if not ups:
        return []
    up = {**ups[0][1], "task": {}}
    found = [("rule check", str(rule.item["id"]).strip(), up, {**AT_ROOT, "command": rule.command}) for rule in rule_checks(env)]
    found += [("sweep", path, up, {**AT_ROOT, "command": command}) for _repository, path, command in _sweeps(env)]
    return found + ([("exit", name, around, row) for name, around, row in closing_commands(env)] if _ends(env)[0] else [])


# ---------------------------------------------------------------- the pairs of the Orchestration

# Each source of steps, in the order in which a group shows them.
ACCEPTANCE_SOURCES = [verdict_steps, control_steps, output_steps]


def acceptance_group(title, steps, when="before the next task starts"):
    """The lines of one group: its item, and below it one item for each step."""
    out = [f"- [ ] **{title}**. Do these steps {when}:"]
    for step in steps:
        text, *block = re.split(r"\n\n(?=```)", str(step), maxsplit=1)
        out += [f"  - [ ] {' '.join(text.split())}", *_indented(["", *block[0].split("\n")] if block else [], "    ")]
    return out


def _task_env(env, task, typed):
    """The environment of the Orchestration with one of its tasks."""
    return SimpleNamespace(**{**vars(env), "task": task, "typed_task": typed})


def o_acceptance(lines, i, env):
    """One group of steps for each task of the session, in the pair of its mode, and behind each layer the checks of the rules."""
    from scaffold_render import layers
    if env.version == 1 or (env.session["mode"] == "DIRECT") != ("from: direct_acceptance " in lines[i]):
        return None
    out, when = [], "before the session closes" if env.session["mode"] == "DIRECT" else "before the next task starts"
    found, tasks = layers(env.session["tasks"]), {task["number"]: task for task in env.session["tasks"]}
    for layer, members in found.items():
        for task in (tasks[number] for number in members):
            typed = typed_objects(env.typed_plan, env.sprint, env.session, task)[3]
            if typed is None:
                continue
            own = _task_env(env, task, typed)
            up = up_of(own)
            steps = [step for source in ACCEPTANCE_SOURCES for step in source(own, up)]
            if steps:
                out += acceptance_group(f"Accept {task_id(env.spec, env.sprint, env.session, task)} ({task['name']})", steps, when)
        out += _layer_group(env, layer, members, layer == max(found))
    if not out:
        return None
    _inner, count = read_pair(lines, i)
    consume(env, lines, i, count, "derived")
    return [lines[i], *out, lines[i + count - 1]], count


def _all_triggers(env):
    """{identity of a typed session: the triggers that hold for it} for each session of version 2 of the plan."""
    from plan_fields import _walk
    from plan_mode_rules import _sessions_of, _triggers
    from plan_sizes import keep_sizes
    plan, root = env.typed_plan, Path(os.path.abspath(env.project_root))
    config = up_of(env)["config"]
    tasks = list(_walk(plan, config, root))
    keep_sizes(tasks)
    return {id(rows[0]["session"]): _triggers(plan, config, root, tasks, rows) for _where, rows in _sessions_of(tasks)}


def o_strategy(lines, i, env):
    """The mode of the session, why it has this mode, and the agent of each task."""
    from scaffold_plan import _is_text
    if env.version == 1 or not _is_text(env.typed_session.get("mode")):
        return None
    inner, count = read_pair(lines, i)
    consume(env, lines, i, count, "derived")
    plan, name = env.typed_plan, printed_ids(task_id(env.spec, env.sprint, env.session, {"number": 0}), env.typed_plan).rpartition("-")[0]
    triggers = _kept(env, "triggers", lambda: _all_triggers(env)).get(id(env.typed_session), [])
    mode = next((sub_line(line, env) for line in inner if line.startswith("**Mode:**")), f"**Mode:** {env.typed_session['mode']}")
    reason = _told(env.typed_session.get("mode_reason"), plan, f"{name}: `mode_reason`", env.project_root) or "No trigger holds"
    held = printed_ids("; ".join(triggers), plan) or "none of `references/session-plan-requirements.md` § Execution Strategy (Set by Planner) holds"
    agents = []
    for task in env.typed_session.get("tasks") or ():
        why = _told(task.get("agent_reason"), plan, f"{name}, task {task.get('number')}: `agent_reason`", env.project_root, task)
        agents.append(f"- Task {task.get('number'):02d}, {task.get('name')}: {task.get('agent')}{f'. {why}' if why else ''}")
    return [lines[i], mode, f"**Reason:** {reason}", f"**Triggers:** {held}", "", *agents, lines[i + count - 1]], count


# The handlers of version 2 for each document, each with the opening comment of its pair.
ORCH_ACCEPTANCE = [H(r"<!-- from: strategy -->", o_strategy), H(r"<!-- from: acceptance -->", o_acceptance),
                   H(r"<!-- from: direct_acceptance -->", o_acceptance), H(r"<!-- from: exit_criteria -->", o_exit),
                   H(r"<!-- from: commits -->", o_commits)]
