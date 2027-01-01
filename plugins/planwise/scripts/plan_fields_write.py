"""The write of `scaffold_plan.py fields`: the files, their hashes, the sizes and the totals, again and again until no figure moves.

The matrix in `plan_fields_command.py` names each outcome.

* `run(files, step, call)`: the exit code of the whole write, 0 or 3. `files` maps each path below the plan folder to `(old bytes, new bytes)`, and `step()` gives
  `(files, faults, notes)` again from the disk as it stands then. `call` is a `Call`.
* `Call(level, rels, plan_dir, root, manifest, known, spec_path, filled, givens)`: `rels` holds the paths of the render, and `known` the hashes of the manifest in front of the run.
  `filled(rel, text)` gives the pairs of a Recovery file with a text that no build and no field gave. `givens(rel)` gives what is known of a file, or None for one that nobody can compare:
  `now` (the texts of today), `last()` (those of the last copies), `texts()` (all, with the recorded values), `mask` (takes the figures of the write-back out of a text), `names()` (what `told_names` gives for the fields, the last copies and the record),
  and `carried(old)` (what `new_text` handed on for this text of the file).
* `rewritten(old, new, texts, mask, names, carried)`: one sentence for each line of `old` that no known text holds and that `new` lost, and for each one that stood in another order or twice.
* `with_copy(files, fields, session, plan_dir, project_root)`: the files with the fields copy of the session behind them.
* `locked(files, call)`: one sentence for each linked or read-only file that the run would write.
* `file_hash(data)`: the hash that the manifest holds for these bytes.

One round writes the texts, records their hashes, measures the sizes, and records the hashes of the files that the measuring wrote. A run that stops at any place
leaves a manifest that knows each file which landed before. The next round renders again, because the files of a plan show their own sizes. A round that writes
nothing, or that ends with the bytes of the round in front of it, is the last one. When `ROUNDS` rounds find no such end, the run names the files that still move and exits 3.

Behind the last round each written file is compared with its text from before the run. A line that went and that no known text holds is quoted in a `NOTE:` line, so no edit goes
without a word. A moved figure and the day of a run are no edit. A write-back of its own leaves old hashes in the manifest. In front of the first write the run gives a file its hash
when its whole text, without the figures, equals the whole text that the last copies or the fields of today give with the bodies.

What it cannot see: a file that somebody writes between the last look and the write, a typed number in the place of a figure, and a line that somebody took out of a pair.
"""

import functools
import hashlib
import re
import stat
import sys
from collections import Counter, namedtuple
from difflib import SequenceMatcher
from pathlib import Path

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

ROUNDS = 4  # the files of a plan show their own sizes, so each write can move a figure once more
Call = namedtuple("Call", "level rels plan_dir root manifest known spec_path filled givens", defaults=(lambda _rel, _text: (), lambda _rel: None))
OPEN = r"\{writeback:\w+\}"  # a word that the write-back fills in a text of the render
QUOTED = 20  # how many lines of one file the notes quote


def file_hash(data):
    """The hash of these bytes, as `file_hash` of `plan_build.py` takes it from a file."""
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def with_copy(files, fields, session, plan_dir, project_root):
    """Add the fields copy of the session behind the plan files."""
    import plan_fields as pf
    row = next(row for _at, name, row in pf._sessions(fields) if name == session)
    name = next(rel for rel in files if rel.endswith("-Orchestration.md")).replace("-Orchestration.md", "-Fields.json")
    path = Path(plan_dir) / name
    old, new = path.read_bytes() if path.is_file() else None, pf.session_copy(fields, row, root=project_root).encode("utf-8")
    if old is not None and b"\r\n" in old:
        new = new.replace(b"\n", b"\r\n")
    return {**files, name: (old, new)}


def _reason(exc):
    return " ".join(f"{type(exc).__name__}: {exc}".split())


def _text(path):
    return path.read_bytes().decode("utf-8", errors="replace")


# ---------------------------------------------------------------- what goes without a rule for it

def _forms(text, mask):
    """[(the line without its figures, the line itself)]. The two lines that the write-back writes whole keep their words."""
    from token_saver_writeback import _FOOTER_COMMAND
    lines = text.removeprefix("\ufeff").replace("\r\n", "\n").replace("{writeback:measured_command}", _FOOTER_COMMAND).split("\n")
    shown = [form.rstrip() + line[len(line.rstrip()):] for line, form in zip(lines, mask("\n".join(lines)), strict=True)]  # a mask takes the blanks at the end of a row
    return [(re.sub(r"\d[\d.,-]*", "#", line) if line.startswith(("**Measured:**", "**Context subtotal:**")) else form if line.strip() else "", line) for line, form in zip(lines, shown, strict=True)]


def _fits():
    """A test whether a line of a file is a line of a known text. A slot of the known text stands for each recorded value or for the day of a run, and an open word of the write-back for each word."""
    from plan_run_places import SLOT_RE, _same

    @functools.cache
    def fits(form, one):
        return (form == one or (SLOT_RE.search(one) is not None and _same(form, one))
                or (re.search(OPEN, one) is not None and re.fullmatch(r"\S+".join(map(re.escape, re.split(OPEN, one))), form) is not None))
    return fits


def told_names(parts, rows=()):
    """{(the name of an object, a key of it, "" for the object itself)} as `told_changes` can write it, for each field in these parts of a plan and in the rows of the record.
    `parts` holds (the front of the fields, such as `S01-01`, the object)."""
    from plan_record_rules import NAMED_BY
    from render_links import _object_of
    out = {_object_of(row["field"]) for row in rows if isinstance(row, dict) and isinstance(row.get("field"), str)}

    def walk(obj, where):
        for key, value in obj.items():
            out.add(_object_of(f"{where}.{key}"))
            if isinstance(value, dict):
                walk(value, f"{where}.{key}")
            for k, row in enumerate(value if isinstance(value, list) else (), 1):
                if isinstance(row, dict):
                    at = f"{where}.{key}[{next((row[name] for name in NAMED_BY if row.get(name) is not None), k)}]"
                    out.add(_object_of(at))
                    walk(row, at)

    for front, obj in parts:
        walk(obj, front)
    return out


def _is_note(line, names):
    """Whether the last line of a Master Plan is one that `told_changes` writes: each name and each key stands in `names`, at the places where the function writes them. The
    render takes this line from the disk, so a known text says nothing about it."""
    from plan_run_places import DAY_RE
    from render_links import told_changes
    note = re.fullmatch(rf"\*Last Updated: {DAY_RE.pattern}(?: \((.*)\))?\*", line)
    if note is None or note[1] is None or note[1] == told_changes([]) or re.fullmatch(r"\d+ changes", note[1]):
        return note is not None

    def is_part(part):
        objects, sep, rest = part.partition(": ")
        objects = re.split(r", | to ", objects if sep else part.removesuffix(" added"))
        keys = [one.strip("`") for one in rest.removesuffix(" changed").split(", ")] if sep else [""]
        return part.endswith(" changed" if sep else " added") and all((name, key) in names for name in objects for key in keys)

    return all(is_part(part) for part in re.sub(r" and \d+ more$", "", note[1]).split("; "))


def rewritten(old, new, texts, mask, names=(), carried=None):
    """The module docstring names the result. It knows no pair, no box and no table.

    A line that no known text holds went when the new text holds it less often. A line that the nearest known text holds at another place, or less often, went when it does not
    stand between the same two lines any more. `carried` is what `new_text` handed on: an old line that gave its mark or its cells to a new one is no loss when a known text holds the rest of it.
    """
    from plan_run_places import DAY_RE, SLOT_RE, WILD, with_recorded
    carried, mine, known, nearest = carried or {}, _forms(old, mask), set(), None
    fits, forms = _fits(), [form for form, _line in mine]

    def rows_of(text):
        """The lines of a known text, and a line with an open place as the file has it. Nothing else of the file comes into a known text."""
        rows = _forms(text, mask)
        open_ = {form for form, _line in rows if SLOT_RE.search(form) or re.search(OPEN, form)} - {*forms}
        alike = {one: form for one in open_ if (form := next((form for form in forms if fits(form, one)), None)) is not None}
        return [(alike.get(form, form), line) for form, line in rows]

    @functools.cache
    def rests():
        """The lines of the old text, and each one that gave something without it."""
        lines = old.split("\n")
        for k, (rest, _line) in carried.items():
            lines[k] = rest
        return [form for form, _line in _forms("\n".join(lines), mask)]

    def came_along(k):
        if k not in carried or carried[k][1] == mine[k][1]:
            return k in carried
        wild = r"(?:\\\||[^|])*" if rests()[k].lstrip().startswith("|") or "|" in rests()[k] else r".*"
        form = re.compile(wild.join(map(re.escape, rests()[k].split(WILD))))
        return any(form.fullmatch(text) for one in known for text in (with_recorded(one, DAY_RE.findall(rests()[k])) if SLOT_RE.search(one) else (one,)))

    came = {line: forms[k] for k, (_rest, line) in carried.items()}  # for the order of the new text and for its count alone
    theirs = [came.get(line, form) for form, line in _forms(new, mask)]
    if forms == theirs and not carried:
        return []
    for text in texts():
        rows = rows_of(text)
        known |= {form for form, line in rows if not line.startswith("*Last Updated:")}
        rows = [form for form, _line in rows]
        held = {*rows}
        loose = {*range(len(forms))} - {k for a, _b, size in SequenceMatcher(None, forms, rows, autojunk=False).get_matching_blocks() for k in range(a, a + size)}
        far = sum(form not in held for form in forms), len(loose)  # first the text with the most lines of the file, then the one with the most in their order
        nearest = (loose, held, far) if nearest is None or far < nearest[2] else nearest

    def around(rows):
        return [*zip(["", *rows], rows, [*rows[1:], ""], strict=False)]

    was, left, places, out = Counter(forms), Counter(theirs), {*around(theirs)}, []
    for k, ((form, line), place) in enumerate(zip(mine, around(forms), strict=True)):
        if form not in known:
            if line.strip() and (k in carried or left[form] < was[form]) and not came_along(k) and not _is_note(line, names):
                out.append(f"a person or a run changed this line, and it is written again: {line}")
        elif nearest and k in nearest[0] and form in nearest[1] and place not in places:
            shown = line if line.strip() else f"the empty line behind {next((one for _form, one in reversed(mine[:k]) if one.strip()), 'the start')!r}"
            out.append(f"a person or a run put this line in another order, and it is written again: {shown}")
    return [*dict.fromkeys(out)]


def _quoted(call, rel, old, new):
    """One sentence for each line of a file that somebody edited and that this run wrote again."""
    if old is None or new is None or not rel.endswith(".md") or call.known.get(rel) == file_hash(old) or (given := call.givens(rel)) is None:
        return []
    was, ends = (data.decode("utf-8", errors="replace") for data in (old, new))
    lines = rewritten(was, ends, given.texts, given.mask, given.names(), given.carried(was))
    out = [f"{rel}: {line}" for line in lines[:QUOTED]]
    return [*out, f"{rel}: {len(lines) - QUOTED} more lines that a person or a run changed are written again"] if len(lines) > QUOTED else out


def _of_builds(call):
    """The plan files with an old hash in which only the write-back moved something since the last build. Each other line equals the line of one whole known text, also the status and
    the last line of a Master Plan. A file with another status or another last line keeps its old hash, whoever wrote them."""
    fits, out = _fits(), []
    for rel in call.known if call.manifest.exists() else ():
        path = Path(call.plan_dir) / rel
        if not rel.endswith(".md") or not path.is_file() or file_hash(path.read_bytes()) == call.known[rel] or (given := call.givens(rel)) is None:
            continue
        rows = _forms(_text(path), given.mask)
        if any(line.startswith("*Last Updated:") and not _is_note(line, given.names()) for _form, line in rows):
            continue
        for text in (*given.now, *given.last()):
            known = _forms(text, given.mask)
            if len(rows) == len(known) and all(fits(form, one) and (form or line == other) for (form, line), (one, other) in zip(rows, known, strict=True)):
                out.append(rel)
                break
    return out


# ---------------------------------------------------------------- the sizes and the totals

def _measured_tasks(call):
    """The task files of the render whose figures this call may move."""
    from plan_copies import copies_of
    from plan_fields_command import is_started
    from plan_fields_pairs import SESSION_ID_RE
    from scaffold_plan import NUMBERED_TASK_RE
    plan = Path(call.plan_dir).absolute()
    recovery = {rel.rpartition("/")[0]: rel for rel in call.rels if rel.endswith("-Recovery.md")}

    @functools.cache
    def waits(rel):
        """Whether nobody has begun the session of this Recovery file."""
        return rel is not None and (plan / rel).is_file() and not is_started(_text(plan / rel)) and not call.filled(rel, _text(plan / rel))

    out = []
    for rel in call.rels:
        folder, _slash, name = rel.rpartition("/")
        path = plan / rel
        if not NUMBERED_TASK_RE.match(name) or not path.is_file() or not copies_of(path.parent):
            continue
        if SESSION_ID_RE.search(name)[0] == call.level or waits(recovery.get(folder)):
            out.append(path)
    return out


def _open_sprints(rels, level, plan, tasks):
    """The sprint folders whose Write-Set no task of `tasks` brings into the write-back, although this call writes a table that shows it."""
    from plan_copies import copies_of
    if "-" in level or (level == "PLAN" and tasks):
        return []
    covered = {path.parent.parent for path in tasks}
    found = [plan / rel for rel in rels if rel.endswith("-Sprint-Plan.md") and (level == "PLAN" or rel.endswith(f"-{level}-Sprint-Plan.md"))]
    return [path.parent for path in found if path.is_file() and path.parent not in covered and any(copies_of(folder) for folder in path.parent.iterdir() if folder.is_dir())]


def _write_sets(folders, plan, root):
    """The report of a write-back that prices the Write-Sets of these sprints and adds them up in the Master Plan, and touches no other figure."""
    import token_saver_writeback as tsw
    from plan_writeback import leave_filled_files
    from token_saver_derived import _write_write_sets
    moved = None
    for _try in range(tsw._COMMIT_TRIES):
        typed, held, original = tsw.TypedSizes(root), {}, {}
        for _pass in range(tsw._SELF_ROW_PASSES):
            report = {key: [] for key in ("changes", "left", "spans", "shares", "unreadable", "roles", "written", "errors")}
            buf, cache = tsw._Buffers(), tsw._FileCache(held, typed, True)
            _write_write_sets(buf, report, folders, plan, root, cache)
            leave_filled_files(buf, report)
            new = {path.resolve(): "\n".join(buf.lines[path]).encode("utf-8") for path in buf.changed()}
            original.update((path.resolve(), text.encode("utf-8")) for path, text in buf.original.items())
            if not cache.moved(original, new):
                break
            held = new
        if (moved := buf.commit(report)) is None or report["errors"]:
            return report
    report["errors"].append({"file": str(moved), "error": "another writer changed this file each time during the run. Run the command again"})
    return report


def _measure(call, landed, start):
    """Measure the sizes and add up the totals: (one line for each total that stays, why the write stopped or None).

    Each file that changed joins `landed`, and its bytes from before join `start`.
    """
    from datetime import date

    import token_saver_writeback as tsw
    from plan_fields_command import is_started
    from plan_writeback import keeping
    from scaffold_plan import SPEC_VALUE_ERRORS
    from scaffold_render import _today
    plan, root = Path(call.plan_dir).absolute(), Path(call.root) if call.root else Path.cwd()
    notes, wrong = [], []

    def shown(name):
        path = Path(name)
        return path.relative_to(plan).as_posix() if path.is_relative_to(plan) else path.as_posix()

    try:
        before = {path: path.read_bytes() for path in plan.rglob("*.md")}
        tasks = _measured_tasks(call)
        folders = _open_sprints(call.rels, call.level, plan, tasks)
        texts = {rel: _text(plan / rel) for rel in call.rels if rel.endswith("-Recovery.md") and (plan / rel).is_file()}
        kept = {plan / rel: call.filled(rel, text) for rel, text in texts.items() if not is_started(text)}
        for ready, write in ((tasks, lambda: tsw.write_estimates(tasks, plan, root, today=date.fromisoformat(_today()), generated_only=True)), (folders, lambda: _write_sets(folders, plan, root))):
            if not ready or wrong:
                continue
            with keeping(kept):
                report = write()
            for path in dict.fromkeys(Path(name) for name in (*report["written"], *(row["file"] for row in report["errors"]))):
                if path in before and path.is_file() and path.read_bytes() != before[path]:  # a restore that failed leaves the new bytes there
                    landed += [shown(path)] if shown(path) not in landed else []
                    start.setdefault(shown(path), before[path])
            notes += [f"{shown(row['file'])}: {row['what']}: {row['reason']}" for row in report["unreadable"]]
            wrong += [f"{shown(row['file'])}: {row['error']}" for row in report["errors"]]
    except (OSError, *SPEC_VALUE_ERRORS) as exc:
        return notes, _reason(exc)
    return notes, "; ".join(wrong) or None


# ---------------------------------------------------------------- the files that nobody may replace

def locked(files, call):
    """One sentence for each linked and each read-only file that the run would write. A replace turns a link into a plain file, and on Linux it takes no notice of the mode."""
    import token_saver_writeback as tsw
    from plan_fields_command import filled_by_hand, is_started
    plan = Path(call.plan_dir).absolute()

    def why(path):
        if path.is_symlink():
            return "is a link, and a write would put a plain file into its place. Write the plan where the link points to, or replace the link by the file"
        if path.is_file() and not path.stat().st_mode & stat.S_IWUSR:
            return "is read-only. Make it writable, or leave it out of the plan"
        return ""

    own = [rel for rel, (old, new) in files.items() if old != new]
    tasks = _measured_tasks(call)
    folders = {path.parent for path in tasks}
    near = {*folders, *(folder.parent for folder in folders), *_open_sprints(call.rels, call.level, plan, tasks)}
    near |= {folder.parent for folder in near if folder.parent != plan.parent and plan in (folder.parent, *folder.parent.parents)}
    others = []
    for rel in call.rels:
        path = plan / rel
        if rel not in own and rel.endswith(".md") and path.parent in near and why(path):
            is_file, name = path.is_file(), path.name
            if not (is_file and (filled_by_hand(name, _text(path)) or (name.endswith("-Recovery.md") and is_started(_text(path))))):
                others.append(rel)
    if others and not own and tasks:  # nothing but a figure can move, so ask which ones do
        moved = {Path(row["file"]) for row in tsw.write_estimates(tasks, plan, Path(call.root) if call.root else Path.cwd(), dry_run=True, generated_only=True)["changes"]}
        others = [rel for rel in others if plan / rel in moved]
    return [f"{rel}: this file {said}" for rel in (*own, *others) if (said := why(plan / rel))]


# ---------------------------------------------------------------- the write

def _write(files, plan_dir, landed):
    """Replace each file whose bytes change. Each finished path joins `landed`."""
    from atomic_replace import write_text_atomic
    for rel, (old, new) in files.items():
        if old != new:
            write_text_atomic(Path(plan_dir) / rel, new.decode("utf-8"))
            landed.append(rel)


def _record(start, landed, call):
    """Record the hash of each landed file that matched its old one.

    `start` maps a path to its bytes in front of the whole run.
    """
    import plan_build as pb
    if not landed or not call.manifest.exists():
        return
    ours = [rel for rel in landed if start[rel] is None or call.known.get(rel) == file_hash(start[rel])]
    if ours:
        pb.record_landed(call.plan_dir, call.spec_path, ours, pb.read_stale(call.manifest), call.manifest)


def run(files, step, call):
    """Write, record and measure until no figure moves. The module docstring names the arguments."""
    import plan_build as pb
    from scaffold_plan import SPEC_VALUE_ERRORS
    start, notes, last, failed = {}, [], None, False  # `start`: the bytes of each written file in front of this run
    plan = Path(call.plan_dir)

    def record(landed):
        """Whether the manifest took the hashes."""
        try:
            _record(start, landed, call)
        except pb.MANIFEST_ERRORS as exc:
            print(f"FAILED: {call.manifest.name} does not hold the new hash of {', '.join(landed)} ({type(exc).__name__}: {exc}). Fix: free the file. The next build reports "
                  "these files as changed, so compare them, then build with --force.")
            return False
        return True

    def now():
        return {rel: (plan / rel).read_bytes() if (plan / rel).is_file() else None for rel in start}

    try:
        if ours := _of_builds(call):
            call.known.update({rel: file_hash((plan / rel).read_bytes()) for rel in ours})
            pb.record_landed(call.plan_dir, call.spec_path, ours, pb.read_stale(call.manifest), call.manifest)
    except (OSError, pb.DocIdError, *pb.MANIFEST_ERRORS, *SPEC_VALUE_ERRORS):
        pass  # the old hash only says less
    for number in range(ROUNDS):
        landed, faults = [], []
        if number:
            try:
                again, faults, _notes = step()
            except (OSError, pb.DocIdError, *SPEC_VALUE_ERRORS) as exc:
                faults = [_reason(exc)]
            if faults:
                failed = True
                print(f"FAILED: the files of the plan changed during this command, so it stopped ({'; '.join(faults)}). Written: {', '.join(start) or 'none'}. "
                      "Fix: correct what the line names, then run this command again.")
                break
            files = again
        try:
            _write(files, plan, landed)
        except OSError as exc:
            failed = True
            print(f"FAILED: the write stopped after {len(landed)} of {sum(old != new for old, new in files.values())} files ({_reason(exc)}). "
                  f"Written: {', '.join(landed) or 'none'}. Fix: free the plan folder, then run this command again.")
        finally:  # an interrupt leaves the hashes of what landed too
            for rel in landed:
                start.setdefault(rel, files[rel][0])
            failed = not record(landed) or failed
        if not failed and (landed or not number):
            sized = []
            notes, why = _measure(call, sized, start)
            if why:
                print(f"FAILED: the sizes and the totals are not written ({why}). Written: {', '.join(dict.fromkeys([*landed, *sized])) or 'none'}. "
                      "Fix: correct or free what the line names, then run this command again.")
            failed = not record(sized) or bool(why)
            landed += sized
        held = now()
        if failed or not landed or held == last:
            break
        before, last = last or {}, held
    else:
        failed = True
        print(f"FAILED: after {ROUNDS} rounds the figures of these files still move: {', '.join(sorted(rel for rel, data in held.items() if before.get(rel) != data))}. "
              "Fix: run this command again. When the same files move each time, a file of the plan shows a size that hangs on itself, so take that size out of its text.")
    ends = now()
    for rel, old in start.items():
        lines = _quoted(call, rel, old, ends[rel])
        if not lines and old is not None and call.manifest.exists() and rel in call.known and call.known[rel] != file_hash(old):
            lines = [f"{rel}: somebody edited this file since the last build, so {call.manifest.name} keeps its old hash"]
        notes = [*notes, *lines]
    for line in notes:
        print(f"NOTE: {line}")
    print(f"fields session={call.level} changed={sum(data != start[rel] for rel, data in now().items())} files={len(files)}\nexit={3 if failed else 0}")
    return 3 if failed else 0


SPRINT_TOTAL_RE = re.compile(r"\*\*Total: (\d+) deliverables\*\*")


def with_total(text):
    """The text of a Sprint Plan, whose sentence `rather than repeating <n>` in the prose names the total of the table as it stands now."""
    from render_writeback import _TOTAL_REF_RE
    total = SPRINT_TOTAL_RE.search(text)
    return _TOTAL_REF_RE.sub(rf"\g<1>{total[1]}\g<3>", text) if total else text
