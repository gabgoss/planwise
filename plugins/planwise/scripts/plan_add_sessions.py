"""The `add-sessions` command of `plan_build.py`: render named sessions into an existing built plan.

`plan_build.py` documents the command line and the report. Three rules hold for every
run, and they are why this is not a `build` with a filter:

    No existing path is written. A rendered path that exists refuses the whole run.
    No existing file changes. A gate that rewrites one gets its bytes put back.
    No existing manifest hash moves. A hand edit stays a hand edit to the next build.

The Sprint Plan and the Master Plan are hand-edited prose, so the run prints their new
lines and edits neither file. A printed table row has the columns of its table on disk, matched by name.

The derived Depends On entries go into the new files and the printed Session Details blocks.
A built task that an added task produces for gets a NOTE per line it would gain, and exit 1.
Neither holds for a session of version 2, because the render writes its entries from the fields.

With a session of version 2 in the plan the run does what `build` does with the typed fields. It refuses an answer whose text changed and an
error of a check at the moment `lint`. It records the changed values and the answers as its last step before the write. It prints one `ASK` line for each
open question of the plan and of a named session, and exits 1 while one is open. A question of another session gives no line. The logs and the dates
of the plan documents stay to the next build, because this command writes none of them. The gate `checks` reads the plan with the printed rows in it.

A sprint of a version 2 plan that gets its second session gets its Sprint Signoff too. A Signoff that stands on the disk
stays as it is, and the run prints its new lines as `ADD-ROW`.
"""

import os
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # a direct import must not grow scripts/__pycache__
sys.path.insert(0, str(Path(__file__).resolve().parent))

import plan_build as pb
import plan_build_checks as build_checks
import plan_open_slots as open_slots
import plan_typed_build as typed_build
import scaffold_depends as sd
import scaffold_plan as sp
from markdown_parser import retried_cells, split_row_cells
from plan_copies import double_at
from render_rows import table_row
from render_writeback import old_part

# The gates whose detail lines name the file they are about. A scan line names the cited file and never the
# task that cites it, and the index gate speaks about the whole plan, so neither is cut.
FILE_GATES = ("estimates", "headings", "deviations", "aliases", "pre-edit", "dependencies")
FAILED_CALL_RE = re.compile(r"\bexit=[1-9]|: ERROR:")  # an estimates call that failed may name no file
UNGRADED = "cannot grade the tree"  # the deviation gate graded nothing
NAMED_TASK_RE = re.compile(r"\btask [\w-]*?(S\d{2,}-\d{2,}-\d{2,})(?![\w-])")  # a task a lint message names by id


def _group(rel):
    """The session of a rendered path, the plan group of a plan document, or None for any other file."""
    doc = pb.doc_id(rel)
    return None if doc is None else pb.session_of(doc)


def session_files(tree, sessions):
    """The rendered files of the named sessions: each session document, and each other file in its folder."""
    folders = tuple({f"{rel.rsplit('/', 1)[0]}/" for rel in tree if _group(rel) in sessions})
    return {rel: text for rel, text in tree.items()
            if _group(rel) in sessions or (pb.doc_id(rel) is None and rel.startswith(folders))}


def named_sessions(core, sessions):
    """[(sprint, session)] of the core spec for each named SXX-YY, in spec order."""
    return [(sprint, session) for sprint in core["sprints"] for session in sprint["sessions"]
            if f"S{sprint['number']:02d}-{session['number']:02d}" in sessions]


def plan_documents(skeleton, pairs):
    """The Master Plan and the Sprint Plan of each sprint that holds a named session."""
    wanted = {"MASTER", *(f"S{sprint['number']:02d}" for sprint, _session in pairs)}
    return {rel: text for rel, text in skeleton.items() if pb.doc_id(rel) in wanted}


def row_patterns(core, pairs):
    """One test per named session: a line holds its session id, or its sprint and session folders.

    The Sprint Plan names a session by id. The Master Plan tracking row names it by
    `Sprint-XX` and the session folder.
    """
    tests = []
    for sprint, session in pairs:
        sid = re.compile(rf"(?<!\w){re.escape(sp.session_id(core, sprint, session))}(?!\d)")
        folder = sp.session_dir(sprint, session).rsplit("/", 1)[1]
        folder_re = re.compile(rf"(?<![\w-]){re.escape(folder)}(?![\w-])")
        sprint_re = re.compile(rf"(?<!\w)Sprint-{sprint['number']:02d}(?!\d)")
        tests.append((sid, folder_re, sprint_re))
    return tests


def _table_lines(lines):
    """[(line index, the heading above, the header cells)] of each table line outside a fence."""
    found, heading, header, depth = [], "", None, ()
    for k, line in enumerate(lines):
        depth = sp.fence_step(line, depth)
        if not depth and line.startswith("|"):
            header = header or split_row_cells(line)
            found.append((k, heading, header))
            continue
        header = None
        if not depth and re.match(r"#{1,3} ", line):
            heading = sp.norm_heading(line)
    return found


def _names(header):
    return [name.casefold() for name in header]


def rows_as_held(text, held):
    """The lines of a rendered plan document, with each table row in the columns of the table that `held` has there.

    `held` is the text of the same document on disk. The two tables stand below the same heading, and the
    columns match by name. A column that only `held` has gives `n/a`, and a column that it lacks is left out.
    A table with the same header, or with no table to match, keeps its lines.
    """
    on_disk = {}
    for _k, heading, header in _table_lines(held.splitlines()):
        on_disk.setdefault(heading, []).append(header)
    lines = text.splitlines()
    for k, heading, header in _table_lines(lines):
        names = _names(header)
        target = max(on_disk.get(heading, []), key=lambda other: len(set(names) & set(_names(other))), default=[])
        cells = retried_cells(lines[k], split_row_cells(lines[k]), len(names))
        if _names(target) == names or not set(names) & set(_names(target)) or len(cells) != len(names):
            continue
        by_name = dict(zip(names, cells, strict=True))
        lines[k] = table_row(heading, target, [by_name.get(name, "n/a") for name in _names(target)])
    return lines


def add_row_lines(plan_files, tests, out):
    """One `ADD-ROW: {rel}: {line}` per line of the plan documents that names a session.

    A table row takes the columns of its table in the file under `out`. The rendered line decides whether it
    names a session, because the table on disk may lack the column that does.
    """
    rows = []
    for rel, text in plan_files.items():
        held = (out / rel).read_bytes().decode("utf-8") if (out / rel).is_file() else ""
        rows.extend(f"ADD-ROW: {rel}: {shown.rstrip()}"
                    for line, shown in zip(text.splitlines(), rows_as_held(text, held), strict=True)
                    if any(sid.search(line) or (folder.search(line) and sprint.search(line))
                           for sid, folder, sprint in tests))
    return rows


def sessions_line(core, pairs):
    """The session counts of the spec: one per sprint that holds a named session, then the plan's."""
    sprints = {sprint["number"]: len(sprint["sessions"]) for sprint, _session in pairs}
    total = sum(len(sprint["sessions"]) for sprint in core["sprints"])
    return f"SESSIONS: sprint={','.join(str(sprints[n]) for n in sorted(sprints))} plan={total}"


def writeback_master(plan_files, out, built):
    """The built Master Plan text under `out` for a tree that holds no Master Plan, else None.

    A tree that holds the Master Plan reads its own copy, rendered from the current bodies.
    `plan_documents` always adds the Master Plan, so this command reads `out` only when a
    meta tree or a later caller passes plan files without it.
    """
    if any(pb.doc_id(rel) == "MASTER" for rel in plan_files):
        return None
    rel = next((rel for rel in built if pb.doc_id(rel) == "MASTER"), None)
    return (out / rel).read_text(encoding="utf-8") if rel and (out / rel).is_file() else None


def _session_of_task(task_id):
    """The session `SXX-YY` of a task id, after a plan abbreviation of any shape."""
    return "-".join(task_id.rsplit("-", 3)[1:3])


def late_consumers(register, plans, out, old, sessions, abbrev):
    """(NOTE lines, finding NOTE lines) for the built tasks that an added task produces for.

    `register` holds the plan documents as the current bodies render them. `plans` names the
    plan documents under the names they have on disk, so a Sprint Plan added by hand is read
    too. This command changes no existing file, so it prints each line the entry would change.
    `old` also names the fields copies, so `old_part` leaves out the built sessions of version 2.
    """
    pairs = [(producer, consumer, source) for producer, consumer, source in sd.register_pairs(register, abbrev)
             if _session_of_task(producer) in sessions and _session_of_task(consumer) not in sessions]
    rels = [rel for rel in old if rel.endswith(".md") and (out / rel).is_file()]
    rels += [rel for rel in plans if sp.file_kind(rel) == "sprint" and (out / rel).is_file()]
    built = {rel: (out / rel).read_text(encoding="utf-8") for rel in rels}
    built = {rel: text for rel, text in old_part({**dict.fromkeys(old, ""), **built}).items() if rel in built}
    after, _notes, findings = sd.depends_writeback(built, abbrev, pairs=pairs)
    lines = [f"NOTE: {rel}: an added task produces for a task here, and this command changes no existing file. "
             f"The derived line is: {new.strip()} Fix: add the row that names the producer to the plan, then "
             f"run scaffold_plan.py writeback --dir {out}."
             for rel in sorted(built)
             for held, new in zip(built[rel].split("\n"), after[rel].split("\n")) if held != new]
    return lines, findings


_SLOT_RE = re.compile(r"\{([^{}\s][^{}]*)\}")
_OWNED_HINTS = ("--side", "**Total:", "rather than repeating")


def _old_form(line):
    """True for a line that holds a FILL marker, or a slot name the render does not keep for run time."""
    return "<!-- FILL" in line or any(not sp.RUNTIME_NAME_RE.fullmatch(m.group(1)) for m in _SLOT_RE.finditer(line))


def _command_spans(line):
    """The backticked spans of a coverage line: a ticked checkbox or reworded prose is no drift."""
    return tuple(re.findall(r"`[^`]*`", line))


def drift_lines(fresh, out):
    """(NOTE lines that set exit 1, migration NOTE lines) for existing files under `out`.

    The build-owned lines of each file are compared as ordered lists, an Orchestration line by
    its command spans only. A line the fresh render adds, changes or drops, or a new order, gets
    an exit-1 NOTE. A file whose built line
    still holds a FILL marker or a slot name predates the derived form, so it gets one
    migration NOTE instead and leaves the exit code alone.
    """
    notes, migrate = [], []
    for rel, text in fresh.items():
        kind = sp.file_kind(rel)
        if kind not in ("sprint", "orchestration") or not (out / rel).is_file():
            continue
        disk = (out / rel).read_bytes().decode("utf-8")
        key = _command_spans if kind == "orchestration" else str
        held, now = sp.build_owned_lines(disk), sp.build_owned_lines(text)
        held_keys, now_keys = [key(line) for line in held], [key(line) for line in now]
        if held_keys == now_keys:  # the same lines in the same order
            continue
        changed = [f"changes this line: {line}" for line, k in zip(now, now_keys) if k not in held_keys]
        changed += [f"drops this line: {line}" for line, k in zip(held, held_keys) if k not in now_keys]
        changed = changed or ["reorders these lines: " + " / ".join(now)]
        if any(hint in line and _old_form(line) for line in disk.split("\n") for hint in _OWNED_HINTS):
            migrate.append(f"NOTE: {rel}: a build-owned line predates the derived form, so this command does not "
                           f"compare it. Fix: rebuild the plan, or run scaffold_plan.py writeback --dir {out} once.")
            continue
        fix = (f"run scaffold_plan.py writeback --dir {out}" if kind == "sprint"
               else "edit the coverage line in this file to the text shown")
        notes.extend(f"NOTE: {rel}: the fresh render {what} Fix: {fix}." for what in changed)
    return notes, migrate


def block_lines(plan_files, core, pairs, out, templates):
    """The `BLOCK:` lines to copy: each named session's `## Session Details` block.

    A Sprint Plan that does not exist under `out` is printed whole, because this command writes none.
    """
    patterns = sp.template_heading_sets(templates)["sprint"][0]
    lines = []
    for rel, text in plan_files.items():
        if pb.doc_id(rel) == "MASTER":
            continue
        body = text.split("\n")
        if not (out / rel).is_file():
            lines.extend(f"BLOCK: {rel}: {line.rstrip()}" for line in body)
            continue
        levels = pb.heading_levels(body, patterns)
        for sid, _folder, _sprint in row_patterns(core, pairs):
            for start in (k for k, level in levels.items() if level == 3 and sid.search(body[k])):
                end = pb.before_separator(body, start, pb.section_end(body, levels, start))
                lines.extend(f"BLOCK: {rel}: {line.rstrip()}" for line in body[start:end])
    return lines


def held_sessions(out, old):
    """The sessions the plan on disk already holds, by its manifest and by its Orchestration files."""
    listed = {_group(rel) for rel in old if (out / rel).is_file()}
    found = {_group(path.name) for path in out.rglob("*-Orchestration.md")}
    return (listed | found) - {None, pb.PLAN_GROUP}


def moved_sessions(out, old, tree):
    """The built Orchestration files on disk that the spec no longer renders at their path."""
    return [rel for rel in old
            if (pb.doc_id(rel) or "").endswith("-ORCH") and (out / rel).is_file() and rel not in tree]


def only_new(report, files):
    """(the gate report cut to the lines about a new file, the count of the lines cut).

    A line is about a new file when it names one. A line that reports a failed estimates
    call or an ungraded tree stays, because it may name no file. A dependencies line that
    names a new task as the producer stays, because its file is the built task that reads
    the new output. A finding with no detail line stays too.
    """
    names = tuple(rel.rsplit("/", 1)[-1] for rel in files if pb.doc_id(rel) is not None)
    new_ids = {pb.doc_id(rel) for rel in files} - {None}
    kept_report, outside = [], 0
    for name, status, figures, details in report:
        if name in FILE_GATES and details and figures != "crashed=1":
            kept = [line for line in details if any(new in line for new in names) or UNGRADED in line
                    or (name == "estimates" and FAILED_CALL_RE.search(line))
                    or (name == "dependencies" and new_ids.intersection(NAMED_TASK_RE.findall(line)))]
            outside += len(details) - len(kept)
            graded = [line for line in kept if " ERROR: " in line] if name in ("pre-edit", "dependencies") else kept
            status, details = ("finding" if graded else "ok"), kept
        kept_report.append((name, status, figures, details))
    return kept_report, outside


def status_notes(report, out, built, asks=()):
    """A NOTE for the built Master Plan that still reads ready while the gate `dependencies` or `checks` holds a finding, or a question is open.

    `build` sets that status itself. This command changes no existing file, so it names the line to change.
    """
    named = " and ".join(name for name, status, _figures, _details in report if name in ("dependencies", "checks") and status == "finding")
    until = [f"the {named} finding is fixed"] * bool(named) + ["each question of an ASK line has its answer"] * bool(asks)
    if not until:
        return []
    return [f"NOTE: {rel}: the status reads READY_TO_EXECUTE, and this command changes no existing file. "
            f"Fix: set it to {pb.PARTIAL_STATUS} until {' and '.join(until)}."
            for rel in built if pb.doc_id(rel) == "MASTER" and (out / rel).is_file()
            and pb.READY_STATUS_RE.search((out / rel).read_text(encoding="utf-8"))]


def hold_bytes(out):
    """{path: bytes} of every Markdown file already under `out`."""
    return {path: path.read_bytes() for path in sorted(Path(out).rglob("*.md")) if path.is_file()}


def put_back(held, out):
    """Restore each held file that changed. Return their paths relative to `out`."""
    changed = []
    for path, data in held.items():
        if not path.is_file() or path.read_bytes() != data:
            path.write_bytes(data)
            changed.append(path.relative_to(Path(out)).as_posix())
    return changed


def read_built_manifest(path):
    """(file hashes, stale hashes, marker record) of the manifest a build wrote."""
    return pb.read_manifest(path), pb.read_stale(path), pb.marker_table(path)  # each doc's entry as stored


def record_added(path, out, added, old, stale, markers, granted=None, size=None, place=None):
    """Add the new files to the manifest. Every earlier hash stays as the last build wrote it. `place` is the plan folder that it keeps."""
    hashes = {**old, **{rel: pb.file_hash(Path(out) / rel) for rel in added}}
    pb.store_manifest(path, hashes, {rel: digest for rel, digest in stale.items() if rel not in added}, markers,
                      granted, size, place)


def whole_plan(skeleton, docs, spec, abbrev, templates, rendered):
    """Each file of the plan with its bodies, under the names that a build writes. `rendered` holds the texts that the run made already."""
    from plan_fields import version_of
    tree = {**sp.sprint_writeback(pb.apply_bodies(skeleton, docs, templates)[0], abbrev)[0], **rendered}
    return pb.meta_tree(tree, abbrev, version_of(spec) == 2) if pb.is_meta(spec) else tree


def cmd_add_sessions(args):
    from plan_fields import version_of

    refusal = pb.build_inputs_refusal(args)
    if refusal:
        print(refusal)
        return 2
    state = {}
    ready = pb.render_command(args, args.date, state)
    if ready is None:
        return 2
    caps, spec, core, skeleton, index = ready
    sessions = list(dict.fromkeys(args.sessions))
    in_spec = {pb.session_of(doc) for doc in index} - {pb.PLAN_GROUP}
    unknown = [s for s in sessions if s not in in_spec]
    if unknown:
        for s in unknown:
            print(f"REFUSED: session {s} is not in the spec. Fix: pass a session such as S01-01.")
        return 2
    abbrev = core["abbrev"]
    if pb.is_meta(spec):
        root = f"Meta-{abbrev}"
        if Path(args.out).resolve().name == root:
            print(f"REFUSED: --out {args.out} already ends in {root}, and the build adds that folder. "
                  "Fix: pass its parent folder.")
            return 2
        args.out = str(Path(args.out) / root)
    out = Path(args.out)
    if not out.is_dir():
        print(f"REFUSED: {args.out} is not a built plan folder. Fix: pass the folder that build wrote.")
        return 2
    path = pb.manifest_path(args.spec, spec)
    missing = typed_build.version_errors(spec, path) if pb.REFUSE_MISSING_VERSION else []
    if missing:
        pb.refuse_errors(missing, "version", typed_build.VERSION_FIX)
        return 2
    try:
        old, stale, known = read_built_manifest(path)
    except pb.MANIFEST_ERRORS as exc:
        print(f"REFUSED: cannot read {path.name} ({type(exc).__name__}: {exc}). "
              "Fix: run build for this plan first, or restore the file.")
        return 2
    if double := double_at(out, manifest=path):
        print(f"REFUSED: {double}. No file was written.")
        return 2
    if not any((out / rel).is_file() for rel in old):
        print(f"REFUSED: {args.out} holds no file that {path.name} lists. Fix: pass the folder that build wrote.")
        return 2

    granted = pb.granted_table(path)  # the manifest read above, so a missing record means a build before it
    docs, load_errors, figures = pb.load_all_bodies(args.spec, args.bodies_dir, core, index, spec)
    typed = state.get("typed", spec)
    lint = [line for group in (pb.PLAN_GROUP, *sessions)  # the plan bodies fill the printed rows
            for line in pb.lint_bodies(index, docs, load_errors, group, known, granted, known is None, typed)[0]]
    if lint:
        pb.refuse_errors(lint, "bodies lint", "correct the bodies files, then re-run this command.")
        return 2
    pairs = named_sessions(core, sessions)
    skeleton_new = session_files(skeleton, sessions)
    held_signoffs = {}
    for rel, text in typed_build.signoffs(core, pairs, skeleton).items():
        name = next(iter(pb.meta_tree({rel: text}, abbrev, True))) if pb.is_meta(spec) else rel
        (held_signoffs if os.path.lexists(out / name) else skeleton_new)[rel] = text
    files, left = pb.apply_bodies(skeleton_new, docs, args.templates)
    unfilled = open_slots.slot_errors(open_slots.open_slots(skeleton_new, files, args.templates, spec))
    if unfilled:
        pb.refuse_errors(unfilled, "open slot", "write a body for the slot, or type the field that fills it.")
        return 2
    plan_files, _left = pb.apply_bodies(plan_documents(skeleton, pairs), docs, args.templates)
    plan_docs = {pb.doc_id(rel) for rel in plan_files}  # the plan documents this run re-renders
    plan_files, writeback_notes, writeback_findings = sp.sprint_writeback(plan_files, abbrev,
                                                                          writeback_master(plan_files, out, old))
    authored = {**plan_files, **held_signoffs}  # for ADD-ROW: a derived cell names a producer's session, and its row is no new row
    derived, depends_notes, depends_findings = sd.depends_writeback(old_part({**files, **plan_files}), abbrev,
                                                                    writeback_master(plan_files, out, old))
    files, plan_files = ({rel: derived.get(rel, text) for rel, text in tree.items()} for tree in (files, plan_files))
    writeback_notes, writeback_findings = writeback_notes + depends_notes, writeback_findings + depends_findings
    others, _others_left = pb.apply_bodies({rel: text for rel, text in skeleton.items()  # the other sprints' plans
                                            if sp.file_kind(rel) == "sprint" and rel not in plan_files},
                                           docs, args.templates)
    plan_master = next((text for rel, text in plan_files.items() if pb.doc_id(rel) == "MASTER"), None)
    others = sp.sprint_writeback(others, abbrev, plan_master or writeback_master({}, out, old))[0]
    orchestrations, _orch_left = pb.apply_bodies({rel: text for rel, text in skeleton.items()  # with their bodies, as built
                                                  if sp.file_kind(rel) == "orchestration" and rel not in files},
                                                 docs, args.templates)
    whole = whole_plan(skeleton, docs, spec, abbrev, args.templates, {**files, **plan_files}) if state else {}
    register = {**others, **plan_files}
    if not plan_master and (built_master := writeback_master({}, out, old)):
        register[f"{abbrev}-Master-Plan.md"] = built_master
    fresh = {**orchestrations, **others, **plan_files}
    if pb.is_meta(spec):  # compare under the names the build wrote
        fresh = pb.meta_tree(fresh, abbrev, version_of(spec) == 2)
    drift, migrate = drift_lines(fresh, out)
    late, late_findings = late_consumers(register, fresh, out, old, sessions, abbrev)
    # `register` also holds the Sprint Plans this run does not re-render, and the write-backs above read some rows twice.
    drift, writeback_findings = drift + late, list(dict.fromkeys(
        writeback_findings + sd.gap_findings(register, abbrev) + late_findings))
    if pb.is_meta(spec):
        plan_level = f"{pb.OUTPUTS_DIR}/.gitkeep"  # `meta_tree` adds it, and the built plan already holds it
        skeleton_new, files, plan_files, authored = (
            {rel: text for rel, text in pb.meta_tree(tree, abbrev, version_of(spec) == 2).items() if rel != plan_level}
            for tree in (skeleton_new, files, plan_files, authored))
    over = sp.path_cap_lines(list(files), args.out, caps)
    if over:
        print("\n".join(over))
        return 2
    existing = [rel for rel in files if os.path.lexists(out / rel)]
    if existing:
        for rel in existing:
            print(f"EXISTS: {rel}")
        print(f"REFUSED: {len(existing)} path(s) already exist under {args.out}. "
              "Fix: name only sessions the plan does not hold yet.")
        return 2
    again = [s for s in sessions if s in held_sessions(out, old)]
    if again:
        for s in again:
            print(f"REFUSED: session {s} is already in the plan under {args.out}. "
                  "Fix: name only sessions the plan does not hold yet.")
        return 2
    moved = moved_sessions(out, old, skeleton)
    if moved:
        for rel in moved:
            print(f"MOVED: {rel}")
        print(f"REFUSED: the spec renames, renumbers or drops {len(moved)} built session(s). "
              "Fix: restore their names and numbers in the spec, and give each new session an unused number.")
        return 2

    if build_checks.refused(args, state, whole):
        return 2
    leaked = {rel: names for rel, text in skeleton_new.items()
              if rel.endswith(".md") and not open_slots.of_version_2(rel, spec) and (names := sp.unmasked_braces(text))}
    # The new documents and the plan documents this run re-renders take their current counts. Every other
    # document keeps its entry as the last build wrote it.
    new_index = {doc: info for doc, info in index.items() if pb.session_of(doc) in sessions or doc in plan_docs}
    # A manifest with no marker record keeps none: a record of the new documents alone would hide that.
    markers = None if known is None else {**known, **pb.known_markers(known, new_index, docs)}
    granted = {**{doc: v for doc, v in granted.items() if doc not in new_index},
               **pb.grandfather_record(known, granted, new_index, docs)}
    size = pb.size_record(spec, pb.render_config(args))
    place = typed_build.place_to_keep(out, spec, sp.config_root(args.config))
    held = hold_bytes(out)
    unrecorded = typed_build.record_changes(state, args.bodies_dir)
    if unrecorded:
        pb.refuse_errors(unrecorded, "record", "free the file, then re-run this command.")
        return 2
    landed = []
    try:
        pb.write_built(files, out, landed)
        record_added(path, out, landed, old, stale, markers, granted, size, place)
    except OSError as exc:
        reason = " ".join(f"{type(exc).__name__}: {exc}".split())
        for rel in landed:
            print(f"LANDED: {rel}")
        print(f"FAILED: the write stopped after {len(landed)} of {len(files)} files ({reason}). "
              "Fix: delete the LANDED files, free the --out folder, then re-run.")
        print(f"fill_remaining={left}\nexit=3")
        return 3
    print(f"added {len(files)} files to {args.out}; fill_remaining={left}; surviving_placeholders="
          f"{sum(len(v) for v in leaked.values())}")
    for rel, names in leaked.items():
        print(f"SURVIVING: {rel}: {', '.join(names)}")

    try:
        report = pb.run_chain(args, files, abbrev)
    finally:
        restored = put_back(held, out)
    report, outside = only_new(report, files)
    pb.print_gates(report, len(files))
    print(f"outside={outside}")
    for rel in restored:
        print(f"KEPT: {rel}: a gate rewrote this file, and the run put its bytes back")
    for line in pb.delta_lines(args.out, files, figures):
        print(line)
    try:
        record_added(path, out, landed, old, stale, markers, granted, size)  # the estimates gate rewrote the new task files
    except OSError as exc:
        for rel in landed:
            print(f"LANDED: {rel}")
        print(f"REFUSED: the manifest rewrite failed ({type(exc).__name__}: {exc}). Fix: delete the LANDED files, "
              "free the --out folder, then re-run. Do not run build --force, which overwrites hand edits.")
        print(f"fill_remaining={left}\nexit=3")
        return 3

    for rel in plan_files:
        if pb.doc_id(rel) != "MASTER" and not (out / rel).is_file():
            print(f"NOTE: {rel} does not exist under {args.out}. This command writes no Sprint Plan, so add it by hand.")
    asks = [ask.line for ask in state.get("asks", ()) if ask.group in (pb.PLAN_GROUP, *sessions)]
    for line in writeback_notes + writeback_findings + drift + migrate + asks + status_notes(report, out, old, asks):
        print(line)
    printed = [*add_row_lines(authored, row_patterns(core, pairs), out),
               *block_lines(plan_files, core, pairs, out, args.templates)]
    for line in printed:
        print(line)
    unfilled = sum("<!-- FILL:" in line for line in printed)
    if unfilled:
        print(f"NOTE: {unfilled} printed line(s) still hold a FILL marker. Write its body in the plan bodies file.")
    print(sessions_line(core, pairs))
    findings = any(status == "finding" for _name, status, _figures, _details in report)
    code = 1 if left or leaked or unfilled or findings or writeback_findings or drift or asks else 0
    print(f"fill_remaining={left}\nexit={code}")
    return code
