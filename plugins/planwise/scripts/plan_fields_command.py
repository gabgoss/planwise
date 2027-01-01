"""The command `scaffold_plan.py fields`: it fills the generated blocks of a plan that exists, and leaves the prose alone.

    fields --spec SPEC --bodies-dir DIR --session SXX-YY|SXX|PLAN --out PLAN_DIR [--config FILE]

`SXX-YY` fills the files of a session and writes its fields copy. `SXX` fills the Sprint Plan and the Sprint Signoff and compares the Execution Input. `PLAN`
fills the Master Plan. The last two write no fields copy and record no changed value, because the run of each session does.

Each state has one outcome. All tests of all files run before the first write.

| State | Outcome |
|---|---|
| the session has version 1, or for a sprint and for `PLAN` the plan | exit 2, writes nothing |
| `load`, `derive`, `resolve` or the spec lint gives an error | exit 2, one `LINT:` line each, writes nothing |
| a field of the session, the sprint or the plan is missing, or one of its questions is open | exit 1, `FIELDS-MISSING:` and `ASK:` lines, writes nothing |
| for `PLAN` a design part that no item names | exit 2, writes nothing |
| a session of the sprint has no fields file | its last fields copy gives each text that hangs on it, and without a copy its fields count as empty. Both with one `NOTE:` line. `PLAN` refuses it |
| a call for a session, and another session lacks its fields file or a list | each text that hangs on it keeps the words of the last fields copy, with one `NOTE:` line |
| a sprint without a session | its Sprint Plan is filled |
| `--out` is not the folder that the manifest names, and that folder exists | exit 2, names both, writes nothing |
| a linked or a read-only file that the call can write | exit 2, names it, writes nothing |
| a file, folder, heading or callout of the render is absent on disk | exit 2, names it, writes nothing. An absent Execution Input or Sprint Signoff is skipped |
| an Execution Input, or a Master Plan that the scaffolding wrote | compared with its template and the conditions that hold, and never written |
| a pair is absent, doubled, nested or not closed | exit 2, names file and pair, writes nothing |
| a file is not UTF-8, or the manifest cannot be read | exit 2, names it, writes nothing |
| a file, heading or block on disk that the render drops | stays, with one `NOTE:` line |
| the text between two comments of a pair | replaced. A line that a person or a run changed is quoted in a `NOTE:` line |
| a self row, a name or a link of the render | replaced. An edited line is quoted in a `NOTE:` line |
| any other line that goes, and that no build, no field and no recorded value gave | quoted in a `NOTE:` line, up to 20 for each file, and then their number |
| a title or a header line that reads as the last build wrote it | replaced |
| one that no recorded value of its field gives, or one that is gone, and its field did not change | stays, with one `NOTE:` line that names it |
| one that no recorded value of its field gives, and its field changed | exit 2, names both values, writes nothing |
| the recorded values need more renders than the limit | as the two rows above, and the sentence says that the script did not compare them all |
| the same for a typed cell: the status of a dependency, the phase and the branches of a check | as the three rows for a header line |
| one that differs from the render, and no fields copy says what the last build wrote | replaced, with one `NOTE:` line that quotes it |
| a line in front of the title | stays |
| a status that a run moved, a cell that the close filled, a box with anything between its brackets, the `**Review:**` line, the words around a done count | stays |
| the status of a sprint and of the plan | stays |
| another status in a session that has not started, also in the tables of the plan | stays, with one `NOTE:` line |
| a filled row behind a further column, a link in its cells or a new name | is found by its numbers or its id, and stays. The further column goes, with one `NOTE:` line that quotes it |
| a filled row, a result or a marked box without a partner in the render, or a row with another number of cells than its table | exit 2, names it, writes nothing |
| the same of a task or a session that left the fields, where the render names it as the owner | goes, with one `NOTE:` line that quotes it. No other task gets its mark |
| a result whose command, folder or expected value changed | goes back to `not run`, with one `NOTE:` line that quotes it |
| the block of a session that left the sprint | stays whole, with one `NOTE:` line |
| in a Sprint Signoff each line outside of a pair | stays |
| the change log | one more row, and in the Master Plan another last line, only when another text of the file moves. A new size of a file on the disk is no such text |
| a changed field that the run of its session already recorded | the row of the log names it, from the record of changed values |
| the sentence `rather than repeating <n>` behind the table of the deliverables | its number follows the total |
| a change log that somebody wrote as a list | stays, with one `NOTE:` line, and gets no row |
| a log of a person elsewhere in the file | stays, and the log of the build moves without it |
| each other byte of the file, prose and line ends included | stays |
| a Recovery file whose `Session Status` is not `NOT_STARTED` | stays whole, and no test reads it |
| a pair of another Recovery file that differs from each text that a build and the fields gave | stays as it is, also when its field changed, with one `NOTE:` line that quotes the first other line. No figure moves in it. Each other pair follows its fields |
| a session whose Recovery file has such a pair | counts as started |
| a line of a Recovery file outside of the pairs that differs there | stays, and then no line outside of the pairs changes. It starts no session, because a person can write a note there |
| the manifest lists the file, and its bytes matched before the write | written, and the new hash is recorded directly behind the write, for the texts and then for the sizes |
| the manifest lists the file, and somebody edited it since | written, and the old hash stays. One `NOTE:` line says so when no line of the file is quoted |
| the manifest does not list the file | written. A fields copy that is new gets its hash |
| the folder has no manifest | written, and none is created |
| a write fails | records the hashes of the files that landed, by the rows about the manifest. Then exit 3 names them |
| the answers file cannot be written | exit 2, and the record of changed values is as before |
| an answer with a broken byte | exit 2, names its line, writes nothing |
| a file of the plan breaks between two rounds | exit 3, names the fault and what landed |
| a figure still moves behind the last round | exit 3, names the files that move |

Behind the fields copy the command calls `write_estimates` of `token_saver_writeback.py`, which measures the sizes and adds up the totals. The rows of this step:

| State | Outcome |
|---|---|
| a figure of the write-back in a generated text | keeps the figure of the disk in the render, and the write-back alone moves it |
| a task file of the named session | its figures move, also when the session has started |
| a task file of another session that has not started | its figures move, and no other text. A sprint and `PLAN` name no session |
| a task file of another session that has started, and its Orchestration | stay |
| a task file of a session without a fields copy, or one that the render no longer has | stays |
| an output or its size changed in the fields, and the call names a sprint or `PLAN` | the last fields copy gives the outputs, as it gives the sizes, with one `NOTE:` line that names the call for the session |
| each session of the sprint, or of the plan, has started | the Write-Set of the sprint and the sums of the Master Plan move all the same |
| the totals in the Orchestration, the Sprint Plan and the Master Plan | follow the task files. The figure of a started session and each status beside it stay |
| a place of `{size:}` inside of a pair | moves |
| the same words outside of a pair | stay |
| an Execution Input, or a Master Plan that the scaffolding wrote | stays whole |
| a table or a total that the write-back cannot read | stays, with one `NOTE:` line |
| the write-back fails | none of its files changes. The outcome is that of a failed write, and the next run finishes |
| the manifest and a file that the write-back wrote | the rows about the manifest hold, by the bytes in front of the whole run |

A file is replaced whole, so a second run after a failed write finishes the rest. The renderer and the fields take sizes from the files of the plan, so the command
computes, renders, writes and measures again until no figure moves, by `run` of `plan_fields_write.py`. A second run after a finished one changes nothing.

* `cmd_fields(args)`: the exit code of the command.
* `settle(spec, spec_path, bodies_dir, level, plan_dir, *, templates, project_root, config, copies=None)`: reads and computes the fields for a session, a sprint or `PLAN`.
  Without `copies` it reads the last fields copies. Its result holds `errors`, `notes`, `missing` and `asks` (what the level still owes), `fields` (the merged spec behind `derive`), `typed` (the one before it), `copies`, `shared` and `answers`.
* `render_plan(fields, plan_dir, bodies, *, templates, project_root, config, copies=(), changes=None, shared=None, caps=None, lacks=(), day=None)`: the whole step in memory apart from the
  comparison and the write. The outputs in `fields` get their limits, which the fields copy holds. It returns `(skeleton, filled, notes, errors)`, two maps from a path below the plan folder to its text, without and with the bodies.
* `new_files(skeleton, filled, session, plan_dir, templates)`: `(files, faults, notes)`. `files` maps each path to `(old bytes, new bytes)`, equal when nothing changes.
* `level_files(skeleton, filled, level, plan_dir, templates, *, fields, changes=None, project_root=None, config=None, former=None, recorded=())`: the same for a sprint or `PLAN`.
  `recorded` holds the rows of the record of changed values, from which the change log takes what the run of a session already told.
* `files_of_level(skeleton, filled, level, plan_dir, templates, *, fields, changes=None, project_root=None, config=None, former=None, recorded=())`: one of these two for any level, with
  each figure of the write-back as the disk has it. `render_plan` and this function are the whole step in memory. `former` is what `former_texts` of `plan_run_places.py` gives. Without it
  the call compares the files with the render, and each edited line counts as a difference. `plan_block_checks.py` asks both ways.
* `mask_figures(text, sizes=())`: the lines of a plan file with an empty place for each figure that the write-back owns: the sizes and the lines of the reading list,
  the advice for a file over a read limit, the subtotal, the `Measured` line, each estimate and total, the windows, and the places of `{size:}` that `size_forms(fields, root)` gives as `sizes`.
  A number that an author typed stays, in the same words and in the reason of a budget line too.
* `keep_figures(new, old, sizes=())`: the new text with the figures of the old one. An estimate stays in its row also when another cell of the row changed.
  A row whose file crossed a read limit stays, with the choice of the author that prints beside the advice.
* `filled_by_hand(name, text)`: whether a person fills this plan file, so that no command writes it.
* `status_rule(rels, plan_dir, filled=None)`: the function that says for a row of a table whether its status stays. `rels` holds the paths of the Recovery files.
* `is_filled(rel, text, skeleton, former, sizes)`: the names of the pairs of a Recovery file with a text that no build and no field gave, the figures of the write-back aside.
* `typed_lint(spec, args, notes)`: `(the spec that the name caps read, errors)` for `lint-spec`. With `--bodies-dir` it merges the fields files of version 2.
* `render_typed(spec, args)`: the exit code of `render --bodies-dir` for a spec of version 2, or None for another one, which the old render writes.
* `is_started(text)`: whether the status line of a Recovery file says that its session has started. A file without this line counts as started.

A check that stops with an exception refuses the call, also when a missing field of another session can be the cause.
A missing field and an open question of another session refuse nothing, nor does an open question of the planner. `PLAN` waits for all of them.
Only a file of the level that would show the missing field itself is refused with exit 2. The render holds a neutral value there, as `lacks` of `render_plan` names it.

What it cannot see: a fault that needs a field of another session which is still missing, a file that somebody writes between the last test and the write, and a figure that
somebody typed where the write-back cannot measure it. A manifest that cannot be written keeps old hashes, and the next build reports these files.
This module imports `plan_build`, `plan_fields` and `scaffold_plan` only inside its functions, because `scaffold_plan` imports this one.
"""

import argparse
import copy
import functools
import re
import sys
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from plan_run_places import (
    MOVED_RE,
    REST,
    Ids,
    former_texts,
    record_rows,
    unwritten,
    with_last_outputs,
    with_last_values,
    without_figures,
)

LEVEL_RE = re.compile(r"PLAN|S\d{2,}(?:-\d{2,})?")
PLAN = "PLAN"
STATUS_RE = re.compile(r"^\*\*Session Status:\*\*[ \t]*([^\r\n]*)", re.MULTILINE)
# The columns that the write-back fills, for the pair around their table, and the lines that hold a total, for the pair around them. "" is the text outside of the pairs.
FIGURE_COLUMNS = {"reads": ("kib", "~tokens"), "surface": ("kib", "~tokens"), "write_set": ("kib", "~tokens"), "write_sets": ("count", "kib", "~tokens"),
                  "sessions": ("est. tokens",), "tasks": ("est. tokens",)}
FIGURE_LINES = {"": ("**Estimated Tokens:**", "**Token Budget:**"), "tasks": ("**Total Estimated:**",), "surface": ("**Session surface:**",), "sessions": ("- ",),
                "window": ("**Main session window:**", "**Further files of the orchestrator:**"), "write_sets": ("**Write-set total:**",)}
WHOLE_LINES = {"": "**Measured:**", "subtotal": "**Context subtotal:**"}
CELL_LINES_RE = re.compile(r"(.*), lines? \d+(?: to \d+)?(?=,|\s*$)")
# What the render adds to a purpose while the file is over a read limit. The size alone decides it, so it is a figure too.
FIGURE_CELL_RE = re.compile(r"(?:\*\*)?~?[\d.,]*K?(?:\*\*)?|-|\u2014")
ADVICE_RE = re.compile(r"\s*(?:\u26a0 (?:PAGED|REFACTOR) \S+ \S+\s+)+Read it (?:whole with|in) `[^|]*? consider a split or refactor\.")
CHOICE_RE = re.compile(r" Choice for this file: .*$")


def is_started(text):
    """Whether a session has started, by its status line. A Recovery file without one counts as started, so nobody writes over it."""
    front = re.split(r"^## ", text, maxsplit=1, flags=re.MULTILINE)[0]
    status = STATUS_RE.search(front)
    return not (status and re.match(r"NOT[_ ]STARTED\b", status[1]))


# ---------------------------------------------------------------- the fields

def settle(spec, spec_path, bodies_dir, level, plan_dir, *, templates, project_root, config, copies=None):
    """Read, compute and check the fields for one level. The module docstring names the result."""
    import plan_build as pb
    import plan_fields as pf
    import plan_owed as owed
    import plan_typed_build as tb
    import scaffold_plan as sp
    root, folder, shared, notes = Path(project_root) if project_root else Path.cwd(), Path(bodies_dir), {}, []
    config = sp._found_config(root) if config is None else config
    new = [name for _at, name, row in pf._sessions(spec) if pf.version_of(spec, row) == 2]
    unread = [name for name in new if not (folder / f"{spec['abbrev']}-fields-{name}.json").is_file()]
    own = [name for name in new if level in (PLAN, name) or (name.startswith(f"{level}-") and name not in unread)]
    copies = tb.last_copies(plan_dir, spec, pb.manifest_path(spec_path, spec), notes) if copies is None else copies
    if level != PLAN and "-" not in level:
        with_copy = {pf._session_id(one["sprint"], one["session"]) for one in copies}
        notes += [f"{spec['abbrev']}-fields-{name}.json does not exist yet, so the files of the sprint show {'the last fields copy' if name in with_copy else 'no field'} of the session {name}"
                  for name in unread if name.startswith(f"{level}-")]
    value, twice = pf.read_json(spec_path)
    fields, faults = pf.load(spec, bodies_dir, [name for name in new if name in own or name not in unread])
    typed = copy.deepcopy(fields)
    found, crash = {"load": [*(twice if value is not None else ()), *faults]}, None
    for name, check in (("derive", lambda: pf.derive(fields, root, copies, notes=notes, config=config)),
                        ("resolve", lambda: pf.resolve(fields, config, root, notes=notes, shared=shared)),
                        ("lint_spec", lambda: sp.lint_spec(tb.lintable(fields), templates, root, config=config, notes=notes, design_parts=level == PLAN, shared=shared))):
        try:
            found[name] = check()
        except sp.SPEC_VALUE_ERRORS as exc:  # a value of the wrong type, which a later check names
            crash = crash or exc
    state = {"command": "fields", "session": level}
    errors, told = owed.sort_out(found, fields, state, None if level == PLAN else own)
    notes += told
    ready = SimpleNamespace(errors=errors, missing=state["missing"], lacks=state["lacks"], asks=[], notes=[line for line in dict.fromkeys(notes) if line != tb.VERSION_1],
                            fields=fields, typed=typed, copies=copies, shared=shared, answers=None)
    if crash and not errors and not ready.missing:
        if not ready.lacks:
            raise crash
        why = (f"a check of the fields stopped, so nobody knows what it would report ({type(crash).__name__}: {crash}). A missing field of "
               f"{', '.join(state['gone'])} can cause that, so type the fields there first")
        ready.errors = errors = [why]
    if not errors:
        ready.asks = [ask for ask in owed.open_questions(fields, root, config, state) if level == PLAN or ask.group in own]
    if not errors and not ready.missing:
        ready.typed = tb._settle(typed, fields)
        ready.answers, ready.errors = tb._answers_of(fields, ready.typed, folder, root, config, copies, only=None if level == PLAN else own, gone=state["gone"])
        ready.lacks, told = with_last_values(fields, unread, ready.lacks, copies, whole="-" not in level)
        ready.notes += [line for line in told if "-" in level or not any(f"-fields-{name}.json" in line for name in unread if name.startswith(f"{level}-"))]
        if "-" not in level:
            ready.notes += with_last_outputs(fields, copies)
    return ready


# ---------------------------------------------------------------- the figures of the write-back

def size_forms(fields, root):
    """[(the pattern of a printed line with `{size:}`, how many words it holds)] for each line that the write-back can find again.

    The same words with a number that an author typed follow as (their pattern, None), because no write-back moves that number.
    """
    from plan_writeback import MARK_RE, _pattern, _places, _typed_twins
    cache, view = SimpleNamespace(), SimpleNamespace(spec=fields, ups={}, root=Path(root) if root else Path.cwd())
    places, names = _places(cache, view)
    held = {}
    for line, _task in places:
        cited = tuple(names[int(k)] for k in MARK_RE.findall(line))
        held.setdefault(MARK_RE.sub("\ue000", line), {})[cited] = line
    forms = [_pattern(next(iter(same.values())), names) for same in held.values() if len(same) == 1]  # nobody can tell two sizes in one text apart
    return [*((form, words) for form, words in forms if words), *((form, None) for _line, form, _task in _typed_twins(cache, view))]


def _figure_rows(lines, pairs):
    """(line number, name of the pair, header, cells) of each row of a table with a column of the write-back."""
    from markdown_parser import split_row_cells
    header = None
    for k, (line, pair) in enumerate(zip(lines, pairs, strict=True)):
        if pair not in FIGURE_COLUMNS or not line.startswith("|"):
            header = None
            continue
        cells = split_row_cells(line.removesuffix("\r"))
        if header is None:
            header = [name.lower() for name in cells]
        elif len(cells) == len(header):
            yield k, pair, header, cells


def mask_figures(text, sizes=()):
    """The lines of a plan file without the figures of the write-back. The module docstring names them."""
    from markdown_parser import PLAN_TIME_FLAG
    from plan_writeback import _alone, pair_names
    pairs = pair_names(text.split("\n"))
    spots, typed = [], [hit.span() for form, words in sizes if words is None for hit in form.finditer(text)]
    for form, words in sizes:
        for hit in form.finditer(text) if words else ():
            if any(a <= hit.start() and hit.end() <= b for a, b in typed):
                continue
            if pairs[text.count("\n", 0, hit.start())] and (words > 2 or _alone(text, *hit.span())):
                spots += [hit.span(k) for k in range(1, form.groups + 1)]
    for start, end in sorted(set(spots), reverse=True):
        text = f"{text[:start]}~K{text[end:]}"
    lines = text.split("\n")
    out = list(lines)
    for k, (line, pair) in enumerate(zip(lines, pairs, strict=True)):
        if line.startswith(WHOLE_LINES.get(pair, "\n")):
            out[k] = WHOLE_LINES[pair]
        elif line.startswith(FIGURE_LINES.get(pair, "\n")):
            out[k] = without_figures(line)
    for k, pair, header, cells in _figure_rows(lines, pairs):
        shown = ["" if name in FIGURE_COLUMNS[pair] and FIGURE_CELL_RE.fullmatch(cell) else cell.replace(f" {PLAN_TIME_FLAG}", "") if name == "role"
                 else CELL_LINES_RE.sub(r"\1", cell) if (pair, name) == ("reads", "file") else ADVICE_RE.sub("", cell) if (pair, name) == ("reads", "purpose") else cell
                 for name, cell in zip(header, cells, strict=True)]
        out[k] = "|".join(shown)
    return out


def _same_choices(new, old, lines, before):
    """The masked lines `new`, where a file that only crossed a read limit has the row of `old`. The choice of the author prints beside the advice alone."""
    from plan_writeback import pair_names
    rows, held = ({k for k, pair, _header, _cells in _figure_rows(text, pair_names(text)) if pair == "reads"} for text in (lines, before))
    out = list(new)
    for k in rows:
        for j in held:
            if new[k] != old[j] and CHOICE_RE.sub("", new[k]) == CHOICE_RE.sub("", old[j]) and bool(ADVICE_RE.search(lines[k])) != bool(ADVICE_RE.search(before[j])):
                out[k] = old[j]
    return out


def _estimates(lines):
    """{line number: (what names the row, the column, its cell, the number of columns)} for each estimate of a session or a task."""
    from plan_fields_pairs import SESSION_ID_RE
    from plan_writeback import pair_names
    heads, scope = [], ""
    for line in lines:
        if line.startswith("#") and (found := SESSION_ID_RE.search(line)):
            scope = found[0]
        heads.append(scope)
    out = {}
    for k, pair, header, cells in _figure_rows(lines, pair_names(lines)):
        if "est. tokens" in header:
            at = header.index("est. tokens")
            out[k] = (pair, heads[k], cells[header.index("id") if "id" in header else 0]), at, cells[at], len(cells)
    return out


def keep_figures(new, old, sizes=()):
    """The new text of a plan file with each figure of the write-back as the old text has it. The write-back measures them behind the write."""
    from token_saver_writeback import _rewrite_cell
    lines, before, out = new.split("\n"), old.split("\n"), []
    held, rows = _estimates(before), _estimates(lines)
    times = Counter(key for key, *_cell in held.values())
    cells = {key: cell for key, _at, cell, _width in held.values() if times[key] == 1}
    masked = mask_figures(old, sizes)
    for kind, a, b, c, d in SequenceMatcher(None, masked, _same_choices(mask_figures(new, sizes), masked, lines, before), autojunk=False).get_opcodes():
        if kind == "equal":
            out += before[a:b]
            continue
        for k in range(c, d):
            key, at, cell, width = rows.get(k, (None, 0, "", 0))
            out.append(_rewrite_cell(lines[k], at, cells[key], width) if cells.get(key, cell) != cell else lines[k])

    def undated(rows):
        return [line for line in rows if not line.startswith("**Last Updated:**")]
    return old if undated(out) == undated(before) else "\n".join(out)  # the date follows another text only


def filled_by_hand(name, text):
    import scaffold_deviations as sd
    from plan_fields_pairs import _front
    if next(form for kind, form in sd.SPRINT_FILES if kind == "ei").fullmatch(name):
        return True
    lines = text.splitlines()
    return name.endswith("-Master-Plan.md") and any(sd.SCAFFOLDED_RE.fullmatch(line.strip()) for line in lines[:_front(lines)])


# ---------------------------------------------------------------- the render

def render_plan(fields, plan_dir, bodies, *, templates, project_root=None, config=None, copies=(), changes=None, shared=None, caps=None, lacks=(), day=None):
    """Render a plan in memory from its merged spec behind `derive`. The module docstring names the result."""
    import plan_build as pb
    import plan_fields as pf
    import plan_typed_build as tb
    import scaffold_plan as sp
    root, shared = Path(project_root) if project_root else Path.cwd(), {} if shared is None else shared
    core = pf.to_core(fields, root, shared=shared)
    tb._measure(fields, core, list(copies), root, config)
    core, notes, errors = sp.cap_spec_names(core, caps or sp.DEFAULT_NAME_CAPS)
    omitted, faults = pb.omit_plan(fields, pb.omittable_names(templates))
    errors = [*errors, *faults, *pb.meta_errors({**core, "meta": fields.get("meta", False)}), *pb.estimate_errors(fields)]
    if errors:
        return {}, {}, notes, errors
    ready = SimpleNamespace(fields=fields, lacks=lacks, more={"fields": fields, "bodies": bodies, "changes": changes, "shared": shared})
    files, _rec = sp.render_all(core, templates, date=day, project_root=root, plan_dir=plan_dir, config=config, **tb.with_names(ready, core))
    skeleton = pb.omit_files(files, omitted, templates)
    filled, _left = pb.apply_bodies(skeleton, copy.deepcopy(bodies), templates)
    filled, _notes, _findings = sp.sprint_writeback(filled, core["abbrev"])  # they are about the files above the session
    if pb.is_meta(fields):
        skeleton, filled = (pb.meta_tree(tree, core["abbrev"], pf.version_of(fields) == 2) for tree in (skeleton, filled))
    return skeleton, filled, notes, []


def _own_files(skeleton, session):
    """The paths of the render that belong to a session: its three kinds of files and what keeps its `Outputs` folder."""
    from plan_build import doc_id, session_of
    own = [rel for rel in skeleton if (doc := doc_id(rel)) and session_of(doc) == session]
    folder = own[0].rpartition("/")[0]
    return folder, [rel for rel in skeleton if rel.startswith(f"{folder}/")]


def files_of_level(skeleton, filled, level, plan_dir, templates, *, fields, changes=None, project_root=None, config=None, former=None, recorded=()):
    """Compare the files of any level with the render, each figure of the write-back aside. The module docstring names the result."""
    sizes = size_forms(fields, project_root)
    if "-" in level:
        return new_files(skeleton, filled, level, plan_dir, templates, sizes, former=former, ids=place_ids(fields))
    return level_files(skeleton, filled, level, plan_dir, templates, fields=fields, changes=changes, project_root=project_root, config=config, sizes=sizes, former=former,
                       recorded=recorded)


def place_ids(fields):
    """The ids of the sprints, the sessions and the tasks of a plan, such as `S01`, `S01-02` and `S01-02-03`."""
    out = set()
    for sprint in fields.get("sprints") or ():
        out.add(f"S{sprint['number']:02d}")
        for session in sprint.get("sessions") or ():
            name = f"S{sprint['number']:02d}-{session['number']:02d}"
            out |= {name, *(f"{name}-{task['number']:02d}" for task in session.get("tasks") or ())}
    return out


def _asks(ids, former, rel):
    """What `new_text` asks about the last builds of one file."""
    if former is None:
        return {"former": None, "ids": ids}
    return {"former": lambda: former(rel), "ids": None if ids is None else Ids(ids, former.ids, lambda: former(rel), former.cut)}


# ---------------------------------------------------------------- the Recovery file

def _unwritten(rel, text, skeleton, former, sizes):
    """The parts of a Recovery file that neither the fields of today nor a build gave, as `unwritten` names them. Without `former` nobody knows the texts of the builds, so only
    the places count that the render leaves open for a run."""
    def givens():
        if former is None:
            yield skeleton[rel]
            return
        yield from filter(None, [former.now(rel)])
        for part in former(rel):
            yield from part
    if former is None:
        from plan_fields_pairs import with_run_cells
        text = with_run_cells(skeleton[rel], text) if rel in skeleton else text
    return unwritten(text, givens(), lambda one: mask_figures(one, sizes))


def is_filled(rel, text, skeleton, former, sizes):
    return tuple(part[0] for part in _unwritten(rel, text, skeleton, former, sizes) if part != REST)


def new_files(skeleton, filled, session, plan_dir, templates, sizes=(), *, former=None, ids=None):
    """Compare the files of a session with the render. The module docstring names the result."""
    import scaffold_plan as sp
    from plan_fields_pairs import new_text, told_pairs, with_pairs, with_run_cells
    from scaffold_render import TEMPLATE_FILES, extract_body, strip_plain_comments
    folder, rels = _own_files(skeleton, session)
    plan, files, faults, notes = Path(plan_dir), {}, [], []
    if not (plan / folder).is_dir():
        return {}, [f"{folder}: this folder of the render is absent"], []
    recovery = next(rel for rel in rels if sp.file_kind(rel.rpartition("/")[2]) == "recovery")
    texts = {}
    for rel in rels:
        path = plan / rel
        if rel.endswith("/.gitkeep"):
            if not path.parent.is_dir():
                faults.append(f"{rel.rpartition('/')[0]}: this folder of the render is absent")
        elif not path.is_file():
            faults.append(f"{rel}: this file of the render is absent")
        else:
            data = path.read_bytes()
            try:
                texts[rel] = data, data.decode("utf-8")
            except UnicodeDecodeError as exc:
                text = data.decode("utf-8", errors="replace")
                if rel == recovery and is_started(text):
                    texts[rel] = data, text
                else:
                    faults.append(f"{rel}: this file is not UTF-8 ({exc.reason} at byte {exc.start})")
    moved = recovery in texts and is_started(texts[recovery][1])
    work = {} if moved or recovery not in texts else _unwritten(recovery, texts[recovery][1], skeleton, former, sizes)
    alone = work.pop(REST, None) is not None and former is not None  # somebody wrote outside of the pairs, so nothing changes there
    for rel, (data, text) in texts.items():
        if rel == recovery and moved:
            continue
        template = strip_plain_comments(extract_body(Path(templates) / TEMPLATE_FILES[sp.file_kind(rel.rpartition("/")[2])]), True)
        render = skeleton[rel], filled[rel]
        if rel == recovery and former is None:
            render = tuple(with_run_cells(one, text) for one in render)
        own = work if rel == recovery and former is not None else {}  # the pairs of `own` are out of sight for the comparison, and come back behind it
        made = new_text(with_pairs(text, skeleton[rel], own) if own else text, *render, template, started=moved or bool(work) and rel != recovery,
                        only_pairs=alone and rel == recovery, **_asks(ids, former, rel))
        if own:
            notes.append(f"{rel}: {told_pairs(own, former.cut())}")
        faults += [f"{rel}: {line}" for line in made.faults]
        notes += [f"{rel}: {line}" for line in made.notes]
        if made.text is not None:
            if former is not None and not own:
                former.carried[rel, text] = made.carried
            files[rel] = data, keep_figures(with_pairs(made.text, text, own) if own else made.text, text, sizes).encode("utf-8")
    known = {rel.rpartition("/")[2] for rel in rels}
    front = recovery.rpartition("/")[2].removesuffix("Recovery.md")
    notes += [f"{folder}/{path.name}: this task file stays, and the render no longer has it" for path in sorted((plan / folder).glob("*.md"))
              if path.name not in known and re.match(rf"{re.escape(front)}\d{{2,}}-", path.name)]
    return files, faults, notes


# ---------------------------------------------------------------- the files of a sprint and of the plan

def status_rule(rels, plan_dir, filled=None):
    """Whether the status of a table row stays. The row of a session asks its Recovery file, and a session without one counts as started. `filled(rel, text)` asks for other texts in it."""
    from plan_fields_pairs import SESSION_ID_RE
    states = {}
    for rel in rels:
        path = Path(plan_dir) / rel
        text = path.read_bytes().decode("utf-8", errors="replace") if path.is_file() else ""
        states[SESSION_ID_RE.search(path.name)[0]] = is_started(text) or (filled is not None and filled(rel, text))

    def stays(row):
        if "Sprint" in row and "Session" in row:
            numbers = [re.search(r"\d+", row[name]) for name in ("Sprint", "Session")]
            return None in numbers or states.get("S" + "-".join(f"{int(one[0]):02d}" for one in numbers), True)
        if name := SESSION_ID_RE.search(row.get("ID", "")):
            return states.get(name[0], True)
        return not row or "Sprint" in row or bool(MOVED_RE.match(row["Status"]))

    return stays


def _hidden(lines, pair):
    """The lines without the headings of a change log that somebody wrote elsewhere. `render_links` takes the first log of a file."""
    from render_links import LOG_HEADING
    own = next((k for k in reversed(range(pair.start)) if lines[k].startswith("## ")), None)
    return [f"\ue000{line}" if line.partition("<!--")[0].strip() == LOG_HEADING and k != own else line for k, line in enumerate(lines)]


def _untold(recorded, changes, before, after):
    """The rows of the record of changed values that tell why the lines `before` became `after`, less those of `changes`. A row counts when a text of it came or went."""
    was, now = "\n".join(before), "\n".join(after)
    gone, came = ("\n".join(line for line in lines if line not in others) for lines, others in ((before, set(after)), (after, set(before))))

    def words(value):
        if isinstance(value, (dict, list)):
            return [text for one in (value.values() if isinstance(value, dict) else value) for text in words(one)]
        text = max((" ".join(part.split()) for part in re.split(r"\{[^{}]*\}", str(value))), key=len)
        return [text] if len(text) > 3 and not isinstance(value, bool) else []

    last = {row["field"]: row for row in recorded if isinstance(row, dict) and isinstance(row.get("field"), str)}
    known = {row["field"] for row in changes or ()}
    return [row for field, row in last.items() if field not in known and (
        any(text in came and text not in was for text in words(row.get("new"))) or any(text in gone and text not in now for text in words(row.get("old"))))]


def _with_log(old, skeleton, filled, template, stays, changes, sprint, sizes=(), recorded=(), **more):
    """`new_text` for a file with a change log, which gets one row more when another text of the file moves."""
    from plan_fields_pairs import find_pairs, new_text
    from render_links import RECOMPUTED_RE, _log_place, logged
    from scaffold_render import _today

    def inside(lines):
        pairs, _faults = find_pairs(lines, {"change_log"})
        return pairs[0] if len(pairs) == 1 else None

    def with_those_of(source, text, day=None):
        """The text with the log from the lines of `source`, and with `day` as the line of the last count."""
        lines = text.split("\n")
        lines = [day if day and RECOMPUTED_RE.fullmatch(line) else line for line in lines]
        if there := inside(lines):
            held = inside(source)
            lines[there.start + 1:there.end] = source[held.start + 1:held.end]
        return "\n".join(lines)

    before = old.replace("\r\n", "\n")
    lines = before.split("\n")
    if (pair := inside(lines)) is None:
        return new_text(old, skeleton, filled, template, started=stays, **more)  # it names the broken pair
    held = [line for line in lines[pair.start + 1:pair.end] if line.strip()]
    place = _log_place(_hidden(lines, pair))
    is_log = place is not None and pair.start < place[0] <= pair.end
    if not is_log and all("Last Updated" in line for line in held):
        return new_text(old, skeleton, filled, template, started=stays, **more)  # an empty log starts again
    made = new_text(old, *(with_those_of(lines, text) for text in (skeleton, filled)), template, started=stays, **more)
    if made.text is None:
        return made
    if not is_log:
        note = "the change log stays as somebody wrote it and gets no row, because it is no table. Write its rows into the table of the template"
        return made._replace(notes=[*made.notes, note]).giving(made.carried)
    text = keep_figures(made.text, old, sizes).replace("\r\n", "\n").split("\n")
    changes = [*(changes or ()), *_untold(recorded, changes, lines, text)]
    last = logged("\n".join(_hidden(text, inside(text))), "\n".join(_hidden(lines, pair)), changes, _today(), sprint).split("\n")
    day = next(filter(RECOMPUTED_RE.fullmatch, last), None)
    return new_text(old, *(with_those_of(last, text, day) for text in (skeleton, filled)), template, started=stays, **more)


def _without_optional(text):
    """The text of a Signoff without its optional callouts, which the close takes out."""
    from render_blocks import blocks, mark_of
    lines = text.split("\n")
    for block in blocks(lines):
        if block.kind == "callout" and (mark := mark_of(block.line)) and mark["optional"]:
            lines[block.start:block.end] = [""] * (block.end - block.start)
    return "\n".join(lines)


def _template_faults(texts, kind, templates, holds):
    """One sentence for each heading, callout and pair of a template that a hand-filled file lacks. `texts` maps the path of each part to its text."""
    import scaffold_deviations as sd
    from plan_fields_pairs import _names, find_pairs
    from render_blocks import blocks, mark_of
    from scaffold_render import footer_separator
    first, faults, found = next(iter(texts)), [], {}
    lines = sd._owed_body(Path(templates), kind).split("\n")
    whole = blocks(lines)
    names = _names(lines)
    for rel, text in texts.items():
        pairs, broken = find_pairs(text.replace("\r\n", "\n").split("\n"), names)
        faults += [f"{rel}: {line}" for line in broken]
        for pair in pairs:
            found.setdefault(pair.name, []).append(rel)
        faults += [f"{rel}: the pair `{name}` is doubled" for name in dict.fromkeys(pair.name for pair in pairs) if found[name].count(rel) > 1]
    choice = {(block.kind, sd._name(block.kind, block.line)) for block in whole if (mark := mark_of(block.line)) and mark["optional"]}
    kept = [(kind_, level, name, None if kind_ == "item" or (kind_, name) in choice else when or "spec version is 2", around)
            for kind_, level, name, when, around in sd._blocks_of(Path(templates), kind, holds)[0]]
    text = "\n\n".join(texts.values()).replace("\r\n", "\n")
    absent = [shown for shown, _field, _when in sd.owed_blocks(text, kept)]
    faults += [f"{first}: the {'heading' if re.match('#+ ', name) else 'callout'} {re.sub('^#+ ', '', name)!r} of the template is absent" for name in absent]
    there = {name for block, _level, name in sd._present(text, ())[0] if block == "heading"}
    heads = [block for block in whole if block.kind == "heading"]
    foot = footer_separator(lines, max((block.start for block in heads), default=0) + 1, len(lines))
    for pair in find_pairs(lines, names)[0]:
        around = [block for block in heads if block.start < pair.start < block.end and pair.start < foot]
        asked = [mark["when"] in holds if (mark := mark_of(block.line))["when"] else not mark["optional"] or sd._name("heading", block.line) in there for block in around]
        if pair.name not in found and all(asked) and not any(f"the pair `{pair.name}`" in fault for fault in faults):
            faults.append(f"{first}: the pair `{pair.name}` is absent, or it stands in an open code block")
    return faults


def level_files(skeleton, filled, level, plan_dir, templates, *, fields, changes=None, project_root=None, config=None, sizes=(), former=None, recorded=()):
    """Compare the files of a sprint or of the plan with the render. The module docstring names the result."""
    import scaffold_deviations as sd
    from plan_fields import conditions
    from plan_fields_pairs import new_text
    from plan_fields_write import with_total
    from scaffold_render import TEMPLATE_FILES, extract_body, strip_plain_comments
    plan, files, faults, notes, texts = Path(plan_dir), {}, [], [], {}
    ends = {"master": "-Master-Plan.md"} if level == PLAN else {"sprint": f"-{level}-Sprint-Plan.md", "signoff": f"-{level}-Sprint-Signoff.md"}
    kinds = {rel: kind for kind, end in ends.items() for rel in skeleton if rel.endswith(end)}
    folder = next(iter(kinds)).rpartition("/")[0]
    if not (plan / folder).is_dir():
        return {}, [f"{folder}: this folder of the render is absent"], []
    if level != PLAN:
        form = next(form for kind, form in sd.SPRINT_FILES if kind == "ei")
        kinds.update({f"{folder}/{path.name}": "ei" for path in sorted((plan / folder).iterdir()) if form.fullmatch(path.name) and f"-{level}-" in path.name})
    for rel, kind in kinds.items():
        if not (plan / rel).is_file():
            faults += [f"{rel}: this file of the render is absent"] if kind != "signoff" else []
            continue
        data = (plan / rel).read_bytes()
        try:
            texts[rel] = data, data.decode("utf-8")
        except UnicodeDecodeError as exc:
            faults.append(f"{rel}: this file is not UTF-8 ({exc.reason} at byte {exc.start})")
    stays = status_rule([rel for rel in skeleton if rel.endswith("-Recovery.md")], plan, lambda rel, text: is_filled(rel, text, skeleton, former, sizes))
    sprint = None if level == PLAN else int(level[1:])
    typed = next((row for row in fields["sprints"] if row["number"] == sprint), None)
    by_hand = {}
    for rel, (data, text) in texts.items():
        kind = kinds[rel]
        if kind == "master" and filled_by_hand(rel, text):
            kind = "scaffolding-master"
        if kind in sd.OWED_TEMPLATES:
            by_hand.setdefault(kind, {})[rel] = text
            files[rel] = data, data
            continue
        template = strip_plain_comments(extract_body(Path(templates) / TEMPLATE_FILES[kind]), True)
        more = _asks(place_ids(fields), former, rel)
        made = (new_text(text, skeleton[rel], _without_optional(filled[rel]), template, started=stays, only_pairs=True, **more) if kind == "signoff"
                else _with_log(text, skeleton[rel], filled[rel], template, stays, changes, sprint, sizes, recorded, **more))
        faults += [f"{rel}: {line}" for line in made.faults]
        notes += [f"{rel}: {line}" for line in made.notes]
        if made.text is not None:
            if former is not None:
                former.carried[rel, text] = made.carried
            files[rel] = data, keep_figures(with_total(made.text) if kind == "sprint" else made.text, text, sizes).encode("utf-8")
    for kind, held in by_hand.items():
        holds = conditions(None, None, spec=fields, sprint=typed, root=Path(project_root) if project_root else Path.cwd(), config=config)
        faults += _template_faults(held, kind, templates, holds)
    return files, faults, notes


# ---------------------------------------------------------------- the command

def _refuse(lines, fix, lead="LINT"):
    for line in lines:
        print(f"{lead}: {line}")
    print(f"REFUSED: {len(lines)} error(s), and no file was written. Fix: {fix}")
    return 2


def cmd_fields(args):
    """Fill the generated blocks of one level. The module docstring holds each state and its outcome."""
    import plan_build as pb
    import plan_fields as pf
    import plan_fields_write as write
    import plan_owed as owed
    import plan_typed_build as tb
    import scaffold_plan as sp
    from plan_copies import DoubleFolder, check_folders
    level, templates = args.session, sp.DEFAULT_TEMPLATES
    if not LEVEL_RE.fullmatch(level):
        print(f"REFUSED: --session {level} names no session, no sprint and not the plan. Fix: pass S01-01, S01 or PLAN.")
        return 2
    of_session = "-" in level
    spec = pb.load_or_refuse(args.spec)
    if spec is None:
        return 2
    rows = [row for _at, name, row in pf._sessions(spec) if level in (PLAN, name, name.partition("-")[0])] if isinstance(spec, dict) else []
    bare = not of_session and isinstance(spec, dict) and any(level in (PLAN, f"S{row['number']:02d}") for _at, row in pf._each(spec, "sprints") if sp.is_int(row.get("number")))
    if not (rows or bare) or not isinstance(spec.get("abbrev"), str):
        print(f"REFUSED: {'session ' if of_session else ''}{level} is not in the spec, or the spec has no abbrev. Fix: pass a session or a sprint of the spec, or PLAN.")
        return 2
    if pf.version_of(spec, rows[0] if of_session else None) != 2:
        print(f"REFUSED: the {f'session {level}' if of_session else 'plan'} is of version 1, which has no generated blocks. Fix: edit its files by hand.")
        return 2
    if not Path(args.bodies_dir).is_dir():
        print(f"REFUSED: --bodies-dir {args.bodies_dir} is no folder. Fix: pass the folder of the fields files.")
        return 2
    pb.find_config(args)
    caps, config, root = pb.name_caps(args), pb.render_config(args), sp.config_root(args.config)
    plan_dir, manifest = pb.sprint_folder_root(args, spec), pb.manifest_path(args.spec, spec)
    place = tb.read_place(manifest) if manifest.exists() else None
    if place and (held := (root or Path.cwd()) / place).is_dir() and pb.sprint_folder_root(argparse.Namespace(out=held), spec).resolve() != Path(plan_dir).resolve():
        print(f"REFUSED: --out {args.out} is not the folder of {manifest.name}, which belongs to {place}. No file was written. Fix: pass --out {held}, or build the other folder "
              "from a bodies folder of its own.")
        return 2
    try:
        check_folders(plan_dir, manifest if manifest.exists() else None)
    except DoubleFolder as exc:
        print(f"REFUSED: {exc}. No file was written.")
        return 2
    try:
        known = pb.read_manifest(manifest) if manifest.exists() else {}
    except pb.MANIFEST_ERRORS as exc:
        print(f"REFUSED: cannot read {manifest.name} ({type(exc).__name__}: {exc}). Fix: restore the file.")
        return 2
    try:
        def settled(copies=None):
            return settle(spec, args.spec, args.bodies_dir, level, plan_dir, templates=templates, project_root=root, config=config, copies=copies)

        ready = settled()
        for line in ready.notes:
            print(f"NOTE: {line}")
        owed._print_missing(ready.missing)
        for ask in ready.asks:
            print(ask.line)
        if ready.errors:
            return _refuse(ready.errors, "correct the spec or the fields file, then re-run this command.")
        if ready.missing or ready.asks:
            print(f"REFUSED: {len(ready.missing)} missing field(s) and {len(ready.asks)} open question(s), and no file was written. "
                  "Fix: type each of them into the fields file, then re-run this command.")
            return 1
        bodies, broken = pb.load_bodies(args.bodies_dir, spec["abbrev"])
        if broken := [line for group, line in broken if group == level or (group == PLAN and not of_session)]:
            return _refuse(broken, "correct the bodies file, then re-run this command.")
        changes = tb._changes(ready.typed, ready.fields, ready.copies)
        rels = {}  # the paths of the render

        def render(fields, **more):
            return render_plan(fields, plan_dir, bodies, templates=templates, project_root=root, config=config, copies=ready.copies, caps=caps, lacks=ready.lacks, **more)

        recorded = [] if of_session else list(record_rows(args.bodies_dir, spec["abbrev"]))
        now = {}  # the skeleton of the last round, and the places of its sizes
        call = write.Call(level, rels, plan_dir, root, manifest, known, args.spec, lambda rel, text: is_filled(rel, text, now["skeleton"], former, now["sizes"]()),
                          lambda rel: known_of(rel))

        @functools.cache
        def names():
            """The names that the last line of the Master Plan can hold."""
            parts = [("plan", ready.fields), *((f"S{sprint['number']:02d}", sprint) for sprint in ready.fields["sprints"]), *((name, session) for _at, name, session in pf._sessions(ready.fields))]
            for one in ready.copies:
                parts += [("plan", one["plan"]), (f"S{one['sprint']['number']:02d}", one["sprint"]), (pf._session_id(one["sprint"], one["session"]), one["session"])]
            return write.told_names(parts, record_rows(args.bodies_dir, spec["abbrev"]))

        def known_of(rel):
            """What `Call` of `plan_fields_write.py` asks about one file."""
            if rel not in now["skeleton"]:
                return None
            today = [former.now(rel)]
            return SimpleNamespace(now=today, last=lambda: former.last(rel), texts=lambda: [*today, *(one for part in former(rel) for one in part)],
                                   mask=lambda text: mask_figures(text, now["sizes"]()), names=names,
                                   carried=lambda old: former.carried.get((rel, old), {}))
        former = former_texts(ready, args.bodies_dir, plan_dir, known, lambda fields, day: render(fields, day=day)[1])

        def step():
            """(the files of the level with their old and new bytes, faults, notes), read from the disk as it stands now."""
            if rels:  # a field can take its size from a file of the plan, which the round before moved
                again = settled(ready.copies)
                if wrong := again.errors or [row.line() for row in again.missing]:
                    return {}, wrong, []
                ready.fields, ready.shared, ready.lacks = again.fields, again.shared, again.lacks
            skeleton, filled, notes, errors = render(ready.fields, changes=changes, shared=ready.shared)
            if errors:
                return {}, errors, []
            rels.update(dict.fromkeys(skeleton))
            now.update(skeleton=skeleton, sizes=functools.cache(lambda: size_forms(ready.fields, root)))
            files, faults, more = files_of_level(skeleton, filled, level, plan_dir, templates, fields=ready.fields, changes=changes, project_root=root, config=config,
                                                 former=former, recorded=recorded)
            if faults := faults or [f"{rel}: it shows a field of another session that nobody typed yet: {'; '.join(f'{row.session} {row.path}' for row in ready.lacks)}"
                                    for rel, (old, new) in files.items() if ready.lacks and owed.NEUTRAL.encode() in new]:
                return {}, faults, []
            return write.with_copy(files, ready.fields, level, plan_dir, root) if of_session else files, [], [*notes, *more]

        files, faults, notes = step()
        if faults:
            return _refuse(faults, "correct the spec, or restore what the line names, then re-run this command.")
        if held := write.locked(files, call):
            return _refuse(held, "change what each line names, then re-run this command.")
    except (OSError, pb.DocIdError, *sp.SPEC_VALUE_ERRORS) as exc:
        reason = " ".join(f"{type(exc).__name__}: {exc}".split())
        print(f"REFUSED: the render failed ({reason}), and no file was written. Fix: correct the spec or the fields file.")
        return 2
    for line in notes:
        print(f"NOTE: {line}")
    own = [one for one in ready.copies if pf._session_id(one["sprint"], one["session"]) == level]  # none for a sprint and the plan
    state = {"typed": ready.typed, "fields": ready.fields, "copies": own, "answers": ready.answers}
    if errors := tb.record_changes(state, args.bodies_dir):
        return _refuse(errors, "free the file, then re-run this command.")
    return write.run(files, step, call)


# ---------------------------------------------------------------- the fields files for `lint-spec` and `render`

def typed_lint(spec, args, notes):
    """Lint a spec, with its fields files when `--bodies-dir` names their folder. The module docstring names the result."""
    import plan_typed_build as tb
    import scaffold_plan as sp
    root, config = sp.config_root(args.config), sp.load_render_config(args.config)
    if not args.bodies_dir or not tb.is_typed(spec):
        return spec, sp.lint_spec(spec, args.templates, root, config=config, notes=notes)
    if not Path(args.bodies_dir).is_dir():
        return spec, [f"--bodies-dir {args.bodies_dir} is no folder. Pass the folder of the fields files"]
    try:
        ready = tb.prepare(spec, args.spec, args.templates, bodies_dir=args.bodies_dir, project_root=root, config=config)
    except (OSError, *sp.SPEC_VALUE_ERRORS) as exc:
        return spec, [f"the check of the fields stopped ({' '.join(f'{type(exc).__name__}: {exc}'.split())}). Correct the spec or the fields file"]
    notes += ready.notes
    return (spec, ready.errors) if ready.errors else (ready.core, [])


def render_typed(spec, args):
    """Write the skeleton of a plan of version 2 and its fields copies into an empty folder. The module docstring names the result."""
    import plan_build as pb
    import plan_typed_build as tb
    import scaffold_plan as sp
    from plan_fields import version_of
    from plan_open_slots import of_version_2
    if not tb.is_typed(spec):
        return None
    if not Path(args.bodies_dir).is_dir():
        print(f"REFUSED: --bodies-dir {args.bodies_dir} is no folder. Fix: pass the folder of the fields files.")
        return 2
    out = pb.sprint_folder_root(args, spec) if isinstance(spec.get("abbrev"), str) else Path(args.out)
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        print(f"REFUSED: {out} exists and is not an empty folder. Fix: pass a new or empty --out folder, or run `fields` for a plan that exists.")
        return 2
    caps = pb.name_caps(args)
    ready = pb.render_core(args.spec, args.templates, date=args.date, caps=caps, spec=spec, project_root=sp.config_root(args.config), plan_dir=out,
                           bodies_dir=args.bodies_dir, config=sp.load_render_config(args.config))
    if ready is None:
        return 2
    core, files, _index = ready
    if pb.is_meta(spec):
        files = pb.meta_tree(files, core["abbrev"], version_of(spec) == 2)
    if over := sp.path_cap_lines(list(files), out, caps):
        print("\n".join(over))
        return 2
    sp.write_tree(files, out)
    leaked = {rel: names for rel, text in files.items() if rel.endswith(".md") and not of_version_2(rel, spec) and (names := sp.unmasked_braces(text))}
    print(f"rendered {len(files)} files to {out}; fill_markers={sum(text.count('<!-- FILL: ') for text in files.values())}; surviving_placeholders="
          f"{sum(map(len, leaked.values()))}")
    for rel, names in leaked.items():
        print(f"SURVIVING: {rel}: {', '.join(names)}")
    return 1 if leaked else 0
