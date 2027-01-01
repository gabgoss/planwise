#!/usr/bin/env python3
"""Find the producers of each task from what the tasks of a plan share: the code behind `edges` of `plan_fields.py`.

Two tasks that share a thing need an order, and the earlier one in the plan is the producer. The causes, by their kind:

* file: a read, a run or a source of a change uses a file that the producer writes, moves or deletes.
* check: only a check, a criterion or a claim of the task uses such a file or cites such a value.
* write: both write the same file, also in two sections of it.
* fact: the task cites a value that the producer makes or moves.
* caller: the task adds the call of a new name, or writes the file that `wired_at` names for it, or wires its own new name into a file of the producer.
* import: the task uses a test or a module that reads a file which the producer edits, by `readers` of `impact_search.py`.
* number: both take the next number of one series. `collides` of `typed_targets.py` compares all takes, as it does for the overlap at dispatch.
* tree: the task runs over the whole tree, and the producer writes into it.
* closes: the task closes a backlog item, and the producer covers an item with this source. Only here can the producer stand later in the plan.
  The task closes it by a move into the archive, a deletion, a closed status in the status field of the item file, or one in the status cell
  of its row in the backlog index. Free text closes nothing.
* name: both take one git index, folder, temp name or port.
* before: the producer uses what this task changes afterwards, so its work must end first.

The kinds of `STATE` leave something that a later session needs. The kinds of `APART` only keep two tasks apart, so such a cause goes when the other causes
and the typed entries already give the two tasks the opposite order. Only `closes` can give it. A task that reads what the other one writes has the
cause `file` or `check` beside it, and that one stays.

Functions:

* `causes_of(spec, tasks, root, config, imports=True)`: `{task id: [Cause]}` for each task of version 2 of a walk. It computes them once for each walk.
* `paths_of(value, up)`: the paths of a `path` or a `reads` value, one for each member of a list fact.
* `opens_file(command, key, row, up)`: a command needs a file. One that only tests, removes or lists it, or that ends well without it, does not.
  In PowerShell a block of `if`, `else`, `try` or `catch` needs none, whatever its condition asks, unless each other way through ends the step with a
  fault, as in `try { ... } catch { exit 1 }`. A command that hides its errors needs none either.
* `producers_of(causes)`: `{task id: [{"task": <id>, "cause": <text>}]}`, with one entry for each producer, in the order of the plan.

What it cannot see: a file that only the text of a step names; a task of an old session that reads a file of a later one; the readers of a
file that no later task could use; and a backlog item that a program closes.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import posixpath
import re
from collections import namedtuple
from itertools import pairwise, product
from types import SimpleNamespace

from config_loader import PROJECT_DIR_DEFAULTS, resolve_index_name
from constants import CLOSED_STATUSES, OPEN_STATUSES
from file_checks import has_ending
from plan_fields import (
    CITATION_RE,
    CITES,
    _objects,
    _plain,
    _spread,
    _wires_a_file,
    caller_of,
)
from plan_moving_rules import (
    LISTERS,
    OTHER_COMMANDS,
    Look,
    Write,
    _looks,
    _touches,
)
from typed_targets import collides
from typed_targets import takes_of as _takes

Cause = namedtuple("Cause", "task kind text")
STATE = ("file", "check", "write", "fact", "caller", "import", "number", "tree", "closes")
APART = ("write", "tree", "number", "before", "name")
# A write of a task: the `Write` of the moving values, the path as typed, and the endings of the files in a folder.
Out = namedtuple("Out", "write path endings")
# A use of a file: what is read, the path as typed, and the kind of the cause.
Use = namedtuple("Use", "look path kind", defaults=("file",))
# The keys that name a file as the source of a value, by the kind of object.
SOURCES = {"criterion": ("items_from",), "check": ("expect_from",), "run": ("expect_from",), "change": ("keeps_from",)}
CLOSED = "|".join(sorted(CLOSED_STATUSES))
OPEN = "|".join(sorted(name.replace("_", "[_ ]") for name in {*OPEN_STATUSES, "OPEN"}))
# What may follow a status: a remark behind a sign or in brackets, or a date. A word that follows directly makes it a sentence, as in `Closed rows`.
BEHIND = r"(?![^\W_])(?!-\w)(?![^\S\n]*[*_`~\"')\]]*[^\S\n]*[^\W\d_])"
MARKS = r"(?:[^\w\n]|_)*"
STATUS_RE = re.compile(rf"^[^\w\n]*status[^\w\n]*[:|]{MARKS}(?:{CLOSED}){BEHIND}", re.IGNORECASE | re.MULTILINE)
CELL_RE = re.compile(rf"{MARKS}(?:(?P<closed>{CLOSED})|{OPEN}){BEHIND}", re.IGNORECASE)
RULE_RE = re.compile(r"\s*\|?[\s:|-]*-[\s:|-]*")
LISTED_RE = re.compile(r"(?<!\{)\{fact:([^{}]+)\}(?!\})")
# The programs that name a file and do not read it. A test with one of these signs asks whether the file is there.
TESTS = ("test", "[", "[[", "test-path")
FILE_SIGNS = ("-e", "-f", "-s", "-r", "-w", "-x", "-d", "-L", "-h", "-a")
MAKERS = ("touch", "mkdir", "md", "new-item", "tee", "set-content", "out-file", "basename", "dirname", "realpath", "readlink", "stat", "get-item", "resolve-path")
GIT_NAMES = ("status", "ls-files", "check-ignore", "rm", "clean")
QUIET_RE = re.compile(r"-(?:erroraction|ea)[ :](?:silentlycontinue|ignore|0)(?!\S)")
# The words of PowerShell that open a block which runs only in some cases, and the pieces of a word around its braces.
CASE_WORDS = ("if", "elseif", "else", "try", "catch")
PIECE_RE = re.compile(r"\$\{[^{}]*\}|[{}]|(?:(?!\$\{)[^{}])+")
TREE_RE = re.compile(r"the whole tree(?: of (\S.*))?")


def _whole(key):
    return Look(key, False, True, False)


def paths_of(value, up):
    """The paths that a `path` or a `reads` value names: one for each member of a list fact. The citation of an empty list stays."""
    import scaffold_plan as sp

    def members(name):
        listed = (sp._cited(f"fact:{name}", up, {}) or {}).get("value")
        return list(map(str, listed)) if isinstance(listed, list) and listed else [f"{{fact:{name}}}"]
    pieces = [members(piece) if k % 2 else [piece] for k, piece in enumerate(LISTED_RE.split(_plain(value, up)))]
    return list(dict.fromkeys(path for row in product(*pieces) if (path := "".join(row).strip())))


def _outs(up, name):
    """Each `Out` of a task of version 2, the files that an effect changes included."""
    import scaffold_plan as sp
    found = []
    for out in sp._rows(up["task"], "outputs"):
        if sp._is_text(out.get("path")):
            endings = tuple(sp._spec_strings(out.get("endings"))) if sp.path_kind(out["path"]) == "folder" else ()
            found.append((out["path"], endings))
            found += [(path, ()) for path in sp._split_paths(out)]
            if out.get("action") == "move" and sp._is_text(out.get("moved_from")):
                found.append((out["moved_from"], ()))
    for effect in sp._rows(up["task"], "effects"):
        if effect.get("kind") in ("outside write", "hook", "settings", "delete") and sp._is_text(effect.get("target")):
            found += [(word, ()) for word in [_plain(effect["target"], up).strip().strip("`")] if sp._is_path_word(word) and not re.search(r"[\s{;]|://", word)]
    rows = {}
    for path, endings in found:
        path = _plain(path, up).strip()
        rows.setdefault(sp._file_key(path, up), Out(Write(name, sp._file_key(path, up), "new"), path, endings))
    return list(rows.values())


def _written(rows):
    """({task id: its `Out`} of the tasks of version 2, the same with the tasks of version 1)."""
    old, outs = {}, {name: _outs(up, name) for name, up in rows}
    for act in rows[-1][1]["site"].acts if rows else ():
        if act.kind == "name":  # an output of a task of version 1
            old.setdefault(act.task, []).append(Out(Write(act.task, act.key, "new"), act.key, ()))
    return outs, {**old, **outs}


def _uses(up):
    """Each `Use` of a file in the fields of a task."""
    import scaffold_plan as sp
    found, task = [], up["task"]

    def add(value, around, use):
        found.extend(Use(_whole(sp._file_key(path, up)), path, use) for path in paths_of(value, around))

    for _at, kind, obj, around in _objects(task, "task", "", up):
        use = "check" if kind in ("claim", "claim source", "criterion", "check") else "file"
        if kind in ("read", "claim source") and sp._is_text(obj.get("path")):
            add(obj["path"], around, use)
        if kind == "check":
            for path in obj["reads"] if sp._is_texts(obj.get("reads")) else ():
                if path.strip() != "none":
                    add(path, around, use)
        for key in SOURCES.get(kind, ()):
            for word in sp._words_of(_spread(obj[key], around)) if sp._is_text(obj.get(key)) else ():
                if sp._is_path_word(word):
                    add(word, around, use)
        for key in ("command", *OTHER_COMMANDS.get(kind, ())):
            if sp._is_text(obj.get(key)) and not (key in SOURCES.get(kind, ()) and not re.search(r"\s-|[|<>]", obj[key])):
                found += [Use(look, look.key, use) for look in _looks(_spread(obj[key], around), obj, {**around, "task": task}, folders=True)]
    return found


def _shares(use, out, root):
    """A use reads what a write changes. A folder whose files have other endings holds no such file."""
    from scaffold_plan import _below
    rest = _below(use.look.key, out.write.key)
    ending = posixpath.splitext(rest)[1] if rest else ""
    return not (out.endings and ending and not has_ending(rest, out.endings)) and _touches(use.look, out.write, root)


# ---- a command without one of its files

def _blocks(words):
    """The words of each block of `CASE_WORDS` and `finally` in one command of PowerShell, or the words as they are when it opens none."""
    rows, cases = [[]], []  # `cases` says for each open brace whether it opens such a block
    for piece in (piece for word in words for piece in PIECE_RE.findall(word)):
        if piece == "{":
            cases.append("".join(rows[-1][:1]).lower() in (*CASE_WORDS, "finally"))
        if piece in ("{", "}") and (cases.pop() if piece == "}" and cases else piece == "}" or cases[-1]):
            rows.append([])
        else:
            rows[-1].append(piece)
    return rows if any("".join(row).lower().startswith((*CASE_WORDS, "finally")) for row in rows[:-1]) else [words]


def _without(part, is_lost):
    """(a command opens a lost file, it ends well without this file)."""
    if any(sign == "<" and is_lost(target) for sign, target in part.redirects):
        return True, False
    words = list(map(str, part.bare))
    found = [_misses(row, is_lost) for row in [row for row in _blocks(words) if any(map(is_lost, row[1:]))] or [words]]
    return any(opens for opens, _good in found), all(good for _opens, good in found)


def _misses(words, is_lost):
    """`_without` for the words of one command."""
    import scaffold_plan as sp
    program, named = words[0].lower() if words else "", any(map(is_lost, words[1:]))
    if program in ("false", "exit") or not named:
        return False, program != "false" and not (program == "exit" and words[1:] not in ([], ["0"]))
    if program in TESTS:
        rest = [word for word in words[1:] if word not in ("]", "]]")]
        negated = rest[:1] == ["!"]
        asks = program == "test-path" or (len(rest) == 2 + negated and rest[-2] in FILE_SIGNS)
        return False, negated or not asks
    if program == "git" and words[1] in GIT_NAMES:
        return False, "--error-unmatch" not in words and (words[1] != "rm" or "--ignore-unmatch" in words)
    if program in (*sp.DELETERS, *LISTERS, *MAKERS) and not {"-exec", "-execdir", "-ok"} & set(words):
        forced = any(re.fullmatch(r"-\w*f\w*|--force", word) for word in words)
        return False, program in MAKERS[:7] or (program in sp.DELETERS and forced)
    hidden = QUIET_RE.search(" ".join(words).lower()) is not None
    return not hidden, hidden


class _Lost:
    """A walk over the commands of a text as a shell runs them without one file. `needs` says that a command opens the file and nothing catches this."""

    def __init__(self, parts, is_lost):
        self.is_lost, self.needs, self.missed, self.over, self.ran = lambda part: lambda word: is_lost(part, word), False, False, False, set()
        self.inside, roots = {}, {}
        for k, part in enumerate(parts):
            node, holder = part, part.list
            while True:
                entry = self.inside.setdefault(id(holder), {}).setdefault(node.place, [])
                if node not in entry:
                    entry.append(node)
                if holder.above is None:
                    break
                node, holder = holder, holder.above
            roots.setdefault(id(holder), (holder, part, parts[k - 1] if k and (part.nested or part.script) else None))
        for holder, first, host in roots.values():  # a substitution runs only when the command around it does
            if host is None or id(host) in self.ran:
                self.over = False
                good = self.run(holder)
                self.needs = self.needs or self.missed or not (good or first.nested)
                self.missed = False

    def first(self, node):
        while not hasattr(node, "bare"):
            node = next(iter(self.inside[id(node)].values()))[0]
        return node

    def run(self, holder):
        """The commands of one list end well."""
        good, active, taken, sign, until = True, True, False, ";", False
        for k, nodes in enumerate(self.inside[id(holder)].values()):
            first = self.first(nodes[0])
            sign = first.before if first.before in ("&&", "||") else sign
            word = next((word for word in first.front if word in ("then", "do", "else", "elif")), None) if k else None  # the first one belongs to the list around this one
            if word in ("then", "do"):
                self.needs, self.missed = self.needs or self.missed, False
                active = active and good != until
                taken, good = taken or active, True
            elif word:
                active, taken = not taken, taken or word == "else"
            elif not k:
                until = "until" in first.front
            if self.over:
                break
            if active and not (sign == "&&" and not good) and not (sign == "||" and good):
                self.needs = self.needs or (self.missed and sign != "||")
                self.missed = False
                good = self.pipe(nodes)
            last = nodes[-1]
            sign = last.after if hasattr(last, "bare") and last.after in ("&&", "||") else ";"
        return good

    def pipe(self, nodes):
        """The last command of a pipe ends well."""
        good, lists = True, any(not hasattr(node, "bare") for node in nodes)
        for node in nodes:
            self.needs, self.missed = self.needs or self.missed, False
            if not hasattr(node, "bare"):
                good = self.run(node)
            elif node.bare or not lists:  # else the word that closes a compound command
                self.ran.add(id(node))
                self.missed, good = _without(node, self.is_lost(node))
                self.over = self.over or list(map(str, node.bare[:1])) == ["exit"]
                if "!" in node.front:
                    self.needs, self.missed, good = self.needs or self.missed, False, not good
        return good


def _begins(word, k):
    """A brace opens the block of this word of `CASE_WORDS`. Behind `if` it starts a command, or else it stands within the condition."""
    return word is not None and (not k or word not in CASE_WORDS[:2])


def _pieces(part):
    return [piece for word in part.typed for piece in PIECE_RE.findall(str(word))]


def _without_way(parts):
    """{(the place of a command, the place of its brace)} of each block of `CASE_WORDS` that has no other way to a good end: a `try` whose every `catch` ends the step with
    a fault, and a block of `if` or `else` when each other block of the same `if` does and one of them is the `else`."""
    found, scripts = [], {}  # a block is [its word, its place, the blocks of its statement, how it ends: True for a fault]
    for n, part in enumerate(parts):
        state, pieces = scripts.setdefault(part.script, SimpleNamespace(open=[], closed={}, word=None)), _pieces(part)
        for k, piece in enumerate(pieces):
            word = piece.lower()
            if word in CASE_WORDS:
                state.word = word
            elif piece == "{":
                begins, depth = _begins(state.word, k), len(state.open)
                same = state.closed.get(depth, []) if state.word in ("elseif", "else", "catch") else []
                state.open.append([state.word if begins else None, (n, k), same, None])
                if begins:
                    same.append(state.open[-1])
                    state.closed[depth], state.word = same, None
                    found.append(state.open[-1])
            elif piece == "}":
                del state.open[-1:]
            elif state.open and state.open[-1][3] is None and word in ("exit", "return", "throw") and (not k or pieces[k - 1] in ("{", "}")):
                state.open[-1][3] = word == "throw" or (word == "exit" and re.fullmatch(r"-?0*[1-9]\d*", "".join(pieces[k + 1:k + 2])) is not None)
    ways = [(block, [other for other in block[2] if other is not block and (block[0] != "try" or other[0] == "catch")]) for block in found]
    return {block[1] for block, others in ways if all(other[3] for other in others) and (block[0] == "try" or (block[0] != "catch" and "else" in [one[0] for one in block[2]]))}


def _outside_cases(parts, is_lost):
    """The commands of PowerShell that name a lost file outside of each block of `CASE_WORDS`, or in one of `_without_way`, and those that name none.

    An `exit` without a fault or a `return` in such a block ends them, once the file stood in a condition or in such a block.
    """
    kept, asked, blocks, waiting, needed = [], False, {}, {}, _without_way(parts)  # `blocks` holds the open blocks of each script, True for one that runs only in some cases
    for n, part in enumerate(parts):
        open_, pieces = blocks.setdefault(part.script, [False]), _pieces(part)
        named, ends = [], False
        for k, piece in enumerate(pieces):
            word, opener = piece.lower(), waiting.get(part.script)
            if word in CASE_WORDS:
                waiting[part.script] = word
            elif piece == "{":
                begins = _begins(opener, k)
                open_.append((begins and (n, k) not in needed) or open_[-1])
                waiting[part.script] = None if begins else opener
            elif piece == "}":
                del open_[max(len(open_) - 1, 1):]
            elif is_lost(part, piece):
                named.append(open_[-1])
                asked = asked or open_[-1] or opener is not None
            elif open_[-1] and asked and (word == "return" or (word == "exit" and pieces[k + 1:k + 2] in ([], ["0"], ["}"]))):
                ends = True
        if ends:
            break
        if not named or not all(named):
            kept.append(part)
    return kept


def opens_file(command, key, row, up):
    """A command needs a file: it reads it, and it is not written to end well without it."""
    import scaffold_plan as sp
    from plan_output_rules import _folder
    base, powershell = _folder(row, up), sp._is_powershell(row, up["task"])

    def is_lost(part, word):
        path = word.partition("=")[2] if word.startswith("-") else word.strip("{}") if powershell else word
        return bool(path) and sp._file_key(sp._in_folder(sp._in_folder(base, part.folder), path.split("::")[0]), up) == key
    parts = [part for part in sp._scan(command, powershell).parts if part.list is not None]
    if not any(is_lost(part, word) for part in parts for word in map(str, [*part.bare, *(_pieces(part) if powershell else ()), *(target for _sign, target in part.redirects)])):
        return True  # another spelling, as in a list of braces
    parts = _outside_cases(parts, is_lost) if powershell else parts
    return _Lost(parts, is_lost).needs if any(_without(part, lambda word, part=part: is_lost(part, word))[0] for part in parts) else False


# ---- the causes

def _near(rows):
    """A function that gives the rows (task, `Out`) which a use of a file can share, in their order. A pattern and the root can share each one."""
    at, below = {}, {}
    for k, (_name, out) in enumerate(rows):
        words = out.write.key.split("/")
        at.setdefault(out.write.key, []).append(k)
        for n in range(1, len(words)):
            below.setdefault("/".join(words[:n]), []).append(k)

    def near(key):
        if key in (".", "") or re.search(r"[*?]", key):
            return rows
        words = key.split("/")
        places = [*below.get(key, ()), *(k for n in range(1, len(words) + 1) for k in at.get("/".join(words[:n]), ()))]
        return [rows[k] for k in sorted(places)]
    return near


def _facts_of(task, up):
    """The facts that a task cites, also through the text of another fact."""
    import scaffold_plan as sp
    names = [name for text in sp._spec_strings(task, skip=None) for kind, name in CITATION_RE.findall(text) if kind == "fact"]
    for _at, kind, obj, _up in _objects(task, "task", "", up):
        for key, kinds in CITES.get(kind, {}).items():
            if "fact" in kinds:
                names += [text.strip() for text in sp._spec_strings(obj.get(key))]
    found = {}
    for name in names:  # the list grows by what each fact cites
        row = sp._cited(f"fact:{name}", up, task) if name not in found else None
        if row:
            found[name] = row
            names += [more for text in sp._spec_strings(row, skip=None) for kind, more in CITATION_RE.findall(text) if kind == "fact"]
    return found


def _is_backlog_index(path, config):
    """A file of the backlog index: the one that the config names, a part of it, or another index file in the backlog folder."""
    *folders, name = path.replace("\\", "/").split("/")
    index, project = resolve_index_name(config, "backlog"), config.get("project") if isinstance(config, dict) else None
    typed = project.get("backlog_dir") if isinstance(project, dict) else None
    folder = posixpath.basename(str(typed or PROJECT_DIR_DEFAULTS["backlog_dir"]).replace("\\", "/").rstrip("/"))
    return name == index or name.startswith(f"{posixpath.splitext(index)[0]}-") or (name.startswith("00-Index") and folder.lower() in map(str.lower, folders))


def _status_places(text):
    """{the number of cells of a row: the place of its status cell} for the tables of a text whose heads name one."""
    from markdown_parser import split_row_cells_code_aware
    found = {}
    for head, rule in pairwise(text.splitlines()):
        if head.lstrip().startswith("|") and RULE_RE.fullmatch(rule):
            cells = [cell.strip("*_` ").lower() for cell in split_row_cells_code_aware(head)]
            if "status" in cells:
                found.setdefault(len(cells), set()).add(cells.index("status"))
    return {width: min(places) for width, places in found.items() if len(places) == 1}


def _closed_in(text, places):
    """The backlog items that the rows of an index close. A row speaks of the item that opens one of its cells, and its status cell decides.

    Without a head that names this cell, a row closes its item when a cell holds a closed status and none an open one.
    """
    from markdown_parser import split_row_cells_code_aware
    from plan_resolve_rules import ITEM_RE
    found = []
    for line in text.splitlines():
        cells = split_row_cells_code_aware(line) if line.lstrip().startswith("|") else []
        alone = next((form[1] for cell in cells if (form := re.fullmatch(rf"[\W_]*({ITEM_RE.pattern})(?:[\W_]*|\W*\]\(.*\)\W*)", cell))), None)
        own = alone or next((form[0] for cell in cells if (form := ITEM_RE.match(cell.lstrip("[*_` ")))), None)
        held = cells[places[len(cells)]:][:1] if len(cells) in places else cells
        states = [form["closed"] for cell in held if (form := CELL_RE.match(cell))]
        if own and states and all(states):
            found.append(own)
    return found


def _closes(up):
    """The backlog items that a task closes: it moves the file into an archive, deletes it, or writes a closed status into the file or the index.

    A change can hold only a part of a line, so the file of today with this change in it counts too.
    """
    import scaffold_plan as sp
    from markdown_parser import normalize_id
    from plan_resolve_rules import ITEM_RE
    task, found = up["task"], {}
    changes = [(change, sp._home_outputs(change, task, up)) for change in sp._rows(task, "changes") if sp._is_text(change.get("new"))]
    for out in sp._rows(task, "outputs"):
        if not sp._is_text(out.get("path")):
            continue
        path = _plain(out["path"], up).replace("\\", "/")
        named = ITEM_RE.match(posixpath.basename(path))
        mine = [change for change, homes in changes if any(home is out for home in homes)]
        texts, root = [change["new"] for change in mine], up["site"].root
        file = root / sp._file_key(path, up) if root and mine and (named or _is_backlog_index(path, up.get("config"))) else None
        today = file.read_text(encoding="utf-8", errors="replace") if file and file.is_file() else ""
        later = [today.replace(change["old"], change["new"], 1) for change in mine if sp._is_text(change.get("old")) and change["old"] in today]
        if named:
            later = [] if STATUS_RE.search(today) else later
            texts += [str(part.get("name")) for part in sp._rows(out, "holds")]
            archived = out.get("action") == "move" and "archive" in path.lower().split("/")
            if archived or out.get("action") == "delete" or (out.get("action") != "create" and any(map(STATUS_RE.search, [*texts, *later]))):
                found[normalize_id(named[0])] = named[0]
        elif _is_backlog_index(path, up.get("config")):
            places = _status_places(today)
            held = set(_closed_in(today, places))
            found.update((normalize_id(name), name) for text in texts for name in _closed_in(text, {**places, **_status_places(text)}))
            found.update((normalize_id(name), name) for text in later for name in _closed_in(text, places) if name not in held)
    return found


def _proofs(spec, tasks):
    """{backlog item: [(the id of an item of the plan from this source, the tasks that cover it)]}."""
    import scaffold_plan as sp
    from markdown_parser import normalize_id
    from plan_cover_rules import RESTS_ON, _acting, _covers
    from plan_resolve_rules import ITEM_RE
    rows, found = [up for kind, _where, up in tasks if kind == "task"], {}
    for item in sp._rows(spec, "items"):
        source = item["source"] if isinstance(item.get("source"), dict) else {}
        named = ITEM_RE.match(posixpath.basename(_plain(str(source.get("path")), {"plan": spec}).replace("\\", "/")))
        if not named or item.get("kind") in RESTS_ON:
            continue
        acting = [sp._numbered_id(up, up["task"]) for entry in sp._spec_strings(item.get("tasks")) for _where, up in _acting(entry, tasks) or ()]
        acting += [sp._numbered_id(up, up["task"]) for up in rows for key in ("steps", "criteria") for row in sp._rows(up["task"], key)
                   if str(item.get("id")).strip() in _covers(row)]
        found.setdefault(normalize_id(named[0]), []).append((str(item.get("id")).strip(), list(dict.fromkeys(acting))))
    return found


def _trees(takes):
    """The top folder of each tree that a task runs over. `takes` holds each `Take` of the task."""
    forms = [TREE_RE.fullmatch(take.name) for take in takes if take.kind == "whole tree run"]
    return [form[1].strip().rstrip("/") if form and form[1] else "." for form in forms]


def _runs_over(takes):
    """A `Use` for each tree that a task runs over."""
    return [Use(_whole(posixpath.normpath(tree)), tree) for tree in _trees(takes)]


def causes_of(spec, tasks, root, config=None, *, imports=True):
    """{task id: [Cause]} for each task of version 2 of a walk. Without `imports`, or without a root, nobody searches the repository."""
    import scaffold_plan as sp
    rows = [(sp._numbered_id(up, up["task"]), up) for kind, _where, up in tasks if kind == "task"]
    if not rows:
        return {}
    kept, imports = rows[0][1]["measured"], bool(imports and root)
    if ("causes", imports) not in kept:
        kept["causes", imports] = _causes(spec, tasks, rows, root, config, imports)
    return kept["causes", imports]


def _causes(spec, tasks, rows, root, config, imports):
    import scaffold_plan as sp
    from plan_moving_rules import _value_movers
    order = {}
    for sprint in sp._rows(spec, "sprints"):
        for session in sp._rows(sprint, "sessions"):
            for task in sp._rows(session, "tasks"):
                order.setdefault(sp._numbered_id({"plan": spec, "sprint": sprint, "session": session}, task), len(order))
    found = {name: {} for name, _up in rows}
    outs, writers = _written(rows)
    uses = {name: _uses(up) for name, up in rows}
    takes = {name: _takes(up) for name, up in rows}

    def add(task, producer, kind, text):
        if task in found and task != producer and producer in order:
            found[task].setdefault((producer, kind, text))

    def pair(name, other, kind, text, before):
        """The cause for the later one of two tasks: `text` when `name` is later, and else `before` for the other one."""
        if order[name] > order[other]:
            add(name, other, kind, text)
        elif before:
            add(other, name, "before", before)

    near = _near([(other, out) for other, held in writers.items() for out in held])
    for name, up in rows:
        others = [(other, out) for other, held in writers.items() if other != name for out in held]
        own, trees = {out.write.key for out in outs[name]}, _trees(takes[name])
        for use in uses[name]:
            if use.look.key in trees:
                continue  # one cause stands for all files of the tree
            for other, out in near(use.look.key):
                if other != name and _shares(use, out, root):
                    path = out.path if use.look.key in (".", "") or len(out.write.key) > len(use.look.key) else use.path
                    pair(name, other, use.kind, f"uses {path}", None if use.look.key in own else f"changes {path}, which the other task uses first")
        for mine in outs[name]:
            for other, out in near(mine.write.key):
                if order[other] < order[name] and _shares(Use(_whole(mine.write.key), mine.path), out, root) and not any(
                        kind in ("file", "check") and producer == other for producer, kind, _text in found[name]):
                    add(name, other, "write", f"also writes {mine.path}")
        _by_callers(up, name, others, order, pair)
        for tree in trees:
            for other, out in others:
                if _touches(_whole(posixpath.normpath(tree)), out.write, root):
                    pair(name, other, "tree", "runs over the whole tree", "writes into the tree that the other task runs over first")
        for mine, typed in takes[name].items():
            for other in (other for other in takes if order[other] < order[name]):
                for theirs, spelled in takes[other].items():
                    if collides(mine, theirs):
                        is_one = (mine.kind, mine.place) == (theirs.kind, theirs.place)
                        told = f"the {theirs.kind} {spelled} too" if is_one else f"the {mine.kind} {typed}, and the other one the {theirs.kind} {spelled}"
                        add(name, other, "number" if mine.kind == "number" else "name", f"takes {told}")

    around = [up for _name, up in rows]
    writes, moving = [out.write for held in writers.values() for out in held], {}
    writes += [Write(name, take.name.lower(), "number") for name, held in takes.items() for take in held if take.kind == "number"]
    for name, up in rows:
        worked = _facts_of({key: value for key, value in up["task"].items() if key not in ("criteria", "claims")}, up)
        for fact, row in _facts_of(up["task"], up).items():
            kind, maker = "fact" if fact in worked else "check", str(row.get("made_by") or "").split(" ")[0]
            if maker in order and order[maker] < order[name]:
                add(name, maker, kind, f"cites the fact {fact}")
            if sp._has(row, "value") and (not sp._has(row, "on_drift") or str(row["on_drift"]).startswith("pinned")):
                continue  # the value stands in the plan
            if fact not in moving:
                looks = [Use(look, "") for look in _looks(row["command"], row, {**up, "task": {}})] if sp._is_text(row.get("command")) else []
                moving[fact] = [other for other in _value_movers(row, f"fact:{fact}", None, around, writes, root)
                                if any(take.kind == "number" for take in takes.get(other, ())) or any(_shares(look, out, root) for look in looks for out in writers[other])]
            for other in moving[fact]:
                if order[other] < order[name]:
                    add(name, other, kind, f"cites the fact {fact}, which that task moves")

    proofs = _proofs(spec, tasks)
    for name, up in rows:
        for key, item in _closes(up).items() if proofs else ():
            for told, acting in proofs.get(key, ()):
                for other in acting:
                    add(name, other, "closes", f"closes {item}, which {told} comes from")
    if imports:
        _by_readers(rows, order, outs, uses, root, config, pair)
    _drop_turns(spec, rows, order, found)
    return {name: [Cause(*row) for row in sorted(held, key=lambda row: order[row[0]])] for name, held in found.items()}


def _drop_turns(spec, rows, order, found):
    """Remove each cause that only keeps two tasks apart and that points against the order which the other causes and the typed entries give."""
    import scaffold_plan as sp
    from plan_cover_rules import _number
    from plan_order_rules import _target
    needs = {name: {producer for producer, kind, _text in held if kind not in APART} for name, held in found.items()}
    for name, up in rows:
        for to in filter(None, (_target(edge, spec) for edge in sp._rows(up["task"], "depends_on"))):
            needs[name].update(other for other in order if order[other] < order[name] and (_number(other) or ())[:len(to)] == to)
    if not any(order[producer] > order[name] for name, held in needs.items() for producer in held):
        return  # each cause points to an earlier task

    def leads(start, end):
        seen, open_ = {start}, [start]
        while open_ and end not in seen:
            new = needs.get(open_.pop(), set()) - seen
            seen |= new
            open_ += new
        return end in seen

    for wanted in APART:
        for name, held in found.items():
            for row in [row for row in held if row[1] == wanted and row[0] not in needs[name]]:
                if leads(row[0], name):
                    del held[row]
                else:
                    needs[name].add(row[0])


def _by_callers(up, name, others, order, pair):
    """The order of a new name and of the tasks that call it."""
    import scaffold_plan as sp
    for change in sp._rows(up["task"], "changes"):
        new = " ".join(_plain(str(change.get("new")), up).split())
        for text in sp._spec_strings(change.get("wired_at")):
            caller = caller_of(_plain(text, up))
            if caller and caller.task in order and caller.task != name and order[caller.task] > order[name]:
                pair(caller.task, name, "caller", f"adds the call of {new}", None)
            elif _wires_a_file(caller, change.get("kind") == "design") and not caller.task:
                key = sp._file_key(caller.path, up)
                for other, out in others:
                    if out.write.key == key:
                        if order[other] > order[name]:
                            pair(other, name, "caller", f"writes {out.path}, which calls {new}", None)
                        else:
                            pair(name, other, "caller", f"adds a call to {out.path}", None)


def _by_readers(rows, order, outs, uses, root, config, pair):
    """The order of a task that edits a file and of the tasks that use a test or a module which reads it."""
    import impact_search
    import scaffold_plan as sp
    last, shared = len(rows) - 1, rows[0][1]["measured"].get("search")
    shared = {} if shared is None else shared  # the dict that several calls of one build hand on
    code = [name for name, up in rows if any(sp.path_kind(path) in ("code", "folder") or (root / path).is_dir()
                                             for path in [*(use.path for use in uses[name]), *(out.path for out in outs[name])])]
    asked = shared.setdefault("readers", {})
    for place, (name, up) in enumerate(rows):
        for out in sp._rows(up["task"], "outputs") if place < last else ():
            path = out.get("moved_from") if out.get("action") == "move" else out.get("path") if out.get("action") in ("edit", "delete") else None
            if not sp._is_text(path) or not (root / (key := sp._file_key(_plain(path, up), up))).is_file():
                continue
            search = str(root), key, out["action"]
            if search not in asked and any(order[other] > order[name] for other in code):
                if ("index", str(root)) not in shared:
                    shared["index", str(root)] = impact_search._Index(root, config)
                asked[search] = [row["path"] for row in impact_search.readers(key, index=shared["index", str(root)], action=out["action"])
                              if row["how"] == "imports" or impact_search.is_test(row["path"])]
            for reader in asked.get(search, ()):
                read = Write("", reader, "new")
                for other in code:
                    if other != name and (any(use.look.key != "." and _touches(use.look, read, root) for use in uses[other]) or any(
                            row.write.key == reader for row in outs[other])):
                        pair(other, name, "import", f"uses {reader}, which reads {key}", f"changes {key}, which {reader} of the other task reads")


def producers_of(causes):
    """{task id: [{"task", "cause"}]}, with one entry for each producer."""
    found = {}
    for name, rows in causes.items():
        told = {}
        for row in rows:
            told.setdefault(row.task, []).append(row.text)
        found[name] = [{"task": task, "cause": "; ".join(dict.fromkeys(texts))} for task, texts in told.items()]
    return found
