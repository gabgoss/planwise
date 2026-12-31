"""The parts of the render engine that its handlers share: substitution, table rows, pairs and written paths.

`scaffold_render.py` turns the templates into plan files with line handlers. This module holds what a handler
needs, so that a handler in another script takes it from here and no import cycle arises. It imports nothing
from `scaffold_render`, and `scaffold_render` still offers each name that it imports from here.

* `sub_line` writes the values of a line, and each name without a value becomes a FILL marker. `Rec` notes what
  happened to each name.
* `table_row(table, header, cells)` writes every generated table row. It escapes a bare pipe, so a caller escapes
  none, and a `\\|` that an author typed stays as it is. It refuses a row with another number of cells than the header.
* `read_pair(lines, i)` gives the lines between `<!-- from: <name> -->` and `<!-- /from: <name> -->`. A handler of
  a version 2 document matches the opening line, and it prints both comments again.
* `output_entries(task)` gives what a task writes, for both versions. `output_text(entry)` is the one text of a
  write target: the Output line, both Write-Sets and the write targets of the layers print it.
* `item_text(name, plan, root)` is the one text of an item of the plan, for each step, criterion, rule and table that shows it.
* `links_in(line)` finds the links of a line, and `replace_links(line, change)` writes each of them anew. `code_lines(lines)` says which lines are
  code. Each script that changes a link takes them from here.
* `with_outputs(spec, fields, root)` puts the typed outputs into the plain spec, with a value in place of each citation of its texts.
* `printed_ids(text, plan)` turns each typed id of a Meta plan into the one that its task file prints. `plan_text` calls it, and so
  does each handler that prints an id from the fields.
"""

from __future__ import annotations

import copy
import os
import re
import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from dispatch_preflight import _file_words
from markdown_parser import PLAN_TIME_FLAG, fence_step, split_row_cells
from token_saver_derived import _QUALIFIER_RE, plain_path, role_spellings, root_path
from token_saver_scan import _clean_file_cell, substitute_roots
from token_saver_writeback import _TOKEN_HEADERS

FILL = "<!-- FILL: {%s} -->"
# The run fills these names at dispatch, so a render keeps them literal. A `prompt:` name is a slot of the
# spawn prompt. A `writeback:` name is written by the build write-back after the render (the Measured
# footer), so it stays literal too.
RUNTIME_NAME_RE = re.compile(r"plugin_root|census:\S+|run:\S+|writeback:\S+|prompt:\S+")
FIELD_RE = re.compile(r"^(\*\*[^*]+:\*\*).*$", re.DOTALL)


def brace_spans(text):
    """Outermost balanced brace groups as (start, end, inner); nested groups included."""
    spans, stack = [], []
    for i, ch in enumerate(text):
        if ch == "{":
            stack.append(i)
        elif ch == "}" and stack:
            a = stack.pop()
            if not stack:
                spans.append((a, i + 1, text[a + 1:i]))
    return spans


def brace_sub(text, fn):
    out, pos = [], 0
    for a, b, inner in brace_spans(text):
        out.append(text[pos:a])
        out.append(fn(inner, text[a:b]))
        pos = b
    out.append(text[pos:])
    return "".join(out)


def norm(name):
    return " ".join(name.split())


class Rec:
    """Per template, per distinct placeholder name, the set of dispositions seen."""

    def __init__(self):
        self.data = {}

    def add(self, tmpl, name, kind):
        self.data.setdefault(tmpl, {}).setdefault(norm(name), set()).add(kind)

    def names(self, tmpl, text, kind):
        for _a, _b, inner in brace_spans(text):
            self.add(tmpl, inner, kind)

    def classes(self, tmpl):
        out = {}
        for name, kinds in self.data.get(tmpl, {}).items():
            for k in ("metadata", "derived", "fill", "inert"):
                if k in kinds:
                    out[name] = k
                    break
        return out


def M(value):
    return ("metadata", value)


def D(value):
    return ("derived", value)


def lookup(vals, name):
    if name in vals:
        return vals[name]
    for k, v in vals.items():
        if k.endswith("*") and name.startswith(k[:-1]):
            return v
    return None


def sub_line(line, env, extra=None):
    vals = dict(env.vals)
    if extra:
        vals.update(extra)

    def repl(inner, whole):
        name = norm(inner)
        if RUNTIME_NAME_RE.fullmatch(name):
            env.rec.add(env.tmpl, name, "inert")
            return whole
        hit = lookup(vals, name)
        if hit:
            env.rec.add(env.tmpl, name, hit[0])
            return str(hit[1])
        env.rec.add(env.tmpl, name, "fill")
        return FILL % name

    return brace_sub(line, repl)


def is_outputs_path(path):
    """Whether a spec path is the session's own `Outputs` folder or a path below it, trailing qualifiers aside."""
    text = plain_path(_clean_file_cell(path))
    while m := _QUALIFIER_RE.search(text):
        text = text[:m.start()].rstrip("/")
    return f"{text}/".startswith("Outputs/")


def write_paths(sprint, text=False):
    """Each path that a sprint writes outside its `Outputs/` folders, once. With `text` each distinct text of a write target."""
    entries = [entry for s in sprint["sessions"] for t in s["tasks"] for entry in output_entries(t) if not is_outputs_path(entry["path"])]
    return list(dict.fromkeys(output_text(entry) if text else entry["path"] for entry in entries))


def consume(env, lines, i, n, kind):
    env.rec.names(env.tmpl, "\n".join(lines[i:i + n]), kind)


def table_run(lines, i):
    """Number of consecutive table rows starting at line i (the template's example rows)."""
    j = i
    while j < len(lines) and lines[j].startswith("|"):
        j += 1
    return j - i


def H(pattern, fn):
    return (re.compile(pattern), fn)


def field_sub(line, value):
    """Replace everything after a `**Label:**` with `value`, across a joined multi-line span too."""
    return FIELD_RE.sub(lambda m: f"{m.group(1)} {value}", line)


def sized_row(header, cells):
    """One Write-Set row in `header` order. Every token header gets the `~tokens` cell, an unknown one `n/a`."""
    names = ("~tokens" if name in _TOKEN_HEADERS else name for name in header)
    return table_row("Write-Set", header, [cells.get(name, "n/a") for name in names])


def role_key(path, sprint, session, root):
    """(comparison key, whether it is a session `Outputs/` path) of one spec path.

    The key has forward slashes, no leading `./`, no trailing slash and its root
    placeholders expanded. `Outputs` and any path below it read from the session
    folder. Any other path below `root`, on disk or not, is keyed by its path
    from `root`, so an absent file and its folder get one spelling.
    """
    text = _clean_file_cell(path)
    if is_outputs_path(path):
        return f"{session_dir(sprint, session)}/{plain_path(substitute_roots(text, root.resolve()))}", True
    return root_path(text, root), False


def role_for(path, task, sprint, session, root):
    """READ, EDIT or CREATE: what `task` does to `path`, from its `outputs`.

    A typed output gives the role by its `action`: `create` and `move` write a new file, `edit` and `delete` change
    one that exists. An output without an action gives it by the disk.

    A path matches an output when it, or a folder above it, is that output. The output with the
    same path wins, and then the one with the longest folder above it. A
    folder output needs no trailing slash and need not exist. The disk is asked for
    the path itself, not for the folder. A trailing qualifier, such as
    `(helpers)` or `:10`, is not part of the name. An output's trailing qualifier
    is not part of its name either.

    The plan folder is unknown here, so a session `Outputs/` file counts as absent,
    and a path that ends in its session-relative text is the same file, whichever
    of the row and the output has the longer spelling.
    """
    key, row_in_session = role_key(path, sprint, session, root)
    spellings = role_spellings(key, root)
    split = [spelling.split("/") for spelling in spellings]
    names = [("/".join(parts[:n]), len(parts) - n) for parts in split for n in range(len(parts), 0, -1)]
    own_dir, nearest = session_dir(sprint, session), None
    for out in output_entries(task):
        out_key, out_in_session = role_key(out["path"], sprint, session, root)
        if not out_key:
            continue
        # A folder above the session folder is one that every plan may hold, so its tail proves nothing.
        below = min((parts for out_name in role_spellings(out_key, root) for name, parts in names
                     if name == out_name or (out_in_session and name.endswith("/" + out_name))
                     or (row_in_session and name.startswith(own_dir) and out_name.endswith("/" + name))), default=None)
        if below is not None and (nearest is None or below < nearest[0]):
            nearest = below, out, out_in_session
    if nearest is None:
        return "READ"
    _below, out, out_in_session = nearest
    if out.get("action"):
        return "CREATE" if out["action"] in ("create", "move") else "EDIT"
    in_session = row_in_session or out_in_session
    return "EDIT" if not in_session and os.path.exists(root / spellings[-1]) else "CREATE"


def role_cell(role, estimated=False):
    return f"{role} {PLAN_TIME_FLAG}" if estimated or role == "CREATE" else role


def header_cells(lines, i):
    """The header cells of the table that holds line `i`, in the template's own spelling."""
    while i > 0 and lines[i - 1].startswith("|"):
        i -= 1
    return [c.strip() for c in split_row_cells(lines[i])]


def table_header(lines, i):
    """The lowered header cells of the table that holds line `i`."""
    return [c.lower() for c in header_cells(lines, i)]


def role_column(lines, i):
    """The index of the `Role` column of the table that holds line `i`, or None when it has none."""
    header = table_header(lines, i)
    return header.index("role") if "role" in header else None


def context_row(cells, role, role_at, header=None):
    """One Required Context row: `cells` with `role` at column `role_at`, or without it for None. `header` holds the columns."""
    cells = [str(c) for c in cells]
    if role_at is not None:
        cells.insert(role_at, role)
    return table_row("Required Context", header or cells, cells)


def sprint_dir(sprint):
    return f"Sprint-{sprint['number']:02d}-{sprint['name']}"


def session_dir(sprint, session):
    return f"{sprint_dir(sprint)}/Session-{session['number']:02d}-{session['name']}"


def session_id(spec, sprint, session):
    return f"{spec['abbrev']}-S{sprint['number']:02d}-{session['number']:02d}"


def task_id(spec, sprint, session, task):
    return f"{session_id(spec, sprint, session)}-{task['number']:02d}"


def task_filename(spec, sprint, session, task):
    return f"{task_id(spec, sprint, session, task)}-{task['agent']}-{task['name']}.md"

# ---------------------------------------------------------------- table rows and pairs

_BARE_PIPE_RE = re.compile(r"(?<!\\)\|")
PAIR_RE = re.compile(r"<!-- /?from: \S+ -->")


def table_row(table, header, cells):
    """One row of the table named `table`, with one cell for each name of `header`.

    A bare pipe is escaped and a line break becomes a space. A row with another number of cells raises a ValueError.
    """
    cells = [_BARE_PIPE_RE.sub(r"\\|", " ".join(str(cell).splitlines())) for cell in cells]
    if len(cells) != len(header):
        row = f"the row {cells[0]!r}" if cells else "a row"
        fault = (f"the field {header[len(cells)]!r} has no cell" if len(cells) < len(header)
                 else f"the cell {cells[len(header)]!r} has no column")
        raise ValueError(f"the table {table}, {row}: {fault}. Give the row {len(header)} cells, one for each column of the template")
    return f"| {' | '.join(cells)} |"


def template_row(table, lines, i, change):
    """The example row at line `i` as a table row, with `change(<column number>, <cell>)` in place of each cell."""
    return table_row(table, header_cells(lines, i), [change(k, cell) for k, cell in enumerate(split_row_cells(lines[i]))])


def read_pair(lines, i):
    """(the lines inside the pair that line `i` opens, the number of lines with both comments).

    The pair ends at the first line that is its closing comment and nothing else, also behind a fence or a callout.
    """
    opened = re.fullmatch(r"<!-- from: (\S+) -->", lines[i])
    if not opened:
        raise ValueError(f"no line `<!-- from: <name> -->` stands at line {i + 1}, which reads {lines[i]!r}")
    close = f"<!-- /from: {opened[1]} -->"
    end = next((k for k in range(i + 1, len(lines)) if lines[k] == close), None)
    if end is None:
        raise ValueError(f"the template never closes `{lines[i]}`. Add the line `{close}` behind the last line of the pair")
    return lines[i + 1:end], end - i + 1


# ---------------------------------------------------------------- the links and the code of a text

CODE_SPAN_RE = re.compile(r"((?<!`)(`+)(?!`).*?(?<!`)\2(?!`))")
# The target of a link or a picture. A target in the form `{link:<path>}` can hold blanks and brackets.
LINK_RE = re.compile(r"(\]\(\s*)(\{link:[^{}]*\}[^\s(){}<>]*|<[^<>]*>|[^\s()<>]*(?:\([^\s()]*\)[^\s()<>]*)*)(?=[\s)])")
WAITING_RE = re.compile(r"\{link:([^{}]*)\}")
TITLE_RE = re.compile(r"""(\s*(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\((?:\\.|[^()\\])*\)|[^()]*)\s*)\)""")
QUOTE_MARK_RE = re.compile(r" *> ?")
LIST_MARK_RE = re.compile(r"\s*(?:[-*+]|\d+[.)])\s+(?=`{3})")


def code_lines(lines):
    """The numbers of the lines inside a fence that closes, its own lines included, also in a quote or a list item. The end of a quote ends its fence."""
    inside, depth, start, marks, indent = set(), (), 0, 0, 0

    def unquoted(line, most=None):
        count = 0
        while (most is None or count < most) and (mark := QUOTE_MARK_RE.match(line)):
            line, count = line[mark.end():], count + 1
        return line, count

    for k, line in enumerate(lines):
        if depth:
            rest, count = unquoted(line, marks)
            if count == marks:
                lead = len(rest) - len(rest.lstrip())
                depth = fence_step(rest.lstrip() if lead <= indent + 3 else rest, depth)
                if not depth:
                    inside.update(range(start, k + 1))
                continue
            depth = ()
        rest, marks = unquoted(line)
        body = LIST_MARK_RE.sub("", rest, count=1).lstrip()
        if "`" not in body.lstrip("`"):  # a line such as "```a``` is code" opens no fence
            depth, start, indent = fence_step(body, ()), k, len(rest) - len(body)
    return inside


def _escaped(line, at):
    return (at - len(line[:at].rstrip("\\"))) % 2 == 1


def in_code(line):
    """A test that says whether a place of this line stands in a code span."""
    spans = [match.span() for match in CODE_SPAN_RE.finditer(line)]
    return lambda at: any(start <= at < end for start, end in spans)


def links_in(line):
    """The match of `LINK_RE` for each link of a line. A code span holds none, and an escaped bracket ends no name."""
    code = in_code(line)
    return [match for match in LINK_RE.finditer(line) if not code(match.start()) and not _escaped(line, match.start())]


def _opening(line):
    """The place of the bracket that opens the name at the end of this text, or None."""
    code, depth = in_code(line), 0
    for at in range(len(line) - 1, -1, -1):
        if line[at] not in "[]" or code(at) or _escaped(line, at):
            continue
        if line[at] == "[" and not depth:
            return at
        depth += 1 if line[at] == "]" else -1
    return None


def replace_links(line, change):
    """The line with `change(<"!" of a picture or "">, name, target, title)` in place of each link, which stays where that is None.

    A name can hold a code span, a bracket and a picture, whose link changes first. A link whose name opens on another line stays.
    """
    out, last = "", 0
    for match in links_in(line):
        if match.start() < last:
            continue
        out, last = out + line[last:match.start()], match.start()
        opened, title = _opening(out), TITLE_RE.match(line, match.end())
        if opened is None or title is None:
            continue
        front = "!" if out[:opened].endswith("!") and not _escaped(out, opened - 1) else ""
        new = change(front, out[opened + 1:], match[2].removeprefix("<").removesuffix(">"), title[1])
        if new is not None:
            out, last = out[:opened - len(front)] + new, title.end()
    return out + line[last:]


# ---------------------------------------------------------------- what a task writes

def output_entries(task):
    """The outputs of a task as objects with the keys of a typed output. An output of version 1 has only its `path`."""
    return [dict(out) if isinstance(out, dict) else {"path": out} for out in task["outputs"]]


def output_growth(entry):
    """The growth of an output, such as `400 bytes`, or "" without one. Behind `derive` it is a number of bytes."""
    adds = entry.get("adds_bytes")
    return "" if adds in (None, "") else str(adds) if isinstance(adds, str) else f"{adds} bytes"


def _attached(value):
    """One part of the text behind a path, its label included, in which no reader of the plan finds a second path or an early end.

    A bracket inside the text becomes a square one, a dash a hyphen and a section mark a word, because the readers cut a path cell
    there. They cut behind a blank, so the label belongs to `value`: a mark at the start of a typed value stands behind the blank of
    its label. A named file and a slash that joins no words stand in quotation marks, because a reader counts a bare one as a write.
    A link becomes its name and its path in words, because its brackets change.
    """
    def in_words(_front, name, target, _title):
        path, name = WAITING_RE.sub(r"\1", target), name.replace("`", "").strip()
        if not re.search(r"[/\\.#]", path) and path == target:  # an index before a bracket, as in `rows[0](x)`
            return None
        return name if path.startswith("#") else f"{name} at {path}" if name not in ("", path) else path

    def quoted(match):
        word = match[0].rstrip(".:")
        return f"“{re.sub('[“”]', '', word)}”{match[0][len(word):]}" if _file_words(word) else match[0]

    text = WAITING_RE.sub(r"\1", replace_links(" ".join(str(value).split()), in_words)).replace("`", "")
    text = re.sub(r"(?<![\w/(*])\*\*(?=\S)(.+?)(?<=\S)\*\*(?![\w/*])", r"\1", text)  # bold marks, never a glob or a `**name`
    text = re.sub(r"(\blines? \d[\d,]*)\s*[-–]\s*(?=\d)", r"\1 to ", text)
    text = re.sub(r"[^\s,;()\[\]\"'*]+", quoted, text)
    text = re.sub(r"\s(?:—|--)(?=\s)", " -", text)
    text = re.sub(r"\s(?:§+\s*)+", " section ", text)
    text = re.sub(r"(?<=[^\s,;:()/\"'*])\s+/\s+(?=[^\s,;()/\"'*])", "/", text)
    text = re.sub(r"[^\s,;()\[\]\"'*]+", quoted, text)  # joined words such as `rows/e.g.` can read as a file
    return re.sub(r"(?<![^\s,;()\[\]\"'*])/+(?=[.:]*(?:[\s,;()\[\]\"'*]|$))", "“/”", text).replace("(", "[").replace(")", "]")


def output_text(entry):
    """The one text of a write target: the path in a code span, and behind it what limits the write."""
    path = entry["path"]
    if not entry.get("action"):
        return f"`{path}`"
    parts = []
    if entry.get("endings"):
        parts.append(f"files: {', '.join(entry['endings'])}")
    if entry.get("section"):
        parts.append(_attached(f"section: {entry['section']}"))
    if entry.get("split"):
        from scaffold_plan import _split_paths
        # A part is a write of the task too, so it stands in a code span.
        parts.append(f"split: {', '.join(f'`{name}`' for name in _split_paths(entry))}")
    if entry.get("when"):
        parts.append(_attached(f"when: {entry['when']}"))
    if growth := output_growth(entry):
        # The source of a figure is the fact itself, and its value would read as a second figure.
        source = re.sub(r"\{(fact|claim):\s*([^{}]*?)\s*\}", r"\1 \2", str(entry.get("size_from") or ""))
        parts.append(", ".join(_attached(part) for part in (f"adds {growth}", f"from {source}" if source else "") if part))
    return f"`{path}` ({entry['action']}{', ' if parts else ''}{'; '.join(parts)})"


def output_phrase(outs):
    q = [output_text(entry) for entry in output_entries({"outputs": outs})]
    return q[0] if len(q) == 1 else ", ".join(q[:-1]) + ", and " + q[-1]


def _numbered(rows, number):
    """The object with this `number` in a list of the typed spec, or None."""
    return next((row for row in rows or () if isinstance(row, dict) and row.get("number") == number), None)


def typed_objects(fields, sprint=None, session=None, task=None):
    """The typed plan, sprint, session and task beside these plain ones, matched by number. None stands for each one without a match."""
    found, rows = [fields], fields
    for key, plain in (("sprints", sprint), ("sessions", session), ("tasks", task)):
        rows = _numbered(rows.get(key), plain["number"]) if rows and plain else None
        found.append(rows)
    return found


# The texts of the plain spec that a handler prints, for each kind of object.
_PLAN_TEXTS = ("ordering", "resolves", "requirements", "token_saver", "prerequisite_for")
_DEPENDENCY_TEXTS = ("dependency", "required_for", "status")
_SESSION_TEXTS = ("objective", "prerequisite")
_TASK_TEXTS = ("title", "blind_to", "runs_in")


def with_outputs(spec, fields, root):
    """A copy of the plain spec whose tasks of version 2 hold their typed outputs, or the spec itself without `fields`.

    `to_core` of `plan_fields.py` gives each path its value. Each other text that a handler prints gets its values and its printed ids
    here, and `size_from` keeps its citation.
    """
    if fields is None:
        return spec
    from plan_fields import _plain, version_of
    spec = copy.deepcopy(spec)

    def tell(obj, keys, place, task=None):
        for key in keys:
            if isinstance(obj.get(key), str):
                obj[key] = plan_text(obj[key], fields, f"{place}, `{key}`", root, task=task)

    if version_of(fields) == 2:
        tell(spec, _PLAN_TEXTS, "the plan")
        for row in spec.get("dependencies") or ():
            tell(row, _DEPENDENCY_TEXTS, "`dependencies`")
        for sprint in spec["sprints"]:
            tell(sprint, ("purpose",), sprint_dir(sprint))
    for sprint in spec["sprints"]:
        for session in sprint["sessions"]:
            if (around := typed_objects(fields, sprint, session)[2]) is not None and version_of(fields, around) == 2:
                tell(session, _SESSION_TEXTS, session_id(spec, sprint, session))
            for task in session["tasks"]:
                _plan, _sprint, around, own = typed_objects(fields, sprint, session, task)
                if own is None or version_of(fields, around) == 1:
                    continue
                name = task_id(spec, sprint, session, task)
                tell(task, _TASK_TEXTS, name, own)
                task["depends_on"] = [printed_ids(entry, fields) if isinstance(entry, str) else entry for entry in task["depends_on"]]
                for row in task["required_context"]:
                    tell(row, ("purpose",), f"{name}, `reads`", own)
                    if isinstance(row.get("span"), str):
                        row["span"] = _plain(row["span"], {"plan": fields})

                def valued(text, own=own, name=name):
                    return plan_text(text, fields, f"{name}, `outputs`", root, task=own) if isinstance(text, str) else text

                rows = [out for out in own.get("outputs") or () if isinstance(out, dict) and isinstance(out.get("path"), str) and out["path"].strip()]
                if len(rows) != len(task["outputs"]):
                    raise ValueError(f"{name}: the plain spec holds {len(task['outputs'])} `outputs` and the fields hold {len(rows)}. "
                                     "Make the plain spec with `to_core` from these fields")
                task["outputs"] = [{**out, "path": path, **{key: valued(out[key]) for key in ("section", "when", "adds_bytes") if key in out},
                                    **({"split": [valued(part) for part in out["split"]]} if isinstance(out.get("split"), list) else {})}
                                   for out, path in zip(rows, task["outputs"], strict=True)]
    return spec


# ---------------------------------------------------------------- an item of the plan

def printed_ids(text, plan):
    """A text in which each id of a sprint, a session or a task of a Meta plan reads as the plan files print it, without `-META`.

    `plan` is the typed plan. The name of a file or a folder keeps its mark, because the file on the disk has it too.
    """
    if not plan.get("meta"):
        return text
    abbrev = re.escape(str(plan.get("abbrev")))
    return re.sub(rf"(?<![\w/\\-])({abbrev})-META-(S\d+(?:-\d+){{0,2}})(?![\w/\\-]|\.\w)", r"\1-\2", text)


def plan_text(text, plan, place, root=None, command=False, task=None):
    """A text of the plan with a value in place of each citation. `place` says in an error where the text stands.

    `task` is the typed task whose text it is, because a claim belongs to its task. A command keeps each id as typed. With `root` a link can
    name a file or a folder without an ending, such as `LICENSE`.
    """
    from plan_fields import substitute
    text, errors = substitute(text, plan, task, command, root=root)
    if errors:
        raise ValueError(f"{place}: {errors[0]}")
    if root and not command and "](" in text:
        from render_links import waiting_links
        text = waiting_links(text, root)
    return text if command else printed_ids(text, plan)


def item_part(item, key, plan, root=None):
    """One text of an item on one line with the value of each fact, or "" without it."""
    value = item.get(key)
    if not isinstance(value, str) or not value.strip():
        return ""
    return " ".join(plan_text(value, plan, f"item {item.get('id')}, `{key}`", root).split())


def item_statement(item, plan, root=None):
    """The statement of an item, or the words that it quotes from its source."""
    from plan_source_rules import _quote_of
    source = item.get("source")
    found = item_part(item, "statement", plan, root) or item_part({**item, "statement": _quote_of(source) if isinstance(source, dict) else ""}, "statement", plan, root)
    if not found:
        raise ValueError(f"item {item.get('id')}, `statement`: the item says nothing. Type the statement, or quote words of the source in `source.part`")
    return found


def item_text(name, plan, root=None):
    """What the item with the id `name` says: its statement, and behind it its reason and its fallback or its answer.

    `plan` is the merged spec behind `derive`, so a task cites an item of its session with the full id. Nothing is cut, so an
    exception inside the statement stays. The text names no task, so each file shows the same one. An unknown id raises a ValueError.
    """
    rows = plan.get("items")
    item = next((row for row in rows if isinstance(row, dict) and row.get("id") == name), None) if name and isinstance(rows, list) else None
    if item is None:
        raise ValueError(f"`items`: no item has the id {name!r}. Give the id of an item of the plan, or add the item to `items`")
    answer = item_part(item, "answer", plan, root)
    more = [f"{label}: {text}" for label, text in (
        ("Reason", item_part(item, "reason", plan, root)), ("Answer", answer),
        ("Until it is settled", "" if answer else item_part(item, "default", plan, root))) if text]
    texts = [item_statement(item, plan, root), *more]
    return " ".join(text if re.search(r"[.!?][\"'`)\]\u201d]*$", text) else f"{text}." for text in texts) if more else texts[0]
