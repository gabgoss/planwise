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
| a session of the sprint has no fields file yet | its fields count as empty, with one `NOTE:` line. `PLAN` refuses it as a missing field |
| a file, folder, heading or callout of the render is absent on disk | exit 2, names it, writes nothing. An absent Execution Input or Sprint Signoff is skipped |
| an Execution Input, or a Master Plan that the scaffolding wrote | compared with its template and the conditions that hold, and never written |
| a pair is absent, doubled, nested or not closed | exit 2, names file and pair, writes nothing |
| a file is not UTF-8, or the manifest cannot be read | exit 2, names it, writes nothing |
| a file, heading or block on disk that the render drops | stays, with one `NOTE:` line |
| the text between two comments of a pair | replaced, also when somebody edited it by hand |
| a title, a header line in front of the first `##`, a self row, a name or a link of the render | replaced |
| a status that a run moved, a cell that the close filled, a ticked box, the `**Review:**` line | stays |
| the status of a sprint and of the plan | stays |
| another status word in a session that has not started, also in the tables of the plan | the first word comes back |
| in a Sprint Signoff each line outside of a pair | stays |
| the change log | one more row, and in the Master Plan another last line, only when another text of the file moves. A new size of a file on the disk is no such text |
| each other byte of the file, prose and line ends included | stays |
| a Recovery file whose `Session Status` is not `NOT_STARTED` | stays whole, and no test reads it |
| the manifest lists the file, and its bytes matched before the write | written, and the new hash is recorded |
| the manifest lists the file, and somebody edited it since | written, and the old hash stays with one `NOTE:` line |
| the manifest does not list the file | written. A fields copy that is new gets its hash |
| the folder has no manifest | written, and none is created |
| a write fails | records the hashes of the files that landed, by the rows about the manifest. Then exit 3 names them |

A file is replaced whole, so a second run after a failed write finishes the rest. The renderer takes the sizes of the plan files from the disk, so the command
renders and writes again until no figure moves. A second run after a finished one changes nothing.

* `cmd_fields(args)`: the exit code of the command.
* `settle(spec, spec_path, bodies_dir, level, plan_dir, *, templates, project_root, config)`: reads and computes the fields for a session, a sprint or `PLAN`. Its
  result holds `errors`, `notes`, `missing` and `asks` (what the level still owes), `fields` (the merged spec behind `derive`), `typed` (the one before it), `copies`, `shared` and `answers`.
* `render_plan(fields, plan_dir, bodies, *, templates, project_root, config, copies=(), changes=None, shared=None, caps=None, lacks=())`: the whole step in memory apart from the
  comparison and the write. The outputs in `fields` get their limits, which the fields copy holds. It returns `(skeleton, filled, notes, errors)`, two maps from a path below the plan folder to its text, without and with the bodies.
* `new_files(skeleton, filled, session, plan_dir, templates)`: `(files, faults, notes)`. `files` maps each path to `(old bytes, new bytes)`, equal when nothing changes.
* `level_files(skeleton, filled, level, plan_dir, templates, *, fields, changes=None, project_root=None, config=None)`: the same for a sprint or `PLAN`.
* `status_rule(rels, plan_dir)`: the function that says for a row of a table whether its status stays. `rels` holds the paths of the Recovery files.
* `typed_lint(spec, args, notes)`: `(the spec that the name caps read, errors)` for `lint-spec`. With `--bodies-dir` it merges the fields files of version 2.
* `render_typed(spec, args)`: the exit code of `render --bodies-dir` for a spec of version 2, or None for another one, which the old render writes.
* `is_started(text)`: whether the text of a Recovery file says that its session has started.

A check that stops with an exception refuses the call, also when a missing field of another session can be the cause.
A missing field and an open question of another session refuse nothing, nor does an open question of the planner. `PLAN` waits for all of them.
Only a file of the level that would show the missing field itself is refused with exit 2. The render holds a neutral value there, as `lacks` of `render_plan` names it.

What it cannot see: a fault that needs a field of another session which is still missing, and a file that somebody writes between the last test and the write. The estimates
are those of the render, not those that a measurement writes into a task file. A manifest that cannot be written keeps old hashes, and the next build reports these files.
This module imports `plan_build`, `plan_fields` and `scaffold_plan` only inside its functions, because `scaffold_plan` imports this one.
"""

import copy
import hashlib
import re
import sys
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

LEVEL_RE = re.compile(r"PLAN|S\d{2,}(?:-\d{2,})?")
PLAN = "PLAN"
ROUNDS = 4  # the files of a plan show their own sizes, so each write can move a figure once more
MOVED_RE = re.compile(r"\W*(?:COMPLETE|IN[ _]PROGRESS|BLOCKED)\b")  # a status that only a person or a run writes
STATUS_RE = re.compile(r"^\*\*Session Status:\*\*[ \t]*([^\r\n]*)", re.MULTILINE)


def is_started(text):
    """Whether a session has started. A Recovery file without a status line counts as started, so nobody writes over it."""
    front = re.split(r"^## ", text, maxsplit=1, flags=re.MULTILINE)[0]
    status = STATUS_RE.search(front)
    return not (status and re.match(r"NOT[_ ]STARTED\b", status[1]))


# ---------------------------------------------------------------- the fields

def settle(spec, spec_path, bodies_dir, level, plan_dir, *, templates, project_root, config):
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
    if level != PLAN and "-" not in level:
        notes += [f"{spec['abbrev']}-fields-{name}.json does not exist yet, so the files of the sprint show no field of the session {name}"
                  for name in unread if name.startswith(f"{level}-")]
    copies = tb.last_copies(plan_dir, spec, pb.manifest_path(spec_path, spec), notes)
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
    return ready


# ---------------------------------------------------------------- the render

def render_plan(fields, plan_dir, bodies, *, templates, project_root=None, config=None, copies=(), changes=None, shared=None, caps=None, lacks=()):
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
    files, _rec = sp.render_all(core, templates, project_root=root, plan_dir=plan_dir, config=config, **tb.with_names(ready, core))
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


def new_files(skeleton, filled, session, plan_dir, templates):
    """Compare the files of a session with the render. The module docstring names the result."""
    import scaffold_plan as sp
    from plan_fields_pairs import new_text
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
                texts[rel] = data, data.decode("utf-8", errors="replace" if rel == recovery else "strict")
            except UnicodeDecodeError as exc:
                faults.append(f"{rel}: this file is not UTF-8 ({exc.reason} at byte {exc.start})")
    started = recovery in texts and is_started(texts[recovery][1])
    for rel, (data, text) in texts.items():
        if rel == recovery and (started or "\ufffd" in text):
            if not started:
                faults.append(f"{rel}: this file is not UTF-8")
            continue
        template = strip_plain_comments(extract_body(Path(templates) / TEMPLATE_FILES[sp.file_kind(rel.rpartition("/")[2])]), True)
        made = new_text(text, skeleton[rel], filled[rel], template, started=started)
        faults += [f"{rel}: {line}" for line in made.faults]
        notes += [f"{rel}: {line}" for line in made.notes]
        if made.text is not None:
            files[rel] = data, made.text.encode("utf-8")
    known = {rel.rpartition("/")[2] for rel in rels}
    front = recovery.rpartition("/")[2].removesuffix("Recovery.md")
    notes += [f"{folder}/{path.name}: this task file stays, and the render no longer has it" for path in sorted((plan / folder).glob("*.md"))
              if path.name not in known and re.match(rf"{re.escape(front)}\d{{2,}}-", path.name)]
    return files, faults, notes


# ---------------------------------------------------------------- the files of a sprint and of the plan

def status_rule(rels, plan_dir):
    """Whether the status of a table row stays. The row of a session asks its Recovery file, and a session without one counts as started."""
    from plan_fields_pairs import SESSION_ID_RE
    states = {}
    for rel in rels:
        path = Path(plan_dir) / rel
        states[SESSION_ID_RE.search(path.name)[0]] = not path.is_file() or is_started(path.read_bytes().decode("utf-8", errors="replace"))

    def stays(row):
        if "Sprint" in row and "Session" in row:
            numbers = [re.search(r"\d+", row[name]) for name in ("Sprint", "Session")]
            return None in numbers or states.get("S" + "-".join(f"{int(one[0]):02d}" for one in numbers), True)
        if name := SESSION_ID_RE.search(row.get("ID", "")):
            return states.get(name[0], True)
        return not row or "Sprint" in row or bool(MOVED_RE.match(row["Status"]))

    return stays


def _with_log(old, skeleton, filled, template, stays, changes, sprint):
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
    if inside(before.split("\n")) is None or _log_place(before.split("\n")) is None:
        return new_text(old, skeleton, filled, template, started=stays)  # it names the broken pair, or starts the log again
    made = new_text(old, *(with_those_of(before.split("\n"), text) for text in (skeleton, filled)), template, started=stays)
    if made.text is None:
        return made
    last = logged(made.text.replace("\r\n", "\n"), before, changes, _today(), sprint).split("\n")
    day = next(filter(RECOMPUTED_RE.fullmatch, last), None)
    return new_text(old, *(with_those_of(last, text, day) for text in (skeleton, filled)), template, started=stays)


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


def level_files(skeleton, filled, level, plan_dir, templates, *, fields, changes=None, project_root=None, config=None):
    """Compare the files of a sprint or of the plan with the render. The module docstring names the result."""
    import scaffold_deviations as sd
    from plan_fields import conditions
    from plan_fields_pairs import _front, new_text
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
    stays = status_rule([rel for rel in skeleton if rel.endswith("-Recovery.md")], plan)
    sprint = None if level == PLAN else int(level[1:])
    typed = next((row for row in fields["sprints"] if row["number"] == sprint), None)
    by_hand = {}
    for rel, (data, text) in texts.items():
        kind, lines = kinds[rel], text.splitlines()
        if kind == "master" and any(sd.SCAFFOLDED_RE.fullmatch(line.strip()) for line in lines[:_front(lines)]):
            kind = "scaffolding-master"
        if kind in sd.OWED_TEMPLATES:
            by_hand.setdefault(kind, {})[rel] = text
            files[rel] = data, data
            continue
        template = strip_plain_comments(extract_body(Path(templates) / TEMPLATE_FILES[kind]), True)
        made = (new_text(text, skeleton[rel], _without_optional(filled[rel]), template, started=stays, only_pairs=True) if kind == "signoff"
                else _with_log(text, skeleton[rel], filled[rel], template, stays, changes, sprint))
        faults += [f"{rel}: {line}" for line in made.faults]
        notes += [f"{rel}: {line}" for line in made.notes]
        if made.text is not None:
            files[rel] = data, made.text.encode("utf-8")
    for kind, held in by_hand.items():
        holds = conditions(None, None, spec=fields, sprint=typed, root=Path(project_root) if project_root else Path.cwd(), config=config)
        faults += _template_faults(held, kind, templates, holds)
    return files, faults, notes


# ---------------------------------------------------------------- the write

def _with_copy(files, ready, session, plan_dir, project_root):
    """Add the fields copy of the session behind the plan files."""
    import plan_fields as pf
    row = next(row for _at, name, row in pf._sessions(ready.fields) if name == session)
    name = next(rel for rel in files if rel.endswith("-Orchestration.md")).replace("-Orchestration.md", "-Fields.json")
    path = Path(plan_dir) / name
    old, new = path.read_bytes() if path.is_file() else None, pf.session_copy(ready.fields, row, root=project_root).encode("utf-8")
    if old is not None and b"\r\n" in old:
        new = new.replace(b"\n", b"\r\n")
    return {**files, name: (old, new)}


def _write(files, plan_dir, landed):
    """Replace each file whose bytes change. Each finished path joins `landed`."""
    from atomic_replace import write_text_atomic
    for rel, (old, new) in files.items():
        if old != new:
            write_text_atomic(Path(plan_dir) / rel, new.decode("utf-8"))
            landed.append(rel)


def _hash(data):
    """The hash of these bytes, as `file_hash` of `plan_build.py` takes it from a file."""
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def _record(files, landed, manifest, args, plan_dir, told):
    """Record the hash of each landed file that matched its old one, and print a line for each that did not and is not in `told`."""
    import plan_build as pb
    if not landed or not manifest.exists():
        return
    hashes = pb.read_manifest(manifest)
    ours = [rel for rel in landed if files[rel][0] is None or hashes.get(rel) == _hash(files[rel][0])]
    for rel in landed:
        if rel in hashes and rel not in ours and rel not in told:
            print(f"NOTE: {rel}: somebody edited this file since the last build, so {manifest.name} keeps its old hash")
    if ours:
        pb.record_landed(plan_dir, args.spec, ours, pb.read_stale(manifest), manifest)


def _refuse(lines, fix, lead="LINT"):
    for line in lines:
        print(f"{lead}: {line}")
    print(f"REFUSED: {len(lines)} error(s), and no file was written. Fix: {fix}")
    return 2


def cmd_fields(args):
    """Fill the generated blocks of one level. The module docstring holds each state and its outcome."""
    import plan_build as pb
    import plan_fields as pf
    import plan_owed as owed
    import plan_typed_build as tb
    import scaffold_plan as sp
    level, templates = args.session, sp.DEFAULT_TEMPLATES
    if not LEVEL_RE.fullmatch(level):
        print(f"REFUSED: --session {level} names no session, no sprint and not the plan. Fix: pass S01-01, S01 or PLAN.")
        return 2
    of_session = "-" in level
    spec = pb.load_or_refuse(args.spec)
    if spec is None:
        return 2
    rows = [row for _at, name, row in pf._sessions(spec) if level in (PLAN, name, name.partition("-")[0])] if isinstance(spec, dict) else []
    if not rows or not isinstance(spec.get("abbrev"), str):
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
    try:
        if manifest.exists():
            pb.read_manifest(manifest)
    except pb.MANIFEST_ERRORS as exc:
        print(f"REFUSED: cannot read {manifest.name} ({type(exc).__name__}: {exc}). Fix: restore the file.")
        return 2
    try:
        ready = settle(spec, args.spec, args.bodies_dir, level, plan_dir, templates=templates, project_root=root, config=config)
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

        def step():
            """(the files of the level with their old and new bytes, faults, notes), read from the disk as it stands now."""
            skeleton, filled, notes, errors = render_plan(ready.fields, plan_dir, bodies, templates=templates, project_root=root, config=config,
                                                          copies=ready.copies, changes=changes, shared=ready.shared, caps=caps, lacks=ready.lacks)
            if errors:
                return {}, errors, []
            files, faults, more = new_files(skeleton, filled, level, plan_dir, templates) if of_session else level_files(
                skeleton, filled, level, plan_dir, templates, fields=ready.fields, changes=changes, project_root=root, config=config)
            if faults := faults or [f"{rel}: it shows a field of another session that nobody typed yet: {'; '.join(f'{row.session} {row.path}' for row in ready.lacks)}"
                                    for rel, (old, new) in files.items() if ready.lacks and owed.NEUTRAL.encode() in new]:
                return {}, faults, []
            return _with_copy(files, ready, level, plan_dir, root) if of_session else files, [], [*notes, *more]

        files, faults, notes = step()
        if faults:
            return _refuse(faults, "correct the spec, or restore what the line names, then re-run this command.")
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
    done, failed = {}, None
    for number in range(ROUNDS):
        landed = []
        try:
            files = files if number == 0 else step()[0]
            _write(files, plan_dir, landed)
        except OSError as exc:
            failed = " ".join(f"{type(exc).__name__}: {exc}".split())
            print(f"FAILED: the write stopped after {len(landed)} of {sum(old != new for old, new in files.values())} files ({failed}). "
                  f"Written: {', '.join(landed) or 'none'}. Fix: free the plan folder, then run this command again.")
        try:
            _record(files, landed, manifest, args, plan_dir, done)
        except pb.MANIFEST_ERRORS as exc:
            failed = True
            print(f"FAILED: {manifest.name} does not hold the new hash of {', '.join(landed)} ({type(exc).__name__}: {exc}). Fix: free the file. The next build reports "
                  "these files as changed, so compare them, then build with --force.")
        done.update(dict.fromkeys(landed))
        if failed or not landed:
            break
    print(f"fields session={level} changed={len(done)} files={len(files)}\nexit={3 if failed else 0}")
    return 3 if failed else 0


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
