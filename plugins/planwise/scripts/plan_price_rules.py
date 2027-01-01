#!/usr/bin/env python3
"""The addends of a task estimate, which `price` of `plan_fields.py` returns with their sum and with the number of assumed figures in them.

`ADDENDS` lists them in their order. Each one takes the task behind its walk and returns tokens:

* reads: what the runner takes into its context, each row once: the rows of `task_reads(up, finder)`, which the reading list of the task file
  shows too, and the task file. A list fact in a path gives one row for each member. A row that every step only searches, runs or copies costs nothing. A part costs its own lines
  in the file of today, by `part_span` of `plan_part_rules.py`, and the whole file when nobody finds it. A file has the size that the tasks before this one give it.
  A folder costs the number of its files times their mean size. Its number stands in the fact that `names_from`
  of the output names, or that the path cites. Without a number there the files on the disk count. An output that edits the files of such a
  folder has a row without a read of a step, because its runner opens each file.
* rules: each rule file below `.claude/rules/` whose `paths` match a file that the runner opens, an output or the task file, once. A row that
  only searches, runs or copies opens no file, and neither does a deleted output or one that a command writes. A rule without `paths` belongs
  to the start cost of a session.
* output: the growth of each output. A cut and a file that a command writes cost nothing.
* work: the calls of the task, by the figures of `WORK_COSTS`. `tries_of(step, number, up)` gives how often a runner repeats a failed step, here and in the
  task file.

Bytes become tokens by the ratio of the agent and of the file type. The task file has its size on the disk. Before the first build it has an
estimated size: the blocks of the template that the task gets, twice its fields, and the text of each rule that the build pastes.

What it cannot see: the texts that an author adds to a new task file, a file that a step names only in its text, one that a command names with a variable or a glob, one that a script opens,
the size of a picture, and the rules of a folder in another project.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import functools
import json
import posixpath
import re
from collections import namedtuple
from decimal import Decimal
from types import SimpleNamespace

from file_checks import has_ending
from plan_edges import paths_of
from plan_fields import CITATION_RE, _plain, _spread, is_caller_path, starts_of
from plan_sizes import _all_files, _disk_size, _growth, _read_size


def _tokens(size, path, agent):
    from read_limits import content_class_for_path, estimate_tokens
    return estimate_tokens(size, agent, content_class_for_path(path))


@functools.cache
def _template_blocks():
    """(the sections of the task template as the render cuts them, the conditions that they name)."""
    import scaffold_plan as sp
    from render_blocks import blocks, mark_of
    from scaffold_render import extract_body, split_sections, strip_plain_comments
    pre, sections = split_sections(extract_body(sp.DEFAULT_TEMPLATES / "task-file.md"))
    parts = [strip_plain_comments("\n".join(part), True).split("\n") for part in (pre, *sections)]
    marks = [mark_of(block.line) for part in parts for block in blocks(part)]
    return parts, {mark["when"] for mark in marks if mark and mark["when"]}


@functools.lru_cache(maxsize=256)
def _kept_bytes(holds, chosen, omitted):
    """The size of the blocks that a task gets, without the text between the comments of a pair, which the build replaces."""
    from render_blocks import _kept
    env = SimpleNamespace(tmpl="task", version=2, holds=holds)
    text = "\n".join(line for part in _template_blocks()[0] for line in _kept(part, env, "task-file.md", chosen, dict(omitted))[0])
    return len(re.sub(r"(<!-- from: (\S+) -->\n).*?(?=<!-- /from: \2 -->)", r"\1", text, flags=re.DOTALL).encode("utf-8"))


def pasted_items(spec, sprint, session, task, root, config):
    """The size of the items that the build pastes, as the plan types them. A text can cite the size of this very task, so nothing is resolved here."""
    from render_rules import item_sentences, task_items
    items = task_items(spec, sprint, session, task, root, config)
    return sum(len(f"- {item['id']} ({item.get('kind')}): {' '.join(item_sentences(item))}\n".encode()) for item in items)


def _pasted_bytes(spec, up, task):
    """The size of the rules that the build pastes, and of its lines for each other repository."""
    from render_rules import (
        REPOSITORY_LINES,
        _pasted,
        other_repositories,
        task_rules,
    )
    root = up["site"].root
    around = spec, up["sprint"], up["session"], task, root, up["config"]
    lines = [line for rule in task_rules(*around) for line in _pasted(rule, root, root / "task.md")]
    return pasted_items(*around) + sum(len(line.encode("utf-8")) + 1 for line in (*lines, *REPOSITORY_LINES * len(other_repositories(*around))))


def _new_file_bytes(spec, up, task):
    """The size that the build will give the file of a task, as an estimate."""
    import scaffold_plan as sp
    from plan_conditions import CONDITIONS, Scope
    from render_blocks import OMITTED, block_name
    pasted = _pasted_bytes(spec, up, task)
    scope = Scope(2, spec, up["sprint"], up["session"], task, [up["session"]], [(up, task)], up["site"].root, up["config"], ())
    # The search for rules is the slow condition, and its answer stands in `pasted`.
    holds = {name for name in _template_blocks()[1] if (pasted if name == "rules has any" else CONDITIONS[name](scope))}
    omitted = {block_name(row["name"]): f"{OMITTED}{row['name']}: {row.get('reason')} -->" for row in sp._rows(task, "omit_sections") if sp._is_text(row.get("name"))}
    # The build adds `typed_growth` to an output, and the task file does not print it.
    outputs = {"outputs": [{key: value for key, value in out.items() if key != "typed_growth"} for out in sp._rows(task, "outputs")]} if "outputs" in task else {}
    fields = json.dumps({**{key: value for key, value in task.items() if key != "because"}, **outputs}, ensure_ascii=False, default=str)
    # Most fields stand there twice: a check in front of the work and behind it, a file as a read and in its step.
    return _kept_bytes(frozenset(holds), tuple(sp._spec_strings(task.get("optional_sections"))), tuple(omitted.items())) + 2 * len(fields.encode("utf-8")) + pasted


def task_files(up, task):
    """The files of a task on the disk. Those of a Meta plan leave the word `-META` of the id out."""
    import scaffold_plan as sp
    folder, name = up["folder"], sp._numbered_id(up, task).replace("-META-", "-")
    return sorted(folder.glob(f"{name}-*.md")) if folder and folder.is_dir() else []


def _task_file_bytes(spec, up, task):
    found = task_files(up, task)
    return found[0].stat().st_size if found else _new_file_bytes(spec, up, task)


# ---- what a task reads

# One row of the reading list: the key of the file, the part in its first spelling, the (first, last) line of the part today or None,
# the (use, purpose) of each place that names it, and whether a place spells it as a folder.
Reading = namedtuple("Reading", "key part lines uses folder")
BINDING = "BINDING SOURCE \u2014 full read required"
# A limit of the plan and no file: `cap`, or `the cap of docs/list.md`.
CAP_SOURCE_RE = re.compile(r"(?:the\s+)?cap(?![\w/\\-]|\.\w)", re.IGNORECASE)
CAP_OF_RE = re.compile(r"(?<![\w./\\-])cap\s+of\s+\S+", re.IGNORECASE)
FLAG_RE = re.compile(r"(?:^|\s)--?\w|[|<>]")
# A text that can only be a part: a heading, or words in quotes.
PART_RE = re.compile(r"#.*|\"[^\"]*\"|'[^']*'|`[^`]*`", re.DOTALL)
WORD_START_RE = re.compile(r"[^\s;|&<>,=()]+")
# What stands between a part and the next file.
JOIN_RE = re.compile(r"(?:[\s,;+&(]|(?<=\s)(?:and|or|plus|with|of|in|from|against|the)(?=\s))*$")


def installed_file(path):
    """The file of the installed plugin that a path below `{plugin_root}` names, or None."""
    from plan_part_rules import PLUGIN, PLUGIN_PATH_RE
    form = PLUGIN_PATH_RE.fullmatch(path)
    return PLUGIN / form[1].replace("\\", "/") if form else None


def _there(path, up):
    """`there` for a file or a folder that stands when the task starts, on the disk or by the work of an earlier task, `open` when nobody can tell, or None."""
    import scaffold_plan as sp
    if path.startswith("{plugin_root}"):
        file = installed_file(path)
        return "there" if file and file.exists() else None
    if len(path) > 1000 or any(len(name.encode("utf-8")) > 255 for name in re.split(r"[/\\]", path)):
        return None  # no file has such a name, and the disk refuses the question
    word = sp._state(up["before"], sp._file_key(path, up), True)[0]
    return word if word in ("there", "open") else None


def _joined(folder, path):
    """A path of a command from the project root. One below `{plugin_root}` starts at no folder of the project."""
    import scaffold_plan as sp
    return path if path.startswith("{plugin_root}") or not folder else sp._in_folder(folder, path)


def _command_files(row, up):
    """Each file and folder that a typed command names whole and that exists when the task starts."""
    import scaffold_plan as sp
    from plan_named_files import (
        LOOSE_RE,
        _given,
        _holds_temp,
        _in_temp_folder,
        _is_plain_file,
        _path_operands,
    )
    from plan_output_rules import GLOB_RE, _folder, _parts
    parts, base, found = _parts(row["command"], up, row), _folder(row, up), {}
    given, away = _given(parts), _in_temp_folder(parts)
    for part in parts:
        folder = _joined(base, part.folder).rstrip("/") if base or part.folder != "/" else "/"
        for text, sure in _path_operands(part, given):
            if text.strip("./\\-") == "" or LOOSE_RE.search(text) or GLOB_RE.search(text) or sp._is_no_file("<", text) or re.match(r"/dev/|\w+://", text):
                continue
            if (id(part) in away or _holds_temp(folder, given)) and not (text.startswith(("/", "{plugin_root}")) or sp.ANCHORED_RE.match(text)):
                continue  # a file below a temp folder of the command
            path = _joined(folder, text)
            if (sure or _is_plain_file(text) or re.search(r"[/\\]", text)) and _there(path, up):
                found[path] = None
    return list(found)


def _path_at(text, up):
    """(path, the text behind it) for the longest path at the start of a text that is there when the task starts, or None. A path of which nobody can tell counts
    when no other one is there, and then it ends at its first ending such as `.md`."""
    ends = {}
    for path, rest in starts_of(text):
        path = re.sub(r"(?<=\w)[.,;:]+$", "", path.strip())
        if is_caller_path(path) and "*" not in path:
            ends[path] = rest  # of two cuts behind one path the earlier one keeps the marks of the part
    if word := re.match(r"[\"'`(]*([^\s\"'`;|&<>,=()]+)", text):
        path = re.sub(r"(?<=\w)[.,;:]+$", "", word[1])
        if is_caller_path(path) and "*" not in path:
            ends.setdefault(path, text[word.end():])
    states = {path: _there(path, up) for path in ends}
    maybe = [path for path in reversed(ends) if states[path]]
    path = next((path for path in ends if states[path] == "there"), None) or next((path for path in maybe if posixpath.splitext(path)[1]), None) or next(iter(maybe), None)
    return (path, ends[path]) if path else None


def _next_file(text, up):
    """Where the next file of a text starts, behind its first character, or None."""
    return next((m.start() for m in WORD_START_RE.finditer(text) if (m[0][0] in "\"'`" or is_caller_path(m[0].rstrip(".,;:"))) and _path_at(text[m.start():], up)), None)


def files_of(text, up, finder):
    """[(path, part, use)] of the files that a source names: files with their parts, a command, or words between which a path stands."""
    import scaffold_plan as sp
    from plan_change_rules import AT_RE, HEADING_FILES, WHOLE_RE
    from plan_resolve_rules import _is_command
    text = _plain(text, up).strip() if sp._is_text(text) else ""
    if len(text) > 2 and text[0] == text[-1] and text[0] in "`\"'" and text[0] not in text[1:-1]:
        text = text[1:-1].strip()
    if not text or CAP_SOURCE_RE.match(text):
        return []

    def suits(name, rest):
        return posixpath.splitext(name)[1].lower() not in HEADING_FILES and FLAG_RE.search(rest)

    if found := _path_at(text, up):
        path, rest = found
        part = AT_RE.sub("", f" {rest}").strip()
        if not part or WHOLE_RE.fullmatch(part):
            return [(path, "", None)]
        runs, only_part = suits(path, rest), PART_RE.fullmatch(part)
        state = None if runs and rest.startswith("-") else _look(path, part, up, finder)[0]
        if state in ("one", "several"):
            return [(path, part, None)]
        if runs and not only_part:
            return [(name, "", "run") for name in _command_files({"command": text}, up)]
        if (at := _next_file(rest, up)) is not None:
            own = JOIN_RE.sub("", rest[:at])
            first = files_of(f'"{path}" {own}', up, finder)
            return first + [row for row in files_of(rest[at:], up, finder) if sp._file_key(row[0], up) != sp._file_key(path, up) or (row[1] and own)]
        return [(path, part if state == "open" else "", None)]
    head = text.split()[0].strip("`\"'")
    if suits(head, text) if sp._is_path_word(head) else _is_command(text, up):
        return [(name, "", "run") for name in _command_files({"command": text}, up)]
    text = CAP_OF_RE.sub("", text)
    at = _next_file(text, up)
    return [] if at is None else files_of(text[at:], up, finder)


def _look(path, part, up, finder):
    """(state, what tells this place from each other one, its (first, last) line or None) of a part of a file, by `look` of `PartFinder`.
    The promise of an earlier task tells a part that no file of today holds."""
    import scaffold_plan as sp
    from plan_part_rules import find_part, part_span
    file, promises = installed_file(sp._file_key(path, up)), []
    if file:
        places = find_part(file, part) if file.is_file() else []
        state = "one" if places else "none"
    else:
        look = finder.look(path, part, up)
        file, places, state = look.file, look.places, look.state
        promises = [(task, spot) for task, texts, _old in look.writers for spot in find_part(texts, part)]
    if places:
        lines = tuple(part_span(file, part) or places[0])
        return state, lines, lines
    return state, promises[0] if promises else part, None


def _uses(up, finder, told):
    """(path, part, use, purpose) for each use of a file, in the order of the task. `told` writes the words of the author."""
    import scaffold_plan as sp
    from plan_output_rules import _check_ids
    task = up["task"]

    def sourced(text, purpose):
        return [(*file, purpose) for file in files_of(text, up, finder)]

    def commands(row, purpose):
        return [(path, "", "run", purpose) for path in _command_files(row, up)] if sp._is_text(row.get("command")) else []

    for n, step in enumerate(sp._rows(task, "steps"), 1):
        for read in sp._rows(step, "reads"):
            if sp._is_text(read.get("path")):
                said = told(str(read.get("for") or f"step {n}"))
                for path in paths_of(read["path"], up):
                    yield path, _plain(str(read.get("part") or ""), up), read.get("use") or None, said
        for run in sp._rows(step, "runs"):
            yield from commands(run, f"step {n}")
            yield from sourced(run.get("expect_from"), f"step {n}: the expected value")
    for criterion in sp._rows(task, "criteria"):
        yield from sourced(criterion.get("items_from"), f"{sp._criterion_id(criterion, task)}: the full list")
        for name, check in zip(_check_ids(criterion, task), sp._rows(criterion, "checks")):
            name = f"check {name}"
            for text in sp._spec_strings(check.get("reads")):
                for path in paths_of(text, up) if text.strip() not in ("", "none") else ():
                    yield path, "", None if sp._is_text(check.get("method")) else "run", name
            named = commands(check, name)
            yield from named
            yield from sourced(check.get("expect_from"), f"{name}: the expected value")
            for text in sp._spec_strings(check.get("literal_from")):
                path = _plain(text, up).strip().partition("today:")[2].strip().strip("`")
                if text.strip().startswith("today:") and path and _there(path, up) and not any(sp._same_file(path, row[0], up) for row in named):
                    yield path, "", "search", f"{name}: a searched text"
    for n, claim in enumerate(sp._rows(task, "claims"), 1):
        name = f"claim {claim['id'] if sp._is_text(claim.get('id')) else f'K{n}'}"
        yield from commands(claim, name)
        source = claim["source"] if isinstance(claim.get("source"), dict) else {}
        for path in paths_of(source["path"], up) if sp._is_text(source.get("path")) else ():
            yield path, _plain(str(source.get("part") or ""), up), None, f"{name}: its source"
    for n, change in enumerate(sp._rows(task, "changes"), 1):
        yield from sourced(change.get("keeps_from"), f"change {n}: what must stay")
    for verdict in sp._rows(task, "verdicts"):
        yield from sourced(verdict.get("recompute"), f"verdict {verdict.get('name')}: its rule")


def _opened_outputs(up, keys):
    """(path, purpose) of each output that the runner opens without a read of a step. `keys` holds the files that the task names elsewhere. An output in another
    repository is read in full when the task creates or edits it, or names it. A folder with `names_from` holds the files that the task edits."""
    import scaffold_plan as sp
    for out in sp._rows(up["task"], "outputs"):
        if sp._is_text(out.get("path")):
            path = _plain(out["path"], up)
            named = sp._file_key(path, up) in keys
            if sp._outside(path, up) and (named or out.get("action") in ("create", "edit")):
                yield path, BINDING
            elif sp._is_text(out.get("names_from")) and out.get("action") == "edit" and not named:
                yield path, "the files that the task edits"


def task_reads(up, finder, told=str):
    """A `Reading` for each file or part that a task uses, without its own task file. Two spellings of one part share a row."""
    import scaffold_plan as sp
    rows, folders = {}, set()

    def add(path, part, use, purpose):
        key, part = sp._file_key(path, up), " ".join(part.split())
        _state, place, lines = _look(path, part, up, finder) if part else (None, "", None)
        rows.setdefault((key, place), (part, lines, []))[2].append((use, purpose))
        if path.endswith(("/", "\\")):
            folders.add(key)

    for row in _uses(up, finder, told):
        add(*row)
    for path, purpose in list(_opened_outputs(up, {key for key, _place in rows})):
        add(path, "", None, purpose)
    return [Reading(key, part, lines, uses, key in folders) for (key, _place), (part, lines, uses) in rows.items()]


def words_of(reading):
    """The words such as `run` of a row that nobody reads, or no word for one that the runner takes into its context."""
    uses = [use for use, _purpose in reading.uses]
    return [] if None in uses else list(dict.fromkeys(map(str, uses)))


def _finder(spec, root, tasks):
    from plan_part_rules import PartFinder
    return PartFinder(spec, root, tasks)


# ---- the sizes

def _number_of(fact):
    """The number of files that a fact lists, or None."""
    from scaffold_plan import is_int
    value = (fact or {}).get("value")
    form = re.search(r"(?<![\w.-])\d+(?![\w.-])", value) if isinstance(value, str) else None
    return len(value) if isinstance(value, list) else value if is_int(value) else int(form[0]) if form else None


def _size_now(name, up, root):
    """The bytes of a file. The kept sizes of a walk count before the disk, because a write-back holds there the texts that it is about to write."""
    kept = up["measured"].get("sizes")
    if not kept:
        return (root / name).stat().st_size
    if name not in kept.found:
        kept.found[name] = [_disk_size(root / name)]
    return kept.found[name][0][0]


def _picked(folder, endings, fact, up, root, config, agent):
    """(bytes, tokens) of the files that a query picks from a folder."""
    import scaffold_plan as sp
    key = sp._file_key(folder, up)
    names = [name for name in _all_files(up, root, config) if (key == "." or sp._below(name, key)) and sp.path_kind(name) != "media" and (root / name).is_file()
             and (not endings or has_ending(name, endings))]
    number, sizes = _number_of(fact), [_size_now(name, up, root) for name in names]
    whole = sum(sizes), sum(_tokens(size, name, agent) for size, name in zip(sizes, names, strict=True))
    return whole if number is None or not names else tuple(round(number * part / len(names)) for part in whole)


def row_size(key, part, up, tasks, root, config, agent):
    """(bytes, lines, tokens) of a file, a part or a folder when the task starts. Lines are 0 for a folder."""
    import scaffold_plan as sp
    from plan_part_rules import part_span
    task = up["task"]
    cited = [sp._cited(f"fact:{name}", up, task) for kind, name in CITATION_RE.findall(key) if kind == "fact"]
    if cited:  # the names are known when the task runs
        size, tokens = _picked(posixpath.dirname(key.partition("{")[0]) or ".", (), cited[0], up, root, config, agent)
        return size, 0, tokens
    out = next((out for out in sp._rows(task, "outputs") if sp._is_text(out.get("path")) and sp._is_text(out.get("names_from"))
                and sp._file_key(_plain(out["path"], up), up) == key), None)
    if out or (root / key).is_dir():
        fact = sp._cited(f"fact:{out['names_from'].strip()}", up, task) if out else None
        size, tokens = _picked(key, list(sp._spec_strings((out or {}).get("endings"))), fact, up, root, config, agent)
        return size, 0, tokens
    if installed := installed_file(key):
        span = part_span(installed, part) if part and installed.is_file() else None
        rows = installed.read_bytes().splitlines(keepends=True)[span[0] - 1:span[1]] if span else None
        size, lines = (sum(map(len, rows)), len(rows)) if span else _disk_size(installed)
    else:
        size, lines = _read_size({"path": key, "part": part}, up, task, tasks, root, config)[:2]
    return round(size), round(lines), 0 if sp.path_kind(key) == "media" else _tokens(size, key, agent)


def _given_reads(task):
    """Each read of a step, and each file that a check with a `method` opens."""
    import scaffold_plan as sp
    given = [read for step in sp._rows(task, "steps") for read in sp._rows(step, "reads") if sp._is_text(read.get("path"))]
    return given + [{"path": path} for criterion in sp._rows(task, "criteria") for check in sp._rows(criterion, "checks") if sp._is_text(check.get("method"))
                    for path in sp._spec_strings(check.get("reads")) if path.strip() not in ("", "none")]


def _reads(spec, up, _task, tasks, root, config, agent):
    return sum(row_size(row.key, row.part, up, tasks, root, config, agent)[2] for row in task_reads(up, _finder(spec, root, tasks)) if not words_of(row))


def _task_file(spec, up, task, _tasks, _root, _config, agent):
    return _tokens(_task_file_bytes(spec, up, task), "task.md", agent)


def _output(_spec, up, task, tasks, root, config, agent):
    import scaffold_plan as sp
    total = 0
    for out in sp._rows(task, "outputs"):
        if sp._is_text(out.get("path")) and not sp._has(out, "made_by") and out.get("action") != "delete":
            grown = _growth(out, up, task, tasks, root, config)
            total += _tokens(max(grown[0], 0) if grown else 0, out["path"], agent)
    return total


def _files_below(key, endings, up, root, config):
    """The files of a folder. An ending of an output stands for a file that the task will write there."""
    import scaffold_plan as sp
    if endings:
        return [f"{key}/file{'' if ending == 'none' else ending}" for ending in endings]
    return [name for name in _all_files(up, root, config) if key == "." or sp._below(name, key)]


def _rules(spec, up, task, tasks, root, config, _agent):
    import scaffold_plan as sp
    from read_limits import estimate_tokens
    from scoped_rules import load_rule_scopes
    scopes = load_rule_scopes(root)
    if not scopes:
        return 0
    outputs = [out for out in sp._rows(task, "outputs") if sp._is_text(out.get("path")) and out.get("action") != "delete" and not sp._has(out, "made_by")]
    paths = [(f"{row.key}/" if row.folder else row.key, ()) for row in task_reads(up, _finder(spec, root, tasks)) if not words_of(row)]
    paths += [(path, tuple(sp._spec_strings(out.get("endings")))) for out in outputs for path in (out["path"], *sp._split_paths(out))]
    names = {posixpath.join(posixpath.dirname(posixpath.dirname(sp._file_key("Outputs/x", up))), f"{sp._numbered_id(up, task)}-{task.get('agent')}-{task.get('name')}.md")}
    for path, endings in paths:
        key = sp._file_key(_plain(path, up), up)
        names.update(_files_below(key, endings, up, root, config) if endings or path.endswith(("/", "\\")) or (root / key).is_dir() else [key])
    return sum(estimate_tokens(len(scope.path.read_text(encoding="utf-8").encode("utf-8"))) for scope in scopes if any(map(scope.matches, names)))


# The tokens of one piece of work, by its kind, and the basis of the figure: the date and the recorded runs behind it, or `assumed`.
WORK_COSTS = {
    "repair": (3_000, "assumed"),  # a check on code fails once: its output, one more look at the code, and the edit
    "retry": (500, "assumed"),  # a further try that a step may take: the command and a short answer, as few tries happen
    "read": (1_500, "assumed"),  # a second look at a changed file: the lines around the change
    "step": (1_000, "assumed"),  # one step: one call with its answer, and the words around it
    "run": (500, "assumed"),  # a further run of a command or a check: the call and a short output
    "item": (200, "assumed"),  # an entry in `items` of a criterion: one line of evidence
}
RETRIES = {"DIRECT": 3, "DELEGATED": 1}


def _on_code(check, task, up):
    """A command tests code: it names a code file of the task in `command` or `proves`, or it names no output and the task writes code."""
    import scaffold_plan as sp
    outputs = [out for out in sp._rows(task, "outputs") if sp._is_text(out.get("path")) and out.get("action") != "delete" and not sp._has(out, "made_by")]
    said = _spread("\n".join([str(check.get("command")), *sp._spec_strings(check.get("proves"))]), up).replace("\\", "/")
    named = [out for out in outputs if posixpath.normpath(_plain(out["path"], up).replace("\\", "/")) in said]
    return sp._is_text(check.get("command")) and any("code" in sp.file_kinds(out) for out in named or outputs)


def _launches_left(effect, number, up):
    """How many more tries of a step the approved total of an effect pays behind the first one, or None for a launch that costs nothing. 0 when a cost is no number."""
    import scaffold_plan as sp
    units = [sp._cost_unit(effect.get(key)) for key in ("cost_per_launch", "cost_total")]
    if None in units or len({unit.lower().removesuffix("s") for unit in units}) > 1:
        return 0
    each, total = (Decimal(effect[key].split()[0]) for key in ("cost_per_launch", "cost_total"))
    if not each:
        return None
    # One try makes as many launches as its run or its check asks for.
    often = [run.get("times") for run in sp._rows(sp._rows(up["task"], "steps")[number - 1], "runs")]
    often += [check.get("repeats") for criterion in sp._rows(up["task"], "criteria") for check in sp._rows(criterion, "checks")
              if number in sp._check_steps(check, {**up, "criterion": criterion})]
    return max(int(total // (each * max([1, *filter(sp.is_int, often)]))) - 1, 0)


def tries_of(step, number, up):
    """How often the runner repeats a step that failed. `number` is its place in the list, from 1.

    A typed `retries` wins. A step that runs once has no further try. Each other step has the number of the mode, and one that costs money
    has no more than the approved total still pays.
    """
    import scaffold_plan as sp
    if sp.is_int(step.get("retries")):
        return max(step["retries"], 0)
    mode, found = up["session"].get("mode"), []
    for effect in sp._rows(up["task"], "effects"):
        if not sp.is_int(effect.get("step")) or effect["step"] != number:
            continue
        if effect.get("kind") == "run once":
            found.append(0)
        elif effect.get("kind") == "paid" or (not sp._costs_none(effect) and (effect.get("kind") == "live" or sp._has(effect, "cost_expected"))):
            found.append(_launches_left(effect, number, up))
    # `to_core` reads an absent mode as DIRECT too.
    return min([RETRIES.get(mode if isinstance(mode, str) else None, RETRIES["DIRECT"]), *(tries for tries in found if tries is not None)])


def work_counts(up, task):
    """{kind of `WORK_COSTS`: how often a task needs it}."""
    import scaffold_plan as sp

    def above_one(value):
        return max(value - 1, 0) if sp.is_int(value) else 0

    steps, criteria = sp._rows(task, "steps"), sp._rows(task, "criteria")
    checks = [check for criterion in criteria for check in sp._rows(criterion, "checks")]
    return {"repair": sum(_on_code(check, task, up) for check in checks),
            "retry": sum(tries_of(step, n, up) for n, step in enumerate(steps, 1) if sp.is_int(step.get("retries")) or step.get("runs") or step.get("checks")),
            "read": sum(out.get("action") in ("edit", "move") and not sp._has(out, "made_by") for out in sp._rows(task, "outputs")),
            "step": len(steps),
            "run": sum(above_one(run.get("times")) for step in steps for run in sp._rows(step, "runs")) + sum(above_one(check.get("repeats")) for check in checks),
            "item": sum(len(criterion["items"]) for criterion in criteria if isinstance(criterion.get("items"), list))}


def _work(_spec, up, task, _tasks, _root, _config, _agent):
    return sum(number * WORK_COSTS[kind][0] for kind, number in work_counts(up, task).items())


# The addends in their order: the name, and the functions whose tokens it holds.
ADDENDS = (("reads", (_reads, _task_file)), ("rules", (_rules,)), ("output", (_output,)), ("work", (_work,)))


def estimate(spec, tasks, task, root, config):
    """{"addends": {name: tokens}, "total", "assumed"} of a task of the walk, or None for another task. `assumed` counts the figures without a recorded run."""
    up = next((up for kind, _at, up in tasks if kind == "task" and up["task"] is task), None)
    if up is None:
        return None
    agent = str(task.get("agent")).lower()
    found = {name: sum(part(spec, up, task, tasks, root, config, agent) for part in parts) for name, parts in ADDENDS}
    return {"addends": found, "total": sum(found.values()), "assumed": sum(number > 0 and WORK_COSTS[kind][1] == "assumed" for kind, number in work_counts(up, task).items())}
