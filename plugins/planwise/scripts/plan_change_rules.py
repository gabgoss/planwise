#!/usr/bin/env python3
"""Test the changes of one task: the rules behind `_lint_changes` of `scaffold_plan.py`.

`CHANGE_RULES` lists the rules in their order. Each one takes the task, its place in the spec, the list of errors and `up`:

1. places: an edited, deleted or moved file and a new code file stand in `home` of a change, unless the output has `made_by`; each
   entry of `home` is an output of the task. `after` is a heading or quoted words that stand once in the file, outside a fence,
   outside the `old` of another change of this or an earlier task, and inside the `section` of the output. New text behind a heading goes behind its last
   subsection. A new heading neither takes the headings below it as its own nor stands in front of a lower number. A NOTE names
   the headings above and below the new text.
2. cases: the examples of new behavior. The docstring of `plan_case_rules.py` names what this rule asks for.
3. callers: a tool, permission or option that is new in an agent, a skill or a settings file owes `wired_at`. Each entry of `wired_at`
   gives a path with a symbol, a task, for a `design` also a later plan, or `none, <reason>`. `caller_of` of `plan_fields.py` takes the entry apart.
4. keeps: an output with a negative growth stands in `home` of a `remove`, `move`, `split`, `merge` or `shorten`. With a `split`, a `merge`
   or a `move` into several files each entry of `keeps` is `<member> -> <file>` or `<member> -> stays`, with one file per member. An arrow in the name of a member is no target.
   `keeps` leaves out no section, function or list entry of `keeps_from`, unless a cut names it in `old`, and it holds only words of a text file
   named there. A statement of `old` in neither `new` nor `keeps` needs a step that covers a decision or a requirement; a NOTE names both.
5. repairs: `defect` is a sentence, and a case of the kind `fails` has an input. An earlier step or task than the edit writes its test,
   unless the test stands in the file today.
6. helpers: `old` of a `copy` is the path and the name of code that exists. A read with `use: run` and a function that a change extends owe a claim of the
   kind `behavior` whose command runs them, unless a task of the plan makes the file or the step writes it again. A NOTE names a function with the name of a new one.

The table `SCHEMA_2` refuses a missing `old`, `new`, `search`, `after`, `cases`, `wired_at`, `defect`, `keeps` or `keeps_from`.

What it cannot see: a file whose text another task changes first, so an `after` there is not looked up; the list that a command in `keeps_from`
prints; and whether the item that a step covers asks for the very cut. A rule on free text looks for the words that its error names.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import os
import posixpath
import re
import subprocess
from collections import Counter
from itertools import takewhile
from pathlib import Path

from markdown_parser import fenced_lines, split_row_cells
from plan_case_rules import _cases, _test_files
from plan_fields import _spread, caller_of, is_caller_path
from scaffold_plan import (
    EXECUTED,
    _below,
    _executes,
    _file_key,
    _flat,
    _has,
    _heading_words,
    _home_outputs,
    _is_code,
    _is_path_word,
    _is_powershell,
    _is_text,
    _is_texts,
    _located,
    _lost,
    _names_file,
    _names_part,
    _outputs_named,
    _owes_change,
    _own_files,
    _plain_text,
    _plan_tasks,
    _quoted,
    _rows,
    _same_file,
    _share_of,
    _state,
    _words_of,
    _writing_steps,
    is_int,
    path_kind,
)

HEADING_RE = re.compile(r"(#{1,6})\s+(\S.*)")
HEADING_FILES = {".md", ".markdown", ".mdx", ".txt"}
NUMBERED_RE = re.compile(r"(\D*)(\d+(?:\.\d+)*)([a-z])?(?![a-z0-9])", re.IGNORECASE)


# ---- the place of a change

def _places(task, where, errors, up):
    changes = _located(task, "changes", where)
    for at, change in changes:
        for name in change["home"] if _is_texts(change.get("home")) else []:
            if not _outputs_named([name], task, up):
                errors.append(f"{at}: 'home' names {name}, which is no output of the task. Add the file to `outputs`, or name an output")
        if change.get("kind") == "add" and _is_text(change.get("after")):
            _lint_after(at, change, task, errors, up)
    if not changes:
        return
    held = {id(out) for _at, change in changes for out in _home_outputs(change, task, up)}
    errors.extend(f"{at}: {out['path']} stands in `home` of no change. Say what the task changes there, in a new change or in `home` of one"
                  for at, out in _located(task, "outputs", where) if _is_text(out.get("path")) and _owes_change(out) and id(out) not in held)


def _lines_before(out, up):
    """The lines of a file as the task receives it, or None when the disk of today does not show them."""
    site = up["site"]
    path = out.get("moved_from") if out.get("action") == "move" else out["path"]
    if not site.root or not up["pending"] or not _is_text(path):
        return None
    key = _file_key(_plain_text(path, up), up)
    if any(not act.done and _below(key, act.key) is not None for act in up["before"].acts) or not (site.root / key).is_file():
        return None
    return (site.root / key).read_text(encoding="utf-8-sig", errors="replace").splitlines()


def _headings(lines, fenced):
    """(line, level, words) of each heading outside a fence."""
    return [(k, len(form[1]), _heading_words(form[2].split("<!--")[0])) for k, line in enumerate(lines)
            if k not in fenced and (form := HEADING_RE.match(line))]


def _lint_after(at, change, task, errors, up):
    """`after` in each file of `home` that exists before the task."""
    after = _plain_text(change["after"], up).strip()
    quoted, heading = re.fullmatch(r'"(.*\S.*)"', after, re.DOTALL), HEADING_RE.fullmatch(after)
    if not quoted and not heading:
        errors.append(f"{at}: 'after' must be a heading such as `## Rows`, or words of the file between quotes such as `\"The rows\"`, got "
                      f"{_quoted(change['after'])}")
        return
    outs = [out for out in _home_outputs(change, task, up) if out.get("action") in ("edit", "move") and path_kind(out["path"]) != "folder"]
    if heading:
        outs = [out for out in outs if Path(_plain_text(out["path"], up)).suffix.lower() in HEADING_FILES] if outs else []
        if not outs and any(out.get("action") in ("edit", "move") for out in _home_outputs(change, task, up)):
            errors.append(f"{at}: 'after' is the heading {_quoted(after)}, and no file of `home` has headings. Quote words that stand once in the file")
            return
    for other, shared in _other_changes(change, outs, task, up):
        if _takes_words(other, quoted, heading, up):
            errors.append(f"{at}: 'after' is {after}, which stands in `old` of another change of {shared}. Name a place that no change takes away")
            return
    found, lacking = False, []
    for out in outs:
        lines = _lines_before(out, up)
        if lines is None:
            found = True  # nobody can say
            continue
        marked = Path(out["path"]).suffix.lower() in HEADING_FILES
        fenced = fenced_lines(lines) if marked else set()
        titles = _headings(lines, fenced) if marked else []
        if heading:
            wanted = (len(heading[1]), _heading_words(heading[2]))
            hits = [k for k, *title in titles if tuple(title) == wanted]
            inside = [k for k in fenced if (form := HEADING_RE.match(lines[k])) and (len(form[1]), _heading_words(form[2])) == wanted]
        else:
            text = "\n".join(lines)
            ends = [text.count("\n", 0, m.end()) for m in re.finditer(r"\s+".join(map(re.escape, quoted[1].split())), text)]
            hits, inside = ends, [k for k in ends if k in fenced]
        if len(hits) > 1:
            errors.append(f"{at}: 'after' is {after}, which stands {len(hits)} times in {out['path']}. Quote words that stand there once")
            return
        if inside and (quoted or not hits):
            errors.append(f"{at}: 'after' is {after}, which stands in a fenced block of {out['path']}. Name a place outside the block")
            return
        if not hits:
            lacking.append(out["path"])
            continue
        found = True
        _lint_position(at, change, out, hits[0], bool(heading), titles, errors, up)
    if lacking and not found:
        errors.append(f"{at}: 'after' is {after}, which {' and '.join(lacking)} does not hold")


def _other_changes(change, outs, task, up):
    """(change, path) for each other change of these files, in this task or in an earlier one that has not run."""
    keys = {_file_key(out["path"], up): out["path"] for out in outs}
    found = [(other, out["path"]) for other in _rows(task, "changes") if other is not change
             for out in _home_outputs(other, task, up) if any(out is own for own in outs)]
    acts = [act for act in up["before"].acts if act.out and not act.done and act.key in keys]
    for earlier in _plan_tasks(up["plan"]) if acts else []:
        for other in _rows(earlier, "changes"):
            found += [(other, keys[act.key]) for act in acts if any(out is act.out for out in _home_outputs(other, earlier, up))]
    return found


def _takes_words(other, quoted, heading, up):
    """`old` of a change holds the words of `after`, or its heading as a line of its own."""
    if other.get("kind") in ("add", "copy", "design") or not _is_text(other.get("old")):
        return False
    old = _plain_text(other["old"], up)
    if quoted:
        return re.search(rf"(?<!\w){re.escape(_flat(quoted[1]))}(?!\w)", _flat(old)) is not None
    return any(_flat(line) == _flat(heading[0]) for line in old.splitlines())


def _numbered(words):
    """("stage", [8, 2]) for `Stage 8b: Build`, or None for a heading without a number. A letter counts as one more number."""
    form = NUMBERED_RE.match(words)
    if not form:
        return None
    letter = [ord(form[3].lower()) - 96] if form[3] else []
    return form[1].strip().lower(), [*map(int, form[2].split(".")), *letter]


def _lint_position(at, change, out, hit, is_heading, titles, errors, up):
    """The headings around the new text: what it may not separate, and the note that names them."""
    own = next(((k, level, words) for k, level, words in reversed(titles) if k <= hit), None)
    behind = next((k for k, level, _words in titles if k > hit and level <= own[1]), None) if is_heading else None
    # The new text goes behind the whole section of a heading, and right behind quoted words.
    below = [title for title in titles if (title[0] >= behind if behind is not None else not is_heading and title[0] > hit)]
    above = [title for title in titles if title not in below]

    def shown(title):
        return f"`{'#' * title[1]} {title[2]}`"

    section = _heading_words(_plain_text(out["section"], up)) if _is_text(out.get("section")) else None
    sections = [title for title in titles if title[2] == section]
    if len(sections) == 1:
        start, level, _words = sections[0]
        end = next((k for k, other, _w in titles if k > start and other <= level), None)
        if hit < start or (end is not None and hit >= end):
            errors.append(f"{at}: 'after' names a place outside {shown(sections[0])}, the `section` to which the task may write in {out['path']}")
            return
    first = _plain_text(change["new"], up).strip().split("\n")[0] if _is_text(change.get("new")) else ""
    new = HEADING_RE.match(first)
    under = list(takewhile(lambda title: title[1] > len(new[1]), below)) if new else []
    if under:
        errors.append(f"{at}: the new heading {_quoted(first)} would take {', '.join(map(shown, under))} of {out['path']} as its own part. "
                      f"Put it behind {shown(under[-1])}")
        return
    number, old = _numbered(_heading_words(new[2] if new else first)), _numbered(own[2]) if own else None
    if number and old and number[0] == old[0] and (new or number[0]):
        later = [title for title in below if title[1] == own[1] and (n := _numbered(title[2])) and n[0] == old[0] and old[1] <= n[1] < number[1]]
        if later:
            errors.append(f"{at}: the new text {_quoted(first)} would stand in front of {', '.join(map(shown, later))} of {out['path']}. "
                          f"Put it behind {shown(later[-1])}")
            return
    if titles and up.get("notes") is not None:
        up["notes"].append(f"{at}: the new text in {out['path']} goes behind {shown(above[-1]) if above else 'the start of the file'} and in front of "
                           f"{shown(below[0]) if below else 'the end of the file'}")


# ---- the callers of a new name

GUIDED_RE = re.compile(r"(?:^|/)(?:agents|skills|commands)/.*\.md$|(?:^|/)SKILL\.md$")
SETTINGS_RE = re.compile(r"(?:^|/)[\w.-]*(?:settings|config|preferences|plugin)[\w.-]*\.(?:jsonc?|ya?ml|toml|ini|cfg)$", re.IGNORECASE)
_TOOL = r"(?:[A-Z][A-Za-z]+(?:\(.*\))?|mcp__[\w*-]+|--?[A-Za-z][\w-]*)"
OPTION_RE = re.compile(rf"(?:the\s+)?(?:(?:new\s+)?(?:tool|permission|option)s?:?\s+)?{_TOOL}(?:(?:\s*,\s*|\s+and\s+){_TOOL})*|"
                       r"(?:the\s+)?(?:new\s+)?(?:tool|permission|option)s?:?\s+\S+|"
                       r"(?:(?:allowed-|disallowed-)?tools|disallowedTools|permissions?|permissionMode|mcpServers|maxTurns|model|effort|hooks|skills|memory|"
                       r"isolation|background|context|agent|paths|argument-hint|disable-model-invocation|user-invocable)\s*:\s*\S[^\n]*")
NAME_RE = re.compile(r"(?:(?:async\s+)?(?:def|class|function|const)\s+)?(-{0,2}[A-Za-z_][\w.-]*)")


def _adds_option(change, task, up):
    """The place in which a change adds a tool, a permission or an option, or None."""
    if change.get("kind") != "add" or not _is_text(change.get("new")):
        return None
    paths = [_plain_text(out["path"], up).replace("\\", "/") for out in _home_outputs(change, task, up)]
    text = _plain_text(change["new"], up).strip().strip("`")
    return next((path for path in paths if SETTINGS_RE.search(path) or (GUIDED_RE.search(path) and OPTION_RE.fullmatch(text))), None)


def _wiring_fault(entry, change, homes, up):
    """Why an entry of `wired_at` names no caller, or None."""
    text, design = _plain_text(entry, up).strip(), change.get("kind") == "design"
    caller = caller_of(text, lambda path: _state(up["before"], _file_key(path, up), True)[0] == "there")
    if caller is None:
        return None if re.fullmatch(r"none(?:\s*[,:]|\s+because\b)\s*[^\s{<].*", text, re.IGNORECASE | re.DOTALL) else "gives no reason"
    if caller.task:
        return None  # `resolve` looks the task up
    path, symbol = caller.path, caller.symbol
    if not is_caller_path(path):
        later = design and re.match(r"[A-Z][\w-]*", path) and path.rstrip(".").lower() not in ("tbd", "todo", "later", "nobody", "nothing")
        return None if later else "names no path"
    if not symbol:
        return "names no symbol, step or sentence of this file"
    new = NAME_RE.match(_plain_text(change["new"], up).strip().strip("`")) if _is_text(change.get("new")) else None
    if new and re.fullmatch(rf"`?{re.escape(new[1])}(?:\(.*\))?`?", symbol) and any(_same_file(path, home, up) for home in homes):
        return "names the new name itself, which is no caller"
    return None


def _callers(task, where, errors, up):
    for at, change in _located(task, "changes", where):
        homes = [_plain_text(out["path"], up) for out in _home_outputs(change, task, up)]
        place = _adds_option(change, task, up)
        if place and not _has(change, "wired_at") and not any(path_kind(path) == "code" for path in homes):
            errors.append(f"{at}: missing required key 'wired_at' (owed when a tool, a permission or an option is new in {place}). Name the sentence or the "
                          "step that uses it, such as `agents/reader.md \"Send the result\"`, or write `none, <reason>`")
        for entry in change["wired_at"] if _is_texts(change.get("wired_at")) else []:
            if fault := _wiring_fault(entry, change, homes, up):
                also = ", or a later plan by its name" if change.get("kind") == "design" else ""
                errors.append(f"{at}: 'wired_at' holds {_quoted(entry)}, which {fault}. Write the path and the symbol of a caller, such as "
                              f"`src/rows.py print_rows`, the id of the task that wires it{also}, or `none, <reason>`")


# ---- what a cut or a move keeps

RELOCATES = ("split", "merge", "move")
CUTS = (*RELOCATES, "remove", "shorten")
KEEPING = (*CUTS, "change member list")
AT_RE = re.compile(r"\s+at\s+(\S+)$")
WHOLE_RE = re.compile(r"(?:(?:the|all|whole|each|its|file|headings?|sections?|parts?|functions?|members?|list)\s*)*", re.IGNORECASE)
ARROW_RE = re.compile(r"(?<=\S)\s*(?:->|\u2192)\s*")
BULLET_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(?=\S)")
DEFINED_RE = re.compile(r"(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:def|class|function\*?|func|fn)\s+([A-Za-z_$][\w$]*)|"
                        r"(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\b\s*)?(?:function\b|\([^()]*\)\s*=>|\w+\s*=>)|"
                        r"([A-Za-z_][\w-]*)\s*\(\)\s*\{")


def _norm(text):
    """A statement without its marks, for a comparison."""
    text = re.sub(r"^#{1,6}\s+", "", BULLET_RE.sub("", text.strip(), count=1))
    return _flat(re.sub(r"[*`\"]", "", text)).strip("| ").rstrip(".").strip().lower()


def _title(text):
    """A heading for a comparison. Its number belongs to its name, and the number in front of a list entry does not."""
    return _norm("# " + re.sub(r"^\s*(?:#{1,6}|[-*+])\s+", "", text))


def _within(short, long):
    return bool(short) and re.search(rf"(?<!\w){re.escape(short)}(?!\w)", long) is not None


def _defined(line):
    form = DEFINED_RE.match(line)
    return next(filter(None, form.groups())) if form else None


def _source(change, up):
    """What `keeps_from` names: (its name, the lines, the members, True for a text with headings); a text that says which part its file does not hold; or None when nobody can read it here."""
    text = _plain_text(change["keeps_from"], up).strip()
    commit = AT_RE.search(text)
    named = text[:commit.start()] if commit else text
    path, _blank, part = named.partition(" ")
    path, part = path.strip("`\""), part.strip()
    if not _is_path_word(path) or "*" in path or "{" in path:
        return None
    lines = _lines_before({"path": path}, up) if not commit or commit[1] == "base" else _lines_at(path, commit[1], up)
    if lines is None:
        return None
    if path_kind(path) == "code":
        names = [name for line in lines if (name := _defined(line))]
        return (path, lines, [(name, name, []) for name in names] if WHOLE_RE.fullmatch(part) else [], False)
    if Path(path).suffix.lower() not in HEADING_FILES:
        return None
    fenced = fenced_lines(lines)
    titles, start, end, level = _headings(lines, fenced), 0, len(lines), 0
    if not WHOLE_RE.fullmatch(part):
        form = HEADING_RE.fullmatch(part.strip("`"))
        hits = [title for title in titles if title[2] == _heading_words(part) and (not form or title[1] == len(form[1]))]
        if form and not hits:
            return f"{part}, which {path} does not hold"
        if len(hits) != 1:
            return None
        start, level = hits[0][0], hits[0][1]
        end = next((k for k, other, _words in titles if k > start and other <= level), end)
    name = path if not level else f"{path} {'#' * level} {hits[0][2]}"
    return name, lines[start:end], _members([(k - start, *rest) for k, *rest in titles if start <= k < end], lines[start:end]), True


def _lines_at(path, commit, up):
    """The lines of a file at a commit, or None."""
    from check_identifier_leaks import git_env
    root = up["site"].root
    if not root or not re.fullmatch(r"[0-9a-f]{7,40}", commit):
        return None
    where = (root / _file_key(path, up)).resolve()
    folder = next((above for above in where.parents if above.is_dir()), root)
    try:
        done = subprocess.run(["git", "-C", str(folder), "show", f"{commit}:./{os.path.relpath(where, folder).replace(os.sep, '/')}"],
                              capture_output=True, env=git_env(), check=False)
    except OSError:
        return None
    return done.stdout.decode("utf-8-sig", errors="replace").splitlines() if done.returncode == 0 else None


def _members(titles, lines):
    """[(name, shown, members below it)] of a part: its headings as a tree, with the list entries or the table rows below the last ones."""
    if not titles:
        return _entries(lines)
    tree, above = [], []
    for (k, level, words), after in zip(titles, [*titles[1:], (len(lines), 0, "")], strict=True):
        node = (words, f"{'#' * level} {words}", [] if after[1] > level else _entries(lines[k + 1:after[0]]))
        above = [(depth, other) for depth, other in above if depth < level]
        (above[-1][1][2] if above else tree).append(node)
        above.append((level, node))
    return tree


def _entries(lines):
    fenced = fenced_lines(lines)
    plain = [line for k, line in enumerate(lines) if k not in fenced]
    entries = [_flat(line[form.end():]) for line in plain if (form := BULLET_RE.match(line)) and not line[0].isspace()]
    if not entries:
        ruled = [k for k, line in enumerate(plain) if re.fullmatch(r"\|[\s|:-]*-[\s|:-]*", line.strip())]
        rows = [line for k in ruled for line in takewhile(lambda row: row.lstrip().startswith("|"), plain[k + 1:])]
        entries = [cells[0].strip() for line in rows if (cells := split_row_cells(line))]
    return [(entry, entry, []) for entry in entries]


def _left_out(members, listed, taken, sole=True):
    """The members that neither `keeps` nor a cut names. One whose members below are listed counts as listed."""
    found = []
    for name, shown, below in members:
        if taken(name, shown) or listed(name, shown):
            continue
        inner = _left_out(below, listed, taken, False)
        if below and (len(inner) < len(below) or (sole and len(members) == 1) or any(one not in [b[1] for b in below] for one in inner)):
            found += inner
        else:
            found.append(shown)
    return found


def _lists(entries, members, titles=()):
    """A test whether an entry names a member: a heading by its words, a list entry also by words around it, or by its first words when no
    other member starts so. `titles` holds the entries as headings."""
    names = [_title(name) if shown.startswith("#") else _norm(name) for name, shown, _below in _all(members)]

    def starts(entry, name):
        return re.match(rf"{re.escape(entry)}(?!\w)", name) is not None

    def test(name, shown):
        titled = shown.startswith("#")
        wanted = _title(name) if titled else _norm(name)
        return (titled and wanted in titles) or any(entry == wanted or (not titled and ((_within(wanted, entry) and entry not in names) or (
            starts(entry, wanted) and sum(starts(entry, other) for other in names) == 1))) for entry in entries if entry)
    return test


def _all(members):
    return [one for member in members for one in (member, *_all(member[2]))]


def _all_names(members):
    return [name for name, _shown, _below in _all(members)]


def _written(change, task, up):
    """The files in `home` that stand after the work, with the parts of a split."""
    outs = [out for out in _home_outputs(change, task, up) if out.get("action") != "delete"]
    return list(dict.fromkeys(path for path, _new in _own_files({"outputs": outs})))


def _goals(at, change, task, held, errors, up):
    """The members in `keeps` without the file behind the arrow. Each one of a `split`, a `merge` or a `move` into several files has one file.

    `held` has the names that the source holds, because a heading can hold an arrow of its own.
    """
    entries, written = [_plain_text(entry, up).strip() for entry in change["keeps"]], _written(change, task, up)
    source = [word for word in _words_of(_plain_text(change["keeps_from"], up)) if _is_path_word(word)] if _is_text(change.get("keeps_from")) else []
    olds = [path for out in _home_outputs(change, task, up) for path in (out["path"], out.get("moved_from")) if _is_text(path)
            and any(_same_file(word, path, up) for word in source)]
    gone = [path for path in olds if not any(_same_file(path, name, up) for name in written)]
    goals = [name for name in written if change["kind"] == "split" or not any(_same_file(name, path, up) for path in olds)]
    if change["kind"] not in RELOCATES:
        return entries, {}

    def places_in(text):
        """(the places that a text behind an arrow names, the one file of `home` among them or None)."""
        target = text.partition("#")[0]
        whole = target.strip("`\" ")  # a file name can hold each sign that separates two places
        places = [whole] if any(len(whole) <= len(name) and _same_file(whole, name, up) for name in written) else [
            place.strip("`\" ") for place in re.split(r"\s*[,;]\s+|\s+(?:[,;&+]|and)\s+", target) if place.strip("`\" ")]
        return places, next((name for name in written if len(places) == 1 and _same_file(places[0], name, up)), None)

    members, sent = [], {}
    for entry in entries:
        cuts = [] if held & {_title(entry), _norm(entry)} else [(entry[:arrow.start()], places_in(entry[arrow.end():])) for arrow in ARROW_RE.finditer(entry)]
        if not cuts and len(goals) < 2:
            members.append(entry)
            continue
        member, (places, hit) = next((cut for cut in reversed(cuts) if cut[1][0] == ["stays"] or cut[1][1]), cuts[-1] if cuts else (entry, ([], None)))
        members.append(member)
        stays = places == ["stays"]
        fault = ("names no file" if not places else "names two places" if len(places) > 1 else None if stays or hit else
                 f"names {places[0]}, which is no file in `home` that stands after the work")
        if fault:
            errors.append(f"{at}: 'keeps' holds {_quoted(entry)}, which {fault}. Write `<member> -> <file>` or `<member> -> stays`")
        elif stays and gone:
            errors.append(f"{at}: 'keeps' holds {_quoted(entry)}, and the task takes {gone[0]} away. Name the file that takes the member")
        else:
            # What goes to the old file itself stays.
            place = "stays" if stays or any(_same_file(hit, path, up) for path in olds) else _file_key(hit, up)
            sent.setdefault(_title(members[-1]), (members[-1], []))[1].append(place)
    return members, sent


def _statements(text, listed):
    """The statements of a text: each heading, table row, list entry and sentence. For a member list each member is one."""
    lines, blocks, fresh = text.splitlines(), [], True
    fenced = fenced_lines(lines)
    for k, line in enumerate(lines):
        row, title = line.strip().startswith("|"), HEADING_RE.match(line)
        if not line.strip() or (row and not re.search(r"\w", line)):
            fresh = True
        elif k in fenced or row or title:
            blocks.append((line.strip(), True))
            fresh = True
        else:
            if fresh or BULLET_RE.match(line) or not blocks:
                blocks.append(("", False))
            blocks[-1] = (f"{blocks[-1][0]} {BULLET_RE.sub('', line, count=1).strip()}".strip(), False)
            fresh = False
    found = []
    for block, whole in blocks:
        shown = block.strip("| ") if block.startswith("|") else block
        found += [shown] if whole else re.split(r"\s*[,;|]\s*(?:and\s+)?|\s+and\s+" if listed else r"(?<=[.!?])\s+(?=[A-Z`\"*\d])", shown)
    return [one for one in found if re.search(r"\w", one)]


PLACE_RE = re.compile(r"#{1,6}\s+[^\n]+|(?:the\s+)?(?:(?:section|part|function|list|class)\s+)?[`\"]?[\w.$/\\-]+(?:\(.*\))?[`\"]?(?:\s+(?:section|part|function|list|class))?",
                      re.IGNORECASE)


def _dropped(change, members, up):
    """The statements of `old` that stand in neither `new` nor `keeps`."""
    old, kind = _plain_text(change["old"], up).strip(), change["kind"]
    if kind in RELOCATES and (PLACE_RE.fullmatch(old) or _is_path_word(_words_of(old)[0] if _words_of(old) else "")):
        return []  # `old` names the text that moves, and `keeps` lists what it holds
    new = _norm(_plain_text(change["new"], up)) if _is_text(change.get("new")) else ""
    kept = [_norm(member) for member in members]
    listed = kind == "change member list"

    def stands(statement):
        return _within(statement, new) or any(_within(statement, entry) or (
            not listed and _within(entry, statement) and 2 * len(entry.split()) > len(statement.split())) for entry in kept)
    return [one for one in _statements(old, listed) if _norm(one) and not stands(_norm(one))]


def _shrinks(out, up):
    """A typed growth below 0, or a share below 1 of the file itself."""
    adds, (factor, path) = out.get("adds_bytes"), _share_of(out)
    if factor is not None:
        return factor < 0 or (factor < 1 and out.get("action") == "edit" and path != "reads" and _same_file(path, out["path"], up))
    return adds < 0 if is_int(adds) else _is_text(adds) and re.match(r"-0*[1-9]\d* lines?\b", adds.strip()) is not None


def _keeps(task, where, errors, up):
    changes = _located(task, "changes", where)
    cut = {id(out) for _at, change in changes if change.get("kind") in CUTS for out in _home_outputs(change, task, up)}
    errors.extend(f"{at}: {out['path']} gets smaller, and no change of the kind {', '.join(CUTS[:-1])} or {CUTS[-1]} has it in `home`. Say what goes in such a "
                  "change, and what survives in its `keeps`" for at, out in _located(task, "outputs", where)
                  if _is_text(out.get("path")) and _shrinks(out, up) and id(out) not in cut)
    for at, change in changes:
        kind = change.get("kind")
        if kind not in KEEPING or not _is_texts(change.get("keeps")) or not change["keeps"] or not _is_text(change.get("old")):
            continue
        source = _source(change, up) if _is_text(change.get("keeps_from")) else None
        names = _all_names(source[2]) if isinstance(source, tuple) else []
        members, sent = _goals(at, change, task, {form(name) for name in names for form in (_title, _norm)}, errors, up)
        if isinstance(source, str):
            errors.append(f"{at}: 'keeps_from' names {source}. Name the part that gave the list")
        elif source:
            _lint_source_list(at, change, members, source, task, errors, up)
        held = Counter(map(_title, names))
        errors.extend(f"{at}: 'keeps' sends {_quoted(_heading_words(shown))} to two places, {' and '.join(dict.fromkeys(places))}. Keep it in one of them"
                      for name, (shown, places) in sent.items() if len(set(places)) > max(held.get(name, 1), 1))
        _lint_dropped(at, change, members, task, errors, up)


def _lint_source_list(at, change, members, source, task, errors, up):
    """`keeps` beside the part of the file that gave the list."""
    name, lines, held, marked = source
    entries = [_norm(member) for member in members]
    text = _title(" ".join(re.sub(r"^\s*#{1,6}\s+", "", line) for line in lines))
    if marked or change["kind"] == "change member list":
        errors.extend(f"{at}: 'keeps' holds {_quoted(member)}, which {name} does not hold. Quote its words, or name the source of the list in 'keeps_from'"
                      for member, entry in zip(members, entries, strict=True)
                      if entry and not _within(entry, text) and not (change["kind"] in ("remove", "shorten") and re.match(r"none\s*,\s*\S", entry)))
    if change["kind"] not in (*RELOCATES, "change member list"):
        return  # `old` holds all that goes

    def olds(other):
        return [_norm(one) for one in _statements(_plain_text(other["old"], up), other["kind"] == "change member list")]

    cuts = [one for other in _rows(task, "changes") if _is_text(other.get("old")) and (other is not change if other.get("kind") in CUTS else other is change)
            for one in olds(other)]
    if change["kind"] == "change member list":
        held = held[0][2] if len(held) == 1 and held[0][1].startswith("#") else held
    else:
        # `old` may name the sections or functions that move. One of prose alone has no members to list, and neither has such a part of the file.
        moved = [member for member in _all(held) if (_title if member[1].startswith("#") else _norm)(member[0]) in olds(change)]
        held = [member for member in moved or held if member[2]] if moved or " #" in name else held
    if not marked:
        entries = [form[1].lower() if (form := NAME_RE.match(member.strip("` "))) else entry for member, entry in zip(members, entries, strict=True)]
    left = _left_out(held, _lists(entries, held, list(map(_title, members))), _lists(cuts, held))
    if left:
        errors.append(f"{at}: 'keeps' leaves out what {name} holds: {', '.join(f'`{one}`' if '`' not in one else one for one in left)}. List each one, or name it in 'old' of "
                      "the change that takes it away")


def _lint_dropped(at, change, members, task, errors, up):
    """The lost text beside the item that asks for it."""
    dropped, steps = _dropped(change, members, up), _rows(task, "steps")
    if not dropped:
        return
    numbers = _change_steps(change, task, up)
    covered = {name for n in numbers if 1 <= n <= len(steps) and _is_texts(steps[n - 1].get("covers")) for name in steps[n - 1]["covers"]}
    items = [item for item in _rows(up["plan"], "items") if _is_text(item.get("id")) and item["id"] in covered and item.get("kind") in ("decision", "requirement")]
    lost = ", ".join(map(_quoted, dropped))
    if not items:
        errors.append(f"{at}: the task drops {lost}, which stands in neither 'new' nor 'keeps', and its step covers no item of the kind decision or "
                      "requirement. Put it in 'keeps', or name the item that asks for the cut in `covers` of the step")
    elif up.get("notes") is not None:
        up["notes"].append(f"{at}: the task drops {lost} for " + ", ".join(
            f"{item['id']}: {_quoted(item['statement']) if _is_text(item.get('statement')) else 'the words of its source'}" for item in items))


def _change_steps(change, task, up):
    """The numbers of the steps that make a change."""
    return {change["step"]} if is_int(change.get("step")) else {n for out in _home_outputs(change, task, up) for n in _writing_steps(out, task, up)}


# ---- a repair

def _repairs(task, where, errors, up):
    for at, change in _located(task, "changes", where):
        if change.get("kind") != "repair":
            continue
        if _is_text(change.get("defect")) and len(change["defect"].split()) < 3:
            errors.append(f"{at}: 'defect' must say the fault in one sentence, such as \"The parser drops the last row\", got {_quoted(change['defect'])}")
        fails = [case for case in _rows(change, "cases") if case.get("kind") == "fails"]
        shown = [case for case in fails if not re.match(r"none\b", str(case.get("given")).strip(), re.IGNORECASE)]
        if fails and not shown:
            errors.append(f"{at}: a repair needs a case of the kind fails with an input that shows the defect. `given: none` shows none")
        late = [_unwritten(case["test"], change, task, up) for case in shown if _is_text(case.get("test"))]
        if late and all(late):
            errors.append(f"{at}: no earlier step than the repair writes {late[0]}, so nobody sees the test fail before the edit. Write the test in an earlier "
                          "step, in a change of its own")


def _unwritten(test, change, task, up):
    """The file of a test that does not stand there when the repair starts, or None."""
    text = _plain_text(test, up)
    name = re.split(r"[\[\s]", text.rpartition("::")[2].strip())[0] if "::" in text else ""
    for path in _test_files(test, up) or []:
        lines = _lines_before({"path": path}, up)
        if lines is not None and (not name or _names_part("\n".join(lines), name)):
            continue
        own = next((out for out in _rows(task, "outputs") if _is_text(out.get("path")) and out.get("action") != "delete" and _same_file(path, out["path"], up)), None)
        if own:
            writers, edits = _writing_steps(own, task, up), _change_steps(change, task, up)
            if writers and edits and min(writers) >= min(edits):
                return path
        elif _state(up["before"], _file_key(path, up), True)[0] not in ("there", "open") and any(
                _same_file(path, written, up) for other in _plan_tasks(up["plan"]) for written, _new in _own_files(other)):
            return path
    return None


# ---- a copied and a used helper

def _helpers(task, where, errors, up):
    names = {}
    for at, change in _located(task, "changes", where):
        kind, homes = change.get("kind"), _home_outputs(change, task, up)
        if kind == "copy" and _is_text(change.get("old")):
            _lint_old_place(at, change, errors, up)
        if kind == "add" and _is_text(change.get("new")) and any(map(_is_code, homes)):
            for name in _new_functions(_plain_text(change["new"], up)):
                names.setdefault(name, at)
        if kind in ("change signature", "change text") and _is_text(change.get("old")) and any(_is_code(out) and out.get("action") == "edit" for out in homes):
            old = _plain_text(change["old"], up).strip().strip("`")
            form = NAME_RE.match(old)
            name = _defined(old) or (form[1] if form and kind == "change signature" else None)
            if name and not _shown(name, None, task, up):
                errors.append(_no_claim(at, name))
    for spot, step in _located(task, "steps", where):
        for at, read in _located(step, "reads", spot):
            if read.get("use") == "run" and _is_text(read.get("path")):
                path, part = _plain_text(read["path"], up), read.get("part")
                name = part.strip("` ").removesuffix("()") if _is_text(part) else ""
                name = name if re.fullmatch(r"[A-Za-z_][\w.]*", name) else None
                if path_kind(path) == "code" and not _made_by_the_plan(path, task, up) and not _written_again(path, step, task, up) and not _shown(name, path, task, up):
                    errors.append(_no_claim(at, name or path))
    names.pop("main", None)
    if names and up.get("notes") is not None:
        _note_twins(names, task, up)


def _no_claim(at, name):
    return (f"{at}: no claim of the kind behavior runs {name}, so nobody knows what it does with the input of this task. Add one whose 'command' runs it on "
            "that input and shows the result, with each default that it should supply")


def _made_by_the_plan(path, task, up):
    """A task of the plan makes the file, so nobody can run it while the plan is written."""
    act = _state(up["before"], _file_key(path, up), True)[1]
    return bool(act and act.kind in ("create", "bring") and not act.done) or any(new and _same_file(path, name, up) for name, new in _own_files(task))


def _written_again(path, step, task, up):
    """The step runs the command that writes the file, so the read says what the command replaces."""
    from plan_output_rules import _runs
    return any(_is_text(out.get("path")) and _is_text(out.get("made_by")) and _same_file(path, _plain_text(out["path"], up), up) and _runs(step, out["made_by"], up)
               for out in _rows(task, "outputs"))


def _shown(name, path, task, up):
    """A claim of the kind `behavior` has a command that names the function, or else the file, and runs something."""
    for claim in _rows(task, "claims"):
        if claim.get("kind") != "behavior" or not _is_text(claim.get("command")):
            continue
        command = _spread(claim["command"], up)
        module = rf"(?:-m|\bimport|\bfrom)\s+(?:[\w.]+\.)?{re.escape(Path(path).stem)}(?!\w)" if path else None
        named = _names_part(command, name.rpartition(".")[2]) if name else _names_file(command, path, up) or re.search(module, command)
        if named and _executes(command, _is_powershell(claim, task)):
            return True
    return False


def _lint_old_place(at, change, errors, up):
    """`old` of a copy: the path and the name of code that stands there."""
    words = re.sub(r"::|#+", " ", _plain_text(change["old"], up)).replace("`", " ").split()
    if not words or not _is_path_word(words[0]):
        errors.append(f"{at}: 'old' of a copy must be the path and the name of the old place, such as `src/io.py read_lf`, got {_quoted(change['old'])}")
        return
    path, form = words[0], NAME_RE.match(" ".join(words[1:]))
    if up["pending"] and (reason := _lost(path, up["before"], up)):
        errors.append(f"{at}: 'old' names {path}, and {reason} it")
        return
    lines = _lines_before({"path": path}, up)
    if form and lines is not None and not _names_part("\n".join(lines), form[1]):
        errors.append(f"{at}: 'old' names {path}, which holds no {form[1]}, so nothing can be copied")


def _new_functions(text):
    """The names of the functions that a new text defines, or that it names as `name`, `name(...)` or "the function name"."""
    text = text.strip().strip("`")
    if found := [name for line in text.splitlines() if not line.startswith("class") and (name := _defined(line))]:
        return found
    form = re.fullmatch(r"(?:the\s+)?(?:new\s+)?(?:function\s+)?`?([A-Za-z_]\w*)`?(?:\(.*\))?(?:\s*->.*)?", text, re.DOTALL)
    return [form[1]] if form else []


def _note_twins(names, task, up):
    """A NOTE for each new function whose name another file of the repository defines."""
    root, own = up["site"].root, {_file_key(path, up) for path, _new in _own_files(task)}
    if not root:
        return
    kept = up.setdefault("texts", {})  # one read of the repository for each lint
    if "files" not in kept:
        from plan_fields import _files
        found = {}
        for path in sorted(_files(up["config"], root)):
            if posixpath.splitext(path)[1].lower() in EXECUTED and (root / path).is_file():
                for line in (root / path).read_text(encoding="utf-8", errors="replace").splitlines():
                    if name := _defined(line):
                        found.setdefault(name, {})[path] = None
        kept["files"] = found
    for name, at in names.items():
        others = [path for path in kept["files"].get(name, ()) if path not in own]
        if others:
            more = f" and {len(others) - 1} more" if len(others) > 1 else ""
            up["notes"].append(f"{at}: a function {name} already stands in {others[0]}{more}. Copy it with a change of the kind `copy`, or call it and add a "
                               "read with `use: run`")


# The rules in their order. Each one takes the task, its place in the spec, the list of errors and `up`, which holds the plan, the
# site, the config, the notes and the task, as every `_lint_` function of `scaffold_plan.py` gets it.
CHANGE_RULES = (
    ("places", _places),
    ("cases", _cases),
    ("callers", _callers),
    ("keeps", _keeps),
    ("repairs", _repairs),
    ("helpers", _helpers),
)
