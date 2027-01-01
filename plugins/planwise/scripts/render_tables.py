"""The handlers that write a version 2 plan from its typed fields: items, shared names, inputs, costs, gates, turns and the levels to close.

`scaffold_render.py` puts each handler into the list of its document. A handler matches the opening comment of a pair,
keeps the head of the table that stands in the pair, and writes the rows below it. A table without a row keeps its head.

* `m_items` writes the pairs `decisions` and `items` of the Master Plan. `Covered By` joins each task, step, criterion and check
  that covers the item, and what an owed item waits for. `-` says that nothing covers it, and a rule can have its own check.
* `m_shared_names` writes the pair `facts` of the Master Plan and of a Sprint Plan from the facts of the kind `name`, one row for each value.
* `m_input_lines` writes the pairs `input_lines` and `part_lines` with the line count of each file. Without `sources` in a
  sprint it returns None, and the rows stay with the author.
* `o_overhead` puts the start cost of a session and the overhead of a runner into the overhead line, from the config. It serves both
  versions. A figure that nobody measured has the word `uncalibrated` behind it, also when the config holds it.
* `o_close_status` writes the pair `close_status`: the files of the session, the Sprint Plan in the last session of the sprint, and
  the Master Plan in the last session of the plan.
* `t_effects` writes the pair `effects` of a task file, one line for each effect.
* `o_gates` writes the pairs `gates` of the Orchestration and of the Recovery file, and `m_costs` the pair `effects` of the Master Plan.
  Each adds up the costs, so the user approves one total. A cost that is no number with a unit raises a ValueError.
* `t_turns` writes the pair `stops` of a task file: the count of `turn_estimate.py` and the text of `stop_lines(task, plan, place, root)`,
  which says where each further dispatch starts. `command_lines(env)` gives the lines of the task file that hold the
  commands of the build, so the header line and the rule `turns` of `plan_limit_rules.py` have the figure that the script counts in the built file.

Each handler but `o_overhead` returns None for a document of version 1. `o_gates` and `t_effects` also return None without a typed gate or effect.
"""

import os
import re
import sys
from decimal import Decimal
from pathlib import Path

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from markdown_parser import split_row_cells
from render_rows import (
    consume,
    item_part,
    item_statement,
    item_text,
    plan_text,
    printed_ids,
    read_pair,
    session_id,
    sprint_dir,
    sub_line,
    table_row,
    table_run,
    task_id,
)

NOT_WRITTEN = "not written yet"


def filled_pair(table, lines, i, env, rows):
    """(the pair at line `i` with `rows` in its table, the number of lines it takes). A row maps the lowered name of a column to its cell."""
    inner, count = read_pair(lines, i)
    at = next((k for k, line in enumerate(inner) if line.startswith("|")), None)
    if at is None:
        raise ValueError(f"the table {table}: `{lines[i]}` of the template holds no table. Add the header row of the table to the pair")
    consume(env, lines, i, count, "derived")
    header = split_row_cells(inner[at])
    for row in rows:
        if unknown := next((name for name in header if name.lower() not in row), None):
            raise ValueError(f"the table {table}: nobody writes the column {unknown!r}. Take the column out of the template")
    body = [table_row(table, header, [row[name.lower()] for name in header]) for row in rows]
    return [lines[i], *inner[:at + 2], *body, *inner[at + table_run(inner, at):], lines[i + count - 1]], count


def code(text):
    """A text as a code span, also when it holds a backtick."""
    longest = max(map(len, re.findall(r"`+", text)), default=0)
    fence = "`" * (longest + 1)
    return f"{fence} {text} {fence}" if longest else f"`{text}`"


def _joined(words):
    return " and ".join(filter(None, (", ".join(words[:-1]), words[-1])))


# ---------------------------------------------------------------- the items

def _natural(text):
    """A sort key that puts D9 before D26."""
    return [int(word) if k % 2 else word.lower() for k, word in enumerate(re.split(r"([0-9]+)", text))]


def _id_order(item):
    """The items of the plan come first, and then those of each session."""
    from plan_fields import SESSION_PREFIX_RE
    name = str(item.get("id"))
    own = SESSION_PREFIX_RE.match(name)
    return _natural(own[1]) if own else [], _natural(name), name


def _covers_of(plan, root, config):
    """{item id: a text for each task that covers it}. A criterion also covers the items of the steps whose work it proves."""
    import scaffold_plan as sp
    from plan_cover_rules import _covers, _steps_of
    from plan_fields import _walk
    found = {}
    for kind, _where, up in _walk(plan, config, root):
        if kind != "task":
            continue
        task, own = up["task"], {}
        steps = {n: _covers(step) for n, step in enumerate(sp._rows(task, "steps"), 1)}
        for n, names in steps.items():
            for name in names:
                own.setdefault(name, ([], []))[0].append(str(n))
        for row in sp._rows(task, "criteria"):
            criterion = sp._criterion_id(row, task)
            checks = [str(check["id"]) if sp._is_text(check.get("id")) else f"{criterion}.{k}" for k, check in enumerate(sp._rows(row, "checks"), 1)]
            text = f"{criterion} (check{'s' if len(checks) > 1 else ''} {_joined(checks)})" if checks else criterion
            for name in _covers(row).union(*(steps.get(n, ()) for n in _steps_of(row, task, up))):
                own.setdefault(name, ([], []))[1].append(text)
        for name, (numbers, proofs) in own.items():
            told = [f"step{'s' if len(numbers) > 1 else ''} {_joined(numbers)}"] if numbers else []
            found.setdefault(name, []).append(f"{printed_ids(sp._numbered_id(up, task), plan)}: {', '.join(told + proofs)}")
    return found


def _owed(item, plan, root):
    """The receiver and the condition of an owed item, or ""."""
    from scaffold_plan import _is_text, _spec_strings
    if not _is_text(item.get("owed_to")):
        return ""
    when, place = item.get("owed_when"), f"item {item.get('id')}, `owed_when`"
    if isinstance(when, dict):
        expected = [plan_text(text, plan, place, root) for text in _spec_strings(when.get("expect"))]
        when = f"{code(plan_text(str(when.get('command')), plan, place, root, True))} gives {_joined(expected or ['a result'])}"
    else:
        when = plan_text(when, plan, place, root) if _is_text(when) else ""
    owed = plan_text(item["owed_to"].strip(), plan, f"item {item.get('id')}, `owed_to`", root)
    return f"owed to {owed}{f', when: {when}' if when else ''}"


def _source(item, plan, root):
    """The path, the part and the lines where the part stands today, or `-` without a source."""
    from plan_fields import _plain
    from plan_part_rules import PLUGIN, PLUGIN_PATH_RE, _numbers, find_part
    from scaffold_plan import _is_text
    source = item["source"] if isinstance(item.get("source"), dict) else {}
    if not _is_text(source.get("path")):
        return "-"
    path, part = (_plain(source[key], {"plan": plan}).strip() if _is_text(source.get(key)) else "" for key in ("path", "part"))
    if not part:
        return code(path)
    installed = PLUGIN_PATH_RE.fullmatch(path)
    file = PLUGIN / installed[1] if installed else root / os.path.expanduser(path)
    if not file.is_file():
        return f"{code(path)} {part}, and the file is absent"
    places = find_part(file, part)
    return f"{code(path)} {part}, {_numbers(places) if places else 'not found today'}"


def m_items(lines, i, env):
    """The decisions, or one row for each other item, in the order of their ids."""
    if env.version == 1:
        return None
    from scaffold_plan import _found_config, _has, _rows
    plan, root, decisions = env.typed_plan, Path(os.path.abspath(env.project_root)), "from: decisions " in lines[i]
    items = sorted((item for item in _rows(plan, "items") if (item.get("kind") == "decision") == decisions), key=_id_order)
    covers = _covers_of(plan, root, env.config or _found_config(root)) if items else {}
    rows = []
    for item in items:
        name = str(item.get("id"))
        cover = covers.get(name.strip()) or (["its own check"] if item.get("kind") == "rule" and _has(item, "check") else [])
        row = {"id": name, "covered by": "; ".join(filter(None, (*cover, _owed(item, plan, root)))) or "-"}
        if decisions:
            row.update(decision=item_statement(item, plan, root), rationale=item_part(item, "reason", plan, root) or "-")
        else:
            row.update(kind=item.get("kind"), statement=item_text(item.get("id"), plan, root), source=_source(item, plan, root))
        rows.append(row)
    return filled_pair("Decisions" if decisions else "Requirement Traceability", lines, i, env, rows)


# ---------------------------------------------------------------- the shared names

def m_shared_names(lines, i, env):
    """One row for each value of a fact of the kind `name`, because the lint reads one literal in a cell. A Sprint Plan shows the names that one of its tasks makes or cites."""
    if env.version == 1:
        return None
    from plan_edges import _facts_of
    from plan_fields import PLACE_RE, _plain, version_of
    from scaffold_plan import _has, _is_text, _numbered_id, _rows
    plan, users = env.typed_plan, {}
    for sprint in _rows(plan, "sprints"):
        for session in _rows(sprint, "sessions"):
            for task in _rows(session, "tasks") if version_of(plan, session) == 2 else ():
                up = {"plan": plan, "sprint": sprint, "session": session, "task": task}
                for name in _facts_of(task, up):
                    users.setdefault(name, []).append((printed_ids(_numbered_id(up, task), plan), sprint.get("number")))
    rows = []
    for fact in (fact for fact in _rows(plan, "facts") if fact.get("kind") == "name"):
        maker = printed_ids(fact["made_by"].split()[0], plan) if _is_text(fact.get("made_by")) else "-"
        found, place = users.get(fact.get("id"), []), PLACE_RE.fullmatch(maker)
        if env.sprint and env.sprint["number"] not in {number for _task, number in found} | ({int(place[2])} if place else set()):
            continue
        value = fact["value"] if isinstance(fact.get("value"), list) else [fact["value"]] if _has(fact, "value") else []
        source = plan_text(fact["from"], plan, f"fact {fact.get('id')}, `from`", env.project_root) if _is_text(fact.get("from")) else "-"
        rows += [{"key": code(str(fact.get("id"))), "kind": "name", "literal": literal, "source": source, "defining task": maker,
                  "consuming tasks": ", ".join(task for task, _number in found if task != maker) or "external"}
                 for literal in [code(_plain(str(one), {"plan": plan})) for one in value] or ["-"]]
    return filled_pair("Contract Keys", lines, i, env, rows)


# ---------------------------------------------------------------- the measured inputs

def _lines_of(path):
    from plan_sizes import _disk_size
    return _disk_size(path)[1] if path and path.is_file() else NOT_WRITTEN


def _input_files(env, sprint):
    """(path from the plan folder, path on the disk or None) of the Execution Input of a sprint, or of each of its parts."""
    from lint_execution_input import EI_PART_RE
    folder, stem = sprint_dir(sprint), f"{env.spec['abbrev']}-S{sprint['number']:02d}-Execution-Input"
    above = Path(env.plan_dir) / folder if env.plan_dir else None
    names = [f"{stem}.md"]
    if above and not (above / names[0]).is_file():
        parts = [path.name for path in above.glob(f"{stem}-Part-*.md") if EI_PART_RE.fullmatch(path.name)]
        names = sorted(parts, key=_natural) or names
    return [(f"{folder}/{name}", above / name if above else None) for name in names]


def m_input_lines(lines, i, env):
    """The Execution Input of each sprint with `sources`, or each file that they name, with its lines as the disk holds it."""
    from plan_fields import _plain
    from scaffold_plan import _is_text, _rows
    given = [] if env.version == 1 else [(sprint, [row for row in _rows(sprint, "sources") if _is_text(row.get("path"))]) for sprint in _rows(env.typed_plan, "sprints")]
    if not any(sources for _sprint, sources in given):
        return None
    if "from: input_lines " in lines[i]:
        rows = [{"sprint": f"{sprint['number']:02d}", "execution input file": code(name), "lines": _lines_of(path),
                 "extracted from": " + ".join(dict.fromkeys(f"Part {row.get('number')}" for row in sources))}
                for sprint, sources in given if sources for name, path in _input_files(env, sprint)]
        return filled_pair("Execution Inputs", lines, i, env, rows)
    files = {}
    for sprint, sources in given:
        for source in sources:
            _number, scope = files.setdefault(_plain(source["path"], {"plan": env.typed_plan}).strip(), (source.get("number"), {}))
            if source.get("use") == "primary":
                scope[str(sprint["name"])] = None
    rows = [{"part": number, "file": code(path), "lines": _lines_of(Path(env.project_root) / os.path.expanduser(path)),
             "sprint scope": ", ".join(scope) or "Cross-sprint reference"}
            for path, (number, scope) in sorted(files.items(), key=lambda row: _natural(str(row[1][0])))]
    return filled_pair("Consolidated Context Parts", lines, i, env, rows)


# ---------------------------------------------------------------- the start cost of a subagent

def _runner_overhead(config):
    """(the overhead of a runner that the config holds or the shipped one, whether it was measured).

    A failed calibration writes a pair of fallback figures into the config. `artifact_upgrade.py` takes the same pairs for no measurement.
    A fallback figure without its partner was not measured either.
    """
    from config_loader import get_token_saver_config
    from context_calibration import (
        FALLBACK_ORCHESTRATOR_OVERHEAD,
        FALLBACK_RUNNER_OVERHEAD,
        LEGACY_FALLBACK_OVERHEADS,
    )
    given = get_token_saver_config(config)
    figures = (str(given[f"token_saver_{name}_overhead"]).strip() for name in ("runner", "orchestrator"))
    runner, orchestrator = (int(figure) if figure.isdecimal() else 0 for figure in figures)
    pairs = dict([(FALLBACK_RUNNER_OVERHEAD, FALLBACK_ORCHESTRATOR_OVERHEAD), LEGACY_FALLBACK_OVERHEADS])
    return runner or FALLBACK_RUNNER_OVERHEAD, runner > 0 and not (runner in pairs and orchestrator in (0, pairs[runner]))


def o_overhead(lines, i, env):
    """The figures of the config in the two slots of the overhead line, for both versions, and the window of each task that a subagent runs."""
    from config_loader import get_window_overhead
    from dispatch_model_override import WINDOW_K
    config = env.config if isinstance(env.config, dict) else {}
    given = {"window": get_window_overhead(config), "ceiling": _runner_overhead(config)}
    text = lines[i]
    for name, (tokens, measured) in given.items():
        text = text.replace(f"{{run:overhead_{name}}}", f"{tokens:,}{'' if measured else ' (uncalibrated)'}")
    windows = []
    for task in env.session["tasks"] if env.session["mode"] == "DELEGATED" else ():
        window = WINDOW_K.get(str(task["agent"]).lower())
        if window and not task.get("runs_in"):
            windows.append(f"task {task['number']} ({task['agent']}) {f'{window / 1000:g}M' if window >= 1000 else f'{window:g}K'}")
    if windows:
        text = f"{text.rstrip().removesuffix('.')}. Windows of this session: {', '.join(windows)}."
    env.rec.names(env.tmpl, lines[i], "derived")
    return [sub_line(text, env)], 1


# ---------------------------------------------------------------- the plan levels that a session may close

def o_close_status(lines, i, env):
    """The item `Update plan status` with the files whose status this session sets. The last session has the highest number."""
    if env.version == 1:
        return None
    _inner, count = read_pair(lines, i)
    consume(env, lines, i, count, "derived")
    ends_sprint = env.session["number"] == max(session["number"] for session in env.sprint["sessions"])
    ends_plan = ends_sprint and env.sprint["number"] == max(sprint["number"] for sprint in env.spec["sprints"])
    name = session_id(env.spec, env.sprint, env.session)
    levels = (("Sprint Plan", f"{env.spec['abbrev']}-S{env.sprint['number']:02d}-Sprint-Plan.md", ends_sprint),
              ("Master Plan", f"{env.spec['abbrev']}-Master-Plan.md", ends_plan))
    files = [code(f"{name}-Orchestration.md"), code(f"{name}-Recovery.md"), *(f"the {level} {code(file)}" for level, file, ends in levels if ends)]
    later = [f"of the {level}" for level, _file, ends in levels if not ends]
    rest = f". A later session closes the rest, so leave the status {_joined(later)} as it is" if later else ""
    return [lines[i], f"- [ ] **Update plan status** — set the status of these files to COMPLETE: {_joined(files)}{rest}", lines[i + count - 1]], count


# ---------------------------------------------------------------- effects, gates and costs

COST_HEADER = ("Gate", "Task", "Effect", "Expected", "Per Launch", "In Total")


def _told(text, plan, place, root, task=None, commands=""):
    """A text of the plan on one line with its values, or "" without one.

    With `spans` in `commands` each text between backticks is a command. With `all` a text without backticks is one too.
    """
    if not isinstance(text, str) or not text.strip():
        return ""
    parts = re.split(r"(`[^`]+`)", text) if commands else [text]
    whole = commands == "all" and len(parts) == 1
    return " ".join("".join(plan_text(part, plan, place, root, whole or k % 2 == 1, task) for k, part in enumerate(parts)).split())


def _place_of(effect, task_name):
    return f"{task_name}, `effects`, step {effect.get('step')}"


def _effect_name(effect, plan, place, root, task):
    return f"step {effect.get('step')}, {effect.get('kind')}, {_told(effect.get('target'), plan, f'{place}: `target`', root, task)}"


def t_effects(lines, i, env):
    """One line for each effect of the task, without its absent parts."""
    from scaffold_plan import _rows, _spec_strings
    effects = [] if env.version == 1 else _rows(env.typed_task, "effects")
    if not effects:
        return None
    _inner, count = read_pair(lines, i)
    consume(env, lines, i, count, "derived")
    plan, task, root, out = env.typed_plan, env.typed_task, env.project_root, []
    for effect in effects:
        place = _place_of(effect, task_id(env.spec, env.sprint, env.session, env.task))

        def told(key, text, commands="", place=place):
            return _told(text, plan, f"{place}: `{key}`", root, task, commands)

        costs = [f"{label} {cost}" for label, key in (("expected", "cost_expected"), ("per launch", "cost_per_launch"), ("in total", "cost_total"))
                 if (cost := told(key, effect.get(key)))]
        before = [text for row in _spec_strings(effect.get("before")) if (text := told("before", row, "spans"))]
        parts = [_effect_name(effect, plan, place, root, task)]
        parts += [f"{label} {text}" for label, text in (
            ("approval", told("approval", effect.get("approval"))), ("", ", ".join(costs)), ("before:", ", ".join(before)),
            ("undo:", told("undo", effect.get("undo"), "spans")), ("log:", told("log", effect.get("log"))),
            ("control:", told("control", effect.get("control"), "all"))) if text]
        out.append(f"**Effect:** {'; '.join(' '.join(part.split()) for part in parts)}")
    return [lines[i], *out, lines[i + count - 1]], count


def _paid_rows(env, sprint, session):
    """[(gate as typed, task id, name of the effect, {key: (number, unit)}, {key: cost as typed})] for each effect of a typed session that costs something."""
    from scaffold_plan import (
        COST_KEYS,
        _cost_unit,
        _costs_none,
        _has,
        _is_text,
        _numbered_id,
        _rows,
    )
    plan, rows = env.typed_plan, []
    for task in _rows(session, "tasks"):
        name = printed_ids(_numbered_id({"plan": plan, "sprint": sprint, "session": session}, task), plan)
        for effect in _rows(task, "effects"):
            if effect.get("kind") not in ("paid", "live") and (_costs_none(effect) or not _has(effect, "cost_expected")):
                continue
            place, costs, typed = _place_of(effect, name), {}, {}
            for key in COST_KEYS:
                if not (unit := _cost_unit(effect.get(key))):
                    raise ValueError(f"{place}: `{key}` is {effect.get(key)!r}, and nobody can add it. Type one number and one unit, such as `3 USD`")
                typed[key] = " ".join(effect[key].split())
                costs[key] = Decimal(typed[key].split()[0]), unit
            gate = effect["approval"] if _is_text(effect.get("approval")) else "-"
            rows.append((gate, name, _effect_name(effect, plan, place, env.project_root, task), costs, typed))
    return rows


def _sum(rows, key):
    """The sum of one cost over the rows of `_paid_rows`. The longest spelling of the unit stands for all of them."""
    costs = [row[3][key] for row in rows]
    return f"{format(sum(number for number, _unit in costs).normalize(), 'f')} {max((unit for _number, unit in costs), key=len)}"


def _at_most(rows):
    return f"{_sum(rows, 'cost_expected')} expected, {_sum(rows, 'cost_total')} at most"


def o_gates(lines, i, env):
    """The gate rows of the Orchestration with the costs behind each gate and one row for each paid effect, or the open rows of the Recovery file."""
    from scaffold_plan import _rows
    gates = [] if env.version == 1 else _rows(env.typed_session, "gates")
    if not gates:
        return None
    if env.tmpl == "recovery":
        inner, _count = read_pair(lines, i)
        # The run fills the slots of the example row, so each gate keeps them.
        head, _rule, *example = [split_row_cells(line) for line in inner if line.startswith("|")] or ([], [])
        slots = {name.lower(): cell for name, cell in zip(head, example[0] if example else ["-"] * len(head))}
        return filled_pair("User-Action Gate", lines, i, env, [{**slots, "gate": gate.get("id"), "status": "OPEN"} for gate in gates])
    paid, rows = _paid_rows(env, env.typed_sprint, env.typed_session), []
    for gate in gates:
        place = f"{session_id(env.spec, env.sprint, env.session)}, gate {gate.get('id')}"

        def told(key, text, place=place):
            return _told(text, env.typed_plan, f"{place}: `{key}`", env.project_root)

        behind, hands = [row for row in paid if row[0] == gate.get("id")], told("hands", gate.get("hands"))
        if behind:
            effects = f"the {len(behind)} paid effects" if len(behind) > 1 else "the paid effect"
            hands = f"{hands.removesuffix('.')}. Cost of {effects} behind this gate: {_at_most(behind)}"
        answers = [(told("value", row.get("value")), row.get("allows") == "yes", told("then", row.get("then"))) for row in _rows(gate, "outcomes")]
        silent = next((then for value, _allows, then in answers if value == "no answer"), "") or "stop, and ask again"
        answers = [row for row in answers if row[0] != "no answer"]
        rows.append({
            "gate": gate.get("id"), "blocks task": told("before", gate.get("before")), "hands the user": hands,
            "allowed answers": "; ".join(f"{value}{' (allows the work)' if allows else ''}" for value, allows, _then in answers),
            "after the answer": "; ".join(f"{value}: {then}" for value, _allows, then in answers),
            "no answer": f"{silent.removesuffix('.')}. The gate stays `OPEN`"})
    out, count = filled_pair("User-Action Gate", lines, i, env, rows)
    if paid:
        table = [(*row[:3], *row[4].values()) for row in paid]
        table.append(("Total", "-", "-", _sum(paid, "cost_expected"), "-", _sum(paid, "cost_total")))
        out[-1:-1] = ["", "Costs of the paid effects of this session:", "", table_row("Costs", COST_HEADER, COST_HEADER), "|---" * len(COST_HEADER) + "|",
                      *(table_row("Costs", COST_HEADER, row) for row in table)]
    return out, count


def m_costs(lines, i, env):
    """One row for each paid effect of the plan, and their sum over all sessions."""
    if env.version == 1:
        return None
    from plan_fields import version_of
    from scaffold_plan import _rows
    plan = env.typed_plan
    paid = [row for sprint in _rows(plan, "sprints") for session in _rows(sprint, "sessions") if version_of(plan, session) == 2
            for row in _paid_rows(env, sprint, session)]
    rows = [{"effect": name, "task": task, "approval": gate,
             "cost": f"{typed['cost_expected']} expected, {typed['cost_per_launch']} per launch, {typed['cost_total']} at most"}
            for gate, task, name, _costs, typed in paid]
    if paid:
        rows.append({"effect": "Total", "task": "all sessions", "cost": _at_most(paid), "approval": "-"})
    return filled_pair("Paid Effects", lines, i, env, rows)


# ---------------------------------------------------------------- the turns, and where the next dispatch starts

def stop_lines(task, plan, place, root=None):
    """One line for each planned end of a dispatch before the last step of a typed task: its step, what it leaves, and where the next one starts."""
    from scaffold_plan import _rows, is_int
    last, ends = len(_rows(task, "steps")), {}
    for stop in _rows(task, "stops"):
        if is_int(step := stop.get("after_step")) and 1 <= step < last:
            ends.setdefault(step, []).append(_told(stop.get("leaves"), plan, f"{place}, `stops`, step {step}: `leaves`", root, task))
    return [f"**Stop after step {step}:** dispatch {n} ends here and leaves: {'; '.join(filter(None, left)).removesuffix('.') or '-'}. "
            f"Dispatch {n + 1} starts with step {step + 1}: the same runner gets a message, or past its size ceiling a fresh runner reads these files"
            for n, (step, left) in enumerate(sorted(ends.items()), 1)]


def command_lines(env):
    """The two sections of a task file in which the build adds commands, as the handlers of the render write them. The header stands in front of both."""
    from render_checks import t_checks, up_of
    from render_landed import landed_lines
    from scaffold_plan import _rows
    kept, key = vars(env.rec).setdefault("kept", {}), ("commands", env.sprint["number"], env.session["number"], env.task["number"])
    if key not in kept:  # a document renders several times, and its commands stay the same
        before = landed_lines(env, up_of(env)) if _rows(env.typed_task, "steps") else []
        checks, _count = t_checks(["<!-- from: checks -->", "<!-- /from: checks -->"], 0, env) or ([], 0)
        kept[key] = ["## Execution Steps", *before, "", "## Verification Commands", "", *checks]
    return kept[key]


def t_turns(lines, i, env):
    """The turn estimate with its counted terms, and with more than one dispatch the lines of `stop_lines`."""
    if env.version == 1:
        return None
    from plan_limit_rules import turn_count
    _inner, count = read_pair(lines, i)
    consume(env, lines, i, count, "derived")
    up = {"plan": env.typed_plan, "sprint": env.typed_sprint, "session": env.typed_session, "task": env.typed_task}
    result, terms = turn_count(up, command_lines(env))
    line = f"**Turn estimate:** about {result.total} tool calls ({terms}), in {result.dispatches} dispatch{'es' if result.dispatches > 1 else ''}"
    stops = stop_lines(env.typed_task, env.typed_plan, task_id(env.spec, env.sprint, env.session, env.task), env.project_root)
    return [lines[i], line, *stops, lines[i + count - 1]], count
