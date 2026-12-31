"""The links between plan files, the links in free text, and the date and the change log of a plan file.

`scaffold_render.py` puts each list of this module into the list of its document. This module imports `scaffold_render` only inside a function.

* `plan_link(path, spec, written, root, text)` returns the markdown of one link from the file `written`. A file that nobody wrote yet has the words
  `not written yet` behind its name.
* `with_links(text, spec, written, root)` replaces each `{link:<path from the project root>}` of a text, and `waiting_links(text, root)` gives a
  typed link to a local file that form. `substitute` of `plan_fields.py` calls both. A code span and a fence show no link, so their text stays.
* `links` writes the pair `links` of the Sprint Plan, the Recovery file and the task file. `m_sprints` and `s_sessions` write the
  tables whose rows link the children. The Orchestration has its links in its header lines and in `o_task_files`.
* `finished(text, env)` gets each rendered text: only there the path of the file is known for each text, and only the whole text shows a change.
* `change_log` writes the older rows of the log, or the row of the template for a new file. `logged(text, old, changes, date, sprint)` adds the
  new row. A figure that each build measures is no change: `MEASURED` names its columns. A caller that changes the text later, as by a body, calls `logged` again with the last text: it starts from the old file each time.

Each handler leaves a document of version 1 as it is, and `finished` writes there only the links of a new session. What it cannot see: a removed object,
because the record of `changed` names none, and a file like the named one that appears on the disk, because the source of a growth then reads another way.
"""

import os
import re
import sys
from pathlib import Path
from urllib.parse import unquote

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from markdown_parser import PLAN_TIME_FLAG, fenced_lines, split_row_cells
from render_rows import (
    WAITING_RE,
    D,
    H,
    code_lines,
    consume,
    field_sub,
    header_cells,
    in_code,
    is_outputs_path,
    links_in,
    output_entries,
    read_pair,
    replace_links,
    session_dir,
    session_id,
    sub_line,
    table_row,
    table_run,
    task_filename,
    template_row,
)
from render_rules import relative_link
from render_tables import NOT_WRITTEN, _input_files, code, filled_pair
from render_totals import added_up, total_line, window_text, windows_of

ADDRESS_RE = re.compile(r"[A-Za-z][\w+.-]+:")  # one letter before the colon is a drive
FILE_LINE_RE = re.compile(r"[^:#]*\w:([0-9]+)(?:-([0-9]+))?")  # `parse.py:12`, or `parse.py:3-9`


# ---------------------------------------------------------------- one link

def _plan_folder(spec, written):
    """The folder of the plan that the file `written` belongs to, and the path of each of its files, or (None, [])."""
    from scaffold_render import plan_paths
    paths, name = plan_paths(spec), Path(written).as_posix()
    own = next((path for path in paths if name.endswith(f"/{path}")), None)
    return (Path(name.removesuffix(own)), paths) if own else (None, [])


def _is_output(file, spec, folder):
    """A task of the plan writes this file."""
    from plan_fields import _plain
    root, plan = folder
    for sprint in spec["sprints"]:
        for session in sprint["sessions"]:
            for path in (_plain(entry["path"], {"plan": spec}).strip() for task in session["tasks"] for entry in output_entries(task) if isinstance(entry.get("path"), str)):
                above = plan / session_dir(sprint, session) if plan and is_outputs_path(path) else root
                if os.path.normcase(os.path.abspath(above / path)) == os.path.normcase(file):
                    return True
    return False


def _is_address(target):
    """An address such as `mailto:a@example.org`, and not the line of a file such as `parse.py:12`."""
    return ADDRESS_RE.match(target) and not ("." in target.partition(":")[0] and FILE_LINE_RE.fullmatch(target.partition("#")[0]))


def plan_link(path, spec, written, root=None, text=None):
    """A link from the file `written` to `path`, which starts at the project root and can end in `#<part>`. The text is the path without a `text`.

    `Outputs/<file>` in a file of a session means the folder of that session. An output of the plan that nobody wrote yet keeps its link, because
    its place is known. Each other absent file gets no link. A line behind the name, as in `parse.py:12`, becomes the part `#L12`.
    """
    from plan_fields import _from_root
    root = Path(os.path.abspath(root or "."))
    path = path.strip().replace("\\", "/")
    if _is_address(path):
        return f"[{text or path}]({path})"
    name, mark, part = path.partition("#")
    if not name:
        return f"[{text or path}]({path})"
    shown_part, line = f"{mark}{part}", FILE_LINE_RE.fullmatch(name)
    whole = name
    if line and not (root / os.path.expanduser(name)).exists():
        name = name[:line.start(1) - 1]
        mark, part = (mark, part) if mark else ("#", "-".join(f"L{number}" for number in line.groups() if number))
    plan, files = _plan_folder(spec, written)
    above = Path(written).parent if is_outputs_path(name) and re.match(r"Session-\d", Path(written).parent.name) else root
    file = above / os.path.expanduser(name)
    if not file.exists() and (above / unquote(name)).exists():
        file = above / unquote(name)
    file = Path(os.path.abspath(file))
    shown = f"{_from_root(file, root) if os.path.isabs(name) else name}{whole[len(name):]}"
    known = file.exists() or (plan is not None and any(file == Path(os.path.abspath(plan / one)) for one in files))
    if not known and not _is_output(file, spec, (root, plan)):
        return f"{f'{text}, ' if text else ''}{code(shown)} ({NOT_WRITTEN})"
    target = relative_link(root / "-", f"{_from_root(file, root)}{mark}{part}", written)
    target = f"<{target}>" if re.search(r"[\s()]", target) else target
    return f"[{text or f'{shown}{shown_part}'}]({target}){'' if known else f' ({NOT_WRITTEN})'}"


def _each_line(text, change):
    """The text with `change` applied to each line that can hold a link and is no code."""
    lines = text.split("\n")
    code = code_lines(lines)
    return "\n".join(change(line) if k not in code and ("](" in line or "{link:" in line) else line for k, line in enumerate(lines))


def waiting_links(text, root=None):
    """The text with the target of each typed link to a local file as `{link:<path>}`. An index before a bracket, as in `rows[0](x)`, is no link.

    With `root` a name without a slash, a dot and a backslash counts too when it stands there.
    """
    def is_local(target):
        path = target.partition("#")[0]
        return "{" not in target and not _is_address(target) and (re.search(r"[/\\.]", path) or (root and path and (Path(root) / unquote(path)).exists()))

    def wait(line):
        for match in reversed(links_in(line)):
            target = match[2].removeprefix("<").removesuffix(">")
            if is_local(target):
                line = f"{line[:match.start(2)]}{{link:{target}}}{line[match.end(2):]}"
        return line

    return _each_line(text, wait)


def with_links(text, spec, written, root=None):
    """The text with a link in place of each `{link:<path>}`. A picture and the title behind a target stay."""
    def link(front, name, target, title):
        if not target.startswith("{link:"):
            return None
        name = WAITING_RE.sub(r"\1", name)  # a link holds no other one
        made = plan_link(WAITING_RE.sub(r"\1", target), spec, written, root, name)
        if not (title or front) or not made.startswith(f"[{name}]("):
            return made
        end = made.rindex(")", 0, -len(NOT_WRITTEN) - 3 if made.endswith(f" ({NOT_WRITTEN})") else None)
        return f"{front}{made[:end]}{title}{made[end:]}"

    def change(line):
        line = replace_links(line, link)
        code = in_code(line)

        def bare(match):
            if code(match.start()):
                return match[0]
            if not re.search(r"\]\(\s*<?$", line[:match.start()]):
                return plan_link(match[1], spec, written, root)
            target = re.match(r"\[x\]\((<[^<>]*>|\S*)\)", plan_link(match[1], spec, written, root, "x"))  # the name stands on another line
            return target[1] if target else match[1]

        return WAITING_RE.sub(bare, line)

    return _each_line(text, change) if "{link:" in text else text


# ---------------------------------------------------------------- the links between plan files

def _own_path(env):
    """The path of the document of an environment from the plan folder."""
    from scaffold_render import sprint_plan_path
    if env.tmpl == "master":
        return f"{env.spec['abbrev']}-Master-Plan.md"
    if env.tmpl == "sprint":
        return sprint_plan_path(env.spec, env.sprint)
    folder = session_dir(env.sprint, env.session)
    if env.tmpl == "task":
        return f"{folder}/{task_filename(env.spec, env.sprint, env.session, env.task)}"
    return f"{folder}/{session_id(env.spec, env.sprint, env.session)}-{env.tmpl.capitalize()}.md"


def _written(env):
    """The document of an environment on the disk. Without a plan folder the project root stands in for it."""
    return Path(os.path.abspath(Path(env.plan_dir or env.project_root) / _own_path(env)))


def _to(env, rel, text=None, part=""):
    """A link from the document of `env` to another file of the plan folder."""
    from plan_fields import _from_root
    file = Path(os.path.abspath(Path(env.plan_dir or env.project_root) / rel))
    return plan_link(f"{_from_root(file, Path(os.path.abspath(env.project_root)))}{part}", env.spec, _written(env), env.project_root, text or Path(rel).name)


def links(lines, i, env):
    """The parent of the document, the Execution Input of a sprint with `sources`, and the Recovery row that holds the state of a task."""
    if env.version == 1:
        return None
    _inner, count = read_pair(lines, i)
    consume(env, lines, i, count, "derived")
    if env.tmpl == "sprint":
        master = _to(env, f"{env.spec['abbrev']}-Master-Plan.md")
        out = [f"**Master Plan:** {master}"]
        if (env.typed_sprint or {}).get("sources"):
            told = [_to(env, rel) if path and path.is_file() else f"{code(Path(rel).name)} ({NOT_WRITTEN})" for rel, path in _input_files(env, env.sprint)]
            out.append(f"**Execution Input:** {', '.join(told)}")
    else:
        front = f"{session_dir(env.sprint, env.session)}/{session_id(env.spec, env.sprint, env.session)}"
        out = [f"**Orchestration:** {_to(env, f'{front}-Orchestration.md')}"]
        if env.tmpl == "task":
            out.append(f"**Status:** see step {env.task['number']} in {_to(env, f'{front}-Recovery.md', part='#step-completion-status')}")
    return [lines[i], *out, lines[i + count - 1]], count


def m_sprints(lines, i, env):
    """One row for each sprint, and its name links the Sprint Plan. The field `Total Sessions` gets the sum of the same rows."""
    if env.version == 1:
        return None
    from scaffold_render import sprint_plan_path
    inner, count = read_pair(lines, i)
    consume(env, lines, i, count, "metadata")
    at = next((k for k, line in enumerate(inner) if line.startswith("|")), None)
    if at is None or table_run(inner, at) < 3:
        raise ValueError(f"the table Sprints: `{lines[i]}` of the template holds no example row. Add the row of a sprint to the pair")
    header, rows = [name.lower() for name in header_cells(inner, at + 2)], []
    for sprint in env.spec["sprints"]:
        cells = {"sprint": f"{sprint['number']:02d}", "name": _to(env, sprint_plan_path(env.spec, sprint), sprint["name"]),
                 "purpose": sprint["purpose"], "sessions": len(sprint["sessions"])}
        rows.append(template_row("Sprints", inner, at + 2, lambda k, cell, cells=cells: cells[header[k]] if header[k] in cells else sub_line(cell, env)))
    env.vals["sum of all sessions"] = D(added_up(env.spec["sprints"], lambda sprint: len(sprint["sessions"])))
    return [lines[i], *inner[:at + 2], *rows, *inner[at + table_run(inner, at):], lines[i + count - 1]], count


def s_sessions(lines, i, env):
    """One row for each session, and its name links the Orchestration. Behind the table stand the windows of each session that takes several."""
    if env.version == 1:
        return None
    rows, told = [], []
    for k, session in enumerate(env.sprint["sessions"], 1):
        name = session_id(env.spec, env.sprint, session)
        tokens = total_line(session["tasks"], "", label="-", value=lambda task: task["estimate_k"], unit="K").rpartition(" ")[2]
        rows.append({"session": k, "id": name, "name": _to(env, f"{session_dir(env.sprint, session)}/{name}-Orchestration.md", session["name"]),
                     "objective": session["objective"], "est. tokens": tokens})
        if windows := window_text(windows_of(env, env.sprint, session)):
            told.append(f"- {name}: {windows}")
    out, count = filled_pair("Sessions", lines, i, env, rows)
    out[-1:-1] = ["", total_line(rows, "sessions"), *(["", *told] if told else [])]
    return out, count


def created(lines, i, env):
    """The line `Created` with the date of the spec. A later build does not move it."""
    if env.version == 1:
        return None
    env.rec.names(env.tmpl, lines[i], "metadata")
    return [field_sub(lines[i], env.spec["created"])], 1


# ---------------------------------------------------------------- the date and the change log

LOG_HEADING = "## Change Log"
FOOTER_RE = re.compile(r"\*Last Updated:[^\r\n]*")
OPEN_RE = re.compile(r"<!-- FILL: .*? -->|\{writeback:[^{}]+\}", re.DOTALL)  # a later step of the build writes these places
STEP_RE = re.compile(r"\.?([\w-]+)(?:\[(.*?)\](?=\.|$))?", re.DOTALL)
BUILD_DAY = "\x00day of the build\x00"  # the renderer writes it for each date of the build, and `finished` puts the date there
UPDATED = "**Last Updated:**"
FIELD_DATE_RE = re.compile(rf"({re.escape(UPDATED)} )[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}$")
RECOMPUTED_RE = re.compile(r"recomputed: [0-9]{4}-[0-9]{2}-[0-9]{2}\.")
# The columns with a figure that each build measures on the disk, for the pair around the table, and the column with the texts of the write targets.
MEASURED = {"write_sets": ("kib", "~tokens"), "write_set": ("kib", "~tokens"), "sessions": ("est. tokens",), "tasks": ("est. tokens",),
            "input_lines": ("lines",), "part_lines": ("lines",)}
TARGETS = {"write_sets": "write-set", "write_set": "path"}
# The forms that `_growth` of `plan_sizes.py` gives to the source of a measured growth. What the author typed there stays: the number of lines, the factor
# and the named file.
MEAN_RE = re.compile(r"adds -?[0-9.]+ bytes, from (-?[0-9]+ lines) x [0-9.e+]+ bytes, "
                     r"(?:(?:the mean line of the [0-9]+ files? with the ending|an assumed line, because)[^)]*)?")
SHARE_RE = re.compile(r"adds -?[0-9.]+ bytes, from (\S+ x) [0-9]+ bytes, (?=the size of )")
LARGEST_RE = re.compile(r", the largest ~\S+K \([^()]*\)")
TOTAL_RE = re.compile(r"(\*\*(?:Estimated Tokens|Write-set total):\*\*) ~\S+K(?= )")
# The objects of the record whose name is no list name without its `s`.
OBJECTS = {"criteria": "criterion", "depends_on": "dependency", "dismiss": "dismissed path", "holds": "part", "omit_sections": "omission", "over_limit": "excess",
           "untouched": "untouched path"}
NOTE_LENGTH = 120  # the limit that the template gives for the note of the Master Plan


def _log_place(lines):
    """(the first line for a row, the numbers of the rows) of the change log, or of the last line `Last Updated`, or None without one.

    A row counts wherever it stands below the header, also behind an empty line or a blank.
    """
    fenced = fenced_lines(lines)
    at = next((k for k, line in enumerate(lines) if k not in fenced and line.partition("<!--")[0].strip() == LOG_HEADING), None)
    if at is not None:
        end = next((k for k in range(at + 1, len(lines)) if k not in fenced and (_opens_section(lines[k]) or lines[k].strip() == "<!-- /from: change_log -->")), len(lines))
        rows = [k for k in range(at + 1, end) if k not in fenced and lines[k].lstrip().startswith("|")]
        if len(rows) >= 2:
            return rows[1] + 1, rows[2:]
    at = next((k for k in reversed(range(len(lines))) if k not in fenced and FOOTER_RE.match(lines[k])), None)
    return None if at is None else (at, [at])


def _taken(lines, place):
    """(the rows at this place of the log, the other lines)."""
    return [lines[k].lstrip() for k in place[1]], [line for k, line in enumerate(lines) if k not in place[1]]


def _opens_section(line):
    return re.match(r"#{1,2} ", line) is not None


def _measured_row(cells, header, pair):
    """The cells of a table row without the figures of `MEASURED`."""
    out, grown = dict(zip(header, cells, strict=False)), False
    if (at := TARGETS.get(pair)) in out:
        text = SHARE_RE.sub(r"adds, from \1 ", MEAN_RE.sub(r"adds, from \1 x ", out[at]))
        out[at], grown = text, text != out[at]
    for name in (*MEASURED[pair], *(["growth"] if grown else [])):
        out.pop(name, None)
    if "role" in out:
        out["role"] = out["role"].replace(f" {PLAN_TIME_FLAG}", "")
    return "|".join((*out.values(), *cells[len(header):]))


def _without_figures(lines):
    """The text without its empty lines, without the day of a new count, and without the figures that each build measures on the disk.

    The files of the plan are among the measured ones, so a second build without a change of the plan finds other figures than the first one. A figure
    is known by its place: the total lines, and the columns of `MEASURED` inside the pair that the build writes. Any other text counts.
    """
    out, pair, header = [], "", []
    for line in filter(str.strip, lines):
        mark = re.fullmatch(r"<!-- (/?)from: (\S+) -->", line)
        if mark:
            pair = "" if mark[1] else mark[2]
        if not line.startswith("|"):
            header = []
            if TOTAL_RE.match(line) or (pair == "sessions" and line.startswith("- ")):
                line = LARGEST_RE.sub("", TOTAL_RE.sub(r"\1", line))
            line = "recomputed:" if RECOMPUTED_RE.fullmatch(line) else line
        elif pair in MEASURED:
            cells = split_row_cells(line)
            line = _measured_row(cells, header, pair) if header else line
            header = header or [name.lower() for name in cells]
        out.append(line)
    return "\n".join(out)


def _same_text(new, old):
    """Both texts are equal where the build knows the new one already. An open place can stand for any text."""
    pieces = OPEN_RE.split(new)
    if len(pieces) == 1:
        return new == old
    first, *middle, last = pieces
    at, end = len(first), len(old) - len(last)
    if not old.startswith(first) or not old.endswith(last):
        return False
    for piece in middle:
        found = old.find(piece, at, max(end, 0))
        if found < 0:
            return False
        at = found + len(piece)
    return at <= end


def _ranges(names):
    """The texts of the names in their order. Three or more that follow each other become one, such as `D26 to D35`."""
    from render_tables import _natural
    runs = []
    for name in sorted(dict.fromkeys(names), key=lambda name: (_natural(name), name)):
        front, number = re.fullmatch(r"(.*?)([0-9]*)", name, re.DOTALL).groups()
        if runs and number and runs[-1][-1][1]:
            before, last = runs[-1][-1][:2]
            if front == before and int(number) == int(last) + 1 and (len(number) == len(last) or number[0] != "0"):
                runs[-1].append((front, number, name))
                continue
        runs.append([(front, number, name)])
    return [text for run in runs for text in ([f"{run[0][2]} to {run[-1][2]}"] if len(run) > 2 else [name for *_id, name in run])]


def _object_of(field):
    """(the name of the object that a field of the record belongs to, the key inside it or "")."""
    name, key, parts = "", "", [match.groups() for match in STEP_RE.finditer(field)]
    place = parts[0][0] if parts else ""
    for word, member in parts[1:]:
        key = f"{key}.{word}" if key else word
        if member is not None:
            kind = OBJECTS.get(word) or (f"{word[:-3]}y" if word.endswith("ies") else word.removesuffix("s"))
            name = member if place == "plan" and word in ("items", "facts") else f"{name} {kind} {member}".strip()
            key = ""
    return (f"{place} {name}".strip() if place != "plan" else name or "the plan"), key


def _told_parts(changes, sprint=None):
    """[(the objects, what happened to them)] for each group of changes. With the number of a `sprint` only those that concern it."""
    new, keys = [], {}
    for entry in changes if isinstance(changes, list) else ():
        field = entry.get("field") if isinstance(entry, dict) else None
        if not isinstance(field, str) or not field:
            continue
        place, tasks = field.partition(".")[0], [task for task in entry.get("tasks") or () if isinstance(task, str)]
        if sprint is not None:
            own = f"S{sprint:02d}"
            if place != "plan" and place.partition("-")[0] != own:
                continue
            if place == "plan" and tasks and not any(re.search(rf"-{own}-", task) for task in tasks):
                continue
        name, key = _object_of(field)
        if not key:
            new.append(name)
        else:
            keys.setdefault(name, {})[key] = None
    groups = {}
    for name, own in keys.items():
        if name not in new:
            groups.setdefault(tuple(own), []).append(name)
    return [*([(_ranges(new), " added")] if new else []),
            *((_ranges(names), f": {', '.join(map(code, own))} changed") for own, names in groups.items())]


def told_changes(changes, sprint=None, limit=None):
    """The changes of the record in words, such as `D26 to D35 added`. Above `limit` characters the last ones become their number."""
    parts = _told_parts(changes, sprint)
    if not parts:
        return "text changed, and the record names no field"
    text = " ".join("; ".join(f"{', '.join(names)}{act}" for names, act in parts).split())
    if not limit or len(text) <= limit:
        return text
    single = [" ".join(f"{name}{act}".split()) for names, act in parts for name in names]
    kept = next((k for k in range(len(single) - 1, 0, -1) if len(f"{'; '.join(single[:k])} and {len(single) - k} more") <= limit), 0)
    return f"{'; '.join(single[:kept])} and {len(single) - kept} more" if kept else f"{len(single)} changes"


def logged(text, old, changes, date, sprint=None):
    """The text of a Sprint Plan or a Master Plan with its date and its log, from the text `old` of the same file on the disk, or None for a new file.

    The older rows come from `old`. A text that differs outside the log gets one row, or in the Master Plan the date with a short note. The same text keeps
    the log and the date of `old`.
    """
    if old is None:
        return text
    lines, before = text.split("\n"), old.replace("\r\n", "\n").split("\n")
    here, there = _log_place(lines), _log_place(before)
    if here is None:
        return text
    start, (own, rest) = here[0], _taken(lines, here)
    kept, others = _taken(before, there) if there else ([], before)
    is_footer = any(FOOTER_RE.match(line) for line in own)
    if any(bool(FOOTER_RE.match(line)) != is_footer for line in kept):
        kept, there = [], None
    if there and _same_text(_without_figures(rest), _without_figures(others)):
        rows, day = kept, next(filter(RECOMPUTED_RE.fullmatch, before), None)
        rest = [day if day and RECOMPUTED_RE.fullmatch(line) else line for line in rest]
    elif is_footer:
        rows = [f"*Last Updated: {date} ({told_changes(changes, limit=NOTE_LENGTH)})*"]
    else:
        header = split_row_cells(lines[start - 2])
        cells = {"date": date, "change": told_changes(changes, sprint), "author": "build"}
        rows = [*(kept or own), table_row("Change Log", header, [cells.get(name.lower(), "-") for name in header])]
    return "\n".join(rest[:start] + rows + rest[start:])


def _on_disk(env):
    """The text of the document on the disk, or None."""
    file = _written(env) if env.plan_dir else None
    return file.read_bytes().decode("utf-8", errors="replace") if file and file.is_file() else None


def change_log(lines, i, env):
    """The older rows of the log, or the row of the template for a file that does not exist yet. `logged` adds the row of this build."""
    if env.version == 1:
        return None
    inner, count = read_pair(lines, i)
    consume(env, lines, i, count, "derived")
    before = (_on_disk(env) or "").replace("\r\n", "\n").split("\n")
    out, there = [sub_line(line, env) for line in inner], _log_place(before)
    kept = _taken(before, there)[0] if there else []
    table = next((k for k, line in enumerate(out) if line.startswith("|")), None)
    if kept and (table is None) == bool(FOOTER_RE.match(kept[0])):
        start, end = (table + 2, table + table_run(out, table)) if table is not None else (0, len(out))
        out[start:end] = kept
    return [lines[i], *out, lines[i + count - 1]], count


def _dated(text, old, day):
    """The text with a date in place of each `BUILD_DAY`. A line that already stands in the old file keeps its date there.

    The line `Last Updated` of a Recovery file keeps its date only when no other line changed.
    """
    lines = text.split("\n")
    before = old.replace("\r\n", "\n").split("\n") if old and BUILD_DAY in text else []

    def date_of(line):
        parts = [re.escape(part) for part in re.split(f"({BUILD_DAY})", OPEN_RE.sub("\x01", line))]
        parts = [part.replace("\x01", r"[^\r\n]*") if k % 2 == 0 else r"([0-9]{4}-[0-9]{2}-[0-9]{2})" if k == 1 else r"\1" for k, part in enumerate(parts)]
        front = re.split(f"{BUILD_DAY}|{OPEN_RE.pattern}", line, maxsplit=1, flags=re.DOTALL)[0]
        return next((found[1] for one in before if one.startswith(front) and (found := re.fullmatch("".join(parts), one))), day)

    lines = [line.replace(BUILD_DAY, date_of(line)) if BUILD_DAY in line else line for line in lines]
    new, former = ("\n".join(line for line in one if not line.startswith(UPDATED)) for one in (lines, before))
    if before and not _same_text(new, former):
        lines = [FIELD_DATE_RE.sub(rf"\g<1>{day}", line) for line in lines]
    return "\n".join(lines)


def _shows_new_session(env):
    """Whether this document of a plan of version 1 prints the texts of a session of version 2."""
    from plan_fields import version_of
    plan = getattr(env, "typed_plan", None)
    return bool(plan) and env.session is None and any(version_of(plan, session) == 2 for sprint in plan.get("sprints") or () for session in sprint.get("sessions") or ())


def finished(text, env):
    """The whole text of a document with its links and its dates, and that of a Master Plan or a Sprint Plan with its log."""
    if env.version == 1:
        return with_links(text, env.spec, _written(env), env.project_root) if "{link:" in text and _shows_new_session(env) else text
    text = with_links(text, env.spec, _written(env), env.project_root)
    if env.tmpl not in ("master", "sprint"):
        return _dated(text, _on_disk(env), env.day)
    return logged(text.replace(BUILD_DAY, env.day), _on_disk(env), env.changes, env.day, env.sprint["number"] if env.tmpl == "sprint" else None)


# The handlers of version 2 for each document, each with the opening comment of its pair.
MASTER_LINKS = [H(r"\*\*Created:\*\*", created), H(r"<!-- from: sprints -->", m_sprints), H(r"<!-- from: change_log -->", change_log)]
SPRINT_LINKS = [H(r"<!-- from: links -->", links), H(r"<!-- from: sessions -->", s_sessions), H(r"<!-- from: change_log -->", change_log)]
ORCH_LINKS = []
RECOVERY_LINKS = [H(r"<!-- from: links -->", links)]
TASK_LINKS = [H(r"<!-- from: links -->", links)]
