"""The sizes and the loads that the token scripts take from the typed fields of a plan.

A session of version 2 has a fields copy beside its task files. For a task of such a session `token_saver_scan.py` and
`token_saver_writeback.py` ask a `TypedSizes`, and for any other task they keep their own figures.

* `TypedSizes(root, config=None, *, problems=None)`: the typed plans of one run. `root` is the project root. Without `config` the config of
  the root counts. With the list `problems` an error becomes one line in it and the answer None. Without it a ValueError names the file.
  Each method takes a task file and returns None when its session has no fields copy or the copy lacks the task.
  - `check(task_path)`: reads the copies of the plan, so that a broken one shows before any other work.
  - `price(cell, task_path, model, cache)`: the price of one File cell of the reading list, in the form that `price_row` returns, or None when
    `price_row` has to price the cell itself. `planned` is true for a file that an earlier task still writes. The size is the one that the render writes: the file behind the work of the earlier tasks, or
    the lines of a part today. A part that no line holds is not priced, unless an earlier task still writes the file.
  - `growth(task_path, path)`: the bytes that the plan adds to the file on the disk, up to and with this task. It is negative for a file that
    earlier tasks cut. A cut by the task itself does not count, because its runner still reads the longer file.
  - `planned_file(cell, task_path)`: the path of a file that is not on the disk and that an earlier task creates.
  - `largest_share(task_path)`: (tokens, words) of the largest planned dispatch, such as `dispatch 2 of 3, steps 4 to 6`. None without a stop
    in front of the last step.
  - `last_task(folder)`: the file of the last task of a session folder.
  - `hold(held)`: takes the texts that a run is about to write as {path: bytes}. They count in place of the files on the disk.

A task whose Recovery row reads COMPLETE adds nothing, because the disk shows its work.

What it cannot see: what a session of version 1 writes, a cell whose path the author of a task file changed by hand to a file that no root holds,
and which step reads or writes a file when the fields name no step. Such a read and such an output count in each share.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import copy
import hashlib
import os
import re
import tempfile
from pathlib import Path

# A File cell as the reading list writes it: the path in a code span, then a dash and the part.
CELL_RE = re.compile(r"(`+)([^\r\n]+?)\1(?:\s+\u2014\s+([^\r\n]+))?")
LINES_RE = re.compile(r"(?:^|,\s*)lines? \d+(?: to \d+)?$")
# What a copy that somebody edited by hand can raise.
BROKEN = (ValueError, TypeError, KeyError, IndexError, AttributeError, ArithmeticError, RecursionError)
# {plan folder: (the key of its files, the `_View`)}
_HELD: dict = {}


def part_bytes(path, part, cache):
    """(first line, last line, bytes) of a part of a file, or None. The text that the run holds counts before the one on the disk."""
    from plan_part_rules import part_span
    data = cache.held.get(path.resolve())
    if data is None:
        data, span = path.read_bytes(), part_span(path, part)
    else:
        with tempfile.TemporaryDirectory() as folder:  # the search takes a file, and reads its name too
            file = Path(folder) / path.name
            file.write_bytes(data)
            span = part_span(file, part)
    return (*span, sum(map(len, data.splitlines(keepends=True)[span[0] - 1:span[1]]))) if span else None


def _place_of(cell):
    """(path, part) that a File cell names, or None for a cell in another form."""
    from token_saver_scan import _clean_file_cell, is_command_corpus, is_used_unread
    text = cell.strip()
    if is_command_corpus(text) or is_used_unread(text):
        return None
    if form := CELL_RE.fullmatch(text):
        return form[2].strip(), LINES_RE.sub("", (form[3] or "").strip())
    return (text, "") if text and "`" not in text and _clean_file_cell(text) == text else None


class _View:
    """One typed plan: its joined spec, and the walk over its tasks with the size of each file behind each task."""

    def __init__(self, plan_dir, root, config):
        from parse_plans import EXEC_DIR_PREFIX, META_DIR_PREFIX
        from plan_fields import _walk, spec_from_copies
        from plan_sizes import keep_sizes
        self.root, self.spec = root, spec_from_copies(plan_dir) or {}
        # The rules look for the plan by its name below the plans folder. The copies stand in `plan_dir`, whatever the config says.
        whole = plan_dir.parent if plan_dir.name.startswith((EXEC_DIR_PREFIX, META_DIR_PREFIX)) else plan_dir
        self.spec["plan_name"], self.config = whole.name, {**(config or {}), "_plans_dir": whole.parent}
        self.tasks = list(_walk(self.spec, self.config, root))
        keep_sizes(self.tasks)
        self.ups = {(up["sprint"].get("number"), up["session"].get("number"), up["task"].get("number")): up for kind, _at, up in self.tasks if kind == "task"}
        self.measured = self.tasks[-1][2]["measured"] if self.tasks else {}
        self.sizes = self.measured.get("sizes")

    def renew(self, held):
        """Forget each size of an earlier run, and take the texts of `held` for their files."""
        self.measured.clear()
        if self.sizes:
            self.measured["sizes"] = self.sizes
            self.sizes.found.clear()
            base = self.root.resolve()
            for path, data in held.items():
                if path.is_relative_to(base):
                    self.sizes.found[path.relative_to(base).as_posix()] = [(len(data), len(data.splitlines()))]
        return self

    def written(self, key, up):
        """An earlier task whose work the disk does not show yet writes the file."""
        return any(k < self.sizes.places[id(up["task"])] for k in self.sizes.writers.get(key, ()))

    def size(self, key, up, before=True):
        from plan_sizes import _sizes
        return round(_sizes(self.tasks, key, up["task"], self.root, self.config, before=before)[0])

    def file_of(self, key):
        from plan_price_rules import installed_file
        return installed_file(key) or self.root / key

    def printed(self, path, part, up):
        """(key, part) of the row of the reading list whose cell shows these words, or None. A cell of a Meta plan prints an id in another form."""
        from plan_part_rules import PartFinder
        from plan_price_rules import task_reads
        from render_rows import printed_ids
        from render_rules import from_home
        rows = task_reads(up, PartFinder(self.spec, self.root, self.tasks))
        return next(((row.key, row.part) for row in rows if (path, part) == (printed_ids(from_home(row.key), self.spec), printed_ids(row.part, self.spec))), None)


class TypedSizes:
    """The typed plans of one run."""

    def __init__(self, root, config=None, *, problems=None):
        self.root, self.config, self.problems = Path(os.path.abspath(root)), config, problems
        self.held, self.views = {}, {}

    def hold(self, held):
        self.held, self.views = held, {}
        return self

    def _asked(self, question, task_path):
        """What `question(view, up)` answers for the task of a file."""
        from plan_copies import DoubleFolder
        try:
            found = self._task(Path(task_path))
            return question(*found) if found else None
        except (*BROKEN, OSError) as exc:
            text = str(exc) if isinstance(exc, (ValueError, OSError)) else f"{type(exc).__name__}: {exc}"
            if "Fields.json" not in text and not isinstance(exc, (OSError, DoubleFolder)):
                text = f"{Path(task_path).parent}: the fields copies of this plan cannot be used: {text}. Build the plan again"
            if self.problems is None:
                raise ValueError(text) from exc
            if text not in self.problems:
                self.problems.append(text)
            return None

    def _task(self, path):
        """(the view of the plan, the names around the task) of a task file, or None."""
        from plan_copies import copies_of
        folder = Path(os.path.abspath(path.parent))
        if not copies_of(folder):  # a session of version 1 needs none of the further modules
            return None
        from scaffold_plan import NUMBERED_TASK_RE, SESSION_FOLDER_RE, SPRINT_FOLDER_RE
        numbers = [pattern.match(name) for pattern, name in ((SPRINT_FOLDER_RE, folder.parent.name), (SESSION_FOLDER_RE, folder.name), (NUMBERED_TASK_RE, path.name))]
        if not all(numbers):
            return None
        plan_dir = folder.parent.parent
        if plan_dir not in self.views:
            self.views[plan_dir] = self._view(plan_dir)
        view = self.views[plan_dir]
        up = view.ups.get(tuple(int(number[1]) for number in numbers))
        return (view, up) if up and (up["folder"] is None or up["folder"].name == folder.name) else None

    def _view(self, plan_dir):
        """A view that holds the sizes of now. The walk is kept while the copies and the Recovery files hold the same bytes."""
        from plan_copies import check_folders
        from scaffold_plan import _found_config
        check_folders(plan_dir)  # the kept walk below knows no task file and no folder without a copy
        config = _found_config(self.root) if self.config is None else self.config
        files = sorted(path for name in ("*-Fields.json", "*-Recovery.md") for path in plan_dir.glob(f"*/*/{name}"))
        key = (self.root, repr(config), *((path, hashlib.sha256(path.read_bytes()).digest()) for path in files))
        if plan_dir not in _HELD or _HELD[plan_dir][0] != key:
            _HELD[plan_dir] = (key, _View(plan_dir, self.root, config))
        return _HELD[plan_dir][1].renew(self.held)

    def check(self, task_path):
        self._asked(lambda view, up: None, task_path)

    def last_task(self, folder):
        """The task file with the highest number in a session folder. A folder without one gives a path that names no task."""
        from scaffold_plan import NUMBERED_TASK_RE
        numbers = {path: int(form[1]) for path in Path(folder).glob("*.md") if (form := NUMBERED_TASK_RE.match(path.name))}
        return max(numbers, key=numbers.get, default=Path(folder) / "none.md")

    # ---- the size of a row

    def price(self, cell, task_path, model, cache):
        place = _place_of(cell)
        return self._asked(lambda view, up: self._price(view, up, *place, task_path, model, cache), task_path) if place else None

    def _key(self, view, up, path, part):
        """(key, part, whether an earlier task still writes the file) of a cell, or None for a set of files, a folder and a file that is nowhere."""
        import scaffold_plan as sp

        def stands(key):
            return view.written(key, up) or view.file_of(key).is_file()

        key = sp._file_key(path, up)
        if re.search(r"[*?]|\{(?!plugin_root\})", key) or view.file_of(key).is_dir():
            return None
        if not stands(key) or part and not (view.file_of(key).is_file() and part_bytes(view.file_of(key), part, self)):
            key, part = view.printed(path, part, up) or (key, part)
        return (key, part, view.written(key, up)) if stands(key) else None

    def _price(self, view, up, path, part, task_path, model, cache):
        from plan_price_rules import _tokens
        from read_limits import bytes_per_token, content_class_for_path
        from scaffold_plan import path_kind
        found = self._key(view, up, path, part)
        if not found:
            return None
        key, part, written = found
        file, span = view.file_of(key), None
        if file.is_file() and os.path.samefile(file, task_path):
            return None
        lines = cache.span(part_bytes, file, part) if part and file.is_file() else None
        if lines:
            first, last, size = lines
            span = f"{part} at :{first} \u2192 ends at :{last} = {last - first + 1} lines / {size:,} bytes"
        elif part and not written:
            return {"priced": False, "reason": f"the file holds no part {part!r}"}
        elif written:
            size = view.size(key, up)
            cache.sized.update((view.root / name).resolve() for name in view.sizes.found)
        else:
            size = cache.size(file)
        return {"priced": True, "bytes": size, "tokens": 0 if path_kind(key) == "media" else _tokens(size, key, model or ""),
                "path": str(file), "span": span, "ratio": bytes_per_token(model or "", content_class_for_path(key)), "planned": written}

    # ---- what the scan takes

    def growth(self, task_path, path):
        def found(view, up):
            import scaffold_plan as sp
            from plan_sizes import _disk_size
            key = sp._file_key(str(path), up)
            return max(view.size(key, up), view.size(key, up, before=False)) - _disk_size(view.root / key)[0]
        return self._asked(found, task_path)

    def planned_file(self, cell, task_path):
        def found(view, up):
            row = self._key(view, up, *place)
            file = view.file_of(row[0]) if row and row[2] else None
            return file if file and not file.exists() and view.size(row[0], up) else None
        place = _place_of(cell)
        return self._asked(found, task_path) if place else None

    # ---- the load of one dispatch

    def largest_share(self, task_path):
        return self._asked(_largest_share, task_path)


def _largest_share(view, up):
    from plan_fields import price
    from scaffold_plan import _rows, is_int
    last = len(_rows(up["task"], "steps"))
    ends = sorted({stop["after_step"] for stop in _rows(up["task"], "stops") if is_int(stop.get("after_step")) and 1 <= stop["after_step"] < last})
    if not ends:
        return None
    found = []
    for n, (before, end) in enumerate(zip([0, *ends], [*ends, last], strict=True), 1):
        spec = copy.deepcopy(view.spec)
        session, k = next((session, k) for sprint in _rows(spec, "sprints") if sprint.get("number") == up["sprint"].get("number")
                          for session in _rows(sprint, "sessions") if session.get("number") == up["session"].get("number")
                          for k, task in enumerate(session["tasks"]) if isinstance(task, dict) and task.get("number") == up["task"].get("number"))
        session["tasks"][k] = part = _part_of(up, before + 1, end)
        steps = f"step {end}" if end == before + 1 else f"steps {before + 1} to {end}"
        found.append((price(spec, session, part, root=view.root, config=view.config)["total"], f"dispatch {n} of {len(ends) + 1}, {steps}"))
    return max(found, key=lambda share: share[0])


def _part_of(up, first, last):
    """A task with the steps from `first` to `last` only, and with what these steps change, run, check and write. An entry that names no step stays."""
    import scaffold_plan as sp
    task, own = up["task"], range(first, last + 1)
    kept = [k for k, out in enumerate(sp._rows(task, "outputs")) if not sp._is_text(out.get("path"))
            or not (steps := sp._writing_steps(out, task, up)) or steps & set(own)]
    part = {key: value for key, value in copy.deepcopy(task).items() if key != "stops"}
    part["outputs"] = [out for k, out in enumerate(sp._rows(part, "outputs")) if k in kept]
    part["steps"] = sp._rows(part, "steps")[first - 1:last]
    for name in ("changes", "effects"):
        rows = [row for row in sp._rows(part, name) if not sp.is_int(row.get("step")) or row["step"] in own]
        part[name] = [{**row, "step": row["step"] - first + 1} if sp.is_int(row.get("step")) else row for row in rows]
    criteria = []
    for typed, criterion in zip(sp._rows(task, "criteria"), sp._rows(part, "criteria"), strict=True):
        name, checks = sp._criterion_id(typed, task), []
        for k, (old, check) in enumerate(zip(sp._rows(typed, "checks"), sp._rows(criterion, "checks"), strict=True), 1):
            run_in = sp._check_steps(old, {**up, "criterion": typed})
            if not run_in or set(run_in) & set(own):
                checks.append({"id": f"{name}.{k}", **check})  # a place in a shorter list would name another check
        if checks:
            criteria.append({**criterion, "id": name, "checks": checks})
    part["criteria"] = criteria
    return part
