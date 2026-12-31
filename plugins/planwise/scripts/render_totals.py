"""The one function that adds up a table of a plan file, and the handlers of its total lines.

`scaffold_render.py` puts each list of this module into the list of its document. This module imports `scaffold_render` only inside a function.

* `total_line(rows, noun, ...)` returns the text of a total, from the rows that the table prints.
* `added_up(rows, value)` is the number inside it. `m_sprints` of `render_links.py` gives it to the field `Total Sessions`.
* `windows_of(env, sprint, session)` returns the windows that a session takes, and `window_text(windows)` their number and the largest one.
* `session_windows(name, is_delegated, tasks)` is the one rule for the windows of a session. The write-back of the token figures takes it too.
* `with_total(handler, noun, column)` puts the total behind the table that a handler writes. A table without a row gets none.

A total holds no figure that a later step of the build measures again, except the tokens in the lines that `token_saver_derived.py` writes.
Each handler returns None for a document of version 1. The costs have their own sums in `render_tables.py`. The shared names have no total,
because the write-back copies their rows into the Sprint Plans.
"""

import sys
from collections import Counter
from decimal import Decimal

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from markdown_parser import split_row_cells
from render_rows import (
    H,
    consume,
    read_pair,
    session_id,
    table_run,
    task_id,
    typed_objects,
)
from render_tables import m_input_lines, m_items


def _figure(number):
    """A number without the zeros at its end. A sum of floats keeps the digits that somebody typed."""
    number = Decimal(str(number))
    return f"{number.normalize():f}" if number.is_finite() else str(number)


def window_text(windows):
    """The number of windows and the largest one, or "" for a single window. A window is a pair of a name and thousands of tokens."""
    if len(windows) < 2:
        return ""
    sizes = [(Decimal(str(size)), name) for name, size in windows]
    size, name = max(sizes, key=lambda row: -1 if row[0].is_nan() else row[0])
    return f"{len(windows)} windows, the largest ~{_figure(size)}K ({name})"


def added_up(rows, value=None):
    """The number of the rows, or the sum of what `value` gives for each one."""
    return sum((Decimal(str(value(row))) for row in rows), Decimal(0)) if value else len(rows)


def total_line(rows, noun, *, label="", value=None, unit="", by=None, windows=()):
    """The total of the rows of one table: `**Total: 11 deliverables** (9 create, 2 edit)`, or with a `label` the text of a field.

    It counts the rows, or adds up what `value` gives for each one. `by` gives the class of a row. With the unit `K` the number is an estimate in
    thousands of tokens. A total over several `windows` says how many there are and names the largest one.
    """
    number = added_up(rows, value)
    if number == 1 and not unit and noun != "deliverables":  # the write-back of the deliverables reads this word
        noun = noun.removesuffix("s")
    shown = f"{'~' if unit else ''}{_figure(number)}{unit}{f' {noun}' if noun else ''}"
    line = f"**{label}:** {shown}" if label else f"**Total: {shown}**"
    if by:
        line += f" ({', '.join(f'{count} {name}' for name, count in Counter(map(by, rows)).items())})"
    return f"{line} over {told}" if (told := window_text(windows)) else line


def session_windows(name, is_delegated, tasks):
    """[(name, thousands of tokens)] for each window of the session `name`. A task is (id, thousands of tokens, number of dispatches, runs in the main session).

    A task with several dispatches has no estimate for one of them, so each one counts with their mean.
    """
    main, found = [], []
    for own, size, count, is_main in tasks:
        if is_main or not is_delegated:
            main.append(size)
            continue
        if count > 1:
            size, own = (size / count).quantize(Decimal("0.1")) if size.is_finite() else size, f"{own}, the mean of its {count} dispatches"
        found += [(own, size)] * count
    return [*([(f"main session of {name}", sum(main, Decimal(0)))] if main else []), *found]


def windows_of(env, sprint, session):
    """[(name, thousands of tokens)] for each window of a session: one for each dispatch of a task, and one for all the work of the main session.

    """
    from plan_fields import version_of
    from turn_estimate import estimate
    tasks = []
    for task in session["tasks"]:
        plan, _sprint, around, own = typed_objects(env.typed_plan, sprint, session, task)
        count = estimate([], own).dispatches if own and version_of(plan, around) == 2 else 1
        tasks.append((task_id(env.spec, sprint, session, task), Decimal(str(task["estimate_k"])), count, bool(task.get("runs_in"))))
    return session_windows(session_id(env.spec, sprint, session), session["mode"] == "DELEGATED", tasks)


def with_total(handler, noun, column=None):
    """`handler` with the total of its table in front of the end of the pair. `column` names the column that holds the class of a row."""
    def fn(lines, i, env):
        made = handler(lines, i, env)
        if made is None or env.version == 1:
            return made
        out, count = made
        at = next(k for k, line in enumerate(out) if line.startswith("|"))
        rows = [split_row_cells(line) for line in out[at + 2:at + table_run(out, at)]]
        if rows:
            place = split_row_cells(out[at]).index(column) if column else 0
            out[-1:-1] = ["", total_line(rows, noun, by=(lambda row: row[place]) if column else None)]
        return out, count
    return fn


def _field(line, text):
    """A total in the line of a template field, with the comment that stands behind the field."""
    _front, mark, rest = line.partition(" <!--")
    return f"{text}{mark}{rest}"


def s_total_tokens(lines, i, env):
    if env.version == 1:
        return None
    consume(env, lines, i, 1, "derived")
    sessions = env.sprint["sessions"]
    return [_field(lines[i], total_line([task for session in sessions for task in session["tasks"]], "total across all sessions", label="Estimated Tokens",
                                        value=lambda task: task["estimate_k"], unit="K",
                                        windows=[window for session in sessions for window in windows_of(env, env.sprint, session)]))], 1


def o_total_tokens(lines, i, env):
    if env.version == 1:
        return None
    consume(env, lines, i, 1, "derived")
    return [_field(lines[i], total_line(env.session["tasks"], "tokens", label="Total Estimated", value=lambda task: task["estimate_k"], unit="K",
                                        windows=windows_of(env, env.sprint, env.session)))], 1


def s_write_set(lines, i, env):
    """The rows of `s_writeset_rows` with their total. It counts no closing file, because no task has it as an output.

    The sizes get no sum: the write-back measures them again, and the Master Plan adds up each path once.
    """
    if env.version == 1:
        return None
    from scaffold_render import s_writeset_rows
    inner, count = read_pair(lines, i)
    at = next((k for k, line in enumerate(inner) if line.startswith("| `{path/or/directory}`")), None)
    if at is None:
        raise ValueError(f"the table Write-Set: `{lines[i]}` of the template holds no example row. Add the row with `{{path/or/directory}}` to the pair")
    rows, taken = s_writeset_rows(inner, at, env)
    total = []
    if env.write_set:
        closing = " The files that closing a session changes join no total." if len(rows) > len(env.write_set) else ""
        total = ["", total_line(env.write_set, "writes", by=lambda row: row[0].get("action") or "-") + ("." if closing else "") + closing]
    return [lines[i], *inner[:at], *rows, *inner[at + taken:], *total, lines[i + count - 1]], count


# The handlers of version 2 for each document, each with the opening comment of its pair or with its field.
MASTER_TOTALS = [
    H(r"<!-- from: decisions -->", with_total(m_items, "decisions")),
    H(r"<!-- from: items -->", with_total(m_items, "items", "Kind")),
    H(r"<!-- from: input_lines -->", with_total(m_input_lines, "files")),
    H(r"<!-- from: part_lines -->", with_total(m_input_lines, "files")),
]
SPRINT_TOTALS = [
    H(r"\*\*Estimated Tokens:\*\* ~\{XX\}K", s_total_tokens),
    H(r"<!-- from: write_set -->", s_write_set),
]
ORCH_TOTALS = [H(r"\*\*Total Estimated:\*\* ~\{XX\}K", o_total_tokens)]
