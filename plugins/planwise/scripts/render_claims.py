"""The claims of a task, and the values of a plan that can move: the census of a session and the values of earlier sprints.

`scaffold_render.py` puts each list of this module into the list of its document. This module imports nothing from `scaffold_render`.

* `t_claims` writes the pair `claims` of a task file, one row for each claim. A cell that a run fills reads `not run yet` until then.
  A claim with a source names it, and a quote also shows the lines where its words stand today.
* `o_census` writes the pair `census` of an Orchestration, one row for each fact that a task of the session cites and each claim of its tasks
  when it has `on_drift`. A claim has its task in front of its id, because each task counts its claims from `K1`.
* `s_consumes` writes the pair `consumes` of a Sprint Plan, one row for each cited value that a task of an earlier sprint makes.
* `command_fence(entries)` gives the lines of the fence below such a table. An entry is (id, command, notes), and `notes` holds pairs such as
  `("tool", "git 2.50")`. The line `# id: <id>` opens each command, and the line `# with <name>: <value>` closes it when it has notes.

A command stands in the fence and never in a cell, because a pipe in it breaks a row. Each handler returns None when it has no row.
"""

import copy
import re
import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from render_checks import _command, _placed, rooted, up_of
from render_rows import H, plan_text, printed_ids
from render_tables import code, filled_pair

NOT_RUN = "not run yet"
CITED_RE = re.compile(r"(?<!\{)\{\s*(?:fact|claim):[^{}]+\}")
HELD = "none, the plan holds the value"
FORMS = {"number": "one number", "text": "a text that is not empty", "list": "a list with at least one line"}


# ---------------------------------------------------------------- cells and commands

def command_fence(entries):
    """The lines of one fence with each command by its id, or [] without an entry."""
    lines = []
    for name, command, notes in entries:
        told = "; ".join(f"{key}: {' '.join(str(value).split())}" for key, value in notes)
        lines += [f"# id: {name}", *command.splitlines(), *([f"# with {told}"] if told else [])]
    fence = "`" * max(3, 1 + max(map(len, re.findall(r"`+", "\n".join(lines))), default=0))
    return ["", fence, *lines, fence] if lines else []


def _with_fence(table, lines, i, env, rows, entries):
    """The pair at line `i` with its rows, and the commands in a fence below the table."""
    (*pair, close), count = filled_pair(table, lines, i, env, rows)
    return [*pair, *command_fence(entries), close], count


def _for_task(env, task):
    """The environment of one typed task, because a claim and its command belong to a task."""
    env = copy.copy(env)
    env.typed_task = task
    return env


def _at_maker(env, fact):
    """The environment of a fact. Its command runs in the project root, for the session of the task that makes it, or of the fields file that holds it."""
    from plan_fields import PLACE_RE, SESSION_PREFIX_RE
    env = _for_task(env, None)
    if made := PLACE_RE.match(str(fact.get("made_by") or "").strip()):
        place = made[2], made[3] or 0
    else:
        held = SESSION_PREFIX_RE.match(str(fact.get("id")))
        place = re.findall(r"\d+", held[1]) if held else (0, 0)
    for sprint in env.spec["sprints"]:
        for session in sprint["sessions"]:
            if [sprint["number"], session["number"]] == [int(number) for number in place]:
                env.sprint, env.session = sprint, session
    return env


def _told(row, key, env, place):
    """A text of a row with its values, or `-` without one."""
    value = row.get(key)
    if value in (None, "", [], {}):
        return "-"
    return " ".join(plan_text(str(value), env.typed_plan, f"{place}, `{key}`", env.project_root, task=env.typed_task).split()) or "-"


def _resolved(text, row, env, place):
    """A value as the task text shows it: with the value of each fact or claim that it cites, and with printed ids. Other braces of a value stand for themselves."""
    if row.get("kind") == "text" or CITED_RE.search(text):
        return plan_text(text, env.typed_plan, f"{place}, `value`", env.project_root, task=env.typed_task)
    return printed_ids(text, env.typed_plan)


def _value(row, env, place):
    """The typed value of a row as a text, or None. The number 0 is a value."""
    value = row.get("value")
    if value in (None, "", [], {}):
        return None
    return _resolved(", ".join(map(str, value)) if isinstance(value, list) else str(value), row, env, place)


def _run_cell(row, key, env, place):
    """A cell that the run of the command fills: the typed text, or that nobody ran it."""
    from scaffold_plan import _is_text
    told = _told(row, key, env, place)
    return NOT_RUN if told == "-" and _is_text(row.get("command")) else told


def _entry(name, row, env, place):
    """[(id, command, notes)] of a row, or [] without a command. A claim runs in the folder and the shell of its task, and a fact in the project root."""
    from scaffold_plan import _is_text
    if not _is_text(row.get("command")):
        return []
    command = row["command"]
    if env.session:  # no session holds the value of a maker that the plan does not have
        command = rooted(command, row if env.typed_task else {"folder": ".", "shell": "bash"}, env)
    notes = _placed(env.typed_task, place, env) if env.typed_task else []
    tool = _told(row, "tool", env, place)
    return [(name, _command(command, env, f"{place}, `command`"), [*notes, *([("tool", tool)] if tool != "-" else [])])]


def _claims(task):
    """(id, claim) of each claim of a task, as a citation counts them."""
    from scaffold_plan import _is_text, _rows
    return [(claim["id"].strip() if _is_text(claim.get("id")) else f"K{k}", claim) for k, claim in enumerate(_rows(task or {}, "claims"), 1)]


# ---------------------------------------------------------------- the claims

def _today(path, statement, up):
    """Where the words of a quote stand in the file of today, also when an earlier task of the plan moves this file."""
    import scaffold_plan as sp
    from plan_fields import _walk
    from plan_part_rules import PLUGIN, PLUGIN_PATH_RE, PartFinder, _numbers, find_part
    from plan_source_rules import _undoubled
    words, root, moved = _undoubled(statement, up), up["site"].root, ""
    if installed := PLUGIN_PATH_RE.fullmatch(path):
        file = PLUGIN / installed[1].replace("\\", "/")
        places = find_part(file, words, literal=True) if file.is_file() else []
    else:
        tasks = list(_walk(up["plan"], up["config"], root))
        own = next((around for kind, _where, around in tasks if kind == "task" and around["task"] is up["task"]), up)
        look = PartFinder(up["plan"], root, tasks).look(path, words, own, literal=True)
        file, places = look.file, look.places
        if file and file.is_relative_to(root) and (now := file.relative_to(root).as_posix()) != sp._file_key(path, own):
            moved = f" of {code(now)} today"
    if not file or not file.is_file():
        return ", and the file is absent"
    return f", {_numbers(places)}{moved}" if places else f", not found{moved or ' today'}"


def _source(claim, env, place):
    """The source of a claim with its part, and for a quote the lines of today, or "" without a source."""
    from plan_fields import _plain
    from scaffold_plan import _is_text
    source = claim["source"] if isinstance(claim.get("source"), dict) else {}
    if not _is_text(source.get("path")):
        return ""
    up = up_of(env)
    path, part = _plain(source["path"], up).strip(), _told(source, "part", env, f"{place}, `source`")
    today = _today(path, claim["statement"], up) if claim.get("kind") == "quote" and _is_text(claim.get("statement")) else ""
    return f"from {code(path)}{'' if part == '-' else f' {part}'}{today}"


def _value_cell(row, env, place, source=""):
    """What a row says about its value: the typed one, the reason why nobody could test it, or the state of its command, and its source."""
    from scaffold_plan import _has, _is_text
    found = f"UNVERIFIED ({_told(row, 'unverified', env, place)})" if _has(row, "unverified") else _value(row, env, place)
    if found is None and _is_text(row.get("command")):
        found = NOT_RUN
    return "; ".join(filter(None, (found, source))) or "-"


def t_claims(lines, i, env):
    """One row for each claim of the task, and each command by its id in the fence below."""
    claims = [] if env.version == 1 else _claims(env.typed_task)
    if not claims:
        return None
    rows, entries = [], []
    for name, claim in claims:
        place = f"claim {name}"
        rows.append({"id": name, "claim": _told(claim, "statement", env, place), "value": _value_cell(claim, env, place, _source(claim, env, place)),
                     "what was counted": _told(claim, "counted", env, place), "tool": _told(claim, "tool", env, place),
                     "commit": _run_cell(claim, "commit", env, place), "date": _run_cell(claim, "date", env, place)})
        entries += _entry(name, claim, env, place)
    return _with_fence("Claims", lines, i, env, rows, entries)


# ---------------------------------------------------------------- the census

def _pointer(name, entries):
    return f"in the fence below, under {code(name)}" if entries else "-"


def _facts_by_task(env, sessions):
    """[(fact, the printed id of each of these tasks that cites it)], in the order of the plan."""
    from plan_edges import _facts_of
    from scaffold_plan import _numbered_id, _rows
    users = {}
    for session in sessions:
        for task in _rows(session, "tasks"):
            up = {"plan": env.typed_plan, "sprint": env.typed_sprint, "session": session, "task": task}
            for name in _facts_of(task, up):
                users.setdefault(name, []).append(printed_ids(_numbered_id(up, task), env.typed_plan))
    return [(fact, users[fact["id"]]) for fact in _rows(env.typed_plan, "facts") if isinstance(fact.get("id"), str) and fact["id"] in users]


def o_census(lines, i, env):
    """One row for each value of the session that the work of another task moves."""
    if env.version == 1:
        return None
    from scaffold_plan import _has, _rows
    found = [(printed_ids(fact["id"], env.typed_plan), fact, _at_maker(env, fact)) for fact, _tasks in _facts_by_task(env, [env.typed_session])]
    for task in _rows(env.typed_session, "tasks"):
        own = "S" + "-".join(f"{obj['number']:02d}" for obj in (env.typed_sprint, env.typed_session, task))
        found += [(f"{own} {name}", claim, _for_task(env, task)) for name, claim in _claims(task)]
    rows, entries = [], []
    for name, row, around in found:
        if not _has(row, "on_drift"):
            continue
        place = f"census {name}"
        entry = _entry(name, row, around, place)
        rows.append({"name": code(name), "scaffold value": _value_cell(row, around, place), "artifact": _told(row, "counted", around, place),
                     "commit": _run_cell(row, "commit", around, place), "date": _run_cell(row, "date", around, place),
                     "re-measure command": _pointer(name, entry), "on drift": _told(row, "on_drift", around, place)})
        entries += entry
    return _with_fence("Session Start Census", lines, i, env, rows, entries) if rows else None


# ---------------------------------------------------------------- the values of earlier sprints

def _asserted(fact, env, place):
    """What a reader of a value checks: the value that the plan holds, one word of a closed list, or the form of the value."""
    from scaffold_plan import _rows
    if (value := _value(fact, env, place)) is not None and not str(fact.get("on_drift") or "").startswith("substitute"):
        return code(" ".join(value.split()))
    if fact.get("kind") == "words":
        words = [_resolved(re.sub(r":\s*exit \d+\s*$", "", str(outcome.get("value"))), fact, env, place) for outcome in _rows(fact, "outcomes")]
        return f"one of {', '.join(map(code, words))}" if words else "-"
    return FORMS.get(str(fact.get("counted")).partition(":")[0].strip().lower(), "a result that is not empty")


def s_consumes(lines, i, env):
    """One row for each value that a task of an earlier sprint makes and a task of this sprint cites."""
    if env.version == 1:
        return None
    from plan_fields import PLACE_RE
    from scaffold_plan import _rows, is_int
    number, rows, entries = env.typed_sprint.get("number"), [], []
    for fact, tasks in _facts_by_task(env, _rows(env.typed_sprint, "sessions")):
        maker = str(fact.get("made_by") or "").strip()
        made = PLACE_RE.match(maker)
        if not made or not made[4] or not is_int(number) or int(made[2]) >= number:
            continue
        name = printed_ids(fact["id"], env.typed_plan)
        place, around = f"fact {name}", _at_maker(env, fact)
        entry = _entry(name, fact, around, place)
        rows.append({"name": code(name), "artifact": _told(fact, "counted", around, place), "producing task": printed_ids(maker, env.typed_plan),
                     "read command": _pointer(name, entry) if entry else HELD, "consumer asserts": _asserted(fact, around, place), "consuming task": ", ".join(tasks)})
        entries += entry
    return _with_fence("Consumes", lines, i, env, rows, entries) if rows else None


# The handlers of version 2 for each document, each with the opening comment of its pair.
TASK_CLAIMS = [H(r"<!-- from: claims -->", t_claims)]
ORCH_CLAIMS = [H(r"<!-- from: census -->", o_census)]
SPRINT_CLAIMS = [H(r"<!-- from: consumes -->", s_consumes)]
