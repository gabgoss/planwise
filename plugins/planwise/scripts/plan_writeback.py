"""What the write-back takes from the fields copies of a plan: the estimate of a task, the places of `{size:}` and the lines of a part.

`token_saver_writeback.py` calls these functions for a task whose session folder holds a fields copy. For each other task they answer None or do
nothing, so such a file keeps the way of version 1. `cache` is the `_FileCache` of the pass. Its `held` texts count before the files on the disk.

* `subtotal(cache, task_path, line, own_bytes)`: (the subtotal line, the total) with each addend that `price` of `plan_fields.py` returns. The code of
  the build, `t_subtotal` of `render_window.py`, prints it. `own_bytes` is the size of the task file as the run will write it.
* `rows_differ(cache, task_path, rows, own_bytes)`: the words for a table whose rows add up to another figure than the addend that counts them, or None.
  Each row prints a rounded figure, and this much may differ.
* `lost_addends(old, new)`: the words for each addend of a subtotal line that the new line no longer has, or None.
* `behind_pair(lines, at)`: the last line of the pair around line `at`, or `at` itself outside of a pair.
* `move_lines(buf, report, cache, task_path, header_idx, header, file_idx)`: writes the words `lines a to b` of each File cell from the file of today.
  A part that an earlier task still writes has none. A part that no line holds keeps its cell.
* `write_own_sizes(buf, report, cache, task_path, own_bytes)`: writes each place of `{size:}` that the task file shows.
* `write_shared_sizes(buf, report, cache, task_paths)`: does the same for the other files beside these tasks: the ones in their session folders, in the
  sprint folder and in the plan folder. It writes no task file that the run does not name, no Recovery file of a session that has started, and no file
  that the render does not write, such as a design document, an Execution Input or a Master Plan that a person filled.
* `leave_filled_files(buf, report)`: takes back each edit of a plan file that a person fills.
* `pair_names(lines)`: for each line the name of the pair around it, or "".

A place of a size counts only inside of a pair. The words outside belong to a person. The option `generated_only` of the pass changes nothing about that.

A number that an author typed in the words of a `{size:}` text is no place. The code knows it by the fields: it stays where the text of a field prints exactly
this number, and in a task file whose own fields hold the words only with a typed number. When the measured text and the typed one show one figure in one file,
nobody can tell them apart. Both stay, and the report says so.

A total over a sprint or a session takes the `**Estimated Tokens:**` header of each task of a session of version 1, because no copy holds such a task.

The places come from the copies, by the same walk that lists `sizes` there. A plan file prints a text with its values, so the search takes each line of the
printed text and allows any size in it. A line with one or two words counts only when it fills a table cell or a line of the file. A place without a word, and one
line that stands for two different sizes in one file, is reported and not guessed.

A copy that cannot be used raises a ValueError with the name of the file.

What it cannot see: a text that an author wrote in other words, and one that a handler of the render cuts in the middle of a line.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import contextlib
import re
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

SIZE = r"~\d+(?:\.\d+)?K"
# A size, or a number of lines, in a text whose other citations have their values. The number is a place in the list of names.
MARK_RE = re.compile("\ue000(\\d+)\ue001")
# A text that can show a size: the mark of one, or the sign in front of a typed one.
SHOWN_RE = re.compile(f"{MARK_RE.pattern}|~")
HEADER_RE = re.compile(rb"\*\*Estimated Tokens:\*\*[^\r\n]*?~\s*(\d[\d,]*(?:\.\d+)?)\s*K")
LINK_RE = re.compile(r"(\[[^\]]*\]\(\s*<?\{link:[^{}]*\}[^)]*\)|\{link:[^{}]*\}|\s+|\|)")
WORD_RE = re.compile(r"[^\W\d_]{2,}")
# What can stand in front of a short text that fills its line or its cell, and behind it.
FRONT_RE = re.compile(r"(?:.*\|\s*|[\s>]*(?:(?:[-*]|\d+[.)])\s+)?(?:\*\*[^*]+\*\*:?\s+)?)")
BACK_RE = re.compile(r"\s*(?:\|.*)?")
FIGURES = ("**Estimated Tokens:**", "**Token Budget:**", "**Total Estimated:**", "**Context subtotal:**", "**Main session window:**", "**Write-set total:**")


# ---------------------------------------------------------------- the estimate of a task

class _Record:
    """The record that the handlers of a render share. Nobody reads the names here."""

    def names(self, *_told):
        pass


def _kept(cache, key, make):
    """A value of one pass of the write-back."""
    kept = vars(cache).setdefault("estimates", {})
    if key not in kept:
        kept[key] = make()
    return kept[key]


def _read_sizes(cache, view):
    """Tell the pass which files a figure hangs on, so that it runs again when it moves one of them."""
    cache.sized.update((view.root / name).resolve() for name in view.sizes.found)


def _own_addend():
    """The name of the addend that counts the task file."""
    from plan_price_rules import ADDENDS, _task_file
    return next(name for name, parts in ADDENDS if _task_file in parts)


def _addends(cache, view, up):
    """{name: tokens} of `price`, without the task file itself."""
    def made():
        from plan_price_rules import _task_file, estimate
        task = up["task"]
        found = estimate(view.spec, view.tasks, task, view.root, view.config)["addends"]
        own = _task_file(view.spec, up, task, view.tasks, view.root, view.config, str(task.get("agent")).lower())
        _read_sizes(cache, view)
        return {name: tokens - (own if name == _own_addend() else 0) for name, tokens in found.items()}
    return _kept(cache, ("addends", id(up["task"])), made)


def _own_tokens(cache, view, up, own_bytes=None):
    """The tokens of a task file: at `own_bytes`, or at the size that the run holds or the disk shows."""
    from plan_price_rules import _task_file_bytes, _tokens, task_files
    if own_bytes is None:
        files = task_files(up, up["task"])
        own_bytes = cache.size(files[0]) if files else _task_file_bytes(view.spec, up, up["task"])
    return _tokens(own_bytes, "task.md", str(up["task"].get("agent")).lower())


def _terms(cache, view, up, own_bytes):
    """What `estimate_terms` of `render_window.py` gives, with the task file at `own_bytes`."""
    from render_window import _thousands, estimate_terms
    env, own = _env(view, up), _own_addend()
    terms = _kept(cache, ("terms", id(up["task"])), lambda: estimate_terms(env))
    whole = _thousands(_addends(cache, view, up)[own] + _own_tokens(cache, view, up, own_bytes))
    return [(name, whole if name == own else size, parts) for name, size, parts in terms]


def _env(view, up):
    from render_reads import _WALKS
    env = SimpleNamespace(version=2, typed_plan=view.spec, typed_task=up["task"], project_root=view.root, config=view.config, tmpl="task", rec=_Record())
    _WALKS[env.rec] = SimpleNamespace(plan=view.spec, root=view.root, config=view.config, tasks=view.tasks, around=lambda _task: up)
    return env


def subtotal(cache, task_path, line, own_bytes):
    from render_window import _total, t_subtotal

    def made(view, up):
        env, terms = _env(view, up), _terms(cache, view, up, own_bytes)
        env.rec.kept = {("estimate", id(up["task"])): terms}  # the handler prints these terms
        body = line.removesuffix("\r")
        shown = t_subtotal(["<!-- from: subtotal -->", body, "<!-- /from: subtotal -->"], 0, env)[0][1]
        return shown + line[len(body):], _total(terms)
    return cache.typed._asked(made, task_path)


def lost_addends(old, new):
    was, now = (re.findall(r"[+\u2212-]\s*(~[\d.,]+K)\s*\(([^()]*)\)", line) for line in (old, new))
    kept = {re.split(r"\W", words.strip())[0].lower() for _size, words in now}
    lost = [f"{size} ({words})" for size, words in was if re.split(r"\W", words.strip())[0].lower() not in kept]
    return f"it lost {' and '.join(lost)}, because the fields of the task hold no such figure" if lost else None


def rows_differ(cache, task_path, rows, own_bytes):
    def made(view, up):
        counted = next(size for name, size, _parts in _terms(cache, view, up, own_bytes) if name == _own_addend())
        shown = sum(rows, Decimal(0))
        return f"its rows add up to ~{shown:f}K, and the estimate counts ~{counted:f}K for them" if abs(shown - counted) > Decimal("0.05") * (len(rows) + 1) else None
    return cache.typed._asked(made, task_path)


# ---------------------------------------------------------------- the lines of a part

def _lines_now(cache, view, up, path, tail):
    """(the words behind the lines, the words for the lines of today) of a File cell with a part, or None when the cell has to stay."""
    import scaffold_plan as sp
    from plan_part_rules import PartFinder
    from plan_price_rules import task_reads, words_of
    from render_rows import printed_ids
    from render_rules import from_home
    from token_saver_typed import part_bytes
    rows = _kept(cache, ("reads", id(up["task"])), lambda: task_reads(up, PartFinder(view.spec, view.root, view.tasks)))
    key = sp._file_key(path, up)
    for row in rows:
        words = "".join(f", {word}" for word in words_of(row))
        if not row.part or key != row.key and path != printed_ids(from_home(row.key), view.spec):
            continue
        if not any(re.fullmatch(rf"{re.escape(part)}(?:, lines? \d+(?: to \d+)?)?{re.escape(words)}", tail) for part in (row.part, printed_ids(row.part, view.spec))):
            continue
        file = view.file_of(row.key)
        if row.lines is None:
            return (words, "") if view.written(row.key, up) else None
        found = cache.span(part_bytes, file, row.part) if file.is_file() else None
        first, last = found[:2] if found else row.lines
        return words, f", line {first}" if first == last else f", lines {first} to {last}"
    return None


def move_lines(buf, report, cache, task_path, header_idx, header, file_idx):
    from token_saver_typed import CELL_RE
    from token_saver_writeback import _cells, _raw_segments, _split_eol, _table_rows

    def moved(view, up):
        lines = buf.get(task_path)
        for n, at in enumerate(_table_rows(lines, header_idx), 1):
            body, eol = _split_eol(lines[at])
            cells = _cells(body, len(header))
            form = CELL_RE.fullmatch(cells[file_idx].strip()) if len(cells) == len(header) else None
            now = _lines_now(cache, view, up, form[2].strip(), form[3].strip()) if form and form[3] else None
            if now is None:
                continue
            words, shown = now
            segments, spot = _raw_segments(body, len(header)), file_idx + (1 if body.strip().startswith("|") else 0)
            old = segments[spot]
            segments[spot] = re.sub(rf"(?:, lines? \d+(?: to \d+)?)?({re.escape(words)}\s*)\Z", lambda end, shown=shown: shown + end[1], old, count=1)
            if segments[spot] != old:
                lines[at] = "|".join(segments) + eol
                report["changes"].append({"file": str(task_path), "line": at + 1, "what": f"row {n} File", "old": old.strip(), "new": segments[spot].strip()})
    cache.typed._asked(moved, task_path)


# ---------------------------------------------------------------- the places of a size

def _marked(value, names):
    """The value with a mark in place of each `{size:}` and `{lines:}`. `names` takes what each mark stands for."""
    from plan_fields import BRACES_RE
    if isinstance(value, dict):
        return {key: _marked(one, names) for key, one in value.items()}
    if isinstance(value, list):
        return [_marked(one, names) for one in value]
    if not isinstance(value, str) or not ("{size:" in value or "{lines:" in value):
        return value

    def mark(match):
        if not (match["name"] or "").startswith(("size:", "lines:")):
            return match[0]
        names.append(match["name"])
        return f"\ue000{len(names) - 1}\ue001"
    return BRACES_RE.sub(mark, value)


def _texts(value, task=None, key=""):
    """(text, the task that it belongs to, whether it is a command) for each text of a spec."""
    if isinstance(value, str):
        yield value, task, key == "command"
    elif isinstance(value, dict):
        for name, one in value.items():
            if name == "tasks" and isinstance(one, list):
                for row in one:
                    yield from _texts(row, row if isinstance(row, dict) else task)
            else:
                yield from _texts(one, task, name)
    elif isinstance(value, list):
        for one in value:
            yield from _texts(one, task, key)


def _tasks_of(spec):
    from scaffold_plan import _rows
    return [task for sprint in _rows(spec, "sprints") for session in _rows(sprint, "sessions") for task in _rows(session, "tasks")]


def _citing(spec):
    """The citations, such as `{fact:limits}`, whose value shows a size or a sign for one."""
    from scaffold_plan import _rows
    rows = [(f"{{fact:{row.get('id')}}}", row) for row in _rows(spec, "facts")]
    rows += [(f"{{claim:{row.get('id')}}}", row) for task in _tasks_of(spec) for row in _rows(task, "claims")]
    found, number = set(), -1
    while number != len(found):
        number = len(found)
        found |= {name for name, row in rows if any(SHOWN_RE.search(text) or any(one in text for one in found) for text, *_more in _texts(row))}
    return found


def _printed(cache, view):
    """([(a printed line, the task of its text or None)] for each line with a mark of a size, the same for each line with a typed size, the names behind the marks)."""
    def made():
        from render_rows import plan_text
        names = []
        spec = _marked(view.spec, names)
        if not any(name.startswith("size:") for name in names):
            return [], [], names
        owner = {id(marked): up["task"] for marked, up in _pairs(spec, view)}
        citing, found, typed = _citing(spec), [], []
        for text, task, command in _texts(spec):
            if SHOWN_RE.search(text) or any(name in text for name in citing):
                try:
                    shown = plan_text(text, spec, "a text with a size", view.root, command, task)
                except ValueError:  # the check of the fields refuses it, and no file shows it
                    continue
                lines = [(line.strip(), owner.get(id(task))) for line in shown.split("\n")]
                found += [row for row in lines if any(names[int(k)].startswith("size:") for k in MARK_RE.findall(row[0]))]
                typed += [row for row in lines if re.search(SIZE, row[0])]
        return *(list({(line, id(task)): (line, task) for line, task in rows}.values()) for rows in (found, typed)), names
    return _kept(cache, ("printed", id(view)), made)


def _places(cache, view):
    """[(a printed line with its marks, the task of its text or None)] and the names behind the marks."""
    places, _typed, names = _printed(cache, view)
    return places, names


def _typed_twins(cache, view):
    """[(a printed line with a typed size, the pattern that finds it, its task or None)] for each line in the words of a line of `_places`."""
    def made():
        places, typed, names = _printed(cache, view)
        forms = [_pattern(line, names)[0] for line in dict.fromkeys(line for line, _task in places)] if typed else []
        return [(line, _pattern(line, names)[0], task) for line, task in typed if any(form.search(line) for form in forms)]
    return _kept(cache, ("twins", id(view)), made)


def _pairs(spec, view):
    """Each task of the marked spec beside what stands around the same task of the plan."""
    ups = {id(up["task"]): up for up in view.ups.values()}
    return [(marked, ups[id(task)]) for marked, task in zip(_tasks_of(spec), _tasks_of(view.spec), strict=True) if id(task) in ups]


def _pattern(line, names):
    """(the pattern that finds a printed line, how many words it holds)."""
    parts, form = MARK_RE.split(line), []
    for k, part in enumerate(parts):
        if k % 2:
            form.append(f"({SIZE})" if names[int(part)].startswith("size:") else r"[\d,.]+")
            continue
        for piece in LINK_RE.split(part):
            form.append(r"\s+" if piece.isspace() else r"\\?\|" if piece == "|" else r"[^\r\n]{1,400}?" if "{link:" in piece else re.escape(piece))
    return re.compile("".join(form)), sum(len(WORD_RE.findall(part)) for part in parts[::2])


class _Uncounted(Exception):
    """A total covers a task whose estimate nobody can read."""


def _header_tokens(path, cache):
    """The figure of the `**Estimated Tokens:**` header of a task file, or None. `cache.span` asks it, so that a pass runs again when the header moves."""
    found = next((form for line in cache.lines(path) if (form := HEADER_RE.match(line))), None)
    return float(found[1].replace(b",", b"")) * 1000 if found else None


def _untyped(cache, view, name):
    """The figure of each task of version 1 that a sprint, a session or a task covers. No fields copy holds such a task."""
    from plan_copies import _session_folders
    from plan_references import PART_RE
    from scaffold_plan import NUMBERED_TASK_RE
    form, plan_dir = PART_RE.fullmatch(name), next(folder for folder, one in cache.typed.views.items() if one is view)
    if form["abbrev"] not in (None, f"{view.spec.get('abbrev')}{'-META' if view.spec.get('meta') else ''}"):
        return []
    wanted, found = [int(form[key]) for key in ("sprint", "session", "task") if form[key]], []
    for numbers, folder, copies in _session_folders(plan_dir, []):
        for path in sorted(folder.glob("*.md")) if not copies and numbers[:len(wanted)] == tuple(wanted[:2]) else ():
            number = NUMBERED_TASK_RE.match(path.name)
            if number and (len(wanted) < 3 or int(number[1]) == wanted[2]):
                found.append(cache.span(_header_tokens, path))
                if found[-1] is None:
                    raise _Uncounted(f"no fields copy holds the task of {path.name}, and its header shows no estimate")
    return found


def _size(cache, view, name, task, own):
    """The text for one `{size:}` in the words of the build. `own` is (the task of the file, its bytes) or None."""
    from plan_fields import _plain, version_of
    from plan_references import PART_RE, NoReference, _Plan
    from plan_references import _size as printed
    plan = _Plan(view.spec, task, view.root)
    plan.config, plan._ups = view.config, view.tasks  # the sizes of this run
    rest = re.sub(r"\{fact:([^{}]+)\}", lambda m: f"{{fact:{(plan.named('facts', m[1].strip()) or {}).get('id', m[1])}}}", name.partition(":")[2])
    rest = _plain(rest, {"plan": view.spec})

    def thousands(up, row):
        if version_of(view.spec, up["session"]) != 2:
            return row.get("estimate_k")
        up = next(one for one in view.ups.values() if one["task"] is row)
        return (sum(_addends(cache, view, up).values()) + _own_tokens(cache, view, up, own[1] if own and own[0] is row else None)) / 1000

    if PART_RE.fullmatch(rest):
        priced = [({"session": {}}, {"estimate_k": thousands(up, row)}) for up, row in plan.part(rest)]
        priced += [({"session": {}}, {"estimate_k": tokens / 1000}) for tokens in _untyped(cache, view, rest)]
        plan = SimpleNamespace(spec={}, part=lambda _name: priced)  # one function sums the figures and prints them
    try:
        shown = printed(plan, rest)
    except NoReference as exc:
        raise ValueError(f"{{{name}}} names nothing. {exc}") from exc
    _read_sizes(cache, view)
    return shown


def _alone(text, start, end):
    """Whether a short text fills its cell or its line, and the line is none of the figures of the write-back."""
    front, back = text[text.rfind("\n", 0, start) + 1:start], text[end:].partition("\n")[0].removesuffix("\r")
    return bool(FRONT_RE.fullmatch(front) and BACK_RE.fullmatch(back)) and not front.lstrip(" >").startswith(FIGURES)


def pair_names(lines):
    from plan_fields_pairs import _names, find_pairs
    bare = [line.removesuffix("\r") for line in lines]
    out = [""] * len(bare)
    for pair in find_pairs(bare, _names(bare))[0]:
        out[pair.start + 1:pair.end] = [pair.name] * (pair.end - pair.start - 1)
    return out


def behind_pair(lines, at):
    names = pair_names(lines)
    return next((k for k in range(at, len(lines)) if not names[k]), at) if names[at] else at


def _write_sizes(buf, report, cache, view, path, own=None, session=None):
    """Write each place of a size that one file shows. `own` is (the task of the file, its bytes), and `session` the one that the file belongs to."""
    places, names = _places(cache, view)
    if not places:
        return
    text, lines, kept = "\n".join(buf.get(path)), {}, _KEPT.get(Path(path).resolve(), ()) if _KEPT else ()
    for line, task in places:
        lines.setdefault(MARK_RE.sub(lambda mark: f"\ue000{names[int(mark[1])].partition(':')[0]}", line), []).append((line, task))
    taken, pairs = [], pair_names(buf.get(path))
    near = {id(task): 2 for task in (session or {}).get("tasks") or ()}
    outside = 2 if own else 3

    def rank(task):
        """The task of the file comes first, then a text of the plan, then one of a task of the same session, and one of another task last."""
        return 0 if own and task is own[0] else 1 if task is None else near.get(id(task), 3) if session else 2

    # The typed numbers that the file can show, and where it shows them.
    twins = [(line, form, rank(task)) for line, form, task in _typed_twins(cache, view) if not own or rank(task) < 2]
    typed = [hit.span() for _line, form, _rank in twins for hit in form.finditer(text)]

    def told(what, reason):
        report["unreadable"].append({"file": str(path), "what": what, "reason": reason})

    for same in sorted(lines.values(), key=lambda rows: -len(rows[0][0])):
        level = min(rank(task) for _line, task in same)
        same = [(line, task) for line, task in same if rank(task) == level]
        form, words = _pattern(same[0][0], names)
        twin = [far for line, _form, far in twins if form.search(line)]
        if level >= outside and min(twin, default=level) < level:
            continue  # the fields behind this file hold the words with a typed number
        if not words:
            if own and same[0][1] is own[0]:
                told(f"{{{names[int(MARK_RE.search(same[0][0])[1])]}}}", "a text that is only a size cannot be found again. Add words beside it")
            continue
        hits = [hit for hit in form.finditer(text) if (pair := pairs[text.count("\n", 0, hit.start())]) and pair not in kept and (words > 2 or _alone(text, *hit.span())) and not any(a < hit.end() and hit.start() < b for a, b, *_more in taken)]
        if not hits:
            continue
        left = [hit for hit in hits if any(a <= hit.start() and hit.end() <= b for a, b in typed)]
        taken += [(*hit.span(), []) for hit in left]
        hits, wanted = [hit for hit in hits if hit not in left], {}
        for line, task in same:
            cited = [names[int(k)] for k in MARK_RE.findall(line) if names[int(k)].startswith("size:")]
            try:
                wanted.setdefault(tuple(_size(cache, view, name, task or (own[0] if own else None), own) for name in cited), cited)
            except _Uncounted as exc:
                wanted = {}
                told(" ".join(f"{{{name}}}" for name in cited), f"the figure stays: {exc}")
                break
        if not wanted:
            continue
        if len(wanted) > 1:
            told(f"{{{next(iter(wanted.values()))[0]}}}", f"one text stands for {' and '.join(' '.join(values) for values in wanted)}")
            continue
        (values, cited), = wanted.items()
        if left and not hits and level <= min(twin, default=level) and any(hit.groups() != values for hit in left):
            told(f"{{{cited[0]}}}", "an author typed the same words with the figure that stands here, so nobody can tell the two apart. Change the words of one of them")
        taken += [(hit.start(), hit.end(), [(*hit.span(k), value, name) for k, (value, name) in enumerate(zip(values, cited, strict=True), 1)]) for hit in hits]
    for start, end, value, name in sorted((spot for *_span, spots in taken for spot in spots), reverse=True):
        if text[start:end] != value:
            report["changes"].append({"file": str(path), "line": text.count("\n", 0, start) + 1, "what": f"{{{name}}}", "old": text[start:end], "new": value})
            text = text[:start] + value + text[end:]
    buf.get(path)[:] = text.split("\n")


_KEPT = {}  # {a Recovery file: the names of its pairs that somebody filled}, while `keeping` runs


@contextlib.contextmanager
def keeping(pairs):
    """Leave each size in these pairs of a file alone. `pairs` maps a path to the names."""
    _KEPT.update({Path(path).resolve(): names for path, names in pairs.items() if names})
    try:
        yield
    finally:
        _KEPT.clear()


def write_own_sizes(buf, report, cache, task_path, own_bytes):
    cache.typed._asked(lambda view, up: _write_sizes(buf, report, cache, view, task_path, (up["task"], own_bytes)), task_path)


def write_shared_sizes(buf, report, cache, task_paths):
    from plan_copies import copies_of
    from plan_fields_command import filled_by_hand, is_started
    from scaffold_plan import NUMBERED_TASK_RE, file_kind
    done = set()

    def write(view, up, folder):
        for place in (folder, folder.parent, folder.parent.parent):
            for path in sorted(place.glob(f"{view.spec.get('abbrev')}-*.md")) if _places(cache, view)[0] else ():
                kind = "signoff" if path.name.endswith("-Sprint-Signoff.md") else file_kind(path.name)
                if path in done or NUMBERED_TASK_RE.match(path.name) or kind in (None, "task"):
                    continue
                done.add(path)
                try:
                    text = path.read_bytes().decode("utf-8")
                except UnicodeDecodeError:  # no build writes such a file
                    continue
                if not filled_by_hand(path.name, text) and (kind != "recovery" or not is_started(text)):
                    _write_sizes(buf, report, cache, view, path, session=up["session"] if place == folder else None)

    for folder, task_path in {path.parent: path for path in map(Path, task_paths)}.items():
        if not copies_of(folder):  # a total can hold the headers of this session of version 1, so the files beside a typed one follow
            typed = (path for copy in sorted(folder.parent.parent.glob("*/*/*-Fields.json")) for path in sorted(copy.parent.glob("*.md")) if NUMBERED_TASK_RE.match(path.name))
            task_path = next(typed, task_path)
        cache.typed._asked(lambda view, up, folder=Path(task_path).parent: write(view, up, folder), task_path)


def leave_filled_files(buf, report):
    from plan_fields_command import filled_by_hand
    for path in buf.changed():
        if filled_by_hand(path.name, buf.original[path]):
            buf.lines[path][:] = buf.original[path].split("\n")
            report["changes"] = [change for change in report["changes"] if change["file"] != str(path)]
