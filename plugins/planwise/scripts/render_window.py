"""How the estimate of a task adds up, and how full the main session gets.

`scaffold_render.py` puts each list of this module into the list of its document. This module imports `scaffold_render` only inside a function.

* `estimate_terms(env)` gives the printed addends of the typed task as `[(name, thousands of tokens, parts)]`: each addend that `price` of
  `plan_fields.py` returns, in its order. `parts` holds the pieces of work behind the addend `work` as `(name, number, thousands of tokens for each)`.
* `t_subtotal` writes the pair `subtotal`, `t_estimate` the header of the same file and `t_budget` its Token Budget line. All three take their total from the printed addends,
  so no rounding stands between them. The write-back re-rolls the same line behind the build.
* `window_terms(env)` gives the addends of the window of the main session, and `o_window` writes them into the pair `window` with the session target.
  A file of the plan has the size that the surface table of the same Orchestration shows. A task of the main session adds what its steps and
  checks take into the context, and its task file counts once, among the task files. The last addend holds each further file that `session_readers` of
  `render_readers.py` gives the orchestrator to read, such as the Master Plan and the document of a gate. The line `Further files of the orchestrator`
  below the window names each one with its size today. A file that is not on the disk has the size that the plan gives it, or 0, and the word `estimated`.
* `roll_window(buf, report, orch, write_surface, cache)` writes that line again behind the build, for the write-back. The label of an addend says what it
  counts, so each one can be measured again: the files of the plan by the surface table, and the reads by the tables of the task files. The start cost and the
  returns keep their figures, because no file holds them. The further files are measured on the disk or, when the same run writes one, by the text that `cache` holds.
  An estimated one keeps its size until it stands on the disk.

What the window leaves out: the work and the outputs of a task in the main session, and the texts that an author adds behind the render.
Each handler returns None for a document of version 1.
"""

import copy
import os
import posixpath
import re
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from render_acceptance import _kept
from render_reads import _walk_of
from render_rows import (
    H,
    consume,
    field_sub,
    read_pair,
    session_id,
    task_filename,
    task_id,
    typed_objects,
)
from render_tables import code
from render_totals import _figure, windows_of

# The words for an addend and for a piece of work. A new one of `plan_price_rules.py` shows its own name.
ADDEND_WORDS = {"reads": "reads \u2014 the sum of the ~Tokens column", "work": "working"}
WORK_WORDS = {"repair": "repair rounds", "retry": "further tries", "read": "second looks at a changed file", "step": "steps", "run": "further runs", "item": "items to show"}
WINDOW_LABEL = "Main session window"
ADDEND_RE = re.compile(r"~([\d.]+)K \(([^()]*)\)")
WINDOW_RE = re.compile(rf"\*\*{WINDOW_LABEL}:\*\* ~[\d.]+K tokens, (?:above|within) the session target of ([\d.]+)K: ({ADDEND_RE.pattern}(?: \+ {ADDEND_RE.pattern})*)")
FURTHER_LABEL = "Further files of the orchestrator"
FURTHER_RE = re.compile(r"(\d+) further files? of the orchestrator")
# One entry of the line that names these files: the path, the part, the size, and whether the size is an estimate.
ENTRY_RE = re.compile(r"(`+)(?!`)(?P<path>(?:(?!(?<!`)\1(?!`))[^\r\n])+)\1(?!`)(?:, the part (`+)(?!`)(?P<part>(?:(?!(?<!`)\3(?!`))[^\r\n])+)\3(?!`))? ~(?P<size>[\d.]+)K(?P<guess>, estimated)?(?:; |$)")
# The most lines that a runner returns, by section 1.28 of `references/agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md`.
RETURN_LINES = 18
CACHES = {".git", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"}
RETURN_LINE_BYTES = 100  # assumed: nobody measured the mean line of a return


def _thousands(tokens, exact=False):
    """Thousands of tokens at one decimal place, or with `exact` at as many places as the figure needs."""
    size = Decimal(str(tokens)) / 1000
    shown = size.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return size.normalize() if exact and shown != size else shown


# ---------------------------------------------------------------- the estimate of a task

def estimate_terms(env):
    """[(name, thousands of tokens, parts)] of the typed task of `env`, or None for a task that the plan does not hold."""
    def made():
        from plan_price_rules import WORK_COSTS, estimate, work_counts
        walk, task = _walk_of(env), env.typed_task
        found = estimate(walk.plan, walk.tasks, task, walk.root, walk.config)
        if found is None:
            return None
        parts = [(kind, number, _thousands(WORK_COSTS[kind][0], True)) for kind, number in work_counts(walk.around(task), task).items() if number]
        # The parts of the work add up without a rounding, so their addend has none either.
        return [(name, _thousands(tokens, name == "work"), parts if name == "work" else []) for name, tokens in found["addends"].items()]

    return _kept(env, ("estimate", id(env.typed_task)), made) if env.typed_task is not None else None


def _sum(terms):
    return sum((size for _name, size, *_more in terms), Decimal(0))


def _total(terms):
    return f"~{_sum(terms):f}K"


def t_estimate(lines, i, env):
    """The header `Estimated Tokens` with the total of the subtotal line."""
    terms = None if env.version == 1 else estimate_terms(env)
    if terms is None:
        return None
    consume(env, lines, i, 1, "derived")
    return [field_sub(lines[i], _total(terms))], 1


def t_budget(lines, i, env):
    """The line `Token Budget` with the total of the header, in the words of `scaffold_render.py`."""
    terms = None if env.version == 1 else estimate_terms(env)
    if terms is None:
        return None
    from scaffold_render import _t_token_budget
    shown = copy.copy(env)
    shown.task = {**env.task, "estimate_k": _sum(terms)}
    return _t_token_budget(lines, i, shown)


def t_subtotal(lines, i, env):
    """Each addend of the estimate, the parts of the working addend, and the total."""
    terms = None if env.version == 1 else estimate_terms(env)
    if terms is None:
        return None
    inner, count = read_pair(lines, i)
    consume(env, lines, i, count, "derived")
    shown = []
    for name, size, parts in terms:
        told = " + ".join(f"{WORK_WORDS.get(kind, kind)} {number} x {_figure(cost)}K" for kind, number, cost in parts)
        shown.append(f"~{size:f}K ({ADDEND_WORDS.get(name, name)}{f': {told}' if told else ''})")
    line = f"**Context subtotal:** {' + '.join(shown)} = **{_total(terms)} total**"
    return [lines[i], *(line if text.startswith("**Context subtotal:**") else text for text in inner), lines[i + count - 1]], count


# ---------------------------------------------------------------- the window of the main session

def _is_main(session, task):
    return session["mode"] != "DELEGATED" or bool(task.get("runs_in"))


def session_target(config):
    """The session target of a config in tokens. A value that is no number above 0 counts as absent."""
    from config_loader import get_token_saver_config
    for given in (config or {}, {}):
        figure = str(get_token_saver_config(given)["token_saver_session_target"]).strip()
        if figure.isdecimal() and int(figure):
            return int(figure)


def _reads_of(env, task):
    """The tokens that the steps and the checks of a task take into the context, without its task file."""
    from plan_price_rules import _reads
    walk, typed = _walk_of(env), typed_objects(env.typed_plan, env.sprint, env.session, task)[3]
    return _kept(env, ("reads", id(typed)), lambda: _reads(walk.plan, walk.around(typed), typed, walk.tasks, walk.root, walk.config, str(task["agent"]).lower()))


def _folder_files(folder):
    """The path of each file below a folder, from that folder. In a repository git says which ones count, and elsewhere each file outside a cache does.

    A folder that its repository ignores is read from the disk, and each repository below it answers for itself.
    """
    from plan_fields import _git, repository_of
    if repository_of(folder) and (os.path.lexists(folder / ".git") or not _git(folder.parent, "check-ignore", "-z", "--stdin", text=folder.name)):
        names = _git(folder, "ls-files", "-z", "-c", "-o", "--exclude-standard")
        if names is not None:
            return list(dict.fromkeys(names))
    names = []
    for above, below, files in os.walk(folder):
        inner = [name for name in below if name not in CACHES and os.path.lexists(os.path.join(above, name, ".git"))]
        below[:] = [name for name in below if name not in CACHES and name not in inner]
        names += [Path(os.path.relpath(os.path.join(above, name, file), folder)).as_posix() for name in inner for file in _folder_files(Path(above, name))]
        names += [Path(os.path.relpath(os.path.join(above, name), folder)).as_posix() for name in files]
    return names


def _tokens_today(path, part, root, config, cache=None):
    """The tokens of a file, of a part of it or of the files in a folder on the disk, or None when nothing stands there. It takes the heaviest tokenizer.

    `cache` is the `_FileCache` of a write-back. It gives a file that the same run writes the size that it will have.
    """
    from plan_fields import _files, repository_of
    from plan_price_rules import _tokens, installed_file
    from scaffold_plan import _below, path_kind
    from token_saver_typed import part_bytes
    from token_saver_writeback import _FileCache
    cache = _FileCache() if cache is None else cache
    file = installed_file(path) or root / os.path.expanduser(path)
    if os.path.isdir(file):
        folder, base = Path(os.path.abspath(file)), Path(os.path.abspath(root))
        if folder.is_relative_to(base) and repository_of(folder) == repository_of(base):
            key = folder.relative_to(base).as_posix()
            names = [name for name in _files(config, root) if key == "." or _below(name, key)]
            if not names:  # git ignores the folder
                base, names = folder, _folder_files(folder)
        else:  # no list of the project holds these files
            base, names = folder, _folder_files(folder)
        return sum(_tokens(cache.size(base / name), name, None) for name in names if path_kind(name) != "media" and os.path.isfile(base / name))
    if not os.path.isfile(file):
        return None
    if path_kind(path) == "media":
        return 0
    span = cache.span(part_bytes, Path(file), part) if part else None
    return _tokens(span[2] if span else cache.size(Path(file)), path, None)


def _planned_tokens(env, path, part):
    """The tokens that the plan gives a file which is not on the disk, behind the last task of the session."""
    from plan_price_rules import _tokens, row_size
    from plan_sizes import _sizes
    walk = _walk_of(env)
    task = typed_objects(env.typed_plan, env.sprint, env.session, env.session["tasks"][-1])[3]
    if "{" in path:  # a citation: its names are known when the task runs
        return row_size(path, part, walk.around(task), walk.tasks, walk.root, walk.config, None)[2]
    return _tokens(round(_sizes(walk.tasks, path, task, walk.root, walk.config, before=False)[0]), path, None)


def further_files(env):
    """[(path, part, thousands of tokens, estimated)] of each file that the orchestrator takes into its context and that no other addend holds."""
    return _kept(env, ("further files", env.sprint["number"], env.session["number"]), lambda: _further_files(env))


def _further_files(env):
    from render_readers import ORCHESTRATOR, session_readers
    readers, walk, name = session_readers(env), _walk_of(env), session_id(env.spec, env.sprint, env.session)
    # The close of the session writes the summary, so nobody reads it.
    own = {f"{name}-{kind}.md" for kind in ("Orchestration", "Recovery", "Summary")}
    held = {(read.path, "") for read in readers[ORCHESTRATOR] if read.kind == "plan" and (read.task or posixpath.basename(read.path) in own)}
    for task in env.session["tasks"]:
        if _is_main(env.session, task):  # `_reads_of` prices these, without the files that a rule orders the task to open
            held |= {(read.path, read.part) for read in readers[task_id(env.spec, env.sprint, env.session, task)] if read.use is None and read.kind not in ("plan", "rule")}
    wanted = {(read.path, " ".join(read.part.split())): None for read in readers[ORCHESTRATOR] if read.use is None}
    found = []
    for path, part in wanted:
        if (path, part) in held or (path, "") in held or (part and (path, "") in wanted):
            continue
        size = _tokens_today(path, part, walk.root, walk.config)
        found.append((path, part, _thousands(_planned_tokens(env, path, part) if size is None else size), size is None))
    return found


def further_line(files):
    """The line that names the further files with their sizes."""
    return f"**{FURTHER_LABEL}:** " + "; ".join(f"{code(path)}{f', the part {code(part)}' if part else ''} ~{size:f}K{', estimated' if guess else ''}" for path, part, size, guess in files)


def window_terms(env):
    """[(name, thousands of tokens)] for the window of the main session of `env`."""
    from config_loader import get_window_overhead
    from read_limits import estimate_tokens
    tasks, name = env.session["tasks"], session_id(env.spec, env.sprint, env.session)
    sizes = {entry["path"]: entry["tokens"] or 0 for entry in env.surface}
    start, measured = get_window_overhead(_walk_of(env).config or {})
    main = [task for task in tasks if _is_main(env.session, task)]
    returns = len(windows_of(env, env.sprint, env.session)) - bool(main)
    terms = [(f"start cost{'' if measured else ', assumed'}", start), *((kind, sizes.get(f"{name}-{kind}.md", 0)) for kind in ("Orchestration", "Recovery")),
             (f"{len(tasks)} task file{'s' if len(tasks) != 1 else ''}", sum(sizes.get(task_filename(env.spec, env.sprint, env.session, task), 0) for task in tasks))]
    if returns:
        terms.append((f"{returns} return{'s' if returns > 1 else ''} x {RETURN_LINES} lines", returns * estimate_tokens(RETURN_LINES * RETURN_LINE_BYTES)))
    if main:
        numbers = ", ".join(f"{task['number']:02d}" for task in main)
        terms.append((f"reads of the main-session task{'s' if len(main) > 1 else ''} {numbers}", sum(_reads_of(env, task) for task in main)))
    files = further_files(env)
    more = [(f"{len(files)} further file{'s' if len(files) != 1 else ''} of the orchestrator", sum(size for _path, _part, size, _guess in files))] if files else []
    return [*((said, _thousands(tokens)) for said, tokens in terms), *more]


def o_window(lines, i, env):
    """The window of the main session: its sum, the session target beside it, and each addend."""
    if env.version == 1:
        return None
    _inner, count = read_pair(lines, i)
    consume(env, lines, i, count, "derived")
    line = window_line(window_terms(env), Decimal(session_target(_walk_of(env).config)) / 1000)
    files = further_files(env)
    return [lines[i], line, *(["", further_line(files)] if files else []), lines[i + count - 1]], count


def window_line(terms, target):
    """The line for these addends. `target` is the session target in thousands of tokens."""
    return (f"**{WINDOW_LABEL}:** {_total(terms)} tokens, {'above' if _sum(terms) > target else 'within'} the session target of {_figure(target)}K: "
            f"{' + '.join(f'~{size:f}K ({name})' for name, size in terms)}")


# ---------------------------------------------------------------- the window behind the build

def _table_tokens(lines, start=0):
    """[(the file in the first cell or in the File cell, tokens or None)] of the first table with a token column behind a line."""
    import token_saver_writeback as tsw
    for i in range(start, len(lines)):
        header = tsw._table_header_at(lines, i)
        at = tsw._col(header, tsw._TOKEN_HEADERS) if header else None
        if at is None:
            continue
        file = next((n for n, name in enumerate(header) if name.startswith(("file", "path"))), 0)
        rows = [tsw._cells(tsw._split_eol(lines[k])[0], len(header)) for k in tsw._table_rows(lines, i)]
        return [(tsw._clean_file_cell(row[file]), tsw._parse_token_cell(row[at])) for row in rows if len(row) == len(header)]
    return []


def _project_root(files, plan, read):
    """The folder from which the further files are spelled: the one from which the path of the Master Plan or of a Sprint Plan leads into the plan.

    A plan file that a task of the main session reads is no further file. So `read`, the paths in the tables of the task files, can name it too.
    """
    named = [path for path, *_rest in files]
    own = {path.name for path in plan.glob("*-Master-Plan.md")}  # a gate can hand over the Master Plan of another plan
    masters = [path for path in named if path.replace("\\", "/").rpartition("/")[2] in own]
    for path in masters or [*named, *read]:
        path = path.replace("\\", "/")
        depth = 1 if path.endswith("-Master-Plan.md") else 2 if path.endswith("-Sprint-Plan.md") else 0
        if depth and not os.path.isabs(path) and ".." not in path.split("/"):
            for root in (plan, *plan.parents):
                if (root / path).is_file() and (root / path).parents[depth - 1] == plan:
                    return root
    raise ValueError(f"no path of the line `{FURTHER_LABEL}` or of a task file leads from a project root to a plan file")


def _measured_again(line, label, plan, read, cache=None):
    """The line of the further files with the sizes of today. `read` holds the paths that the task files name. A ValueError says which one nobody can measure."""
    from scaffold_plan import _found_config
    if line is None:
        raise ValueError(f"no line names the files of `{label}`")
    text = line.removeprefix(f"**{FURTHER_LABEL}:** ")
    entries = list(ENTRY_RE.finditer(text))
    if "".join(entry[0] for entry in entries) != text:
        raise ValueError(f"the line `{FURTHER_LABEL}` cannot be read")
    if len(entries) != int(FURTHER_RE.fullmatch(label)[1]):
        raise ValueError(f"it counts {label}, and the line below it names {len(entries)}")
    files = [(entry["path"].strip(), (entry["part"] or "").strip(), Decimal(entry["size"]), bool(entry["guess"])) for entry in entries]
    root, found = _project_root(files, plan, read), []
    config = _found_config(root)
    for path, part, size, guess in files:
        today = _tokens_today(path, part, root, config, cache)
        if today is None and not guess:
            raise ValueError(f"{path} is not on the disk")
        found.append((path, part, size, True) if today is None else (path, part, _thousands(today), False))
    return found


def _rolled(line, name, surface, tasks, further):
    """The line with each addend that the files give. `surface` maps a file to its tokens, and `tasks` a task file to its number and the tokens of its reads.
    `further` holds the thousands of tokens of the further files, or None.
    A ValueError says which addend nobody can measure."""
    form = WINDOW_RE.fullmatch(line)
    if form is None:
        raise ValueError("not the one-line shape of the build")
    reads, terms = dict(tasks.values()), []
    for size, label in ADDEND_RE.findall(form[2]):
        files, main = re.fullmatch(r"(\d+) task files?", label), re.fullmatch(r"reads of the main-session tasks? ([\d, ]+)", label)
        found = None
        if FURTHER_RE.fullmatch(label):
            size = further
        elif files:
            if int(files[1]) != len(tasks):
                raise ValueError(f"it counts {files[1]} task files, and the folder has {len(tasks)}")
            found = [surface.get(file) for file in tasks]
        elif main:
            found = [reads.get(int(number)) for number in main[1].split(",")]
        elif label in ("Orchestration", "Recovery"):
            found = [surface.get(f"{name}-{label}.md")]
        if found is not None and None in found:
            raise ValueError(f"no table gives the size of `{label}`")
        terms.append((label, Decimal(size) if found is None else _thousands(sum(found))))
    return window_line(terms, Decimal(form[1]))


def roll_window(buf, report, orch, write_surface, cache=None):
    """Run `write_surface`, which writes the surface table of an Orchestration, and write the line of its pair `window` from the new sizes.

    The line is a part of the file whose size it names. So both start again from the text before them, with the line of the last try, until it stays.
    """
    import token_saver_writeback as tsw
    from token_saver_derived import _surface_number, _surface_tasks
    lines = buf.get(orch)
    at = next((i for i, line in enumerate(lines[1:], 1) if line.startswith(f"**{WINDOW_LABEL}:**") and lines[i - 1].strip() == "<!-- from: window -->"), None)
    if at is None:
        write_surface()
        return
    original, marks = list(lines), {key: len(rows) for key, rows in report.items() if isinstance(rows, list)}
    before, further, reason = original, None, None
    old, eol = tsw._split_eol(lines[at])
    end = next((i for i in range(at, len(lines)) if lines[i].strip() == "<!-- /from: window -->"), at)
    below = next((i for i in range(at, end) if lines[i].startswith(f"**{FURTHER_LABEL}:**")), None)
    if label := next((m[2] for m in ADDEND_RE.finditer(old) if FURTHER_RE.fullmatch(m[2])), None):
        named, named_eol = tsw._split_eol(lines[below]) if below is not None else (None, "")
        try:
            read = [file for path, text in _surface_tasks(buf, orch.parent) if path != orch for file, _size in _table_tokens(text.split("\n"))]
            files = _measured_again(named, label, Path(os.path.abspath(orch)).parents[2], read, cache)
            further = sum(size for _path, _part, size, _guess in files)
            before = [*original[:below], further_line(files) + named_eol, *original[below + 1:]]
        except (ValueError, OSError) as exc:
            reason = str(exc)

    def surface_with(line):
        for key, number in marks.items():
            del report[key][number:]
        lines[:] = [*before[:at], line + eol, *before[at + 1:]]
        write_surface()

    def measured():
        tasks = {}
        for path, text in _surface_tasks(buf, orch.parent):
            if path != orch:
                sizes = [size for file, size in _table_tokens(text.split("\n")) if re.split(r"[/\\]", file)[-1] != path.name]
                tasks[path.name] = _surface_number(text, path), None if None in sizes else sum(sizes)
        start = next((i for i, line in enumerate(lines) if line.startswith("## Session Surface")), len(lines))
        return _rolled(old, orch.name.removesuffix("-Orchestration.md"), dict(_table_tokens(lines, start)), tasks, further)

    line, is_known = old, reason is None
    reason = reason or f"the line still moved after {tsw._SELF_ROW_PASSES} passes"
    for _ in range(tsw._SELF_ROW_PASSES if is_known else 0):
        surface_with(line)
        try:
            new = measured()
        except ValueError as exc:
            reason = str(exc)
            break
        if new == line:
            if new != old:
                report["changes"].append({"file": str(orch), "line": at + 1, "what": WINDOW_LABEL, "old": old, "new": new})
            if before is not original and before[below] != original[below]:
                report["changes"].append({"file": str(orch), "line": below + 1, "what": FURTHER_LABEL, "old": named, "new": tsw._split_eol(before[below])[0]})
            return
        line = new
    before = original
    surface_with(old)
    report["unreadable"].append({"file": str(orch), "what": WINDOW_LABEL, "reason": f"{reason} (line left as it was)"})


# The handlers of version 2 for each document, each with the opening comment of its pair or with its field.
TASK_WINDOW = [H(r"\*\*Estimated Tokens:\*\* ~\{X\}K", t_estimate), H(r"\*\*Token Budget:\*\*", t_budget), H(r"<!-- from: subtotal -->", t_subtotal)]
ORCH_WINDOW = [H(r"<!-- from: window -->", o_window)]
