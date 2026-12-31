"""The checks of `plan_checks.py` on the state of the files of a built plan. Each finding is an error, because each test is exact.

* dead-link: a link whose file or folder does not exist in this spelling, or whose anchor equals no heading there. A link in quotes or beside the words
  `not written yet`, a link to an output of the plan, a target that only the run fills and a target that the template types pass.
* leftover: a fill marker, a `NEEDS-COMMAND` marker, a comment or a place of the template, a heading without content, or the comment of a check
  without its command. A heading that `omit_sections` names passes.
* table-shape: a row or a separator with another number of cells than its header. A pipe in code marks breaks a cell, and an escaped one breaks none.
* plugin-path: a path into a versioned plugin folder.
* fence-shape: a fence that opens inside another fence, and whose run of marks is long enough to close that one.

`table-shape` and `fence-shape` also read the design files, and each block of a markdown file that a change or a step with the use `copy` copies.

Functions:

* `built_files(plan)`: [`Built`] for each file that the build wrote for version 2. A Recovery file and a Signoff count only at the build, and only while
  no work of theirs has begun, because a run writes into them.
* `broken_rows(lines, code)`: [(index, cells, cells of the header)]. `code` holds the indexes to leave out.
* `anchors(text)`: the anchors of a markdown text, folded to lower case.

What they cannot see: a link that leads out of a plan in memory, an anchor in a file that is no markdown, a link whose name opens on another line, a
fence that another one closes too early when both have no info string, a table without a pipe at the start of its rows, and a place of the template inside
a callout or a fence, and a place of one word in an authored sentence.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import functools
import os
import posixpath
import re
from collections import namedtuple
from pathlib import Path
from urllib.parse import unquote

from lint_verification_gates import SEVERITY_ERROR
from plan_texts import (
    BLANK,
    SAMPLE_FOLDER,
    _bare,
    _uncommented,
    code_of,
    fences,
    folded,
    kinds_of,
    sample,
    unmarked,
    unquoted,
)

MOMENTS = ("build", "review", "dispatch")
# A built file. `task` is the typed task of a task file, `kind` the kind of its template or `signoff`, and `lines` its lines.
Built = namedtuple("Built", "name shown session doc kind task lines")

NOT_WRITTEN_RE = re.compile(r"\bnot written yet\b", re.IGNORECASE)
HEADING_RE = re.compile(r" {0,3}(#{1,6})(?:[ \t]+([^\r\n]*?))?(?:[ \t]+#+)?[ \t]*")
SEPARATOR_RE = re.compile(r"\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?")
HTML_ANCHOR_RE = re.compile(r"<[A-Za-z][^<>]*?\b(?:id|name)\s*=\s*[\"']([^\"']+)[\"']", re.IGNORECASE)
LINE_ANCHOR_RE = re.compile(r"L\d+(?:C\d+)?(?:-L?\d+(?:C\d+)?)?")
FILL_RE = re.compile(r"<!--\s*FILL:\s*\{[^\r\n]*?\}\s*-->")
NEEDS_RE = re.compile(r"<!--\s*NEEDS-COMMAND\b")
MARK_RE = re.compile(r"<!--\s*(?:REQUIRED\b|OPTIONAL\b|CONDITIONAL\b|OMITTED:|/?from:)")
OPEN_RE = re.compile(r"<!--\s*(?:OMITTED:|FILL:|NEEDS-COMMAND)")  # a note, or a marker with a finding of its own
CHECK_COMMENT_RE = re.compile(r"#\s[^\r\n]*?\s\u00b7\s(?:runner|orchestrator)\s\u00b7\s[^\r\n]*")
# `.../plugins/cache/<marketplace>/<plugin>/1.2.3/` and `.../planwise/1.2.3/`, in both spellings of a slash.
PLUGIN_PATH_RE = re.compile(r"(?:plugins[\\/]+cache[\\/]+[^\\/\s\"'`]+[\\/]+[^\\/\s\"'`]+|(?<![\w-])planwise)[\\/]+v?\d+(?:\.\d+){1,3}(?:[-+][\w.]+)?(?=[\\/\"'`\s)]|$)", re.IGNORECASE)
MARKDOWN = {".md", ".markdown"}


# ---- the files

def built_files(plan):
    return plan._once("built files", lambda: list(_files(plan)))


def _files(plan):
    from plan_build import doc_id
    from plan_fields import version_of
    from plan_texts import _TASK_NUMBER_RE
    from scaffold_plan import _rows, file_kind
    folders = {own.folder: own for own in plan.sessions}
    sprints = {posixpath.dirname(folder) for folder in folders} if plan.sessions and version_of(plan.sessions[0].whole["plan"]) == 2 else set()
    begun = {plan.session_of(up) for _where, up, _task in plan.tasks if not up.get("pending", True)}
    for name in plan.tree.names:
        folder, base = posixpath.split(name)
        own = folders.get(folder)
        kind = file_kind(name) or ("signoff" if base.endswith("-Sprint-Signoff.md") else None)
        in_session = own and kind in ("task", "orchestration", "recovery")
        if not (in_session or (sprints and kind == "master" and not folder) or (kind in ("sprint", "signoff") and folder in sprints)):
            continue
        if kind in ("recovery", "signoff") and plan.at != "build":
            continue
        text = plan.tree.text(name)
        if (kind == "recovery" and own.id in begun) or (kind == "signoff" and not re.search(r"^\*\*Status:\*\* NOT STARTED", text, re.MULTILINE)):
            continue
        number = _TASK_NUMBER_RE.search(base) if kind == "task" else None
        task = next((row for row in _rows(own.data, "tasks") if row.get("number") == int(number[1])), None) if number else None
        yield Built(name, plan.tree.shown(name), own.id if own else "", doc_id(base.replace("-META-", "-", 1)) or "", kind, task, text.split("\n"))


def _at(plan, built, k, message):
    """The finding about line `k` of a built file, which names the heading above it."""
    from render_blocks import block_name
    code = _code(plan, built.name, built.lines)
    heading = next((built.lines[j] for j in range(k, -1, -1) if built.lines[j].startswith("#") and j not in code and HEADING_RE.fullmatch(built.lines[j])), "")
    return plan.finding(message, command=built.lines[k].strip(), file=built.shown, line=k + 1, session=built.session,
                        field=" ".join(filter(None, (built.doc, block_name(heading) if heading else ""))))


# ---- fences and tables

def _code(plan, name, lines):
    return plan._once(("code of", name), lambda: code_of(lines))


def _plain_lines(plan, built, code):
    """The lines of a built file without their comments. A line of a fence stays."""
    return plan._once(("plain", built.name), lambda: _uncommented(built.lines, ["code" if k in code else "text" for k in range(len(built.lines))]))


def broken_rows(lines, code=frozenset()):
    from markdown_parser import count_cells
    found, header, last = [], None, None
    for k, line in enumerate(lines):
        rest = _bare(line)[0].strip() if k not in code else ""
        if not rest.startswith("|"):
            header = last = None
        elif header is not None:
            if count_cells(rest) != header:
                found.append((k, count_cells(rest), header))
        elif last is not None and SEPARATOR_RE.fullmatch(rest):
            header = last
            if count_cells(rest) != header:
                found.append((k, count_cells(rest), header))
        else:
            last = count_cells(rest)
    return found


def _sources(plan):
    """(path for a finding, lines, first index, last index + 1, field, session) of each design file and each copied block, each span once."""
    lost = plan._once("lost sources", dict)
    found = plan._once("sources", lambda: list(_read_sources(plan, lost)))
    for path, why in lost.items():
        plan.incomplete(f"{path} cannot be read: {why}")
    return found


def _read_sources(plan, lost):
    from plan_checks import short
    from plan_fields import _plain
    from plan_part_rules import _lines, part_span
    from plan_value_checks import file_bytes
    from scaffold_plan import _file_key, _is_text, _located
    seen = set()

    def lines_of(name):
        data, why = file_bytes(plan.root / os.path.expanduser(name)) if posixpath.splitext(name)[1].lower() in MARKDOWN else (None, "")
        try:
            lines = None if data is None else _lines(data.decode("utf-8-sig"))
        except UnicodeDecodeError as exc:
            lines, why = None, type(exc).__name__
        if why:
            lost[name] = why
        return lines

    design = plan.spec.get("design") if isinstance(plan.spec, dict) else None
    for entry in design if isinstance(design, list) else [design]:
        path = re.split(r"\s+#|#", entry.strip().strip("`"), maxsplit=1)[0].strip().replace("\\", "/") if _is_text(entry) else ""
        lines = lines_of(path) if path and not path.lower().startswith("none because") else None
        if lines is not None and path not in seen:
            seen.add(path)
            yield posixpath.normpath(path), lines, 0, len(lines), "plan.design", ""
    whole = set(seen)
    for where, up, task in plan.tasks:
        at, session = short(where), plan.session_of(up)
        copied = [(f"{spot}.old", *_place_of(plan, _plain(change["old"], up).strip(), up)) for spot, change in _located(task, "changes", at) if change.get("kind") == "copy" and _is_text(change.get("old"))]
        for step_at, step in _located(task, "steps", at):
            copied += [(f"{spot}.path", _plain(read["path"], up).strip(), _plain(read.get("part") or "", up).strip()) for spot, read in _located(step, "reads", step_at)
                       if read.get("use") == "copy" and _is_text(read.get("path")) and isinstance(read.get("part") or "", str)]
        for field, path, part in copied:
            key = _file_key(path, up) if path else ""
            lines = lines_of(key) if key and key not in whole else None
            if lines is None:
                continue
            span = part_span(plan.root / os.path.expanduser(key), part) if part else (1, len(lines))
            if span and (key, *span) not in seen:
                seen.add((key, *span))
                yield key, lines, span[0] - 1, span[1], field, session


def _place_of(plan, text, up):
    """(path, part) of a place such as `docs/notes.md ## Keys`. A path can hold a blank, so the longest file that exists counts."""
    from scaffold_plan import _file_key
    text = text.replace("`", "")
    ends = [len(text), *(space.start() for space in reversed(list(re.finditer(r"\s+", text))))]
    end = next((end for end in ends if (plan.root / _file_key(text[:end], up)).is_file()), 0)
    return text[:end], text[end:].strip()


def _in_sources(plan, find, message):
    for path, lines, first, end, field, session in _sources(plan):
        for k, *more in find(path, lines):
            if first <= k < end:
                yield plan.finding(message(lines, k, *more), command=lines[k].strip(), file=path, line=k + 1, field=field, session=session)


def _table_shape(plan):
    def message(_lines, _k, cells, header):
        return f"the row has {cells} cells, and its header has {header}. Write one cell for each column, and write a pipe inside a cell as `\\|`, also between code marks"

    for built in built_files(plan):
        for k, cells, header in broken_rows(built.lines, _code(plan, built.name, built.lines)):
            yield _at(plan, built, k, message(built.lines, k, cells, header))
    yield from _in_sources(plan, lambda path, lines: broken_rows(lines, _code(plan, path, lines)), message)


def _fence_shape(plan):
    def message(lines, k, outer):
        return (f"this fence opens inside the fence of line {outer + 1}, so the next bare fence closes the outer one too early. "
                f"Give the outer fence more marks than the inner one, or close it in front of this line. The outer one reads {lines[outer].strip()}")

    for built in built_files(plan):
        for k, outer in fences(built.lines)[0]:
            yield _at(plan, built, k, message(built.lines, k, outer))
    yield from _in_sources(plan, lambda _path, lines: fences(lines)[0], message)


# ---- dead-link

def _slug(words):
    """The anchor that GitHub gives a heading."""
    from render_rows import LINK_RE
    plain = re.sub(r"!?\[([^\]]*)", r"\1", LINK_RE.sub("](", words)) if "](" in words else words
    return re.sub(r"[^\w\- ]", "", re.sub(r"<[^<>]*>", "", plain).lower()).replace(" ", "-")


def anchors(text):
    lines, found, counts = text.replace("\r\n", "\n").split("\n"), set(), {}
    code = code_of(lines)
    for k, line in enumerate(lines):
        if k in code:
            continue
        found.update(name.casefold() for name in HTML_ANCHOR_RE.findall(line))
        rest = _bare(line)[0]
        heading = HEADING_RE.fullmatch(rest)
        words = heading[2] or "" if heading else rest if k + 1 < len(lines) and rest.strip() and re.fullmatch(r"(?:=+|-+)[ \t]*", _bare(lines[k + 1])[0]) else None
        if words is None:
            continue
        words = re.sub(r"<!--.*?-->", "", words)
        slug = _slug(words.strip())
        number = counts[slug] = counts.get(slug, -1) + 1
        name = f"{slug}-{number}" if number else slug
        # A comment behind the words leaves a blank there, which some readers keep.
        found |= {name, _slug(words.rstrip() + " ") if words != words.rstrip() else name, re.sub(r"(?<!\w)_+|_+(?!\w)", "", name)}
    return found


class _Files:
    """Which names exist, in their exact case. The plan can run on another system, which tells `Rows.md` and `rows.md` apart."""

    def __init__(self, plan):
        self.plan, self.held, self.titles = plan, {}, {}
        self.folders = {posixpath.dirname(name) for name in plan.tree.names}
        self.folders |= {"/".join(folder.split("/")[:k]) for folder in self.folders for k in range(folder.count("/") + 1)}

    def names(self, folder):
        if folder not in self.held:
            try:
                self.held[folder] = set(os.listdir(folder))
            except OSError:
                self.held[folder] = set()
        return self.held[folder]

    def on_disk(self, path):
        """The path when each part below the project root or the plan folder has this spelling."""
        base = next((base for base in (self.plan.root, self.plan.tree.folder) if base and path.is_relative_to(base)), None)
        if base is None:
            return path.exists()
        for part in path.relative_to(base).parts:
            if part not in self.names(base):
                return False
            base /= part
        return True

    def anchors(self, key, read):
        if key not in self.titles:
            try:
                self.titles[key] = anchors(read())
            except (OSError, ValueError):
                self.titles[key] = None
        return self.titles[key]


def _outputs_of(plan):
    """Each output of the plan as a path from the project root."""
    from render_rows import is_outputs_path
    from scaffold_plan import _file_key, _is_text, _rows, _split_paths
    folders = {own.id: own.folder for own in plan.sessions}

    def key(path, up):
        if not is_outputs_path(posixpath.normpath(path.replace("\\", "/"))):
            return _file_key(path, up)
        return posixpath.normpath(plan.tree.shown(f"{folders[plan.session_of(up)]}/{path}".replace("\\", "/")))  # the checked folder can have another name than the plan

    return {key(path, up).rstrip("/") for _where, up, task in plan.tasks for out in _rows(task, "outputs") if _is_text(out.get("path"))
            for path in (out["path"], *(_split_paths(out) if isinstance(out.get("split"), list) else ()))}


def _broken(plan, files, built, target):
    """What is wrong with the target of a link, or None."""
    path, _mark, part = target.partition("#")
    path, part = path.partition("?")[0].replace("\\", "/"), unquote(part)
    tree, read = plan.tree, None
    if not path:
        key, read = built.name, lambda: "\n".join(built.lines)
    elif tree.folder:
        above = plan.root if path.startswith("/") else tree.folder / posixpath.dirname(built.name)
        spelled = [Path(os.path.abspath(above / one.lstrip("/"))) for one in (path, unquote(path))]
        found = next((one for one in spelled if files.on_disk(one)), None)
        if found is None:
            shown = spelled[-1].relative_to(plan.root).as_posix() if spelled[-1].is_relative_to(plan.root) else ""
            planned = plan._once("planned outputs", lambda: _outputs_of(plan)) if shown else ()  # no output of the plan stands outside the project
            return None if shown in planned or any(one.startswith(f"{shown}/") for one in planned) else f"leads to no file and no folder of this spelling{_moved(plan, shown)}"
        if found.is_dir() or found.suffix.lower() not in MARKDOWN:
            return None
        key, read = found, lambda: found.read_text(encoding="utf-8-sig")
    else:
        names = [posixpath.normpath(posixpath.join(posixpath.dirname(built.name), one)) for one in (path, unquote(path))]
        if path.startswith("/") or re.match(r"[A-Za-z]:", path) or any(name.startswith("..") for name in names):
            return None  # it leads out of a plan in memory, which has no place on the disk
        if any(name in files.folders or name == "." for name in names):
            return None
        key = next((name for name in names if name in tree.names), None)
        if key is None:
            return None if "Outputs" in names[-1].split("/") else "leads to no file and no folder of this spelling"
        if posixpath.splitext(key)[1].lower() not in MARKDOWN:
            return None
        read = functools.partial(tree.text, key)
    if not part or LINE_ANCHOR_RE.fullmatch(part):
        return None
    held = files.anchors(key, read)
    return None if held is None or part.casefold() in held else f"names the anchor #{part}, and no heading of that file gives it"


def _moved(plan, shown):
    """Where a backlog item stands now, because an item moves into the archive when somebody closes it."""
    number = re.match(r"([A-Z]+-\d+)", posixpath.basename(shown))
    if not number or not plan.config:
        return ""
    try:
        from parse_backlog import find_item_file
        found = find_item_file(number[1], plan.config)
    except (Exception, SystemExit):  # noqa: BLE001 - a backlog that nobody can read says nothing about the link
        return ""
    path = Path(found).resolve() if found else None
    return f", and {number[1]} stands in {path.relative_to(plan.root.resolve()).as_posix()}" if path and path.is_relative_to(plan.root.resolve()) else ""


def _dead_link(plan):
    from render_links import _is_address
    from render_rows import links_in
    files = _Files(plan)
    for built in built_files(plan):
        code = _code(plan, built.name, built.lines)
        for k, line in enumerate(_plain_lines(plan, built, code)):
            if k in code or "](" not in line:
                continue
            links, quoted = links_in(line), unquoted(line)
            if not links:
                continue
            for link, behind in zip(links, [*(other.start() for other in links[1:]), len(line)], strict=True):
                target = link[2].removeprefix("<").removesuffix(">")
                # A link inside quotes is a text for another file.
                if not target or quoted[link.start()] == BLANK or "{" in target or target in _of_template(built.kind)[2] or _is_address(target) or target.startswith("//") or NOT_WRITTEN_RE.search(line[link.end():behind].partition("|")[0]):
                    continue
                if wrong := _broken(plan, files, built, target):
                    yield _at(plan, built, k, f"the link to {target} {wrong}. Correct the path or the anchor where the text is typed, or build the plan again when a folder has "
                              "a new name. Write `(not written yet)` behind a link to a file that the run makes")


# ---- leftover

@functools.cache
def _of_template(kind):
    """(the names of the places outside callouts and fences, each comment that is no mark, each target of a link that the template types) of a template.

    The build keeps such a target, and no author can change it."""
    from render_blocks import _kinds
    from render_rows import brace_spans, links_in, norm
    from scaffold_plan import DEFAULT_TEMPLATES, HEADING_TEMPLATE_FILES, extract_body
    if kind == "signoff":
        return frozenset(), (), frozenset()
    names, comments, targets = set(), [], set()
    for one in (kind, "scaffolding-master") if kind == "master" else (kind,):
        lines = extract_body(Path(DEFAULT_TEMPLATES) / HEADING_TEMPLATE_FILES[one]).split("\n")
        texts = [line if found == "text" else "" for line, found in zip(lines, _kinds(lines), strict=True)]
        names |= {norm(inner) for line in texts for _start, _end, inner in brace_spans(line)}
        targets |= {link[2] for line in texts for link in links_in(line) if "{" not in link[2]}
        comments += [folded(comment) for comment in re.findall(r"<!--.*?-->", "\n".join(unmarked(line) for line in texts), re.DOTALL) if not MARK_RE.match(comment)]
    return names, comments, targets


def _left_places(line, kind):
    """The places of the template that a line still holds. A name of one word counts only when the whole line is one of the template, because a sentence can speak about `{name}`."""
    from plan_texts import _normal, _template
    from render_rows import RUNTIME_NAME_RE, brace_spans, norm
    if "{" not in line:
        return []
    names = _of_template(kind)[0]
    found = [inner for _start, _end, inner in brace_spans(unquoted(re.sub(r"<!--.*?-->", "", line))) if norm(inner) in names and re.search(r"\w\W+\w", inner)]
    if not found:
        plain = _normal(line)
        found = [name for front, pattern, places in _template(kind)[1] if plain.startswith(front) and (held := pattern.fullmatch(plain))
                 for k, name in enumerate(places, 1) if held[k] == f"{{{name}}}"]
    return [name for name in dict.fromkeys(found) if not RUNTIME_NAME_RE.fullmatch(norm(name)) and not re.fullmatch(r"\d+(?:, \d+)*", name)]


def _empty_headings(plan, built, code):
    """The index of each heading with nothing below it. A deeper heading is content, and so is the note of an omitted block."""
    from render_blocks import block_name
    from scaffold_plan import _is_text, _rows
    omitted = {block_name(row["name"]).casefold() for row in _rows(built.task or {}, "omit_sections") if _is_text(row.get("name"))}
    held = None  # (index, level) of the last heading
    for k, line in enumerate([*_plain_lines(plan, built, code), None]):
        heading = HEADING_RE.fullmatch(line) if line is not None and k not in code else None
        if held and (line is None or heading) and (line is None or len(heading[1]) <= held[1]) and block_name(built.lines[held[0]]).casefold() not in omitted:
            yield held[0]
        if heading:
            held = (k, len(heading[1])) if len(heading[1]) > 1 else None  # the title of a file can stand alone
        elif line is not None and ((line.strip() and not re.fullmatch(r"[ \t]*(?:-{3,}|\*{3,}|_{3,})[ \t]*", line)) or OPEN_RE.search(built.lines[k])):
            held = None


def _loose_comments(built, code):
    """The index of each comment of a check that stands in a fence below no command."""
    for k in sorted(code):
        rest = _bare(built.lines[k])[0].strip()
        if CHECK_COMMENT_RE.fullmatch(rest):
            above = _bare(built.lines[k - 1])[0].strip() if k else ""
            if not above or above.startswith(("```", "~~~", "#")):
                yield k


def _leftover(plan):
    for built in built_files(plan):
        code = _code(plan, built.name, built.lines)
        marked = [unmarked(line) if k not in code and "<!--" in line else line for k, line in enumerate(built.lines)]
        for k, line in enumerate(marked):
            if FILL_RE.search(line):
                yield _at(plan, built, k, "the line still holds a fill marker. Write its text in the bodies file, and build the plan again")
            elif NEEDS_RE.search(line):
                yield _at(plan, built, k, "the marker NEEDS-COMMAND stands where a command belongs. Type the check in `criteria` of the task")
        if built.kind in ("recovery", "signoff"):
            continue  # the run fills the places of these files
        comments = _of_template(built.kind)[1]
        for k, kind in enumerate(kinds_of(built.lines)):
            if kind != "text":
                continue
            if "<!--" in marked[k] and (comment := next((front for front in comments if front in folded(marked[k])), None)):
                yield _at(plan, built, k, f"the comment of the template `{comment}` stands in the built file. Build the plan again, or delete the comment")
            if places := _left_places(built.lines[k], built.kind):
                yield _at(plan, built, k, f"the line still holds {', '.join(f'{{{name}}}' for name in places)} of the template. Write the value in its place")
        for k in _empty_headings(plan, built, code):
            yield _at(plan, built, k, "nothing stands below this heading. Write its content, delete a heading that you added, or name the block in `omit_sections` with a reason")
        for k in _loose_comments(built, code):
            yield _at(plan, built, k, "the comment describes a check, and no command stands above it. Type the command in the check, or delete the comment")


# ---- plugin-path

def _plugin_path(plan):
    for built in built_files(plan):
        for k, line in enumerate(built.lines):
            for found in PLUGIN_PATH_RE.finditer(line):
                if "://" in re.split(r"[\s\"'`(<]", line[:found.start()])[-1]:
                    continue  # an address
                yield _at(plan, built, k, f"{found[0]} is a versioned plugin folder, and an upgrade makes it wrong. Write `{{plugin_root}}` in place of the path up to the version, such as "
                          "`{plugin_root}/scripts/<name>.py`")
                break


# ---- the list

_NAME = "ABC-S01-01-01-Sonnet-One.md"


def _task(text):
    return sample({}, docs={_NAME: f"# Task\n\n## Notes for Agent\n\n{text}\n"})


def _linked(folder):
    return sample({}, docs={_NAME: f"# Task\n\n## Notes for Agent\n\nRead [the session](../{folder}/ABC-S01-01-Orchestration.md).\n", "ABC-S01-01-Orchestration.md": "# One\n"})


CHECKS = tuple({"id": name, "versions": (2,), "moments": MOMENTS, "severity": SEVERITY_ERROR, "run": run, "bad": bad, "good": good} for name, run, bad, good in (
    ("dead-link", _dead_link, _linked("Session-None"), _linked(posixpath.basename(SAMPLE_FOLDER))),
    ("leftover", _leftover, _task("<!-- FILL: {notes} -->"), _task("Read `{plugin_root}/scripts/a.py`.")),
    ("table-shape", _table_shape, _task("| Id | Text |\n|---|---|\n| 1 | `a | b` |"), _task("| Id | Text |\n|---|---|\n| 1 | `a \\| b` |")),
    ("plugin-path", _plugin_path, _task("Run `python ~/.claude/plugins/cache/shop/planwise/1.2.3/scripts/a.py`."), _task("Run `python {plugin_root}/scripts/a.py`.")),
    ("fence-shape", _fence_shape, _task("```\nAn example:\n```python\nx = 1\n```\n```"), _task("````\nAn example:\n```python\nx = 1\n```\n````")),
))
