"""The checks of `plan_checks.py` that compare the files of a built plan with a new render of its fields copies. Each finding is an error.

* stale-block: a generated text that differs from the render: the text of a pair, a header line, the title, a heading of a session, the first status of a
  session that has not started. Also a key that two fields copies of the plan hold with two values. Then no text is compared, because nobody knows which copy is right.
* required-element: a file, a heading, a callout, a pair or a checklist item that the plan owes and that is absent or broken. It takes the list `owed` of
  `scaffold_deviations.scan`, its classes A and B for the files of version 2, and the refusals of `files_of_level` in `plan_fields_command.py`. `scan` names
  none of these, so the check looks for them itself: a check of the block `checks` (the size check, the lint and the test command among them), its owner, and
  a step that recomputes a verdict. It also reports a session folder without `Outputs/.gitkeep`, and a session folder, an Orchestration or a task file that no plan file lists.

One fault gives one finding. An absent block or element belongs to `required-element`, with nothing about what stood inside of it, and other words inside
of a pair to `stale-block`. A file with a broken block is compared again when the block is whole. `plan_item_texts.py` compares the item texts elsewhere.

Functions:

* `comparison(plan)`: a `Comparison` for both checks and for `plan_item_texts.py`, made once per run.
  - `files`: {path in the plan: `Compared`} for each file that was compared. `skipped` holds the names of the pairs that no call compared.
  - `faults`: [(path, sentence)] from `files_of_level`
  - `shapes`: {path: the lines of the render, or of the template for a file that a person fills}
  - `kept(level)`: {path: (old bytes, new bytes)} of what the command `fields` would write. It leaves a line as it is when no recorded value of its field gives it
* `missing_elements(plan)`: [`Element`], each absent one once.

What differs without an edit gives no finding: each figure of the write-back, by `keep_figures`; the change log and the date, which follow another text;
the lines and the absence of a source; and in the two reading lists the row of an output of the plan, and the task that writes a file, because both follow
whether the file stands on the disk.

A call without the bodies folder does not compare a pair that prints a body text, and says so in a note. A plan in memory is written to a temporary folder.
Its links are those of the folder that the build manifest or the config names.

What they cannot see: an Execution Input and a scaffolded Master Plan, whose words a person types; prose outside of a pair; a Recovery file of a session that
has started; an edit in the change log; and a rule or a pair that a run fills. In a plan that also holds sessions of version 1 they see neither the files above
the sessions nor the pairs of `OLD_PAIRS`, because no copy knows those sessions.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import ast
import functools
import json
import posixpath
import re
from collections import namedtuple
from collections.abc import Mapping
from difflib import SequenceMatcher
from pathlib import Path
from types import SimpleNamespace

from lint_verification_gates import SEVERITY_ERROR
from plan_texts import SAMPLE_FOLDER

MOMENTS = ("build", "review", "dispatch", "close")  # at `lint` the tree is the render itself
Comparison = namedtuple("Comparison", "fields files faults shapes differing beside_old kept")
Compared = namedtuple("Compared", "level old new skipped")
Element = namedtuple("Element", "file name message field session line")
Row = namedtuple("Row", "number text pair")  # a line of a file: its index, its text, and the name of the pair around it
Spot = namedtuple("Spot", "level kind sprint session task")

DIFFERS_RE = re.compile(r"(.+?) has another value in the fields copy of (.+) than in that of (\S+), which counts")
LACKS_RE = re.compile(r"(.+?): the fields copy of (.+) lacks the key '([^']+)'\. The value of (\S+) counts")
ROW_RE = re.compile(r"'(facts|items|answers)', (.+)")
ABSENT_RE = re.compile(r"(?:the pair `(?P<pair>[^`]+)`(?: below the heading (?P<scope>.+?))? is absent\b.*|the (?P<kind>heading|callout) (?P<name>.+) of the (?:render|template) is absent)")
CLASS_RE = re.compile(r'CLASS_[AB] (.+?) missing "(.*)"')
SESSION_ID_RE = re.compile(r"\bS\d{2,}-\d{2,}\b")
LABEL_RE = re.compile(r"\*\*([^*:]+):\*\*")
CHECK_RE = re.compile(r"(?:# |- )([^·\r\n]+?) · (?:(runner|orchestrator) · )?")
GATE_LINE_RE = re.compile(r"(Lint|Test) gate: ")
VERDICT_RE = re.compile(r"Recompute the verdict (`[^`]*`)")
RECOMPUTE_RE = re.compile(r"\bRecompute\b")
SOURCE_RE = re.compile(r", (?:lines? \d+(?:(?:, | and )\d+)*|not found today|and the file is absent)")
WRITER_RE = re.compile(r"(?:^|; )written by [^|⚠]*?(?=\s*(?:\||⚠|Choice for this file:|$))")
# The figures of a row of the reading list. A finished step takes the writer out of the row, and then the render gives the row its own figures.
FIGURES_RE = re.compile(r"(?<=\| )[\d.,]+ \| ~[\d.,]+K(?= \|)| \(plan-time estimate\)(?= \|)|, lines? \d+(?: to \d+)?(?= \|)")
BODY_PAIRS = {"task": "rules", "signoff": "objective"}  # the render reads the bodies for them, and prints another text without one
MOVING_PAIRS = ("change_log",)  # the command writes them behind another change
# What a session of version 1 gives to the files of another one: an earlier task, a file of its own, a size. No copy knows it.
OLD_PAIRS = {"prerequisite", "tasks", "stops", "depends_on", "reads", "subtotal", "window", "surface", "boundary", "overhead", "layers", "collisions", "flags", "acceptance"}

# The field behind a pair, from the object of its file on. A pair that is not here has the name of its field.
FIELDS = {
    "task": {"links": "name", "reads": "steps", "subtotal": "outputs", "checks": "criteria", "parts": "outputs", "helpers": "changes", "rules": "steps"},
    "orchestration": {"links": "name", "prerequisite": "tasks", "reads": "tasks", "strategy": "mode", "boundary": "tasks", "overhead": "tasks", "window": "tasks", "surface": "tasks",
                      "layers": "tasks", "collisions": "tasks", "criteria": "items", "census": "facts", "prompt": "tasks", "acceptance": "tasks", "coverage": "tasks",
                      "task_files": "tasks", "flags": "items", "direct_acceptance": "tasks", "exit_criteria": "items", "close_status": "tasks", "owed": "items", "commits": "tasks"},
    "recovery": {"links": "name", "steps": "tasks", "received": "items", "base": "facts", "census": "facts", "consumes": "facts", "commit_pin": "tasks"},
    "sprint": {"links": "name", "prerequisites": "sessions", "write_set": "sessions", "criteria": "items", "deliverables": "sessions", "guardrails": "items", "objective": "sessions",
               "tasks": "sessions", "key_requirements": "items", "shared": "sessions", "consumes": "facts"},
    "signoff": {"links": "name", "objective": "purpose", "criteria": "items", "anchors": "items"},
    "master": {"input_lines": "sprints", "part_lines": "sprints", "strategy": "ordering", "effects": "sprints", "deferral": "sprints", "write_sets": "sprints",
               "pairs": "parallel_pairs", "decisions": "items", "tracking": "sprints", "criteria": "items"},
}
SHARED = ("items", "facts")  # they stand in the plan and not in the object of the file
HEADERS = {"Agent": "agent", "Task ID": "number", "Output": "outputs", "Sprint Name": "name", "Mode": "mode", "Created": "created"}


# ---- the comparison

def comparison(plan):
    return plan._once("comparison with the render", lambda: _compared(plan))


def _place(plan, fields):
    """The folder of the plan in the project, for its links. A plan in memory has the one that the build manifest or the config names."""
    from plan_build import manifest_path
    from plan_typed_build import read_place
    from scaffold_plan import _plan_folder
    if plan.tree.folder:
        return plan.tree.folder
    kept = read_place(manifest_path(Path(plan.bodies_dir) / "spec.json", fields)) if plan.bodies_dir else None
    return plan.root / kept if kept else _plan_folder(fields, plan.config) or plan.root / "planwise" / "Plans" / str(fields["plan_name"])


def _levels(plan, fields):
    """The levels of `fields` whose files the copies can tell: the sessions, and in a plan of version 2 without an old session the sprints and the plan."""
    from plan_fields import _sessions, version_of
    found = [name for _at, name, _row in _sessions(fields)]
    if version_of(fields) == 2 and not _old_sessions(plan):
        found = ["PLAN", *dict.fromkeys(name.partition("-")[0] for name in found), *found]
    return found


def _old_sessions(plan):
    """The ids of the sessions of version 1 that a Sprint Plan lists. A folder that somebody added by hand is none of them."""
    from plan_checks import SESSION_FILE_RE, _id
    if not plan.old:
        return []
    plans = {posixpath.dirname(name): plan.tree.text(name) for name in plan.tree.names if name.endswith("-Sprint-Plan.md")}
    found = {at[1]: _id((int(at[2]), int(at[3]))) for name in plan.tree.names if (at := SESSION_FILE_RE.fullmatch(name))}
    typed = {own.folder for own in plan.sessions}
    return [folder for folder, name in found.items() if folder not in typed and _lists(plans.get(posixpath.dirname(folder), ""), folder, name)]


def _lists(text, folder, name):
    """Whether a Sprint Plan names a session folder of version 1, by the folder or by the id of the session."""
    return posixpath.basename(folder) in text or bool(re.search(rf"(?<!\d){name}(?!\d)", text))


def _written_by_fields(plan, fields, render, skeleton, filled):
    """What the command `fields` would write into the files of a level, by the texts of the last build. Nobody asks before the first difference."""
    import plan_build as pb
    import plan_fields_command as fc
    import scaffold_plan as sp
    from plan_run_places import former_texts
    from plan_typed_build import last_copies
    folder = plan.disk.folder
    manifest = pb.manifest_path(Path(plan.bodies_dir) / "spec.json", fields) if plan.bodies_dir else Path(folder) / "no-manifest"
    try:
        known = pb.read_manifest(manifest) if manifest.is_file() else {}
    except pb.MANIFEST_ERRORS:  # the command refuses such a manifest and names it
        known = {}
    former = former_texts(SimpleNamespace(fields=fields, copies=last_copies(folder, fields, manifest, [])), plan.bodies_dir, folder, known, lambda spec, day: render(spec, day)[1])
    return functools.cache(lambda level: fc.files_of_level(skeleton, filled, level, folder, sp.DEFAULT_TEMPLATES, fields=fields, project_root=plan.root, config=plan.config, former=former)[0])


def _compared(plan):
    import config_loader
    import plan_build as pb
    import plan_fields_command as fc
    import scaffold_plan as sp
    from plan_copies import spec_from_copies
    said, folder, notes = [], plan.disk.folder, []
    fields = spec_from_copies(folder, notes=said)
    bodies, broken = pb.load_bodies(plan.bodies_dir, fields["abbrev"]) if plan.bodies_dir else ({}, [])
    notes += [f"a bodies file cannot be read: {line}" for _group, line in broken]
    caps, _note = sp.load_name_caps(config_loader.find_config_upward(plan.root, stop_at=plan.root))

    def render(spec, day=None):
        return fc.render_plan(spec, _place(plan, fields), bodies, templates=sp.DEFAULT_TEMPLATES, project_root=plan.root, config=plan.config, caps=caps, day=day)

    skeleton, filled, _notes, errors = render(fields)
    if errors:
        raise ValueError(f"the fields copies give no plan: {'; '.join(errors)}. Correct the fields files, and build the plan again")
    files, faults = {}, []
    shapes = {rel: text.split("\n") for rel, text in skeleton.items() if rel.endswith(".md")}
    for level in _levels(plan, fields):
        held, wrong, _said = fc.files_of_level(skeleton, filled, level, folder, sp.DEFAULT_TEMPLATES, fields=fields, project_root=plan.root, config=plan.config)
        faults += [tuple(line.split(": ", 1)) for line in wrong]
        for rel, (old, new) in held.items():
            if rel not in skeleton or fc.filled_by_hand(rel, old.decode("utf-8")):
                shapes[rel] = _template_of(rel)
                continue
            files[rel] = Compared(level, old.decode("utf-8"), new.decode("utf-8"), _open_pairs(rel, filled[rel], bool(plan.bodies_dir)))
    for rel in {rel for rel, _fault in faults} - set(shapes):
        if rel.endswith(".md"):
            shapes[rel] = _template_of(rel)
    if waits := sum(len(row.skipped) for row in files.values()) if not plan.bodies_dir else 0:
        notes.append(f"stale-block did not compare {waits} pair{'s' if waits > 1 else ''} that print{'' if waits > 1 else 's'} a text of the bodies files, because the call names no bodies folder")
    plan.notes += [line for line in notes if line not in plan.notes]
    return Comparison(fields, files, list(dict.fromkeys(faults)), shapes, [row for line in said if (row := _differing(line))], bool(_old_sessions(plan)),
                      _written_by_fields(plan, fields, render, skeleton, filled))


def _template_of(rel):
    """The lines of the template of a file that a person fills."""
    import scaffold_deviations as sd
    from scaffold_plan import DEFAULT_TEMPLATES
    return sd._owed_body(Path(DEFAULT_TEMPLATES), "scaffolding-master" if rel.endswith("-Master-Plan.md") else "ei").split("\n")


def _open_pairs(rel, text, has_bodies):
    """The names of the pairs whose text waits for a body, so nobody compares them."""
    from plan_fields_pairs import FILL_RE
    from plan_writeback import pair_names
    lines = text.split("\n")
    names = pair_names(lines)
    found = {name for line, name in zip(lines, names, strict=True) if name and FILL_RE.search(line)}
    return found if has_bodies else found | ({BODY_PAIRS.get(_kind_of(rel))} & set(names))


def _kind_of(rel):
    from scaffold_plan import file_kind
    base = posixpath.basename(rel)
    return "signoff" if base.endswith("-Sprint-Signoff.md") else "ei" if "-Execution-Input" in base else file_kind(rel)


def _differing(line):
    """(the field, the sessions with another value or without one, the session whose value counts) of a note of `plan_copies.py`, or None."""
    if found := DIFFERS_RE.fullmatch(line):
        what, others, first = found.groups()
    elif found := LACKS_RE.fullmatch(line):
        what, others, first = f"{found[1]}: the key '{found[3]}'", found[2], found[4]
    else:
        return None
    where, _colon, key = what.partition(": ")
    row = ROW_RE.fullmatch(key)
    name = f"{row[1]}[{_plain_name(row[2])}]" if row else key.removeprefix("the key ").strip("'")
    return (f"plan.{name}" if where == "the plan" else f"{where.removeprefix('the sprint ')}.{name}"), others.split(", "), first


def _plain_name(text):
    """The id in a mark of `plan_copies.py`, which is JSON."""
    try:
        value = json.loads(text)
    except ValueError:
        return text
    return value if isinstance(value, str) else " ".join(str(one) for one in value if one) if isinstance(value, list) else text


# ---- the object behind a file

def _spot(plan, rel, level):
    """The `Spot` of a plan file: its kind, and the indexes of its sprint, its session and its task in the merged spec."""
    from plan_checks import TASK_FILE_RE
    from scaffold_plan import _rows
    fields = comparison(plan).fields
    base, kind = posixpath.basename(rel), _kind_of(rel)
    numbers = [int(part) for part in re.findall(r"\d+", level)] if level != "PLAN" else []
    sprint = next((k for k, row in enumerate(_rows(fields, "sprints")) if numbers and row.get("number") == numbers[0]), None)
    sessions = _rows(fields["sprints"][sprint], "sessions") if sprint is not None else []
    session = next((k for k, row in enumerate(sessions) if len(numbers) > 1 and row.get("number") == numbers[1]), None)
    number = TASK_FILE_RE.fullmatch(base) if kind == "task" else None
    task = next((k for k, row in enumerate(_rows(sessions[session], "tasks")) if number and row.get("number") == int(number[1])), None) if session is not None else None
    return Spot(level, kind, sprint, session, task)


def _task_at(plan, spot, k):
    return comparison(plan).fields["sprints"][spot.sprint]["sessions"][spot.session]["tasks"][k]


def _path(spot, field):
    """The path of a field, from the task or the session of a file on, because the key `session` of a finding holds the rest."""
    if field.partition("[")[0] in SHARED:
        return f"plan.{field}"
    front = f"task[{spot.task}]." if spot.task is not None else "" if spot.session is not None else f"sprint[{spot.sprint}]." if spot.sprint is not None else "plan."
    return front + field


def _check_path(plan, spot, name, more=""):
    """The path of a typed check of the task, or of what the build takes its own check from."""
    from plan_output_rules import _check_ids
    from scaffold_plan import _rows
    if name.startswith(("lint ", "test ")):
        return "config.repos"
    task = _task_at(plan, spot, spot.task) if spot.task is not None else {}
    for k, criterion in enumerate(_rows(task, "criteria")):
        for n, one in enumerate(_check_ids(criterion, task)):
            if one == name:
                return _path(spot, f"criteria[{k}].checks[{n}]{more}")
    return _path(spot, "outputs")


def _verdict_path(plan, spot, name):
    from scaffold_plan import _rows
    fields = comparison(plan).fields
    tasks = _rows(fields["sprints"][spot.sprint]["sessions"][spot.session], "tasks") if spot.session is not None else []
    return next((f"task[{k}].verdicts[{n}].recompute" for k, task in enumerate(tasks) for n, row in enumerate(_rows(task, "verdicts")) if f"`{row.get('name')}`" == name), "tasks")


def _session_of(spot):
    return spot.level if spot.session is not None else ""


def _call(spot):
    return f"`scaffold_plan.py fields --session {spot.level}`"


# ---- the elements inside of a pair

def _bare(line):
    return re.sub(r"^(?:\s*>)+ ?", "", line)


def _rows_of(text):
    from plan_writeback import pair_names
    lines = text.split("\n")
    return [Row(k, line.removesuffix("\r"), pair) for k, (line, pair) in enumerate(zip(lines, pair_names(lines), strict=True))]


def _checks_of(rows):
    """{(block, name of the check): (its rows, whether its command stands there, its owner)}. The last row is the comment that names it."""
    found, block, first = {}, "", 0
    for k, row in enumerate(rows):
        line = _bare(row.text)
        if row.pair != "checks":
            first = k + 1
        elif label := re.fullmatch(r"\*\*(Before|After):\*\*", line.strip()):
            block, first = label[1], k + 1
        elif line.strip().startswith("```") or not line.strip():
            first = k + 1
        elif head := CHECK_RE.match(line):
            found.setdefault((block, head[1].strip()), (rows[first:k + 1], k > first or line.startswith("- "), head[2]))
            first = k + 1
    return found


def _word_of(name):
    kind = name.partition(" ")[0]
    return {"size": "the size check", "lint": "the lint command", "test": "the test command"}.get(kind, "the check")


def _without(rows, gone):
    numbers = {row.number for row in gone}
    return [row for row in rows if row.number not in numbers]


def _elements(plan, rel):
    """(the elements that a compared file lacks inside of its pairs, its rows and those of the render without these elements)."""
    file = comparison(plan).files[rel]
    old, new = _rows_of(file.old), _rows_of(file.new)
    if old == new:
        return [], old, new
    spot, found = _spot(plan, rel, file.level), {}
    first = {pair: next(row.number for row in old if row.pair == pair) for pair in {row.pair for row in old}}

    def absent(name, said, field, pair):
        found.setdefault(name, Element(rel, name, said, field, _session_of(spot), first.get(pair, 0)))

    if comparison(plan).beside_old:  # a check on the producer comes from the other session
        old = _without(old, [row for (_block, name), (rows, _command, _owner) in _checks_of(old).items() if name.startswith("producer ") for row in rows])
        old, new = ([row for row in rows if not (row.pair == "criteria" and row.text.startswith("- [ ] Each check that the build adds"))] for rows in (old, new))
    held = _checks_of(old)
    for (block, name), (rows, has_command, owner) in _checks_of(new).items():
        what = f"{_word_of(name)} `{name}`"
        there = held.get((block, name))
        if there is None or (has_command and not there[1]):
            absent(name, f"lacks {what}, which reads: {_shown(rows[0].text)}", _check_path(plan, spot, name), "checks")
            old, new = _without(old, there[0] if there else ()), _without(new, rows)
        elif owner and not there[2]:
            absent(name, f"names no owner for {what}. Write ` · {owner} · ` behind its name", _check_path(plan, spot, name, ".owner"), "checks")
            as_it_was = re.sub(rf" · {owner} · ", " · ", rows[-1].text, count=1)
            if as_it_was == there[0][-1].text:
                old, new = _without(old, there[0][-1:]), _without(new, rows[-1:])
    for row in [row for row in new if row.pair == "checks" and GATE_LINE_RE.match(_bare(row.text))]:
        kind = GATE_LINE_RE.match(_bare(row.text))[1]
        if not any(one.pair == "checks" and _bare(one.text).startswith(f"{kind} gate: ") for one in old):
            absent(f"{kind} gate", f"lacks the line about the {kind.lower()} command, which reads: {_shown(row.text)}", "config.repos", "checks")
            new = _without(new, [row])
    for row in [row for row in new if row.pair and VERDICT_RE.search(row.text)]:
        name = VERDICT_RE.search(row.text)[1]
        if not any(one.pair == row.pair and (own := VERDICT_RE.search(one.text)) and own[1] == name for one in old):
            absent(f"Recompute {name}", f"lacks the step that recomputes the verdict {name}, which reads: {_shown(row.text)}", _verdict_path(plan, spot, name), row.pair)
            new = _without(new, _item(new, row))
    return list(found.values()), old, new


def _item(rows, row):
    """The rows of a list item: its own one, and those below it that are indented deeper."""
    at, deep = rows.index(row), len(row.text) - len(row.text.lstrip())
    end = next((k for k in range(at + 1, len(rows)) if rows[k].pair != row.pair or (rows[k].text.strip() and len(rows[k].text) - len(rows[k].text.lstrip()) <= deep)), len(rows))
    return rows[at:end]


# ---- stale-block

def _shown(text, most=300):
    text = " ".join(text.split())
    return f"`{text[:most]}{'...' if len(text) > most else ''}`" if text else "an empty line"


def _settled(row):
    """What is compared of a line, without the words that the state of the project gives it."""
    text = SOURCE_RE.sub("", row.text) if row.pair in ("items", "decisions", "guardrails") else row.text
    if row.pair == "reads":
        text = FIGURES_RE.sub("", WRITER_RE.sub("", text))
    return text, bool(row.pair)


def _moves_alone(row):
    from render_links import RECOMPUTED_RE
    return row.pair in MOVING_PAIRS or row.text.startswith("**Last Updated:**") or bool(RECOMPUTED_RE.fullmatch(row.text))


def _known_to_both(plan, old, new):
    """Both lists of rows without each row of a reading list that the disk alone brings or takes: the render names an output of the plan when its file exists."""
    from plan_built_checks import _outputs_of

    def paths(rows):
        return {(row.pair, found[1]): row for row in rows if row.pair in ("reads", "surface") and (found := re.match(r"\| (?:\d+ \| )?`([^`]+)`", row.text))}

    mine, theirs = paths(old), paths(new)
    if mine.keys() == theirs.keys():
        return old, new
    planned = plan._once("planned outputs", lambda: _outputs_of(plan))
    came = [row for key, row in theirs.items() if key not in mine and key[1] in planned and (plan.root / key[1]).exists()]
    went = [row for key, row in mine.items() if key not in theirs and key[1] in planned and not (plan.root / key[1]).exists()]
    return _without(old, went), _without(new, came)


def changes_of(plan, rel):
    """[(rows of the file, rows of the render)] for each place of a compared file that differs."""
    _absent, old, new = _elements(plan, rel)
    if old == new:
        return []
    old, new = ([row for row in rows if not _moves_alone(row)] for rows in (old, new))
    old, new = _known_to_both(plan, old, new)
    skipped = comparison(plan).files[rel].skipped
    if comparison(plan).beside_old:
        skipped = skipped | OLD_PAIRS
    rows = SequenceMatcher(None, [_settled(row) for row in old], [_settled(row) for row in new], autojunk=False).get_opcodes()
    found = [(old[a:b], new[c:d]) for kind, a, b, c, d in rows if kind != "equal"]
    return [(mine, theirs) for mine, theirs in found if not skipped & {row.pair for row in (*mine, *theirs)} and any(row.text.strip() for row in (*mine, *theirs))]


def _field_of(plan, spot, mine, theirs):
    """The path of the field that prints a changed place."""
    row = next(iter(theirs or mine))
    if not row.pair:
        label = LABEL_RE.match(row.text)
        if label:
            return _path(spot, HEADERS[label[1]]) if label[1] in HEADERS else label[1]
        if row.text.startswith("#"):
            return _path(spot, "name" if not (found := SESSION_ID_RE.search(row.text)) or spot.session is not None else f"sessions[{found[0]}].name")
        return _path(spot, "omit_sections") if row.text.startswith("<!-- OMITTED: ") else _path(spot, "name")
    if row.pair == "checks" and spot.task is not None:
        ours, held = _checks_of(_rows_of(comparison(plan).files[_rel(plan, spot)].new)), {one.number for one in theirs or mine}
        for (_block, name), (rows, _command, _owner) in ours.items():
            if theirs and held & {one.number for one in rows}:
                is_comment = rows[-1].number in held and len(held & {one.number for one in rows}) == 1
                more = (".expect" if is_comment else ".command") if len(mine) == len(theirs) else ""
                path = _check_path(plan, spot, name, more)
                return path if path.endswith(more) else path.removesuffix(more)
    if spot.kind in ("task", "orchestration", "recovery", "sprint", "signoff") and row.pair == "tasks":
        return _path(spot, "tasks" if spot.session is not None else "sessions")
    if row.pair == "claims" and theirs and (found := re.match(r"\| (\S+) \|", row.text)):
        return _path(spot, f"claims[{found[1]}]")
    return _path(spot, FIELDS.get(spot.kind, {}).get(row.pair, row.pair))


def _rel(plan, spot):
    return next(rel for rel, file in comparison(plan).files.items() if file.level == spot.level and _spot(plan, rel, file.level) == spot)


def _why_not(plan):
    """Why the copies give no render, or "". Each build writes the keys `created` and `ordering`, so a copy without one of them comes from no build."""
    from scaffold_plan import SPEC_VALUE_ERRORS
    try:
        comparison(plan)
    except (OSError, *SPEC_VALUE_ERRORS) as exc:
        lost = [key for key in ("created", "ordering") if not plan.spec.get(key)]
        return " ".join(f"{type(exc).__name__}: {exc}".split()), lost
    return "", []


def _stays(plan, rel, file, mine, theirs):
    """Whether the command `fields` leaves this place as the file has it."""
    held = comparison(plan).kept(file.level).get(rel)
    if held is None:
        return False
    lines = {line.removesuffix("\r") for line in held[1].decode("utf-8").split("\n")}
    shown, given = ({row.text for row in rows if row.text.strip()} for rows in (mine, theirs))
    return shown <= lines and not given - shown <= lines


def _stale_block(plan):
    why, lost = plan._once("no render", lambda: _why_not(plan))
    if lost:
        plan.incomplete(f"the fields copies hold no {' and no '.join(lost)}, so no build wrote them, and nothing was compared")
    elif why:
        yield plan.finding(f"the fields copies give no plan, so no text was compared ({why}). Correct the fields files, and build the plan again", file=plan.tree.shown(plan.sessions[0].copy), line=1)
    if why:
        return
    made = comparison(plan)
    for field, others, first in made.differing:
        names = [first, *others]
        calls = ", ".join(f"`scaffold_plan.py fields --session {name}`" for name in names)
        copy = next((own for own in plan.sessions if own.id == others[0]), plan.sessions[0])
        yield plan.finding(f"the fields copies of {', '.join(names)} hold different values of {field}. Correct the field, and run {calls}. The texts of the plan are compared again when the "
                           "copies agree", field=field, session=others[0] if copy.id == others[0] else "", involves=names, file=plan.tree.shown(copy.copy), line=1)
    if made.differing:
        return
    for rel, file in made.files.items():
        spot = _spot(plan, rel, file.level)
        for mine, theirs in changes_of(plan, rel):
            field = _field_of(plan, spot, mine, theirs)
            reads = f"The file reads {_shown(chr(10).join(row.text for row in mine))}" if mine else "The file lacks the line"
            gives = f"the fields give {_shown(chr(10).join(row.text for row in theirs))}" if theirs else "the fields give no such line"
            line = mine[0].number + 1 if mine else _line_for(file, theirs[0])
            if _stays(plan, rel, file, mine, theirs):
                fix = f"`fields` keeps this place, because no recorded value of its field gives that. When the file is right, type its value into {field}, and run {_call(spot)}. When the fields are right, write their text into the file"
            else:
                fix = f"When the file is right, change {field}. Then run {_call(spot)}, which writes the text of the fields"
            yield plan.finding(f"a generated text differs from the fields. {reads}, and {gives}. {fix}",
                               command=(mine or theirs)[0].text.strip(), file=plan.tree.shown(rel), line=line, field=field, session=_session_of(spot))


def _line_for(file, row):
    """The line of the file at the place of a row of the render: the opening comment of its pair, or the first line."""
    lines = file.old.split("\n")
    return next((k for k, line in enumerate(lines, 1) if row.pair and line.startswith(f"<!-- from: {row.pair} -->")), 1)


# ---- required-element

def _key(name):
    """What an element is known by in each source: the id in the heading of a session, else its words without marks."""
    from render_blocks import block_name
    text = re.sub(r"^\s*- \[[ xX]\]\s+", "", name.strip())
    if name.startswith("#"):
        text = block_name(name)
    if (found := SESSION_ID_RE.search(text)) and re.match(r"Session \d", text):
        return found[0]
    label = re.match(r"\*\*(.+?)\*\*", text)
    return (label[1] if label else text).casefold()


def _spans(lines):
    """[(what a line is known by, its index, the index behind its block)] for each heading, callout, list item and pair of a file."""
    import scaffold_deviations as sd
    from plan_fields_pairs import _names, find_pairs
    from render_blocks import blocks
    out = [(_key(f"{'#' if block.kind == 'heading' else ''}{sd._name(block.kind, block.line)}"), block.start, block.end) for block in blocks(lines)]
    return out + [(f"`{pair.name}` {pair.scope}", pair.start, pair.end + 1) for pair in find_pairs(lines, _names(lines))[0]]


def _pair_key(lines, name, scope):
    """The key of an absent pair in `_spans`. A name that stands in one place needs no heading."""
    keys = [key for key, _start, _end in _spans(lines) if key.startswith(f"`{name}` ")]
    return next((key for key in keys if scope and key.endswith(f" {scope}")), keys[0] if keys else f"`{name}` ")


def _unquoted(text):
    try:
        return str(ast.literal_eval(text))
    except (ValueError, SyntaxError):
        return text


def missing_elements(plan):
    return plan._once("missing elements", lambda: _missing(plan))


def _missing(plan):
    made, found = comparison(plan), {}
    levels = {rel: file.level for rel, file in made.files.items()}

    def spot_of(rel):
        return _spot(plan, rel, levels.get(rel) or _level_of(plan, rel))

    def add(rel, key, message, field, line=0):
        found.setdefault((rel, key), Element(rel, key, message, field, _session_of(spot_of(rel)), line))

    scanned = _scanned(plan)
    known = {(rel, key) for rel, key, _shown_name, _field in scanned}
    for rel, fault in made.faults:
        absent = ABSENT_RE.fullmatch(fault)
        if not absent:
            add(rel, fault, f"{rel}: {fault}. Put it back, or build the plan again", "")
        elif absent["pair"]:
            field = _path(spot_of(rel), FIELDS.get(spot_of(rel).kind, {}).get(absent["pair"], absent["pair"]))
            key = _pair_key(made.shapes[rel], absent["pair"], _unquoted(absent["scope"] or ""))
            add(rel, key, f"{fault}. Put its two comments back, and run {_call(spot_of(rel))}, which writes the text between them", field)
        else:
            name = _unquoted(absent["name"])
            key = _key(f"#{name}" if absent["kind"] == "heading" else name)
            key = SESSION_ID_RE.fullmatch(name)[0] if SESSION_ID_RE.fullmatch(name) else key
            if plan.bodies_dir or (rel, key) in known or rel not in made.files and rel not in _rendered(made):
                add(rel, key, f"{fault}. Put the {absent['kind']} back with the words of the template", "")
            else:
                plan.incomplete(f"{rel} lacks the {absent['kind']} {name!r}, and only the bodies folder says whether a body text took its place")
    for rel, key, shown, field in scanned:
        add(rel, key, f'the file lacks "{shown}", which the template requires. Put the block back{", or name it in `omit_sections` with the reason" if spot_of(rel).kind == "task" else ""}', field)
    for rel in made.files:
        for one in _elements(plan, rel)[0]:
            found.setdefault((rel, one.name), one._replace(message=f"the file {one.message}. Run {_call(spot_of(rel))}, which writes it again"))
        for shown in _lost_steps(made, rel):
            add(rel, _key(shown), f"the file lacks the step {_shown(shown)}. Put it back with the words of the template", "")
    outer = {rel: [span for span in _spans(made.shapes[rel])] for rel in {rel for rel, _key_ in found} if rel in made.shapes}
    return [one for (rel, key), one in found.items() if not _inside_another(made, rel, key, outer.get(rel, ()), found)]


def _rendered(made):
    """The files that the render writes and that a fault kept from the comparison."""
    from plan_fields_command import filled_by_hand
    return {rel for rel, _fault in made.faults if rel in made.shapes and not filled_by_hand(rel, "\n".join(made.shapes[rel]))}


def _lost_steps(made, rel):
    """The checklist items outside of a pair that recompute a value and that the file lacks."""
    import scaffold_deviations as sd
    from plan_fields_pairs import _names, find_pairs, outside

    def steps(lines):
        return {sd._name("item", line): line for line in outside(lines, find_pairs(lines, _names(lines))[0]) if re.match(r"\s*- \[[ xX]\] ", line) and RECOMPUTE_RE.search(line)}

    wanted = steps(made.shapes[rel])
    held = steps([line.removesuffix("\r") for line in made.files[rel].old.split("\n")]) if wanted else {}
    return [line.strip() for name, line in wanted.items() if name not in held]


def _inside_another(made, rel, key, spans, found):
    """Whether another finding tells of this element: its own block is absent, or it stands in a pair that `stale-block` compares."""
    place = next(((start, end) for name, start, end in spans if name == key), None)
    if place is None:
        lines = made.shapes.get(rel, [])
        place = next(((k, k + 1) for k, line in enumerate(lines) if _key(line) == key or (len(key) > 1 and line.casefold().startswith(key))), None)
    if place is None:
        return False
    for name, start, end in spans:
        if name != key and start < place[0] < end and ((rel, name) in found or (name.startswith("`") and rel in made.files and (rel, key) in found and not found[rel, key].line)):
            return True
    return False


def _level_of(plan, rel):
    """The level of a file by its folder."""
    from plan_checks import SESSION_FILE_RE, _id
    if at := SESSION_FILE_RE.fullmatch(rel):
        return _id((int(at[2]), int(at[3])))
    sprint = re.match(r"Sprint-(\d+)-[^/]*(?:/|$)", rel)
    return f"S{int(sprint[1]):02d}" if sprint else "PLAN"


def _scanned(plan):
    """[(path, key, the shown text, field)] of the elements of version 2 that `scan` names. An element with two marks stands there once."""
    import scaffold_deviations as sd
    from plan_fields import version_of
    from scaffold_plan import DEFAULT_TEMPLATES
    owed, folders = [], {own.folder for own in plan.sessions}
    whole = version_of(comparison(plan).fields) == 2
    classes = sd.scan(plan.disk.folder, sd.load_templates(DEFAULT_TEMPLATES), owed=owed, bodies_dir=plan.bodies_dir)
    rows = [(row["file"], row["command"], row["field"]) for row in owed if plan.at == "close" or not row["file"].endswith("-Summary.md")]
    rows += [(found[1], found[2], "") for _class, line in classes if (found := CLASS_RE.fullmatch(line))]
    kept, known = {}, comparison(plan).shapes
    for rel, shown, field in rows:
        folder = posixpath.dirname(rel)
        if rel not in known and "/" in rel and not folder.endswith("/Outputs"):
            continue  # a file that somebody added by hand is one finding
        if folder.removesuffix("/Outputs") in folders or (whole and folder.count("/") == 0 and "Session-" not in folder):
            kept.setdefault((rel, _key(shown)), (rel, _key(shown), shown, field))
    return list(kept.values())


def _unlisted(plan):
    """[(path, message, session)] of each session folder, Orchestration and task file that no plan file lists, and each folder without `Outputs/.gitkeep`."""
    from plan_checks import SESSION_FILE_RE, TASK_FILE_RE, _id
    made, tree = comparison(plan), plan.tree
    lost = {rel for rel, _fault in made.faults}
    folders = {}
    for name in tree.names:
        if at := SESSION_FILE_RE.fullmatch(name):
            folders.setdefault(at[1], (_id((int(at[2]), int(at[3]))), []))[1].append(name)
    typed = {own.folder for own in plan.sessions}
    for folder, (session, names) in folders.items():
        above, base = posixpath.split(folder)
        plans = [name for name in tree.names if posixpath.dirname(name) == above and name.endswith("-Sprint-Plan.md")]
        text = "\n".join(map(tree.text, plans))
        own = session if folder in typed or session in plan.old else ""
        if not (base in text if folder in typed or not own else _lists(text, folder, session)):
            if plans or not any(rel.startswith(f"{above}/") and rel.endswith("-Sprint-Plan.md") for rel in lost):
                yield folder, (f"no Sprint Plan lists the session folder {folder}. Type its session in the spec and in a fields file, and build it with `plan_build.py add-sessions`, "
                               "or remove the folder"), own
            continue
        if folder not in typed:
            continue
        known = {rel for rel in made.shapes if posixpath.dirname(rel) == folder}
        for name in names:
            is_file = posixpath.dirname(name) == folder and name not in known
            if is_file and name.endswith("-Orchestration.md"):
                yield name, f"no Sprint Plan lists the Orchestration {posixpath.basename(name)}. Remove it, or type its session in the spec", session
            elif is_file and TASK_FILE_RE.fullmatch(posixpath.basename(name)):
                yield name, f"no plan file lists the task file {posixpath.basename(name)}. Type the task in the fields file of the session and build the plan again, or remove the file", session
        if f"{folder}/Outputs/.gitkeep" not in names and f"{folder}/Outputs" not in lost:
            yield f"{folder}/Outputs", f"the folder {folder} lacks `Outputs/.gitkeep`, so git drops the empty folder. Create the file", session


def _required_element(plan):
    if plan._once("no render", lambda: _why_not(plan))[0]:
        plan.incomplete("the fields copies give no plan, as stale-block tells")
        return
    for one in missing_elements(plan):
        yield plan.finding(one.message, command=one.name, file=plan.tree.shown(one.file), line=one.line + 1, field=one.field, session=one.session)
    for path, message, session in _unlisted(plan):
        yield plan.finding(message, command=posixpath.basename(path), file=plan.tree.shown(path), field="sessions" if "-Orchestration" in path or not path.endswith(".md") else "tasks",
                           session=session)


# ---- the list

def _small_plan():
    """The merged spec of a plan with one task, as its author types it."""
    task = {"number": 1, "name": "CountRows", "title": "Count the rows", "agent": "Sonnet", "agent_reason": "One small file",
            "outputs": [{"path": "docs/rows.md", "action": "create", "adds_bytes": 400, "holds": [{"name": "## Rows", "from": "step 1", "criterion": "C1"}]}],
            "steps": [{"number": 1, "text": "Write the rows."}],
            "criteria": [{"id": "C1", "text": "The file holds the rows.", "checks": [
                {"command": "grep -c '^## Rows' docs/rows.md", "expect": ["= 1"], "fails_on": "today", "literal_from": ["## Rows"], "passes_on": "## Rows"}]}]}
    session = {"number": 1, "name": "One", "objective": "Count the rows", "mode": "DIRECT", "mode_reason": "One short task", "tasks": [task]}
    return {"spec_version": 2, "plan_name": "One", "abbrev": "ABC", "created": "2030-01-15", "ordering": "One session", "design": "none because the task states each rule",
            "items": [], "facts": [], "sprints": [{"number": 1, "name": "One", "purpose": "Count the rows", "sessions": [session]}]}


@functools.cache
def _small_tree():
    """{path: text} of that plan as the build writes it, with its fields copy."""
    import tempfile

    import plan_fields as pf
    import plan_fields_command as fc
    import scaffold_plan as sp
    fields = _small_plan()
    with tempfile.TemporaryDirectory(prefix="planwise-sample-", ignore_cleanup_errors=True) as held:
        root = Path(held).resolve()
        errors = pf.derive(fields, root, None, notes=[], config={})
        _skeleton, files, _notes, more = fc.render_plan(fields, root / "planwise" / "Plans" / fields["plan_name"], {}, templates=sp.DEFAULT_TEMPLATES, project_root=root)
        if errors or more:
            raise ValueError("; ".join([*errors, *more]))
        copy = pf.session_copy(fields, fields["sprints"][0]["sessions"][0], root=root)
    return {**files, f"{SAMPLE_FOLDER}/ABC-S01-01-Fields.json": copy}


class _Rendered(Mapping):
    """The files of the small plan with one changed text. It renders on the first look, because a call that runs no sample needs none."""

    def __init__(self, old="", new=""):
        self.change = old, new

    def _files(self):
        files = _small_tree()
        old, new = self.change
        name = next(name for name in files if name.endswith("-CountRows.md"))
        if old and files[name].count(old) != 1:
            raise ValueError(f"the sample does not hold {old!r} once")
        return {**files, name: files[name].replace(old, new)} if old else files

    def __getitem__(self, name):
        return self._files()[name]

    def __iter__(self):
        return iter(self._files())

    def __len__(self):
        return len(_small_tree())


CHECKS = (
    {"id": "stale-block", "versions": (2,), "moments": MOMENTS, "severity": SEVERITY_ERROR, "run": _stale_block,
     "bad": {"tree": _Rendered("→ expect == 1;", "→ expect == 2;")}, "good": {"tree": _Rendered()}},
    {"id": "required-element", "versions": (2,), "moments": MOMENTS, "severity": SEVERITY_ERROR, "run": _required_element,
     "bad": {"tree": _Rendered("## Execution Steps <!-- REQUIRED -->\n", "")}, "good": {"tree": _Rendered()}},
)
