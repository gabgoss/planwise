"""The numbered steps of a task file, each with its reads, its runs and its failure branch.

`scaffold_render.py` puts the handlers of `TASK_STEPS` into the list of the task file. This module imports nothing from `scaffold_render`.

* `t_steps` writes the pair `steps` of a task of version 2. One line before step 1 gives the branch of each step without its own. Each step
  has its text, the lines of `STEP_LINES`, and then the body text `step <n>` of the document. It returns None for a task without `steps`.
* `STEP_LINES` holds the lines below the text as (label, function), in the order in which a step shows them. A function takes
  `(env, up, n, step)`, where `up` is what `up_of` returns and `n` the number of the step, and it returns a list of entries. An entry is a
  text, also one of several lines. A label without an entry prints nothing. Two rows with one label print one line, at the place of the first
  row, so another script adds its own function to the list.
* `step_lines(env, up, n, step)` gives the lines of one step, and `failure_line(env)` the line before step 1.
* `labelled(label, entries)` gives the lines of one label, and `shown_command(command, before, after)` the entry for a command, or with
  `noun` for another text. One of several lines gets a fence.

A field names a step by the place in the list, from 1. A text whose fence never closes, a step without a text and a body text for a step
that the task lacks raise a ValueError. A step that only the orchestrator may check says so. The controls of a verdict stand in no line, because the runner must not see their answers.
"""

import re
import sys
import textwrap

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from render_checks import (
    _built_place,
    _command,
    _expected,
    _own_command,
    _placed,
    rooted,
    up_of,
)
from render_landed import (
    landed_lines,
    picked_lines,
)
from render_reload import (
    reload_lines,
)
from render_rows import (
    H,
    consume,
    item_text,
    plan_text,
    printed_ids,
    read_pair,
    task_id,
)
from render_rules import body_of, other_repositories
from render_tables import code
from render_waits import saved_text, step_command, wait_note

FULL_READ = "Read each cross-repository target in full before any fix reasoning."
LEAVE_FILES = "Leave the edited files as they are, and name each one with what is done and what is missing."
# The first line of a fence, also behind the marks of a list. A backtick behind the first run makes it a code span.
FENCE_OPEN_RE = re.compile(r"\s*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)*(?:(`{3,})[^`\r\n]*|(~{3,})[^\r\n]*)")
FENCE_CLOSE_RE = re.compile(r"\s*(`{3,}|~{3,})\s*")


# ---------------------------------------------------------------- texts inside a list

def _place(env, n):
    return f"{task_id(env.spec, env.sprint, env.session, env.task)}, step {n}"


def _told(env, n, key, text, command=False):
    """A text of a step with its values, on one line."""
    return " ".join(plan_text(str(text), env.typed_plan, f"{_place(env, n)}, `{key}`", env.project_root, command, env.typed_task).split())


def _typed(env, n, key, text):
    """A text of a step with its values and with each of its lines."""
    return plan_text(str(text), env.typed_plan, f"{_place(env, n)}, `{key}`", env.project_root, task=env.typed_task).replace("\r\n", "\n").strip("\n")


def _indented(lines, pad):
    return [f"{pad}{line}" if line.strip() else "" for line in lines]


def block_lines(text, place):
    """The lines of a longer text without empty lines around them. A fence that never closes raises a ValueError, because it would hide the rest of the file."""
    lines, opened = textwrap.dedent("\n".join(text.splitlines())).strip("\n").split("\n"), ""
    for line in lines:
        if not opened:
            opened = next(filter(None, mark.groups()), "") if (mark := FENCE_OPEN_RE.fullmatch(line)) else ""
        elif (mark := FENCE_CLOSE_RE.fullmatch(line)) and mark[1].startswith(opened):
            opened = ""
    if opened:
        raise ValueError(f"{place}: the fence `{opened}` never closes. Add its last line")
    return lines


def labelled(label, entries):
    """The list item of one label: a single entry behind it, or one item below it for each entry."""
    if not entries:
        return []
    if len(entries) == 1 and "\n" not in entries[0]:
        return [f"- **{label}:** {entries[0]}"]
    out = [f"- **{label}:**"]
    for entry in entries:
        first, *rest = entry.split("\n")
        out += [f"  - {first}", *_indented(rest, "    ")]
    return out


def shown_command(command, before="", after="", noun="command"):
    """The entry for a command or another text, with words before and behind it. One of several lines stands unchanged in a fence below the words."""
    if "\n" not in command:
        return f"{before}{code(command)}{after}"
    fence = "`" * max(3, 1 + max(map(len, re.findall(r"`+", command)), default=0))
    return "\n".join([f"{before}the {noun} below{after}", "", fence, *command.split("\n"), fence])


# ---------------------------------------------------------------- the lines below the text

def performs(env, _up, _n, step):
    """The id and the full statement of each covered item."""
    from scaffold_plan import _spec_strings
    names = dict.fromkeys(name.strip() for name in _spec_strings(step.get("covers")))
    return [f"{name}: {item_text(name, env.typed_plan, env.project_root)}" for name in names]


def reads(env, _up, n, step):
    """Each read with its part and its purpose, how the step uses it, and what the step does when the file does not exist."""
    from scaffold_plan import _is_text, _rows
    out = []
    for read in _rows(step, "reads"):
        if not _is_text(read.get("path")):
            continue
        part, purpose = (_told(env, n, "reads", read[key]) if _is_text(read.get(key)) else "" for key in ("part", "for"))
        word = {"search": " (search it, do not read it whole)", "run": " (run it, do not read it)", "copy": " (copy it, do not read it)"}.get(read.get("use"), "") if _is_text(read.get("use")) else ""
        absent = f"; when the file does not exist: {_told(env, n, 'reads', read['if_absent'])}" if _is_text(read.get("if_absent")) else ""
        out.append(f"{code(_told(env, n, 'reads', read['path']))}{f' {part}' if part else ''}{word}{f': {purpose}' if purpose else ''}{absent}")
    return out


def _change_step(change, up):
    """The number of the step that makes a change: the typed one, or the only step that reads each file of `home`, or the first one that writes one of them."""
    import scaffold_plan as sp
    from plan_change_rules import _change_steps
    if sp.is_int(change.get("step")):
        return change["step"]
    task, homes = up["task"], [out["path"] for out in sp._home_outputs(change, up["task"], up)]
    reading = [n for n, step in enumerate(sp._rows(task, "steps"), 1) if homes and all(
        any(sp._is_text(read.get("path")) and sp._same_file(read["path"], path, up) for read in sp._rows(step, "reads")) for path in homes)]
    return reading[0] if len(reading) == 1 else min(_change_steps(change, task, up), default=None)


def _changes_of(up, n):
    from scaffold_plan import _rows
    return [change for change in _rows(up["task"], "changes") if _change_step(change, up) == n]


def _test(text, env, n):
    """The test of a case: a check of the task, or the name of a test."""
    text = _told(env, n, "cases", text)
    return f"check {text}" if re.fullmatch(r"C\d+(?:\.\d+)?", text) else f"test {code(text)}"


def _not_here(up):
    """The ids of the checks that the orchestrator runs."""
    from plan_output_rules import _check_ids
    from scaffold_plan import _rows
    return {name for row in _rows(up["task"], "criteria") for name, check in zip(_check_ids(row, up["task"]), _rows(row, "checks"), strict=True) if check.get("owner") == "orchestrator"}


def first_failures(env, up, n, _step):
    """The tests of a repair, which must fail before the edit."""
    from scaffold_plan import _is_text, _rows
    tests = [_test(case["test"], env, n) for change in _changes_of(up, n) if change.get("kind") == "repair" for case in _rows(change, "cases")
             if case.get("kind") == "fails" and _is_text(case.get("test")) and not re.match(r"\s*none\b", str(case.get("given")), re.IGNORECASE)]
    others = {f"check {name}" for name in _not_here(up)}
    return [f"before the edit, the {test}, which must fail{'. The orchestrator runs it' if test in others else ''}" for test in dict.fromkeys(tests)]


def step_checks(_env, up, _n, step):
    """The ids of the checks that the step runs, and apart from them those of the orchestrator. The id of a criterion stands for all of its checks,
    and `lint` for the lint gates of the build."""
    from plan_output_rules import _check_ids
    from scaffold_plan import _criterion_id, _rows, _spec_strings
    criteria = {_criterion_id(row, up["task"]): _check_ids(row, up["task"]) for row in _rows(up["task"], "criteria")}
    names = dict.fromkeys(name for text in _spec_strings(step.get("checks")) for name in criteria.get(text.strip()) or [text.strip()])
    others = _not_here(up)
    own, apart = ([name for name in names if name != "lint" and (name in others) == is_other] for is_other in (False, True))

    def told(ids):
        return f"check{'s' if len(ids) > 1 else ''} {', '.join(ids)}"

    return [*([told(own)] if own else []), *(["each lint gate of the After block"] if "lint" in names else []),
            *([f"not here: {told(apart)}, because the orchestrator runs {'them' if len(apart) > 1 else 'it'}"] if apart else [])]


def step_runs(env, up, n, step):
    """Each command with what it must return, and with the folder, the shell and the tool of its own. A long one that an earlier step has run reads the saved output."""
    from scaffold_plan import _is_text, _rows, _spec_strings
    out, runs = [], _rows(step, "runs")
    for k, run in enumerate(runs, 1):
        if not _is_text(run.get("command")):
            continue
        place = f"{_place(env, n)}, `runs`"
        own = "".join(f", {word} {code(value)}" for key, value in _placed(run, place, env) for word in ["in the folder" if key == "folder" else "in the shell"])
        tool = f", with {_told(env, n, 'runs', run['tool'])}" if _is_text(run.get("tool")) else ""
        expect = _expected([_told(env, n, "runs", text) for text in _spec_strings(run.get("expect"))])
        often = f", {run['times']} times" if type(run.get("times")) is int and run["times"] > 1 else ""
        long = step_command(env, up, n, k, len(runs))
        if long and long.reads:
            out.append(f"{saved_text(long)} → expect {expect}")
        else:
            out.append(shown_command(_own_command(run, env, place), after=f"{own}{tool}{often} → expect {expect}{wait_note(long) if long else ''}"))
    return out


def _searched(old, change, up):
    """The name that `impact_search.py` looks for when the change types no `search`: that of the definition in the file, or else the one that `old` gives."""
    import scaffold_plan as sp
    from plan_definitions import name_in, renamed
    from plan_fields import _plain
    new, homes = _plain(change["new"], up) if sp._is_text(change.get("new")) else "", {}
    for out in sp._home_outputs(change, up["task"], up):
        key = sp._file_key(_plain(out["path"], up), up)
        file = up["site"].root / key
        homes[key] = file.read_text(encoding="utf-8", errors="replace") if file.is_file() else ""
    found = sorted({own for home, text in homes.items() for own in renamed(text, home, old, name_in(old, home))}, reverse=True)
    names = [own.rpartition(".")[2] for own in found]
    if change.get("kind") == "rename":
        names = [name for name in names if not re.search(rf"\b{re.escape(name)}\b", new)]
    return names[0] if names else name_in(old, next(iter(homes), ""))


def _details(env, up, n, change):
    """What a change says behind its first line: the place, the defect, what it keeps, the search that the build chose, and the worked cases."""
    import scaffold_plan as sp
    out = []
    if sp._is_text(change.get("after")):
        out.append(f"Place: behind {code(_told(env, n, 'changes', change['after']))}")
    if sp._is_text(change.get("defect")):
        out.append(f"Defect: {_told(env, n, 'changes', change['defect'])}")
    kept = [_told(env, n, "changes", text) for text in sp._spec_strings(change.get("keeps")) if text.strip()]
    if kept and change.get("kind") != "copy":  # the table of the helpers shows what a copy keeps
        out.append(f"What stays, and where: {', '.join(text if re.match(r'none *,', text) else code(text) for text in kept)}")
    if change.get("kind") in ("rename", "change signature") and not sp._has(change, "search") and sp._is_text(change.get("old")):
        out.append(f"Search: {code(_searched(_typed(env, n, 'changes', change['old']), change, up))} as a whole word")
    for case in sp._rows(change, "cases"):
        test = f" ({_test(case['test'], env, n)})" if sp._is_text(case.get("test")) else ""
        out.append(shown_command(_typed(env, n, "cases", case.get("given")), f"Case, {case.get('kind')}: ", f" gives {_told(env, n, 'cases', case.get('result'))}{test}", "input"))
    return out


def defines(env, up, n, _step):
    """Each change of the step: its old and its new text, its home and its details."""
    import scaffold_plan as sp
    out = []
    for change in _changes_of(up, n):
        texts = [(label, _typed(env, n, "changes", change[key])) for label, key in (("Old text", "old"), ("New text", "new")) if sp._is_text(change.get(key))]
        is_long = any("\n" in text for _label, text in texts)
        name = "" if is_long or not texts else " " + " \u2192 ".join(code(text) for _label, text in texts)
        homes = ", ".join(code(_told(env, n, "outputs", home["path"])) for home in sp._home_outputs(change, up["task"], up))
        lines = [f"{change.get('kind')}{name}{f' in {homes}' if homes else ''}"]
        for detail in [*(shown_command(text, f"{label}: ", noun="text") for label, text in texts if is_long), *_details(env, up, n, change)]:
            first, *rest = detail.split("\n")
            lines += [f"- {first}", *_indented(rest, "  ")]
        out.append("\n".join(lines))
    return out


def _verdict_step(verdict, up):
    """The number of the step that gives a verdict: the source of the part with its name, or of a part that shows a verdict, or else the last step."""
    import scaffold_plan as sp
    parts = [part for out in sp._rows(up["task"], "outputs") for part in sp._rows(out, "holds")]
    named = [part for part in parts if str(part.get("name")).strip() == str(verdict.get("name")).strip()]
    sources = [source[0] for part in named or [part for part in parts if sp._gives_verdict(part)] if (source := sp._step_of(part))]
    return sources[0] if sources else len(sp._rows(up["task"], "steps"))


def verdict_words(env, up, n, _step):
    """The closed list of each verdict that the step gives, in the order of the list."""
    from scaffold_plan import _plain_words, _rows, _word_list
    out = []
    for verdict in _rows(up["task"], "verdicts"):
        if _verdict_step(verdict, up) == n and (words := _plain_words(_word_list(verdict, up))):
            out.append(f"the verdict {_told(env, n, 'verdicts', verdict.get('name'))}, one of: {', '.join(map(code, words))}")
    return out


def made_facts(env, up, n, _step):
    """Each fact that the step makes. A fact that names no step of its task is there after the last one."""
    import scaffold_plan as sp
    own, last, out = sp._numbered_id(up, up["task"]), len(sp._rows(up["task"], "steps")), []
    for fact in sp._rows(env.typed_plan, "facts"):
        made = re.fullmatch(r"(\S+)(?:\s+step\s+(\d+))?", str(fact.get("made_by")).strip())
        if not made or made[1] != own or int(made[2] or last) != n:
            continue
        command = _command(rooted(fact["command"], {"folder": ".", "shell": "bash"}, env), env, f"fact {fact.get('id')}, `command`") if sp._is_text(fact.get("command")) else ""
        counted = f": {_told(env, n, 'facts', fact['counted'])}" if sp._is_text(fact.get("counted")) else ""
        head = f"the value {code(printed_ids(str(fact.get('id')), env.typed_plan))}{counted}"
        place = "".join(f", {'in the folder' if key == 'folder' else 'in the shell'} {code(value)}" for key, value in _built_place(env))
        out.append(shown_command(command, f"{head}, from ", place) if command else head)
    return out


def failure(env, up, n, step):
    """The tries, the status and the recovery of a step with a branch of its own, or whose effect allows another number of tries than the mode."""
    from plan_price_rules import tries_of
    from scaffold_plan import _is_text
    tries = tries_of(step, n, up)
    if tries == _tries(env) and not any(step.get(key) not in (None, "") for key in ("retries", "fail_status", "if_fails")):
        return []
    recovery = _told(env, n, "if_fails", step["if_fails"]) if _is_text(step.get("if_fails")) else LEAVE_FILES
    return [f"{f'try {tries} more times' if tries else 'do not repeat the step'}, then {step.get('fail_status') or 'BLOCKED'}. {recovery}"]


STEP_LINES = [("Performs", performs), ("Reads", reads), ("Runs", first_failures), ("Runs", step_checks), ("Runs", step_runs), ("Defines", defines),
              ("Records", verdict_words), ("Records", made_facts), ("If it fails", failure)]


# ---------------------------------------------------------------- the pair

def _tries(env):
    from plan_price_rules import RETRIES
    return RETRIES.get(env.session.get("mode"), RETRIES["DIRECT"])


def failure_line(env):
    """The branch of each step without its own."""
    return f"A step with no `If it fails:` line: try {_tries(env)} more times, then BLOCKED. {LEAVE_FILES}"


def step_lines(env, up, n, step):
    """The lines of one step: its text, the labelled lines, and its text in the bodies file."""
    from scaffold_plan import _is_text
    place = _place(env, n)
    if not _is_text(step.get("text")):
        raise ValueError(f"{place}, `text`: the step says nothing. Type what the runner does in it")

    def valued(text, spot):
        return block_lines(plan_text(text, env.typed_plan, spot, env.project_root, task=env.typed_task), spot)

    first, *rest = valued(step["text"], f"{place}, `text`")
    if FENCE_OPEN_RE.fullmatch(first):  # a reader of the file sees a fence only at the start of a line
        first, rest = "Do what this block says:", ["", first, *rest]
    found = {}
    for label, source in STEP_LINES:
        found.setdefault(label, []).extend(source(env, up, n, step))
    lines = [line for label, entries in found.items() for line in labelled(label, entries)]
    if n == 1 and other_repositories(env.typed_plan, env.typed_sprint, env.typed_session, env.typed_task, env.project_root, env.config):
        lines.insert(0, f"- {FULL_READ}")
    if rest and lines:
        lines.insert(0, "")
    long = body_of(env)["fills"].get((f"step {n}", None))
    if _is_text(long):
        lines += ["", *valued(long, f"{place}, the body text `step {n}`")]
    front = f"{n}. "
    return [f"{front}{first}", *_indented([*rest, *lines], " " * len(front))]


def t_steps(lines, i, env):
    """The steps of the task, behind the line with the branch of each step without its own."""
    from scaffold_plan import _rows
    steps = [] if env.version == 1 else _rows(env.typed_task or {}, "steps")
    if not steps:
        return None
    for name, _k in body_of(env)["fills"]:
        if (number := re.fullmatch(r"step (\d+)", name)) and not (1 <= int(number[1]) <= len(steps) and name == f"step {int(number[1])}"):
            raise ValueError(f"{task_id(env.spec, env.sprint, env.session, env.task)}: the bodies file holds a text for `{name}`, and the task has the steps 1 to {len(steps)}. "
                             "Correct the number, or remove the text")
    _inner, count = read_pair(lines, i)
    consume(env, lines, i, count, "derived")
    up = up_of(env)
    out = [failure_line(env), *landed_lines(env, up)]
    for n, step in enumerate(steps, 1):
        out += [*reload_lines(env, up, n), "", *step_lines(env, up, n, step), *picked_lines(env, up, n, step)]
    return [lines[i], *out, lines[i + count - 1]], count


# The handlers of version 2, each with the opening comment of its pair.
TASK_STEPS = [H(r"<!-- from: steps -->", t_steps)]
