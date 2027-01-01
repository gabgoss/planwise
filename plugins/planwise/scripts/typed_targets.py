"""Say what a task writes, which of two tasks write or take one thing, and how large the files of a sprint become.

``dispatch_preflight.py`` offers the functions of the first two parts again, for its subcommand ``overlap`` and for its callers.

**The write targets of a task**

* ``write_targets(text, keep_locators=False, *, task_file=None)``: a set, or None without an Output line. Without ``task_file`` it holds the
  paths of the ``**Output:**`` value: every path-shaped word of each code span, so a conditional split pair written inside the span counts, and
  a bare file name takes the folder of the span's first path. Outside code spans it reads a word that holds a slash and names a file or a
  folder, and a file name with no slash only when nothing else was found. An empty value, or one that ends in a colon, is read with the list
  under it. With ``task_file`` and a fields copy of version 2 beside it that holds the task, it is a ``Typed`` set of ``Entry`` and ``Take``,
  and of the plain paths that only the Output line names, because a run may add a file there. ``Typed.only_line`` and ``Typed.only_copy`` hold the
  paths that stand on one side only, and ``overlap`` prints one ``note:`` line for each. It raises ValueError or OSError for a copy that cannot be used.
* ``Entry(path, section, split, names_from, endings)``: a file or a folder from the project root. A folder ends in a slash. A split name, each
  name behind ``names_from`` and the old path of a move are entries of their own. A folder stands whole only when its names have no value.
* ``Take(kind, name, place)``: a shared thing of ``takes``. ``place`` is the path of a scratch folder or a temp name from the project root.
  ``takes_of(up)`` gives those of a task, each with its name as typed. ``target_paths(targets)`` leaves takes out and returns plain paths.
* ``output_paths(text)``: the declared paths of the Output line only. ``declares_no_output(text)``: the value opens with ``none`` or ``n/a``.

**Two tasks**

* ``shared_writes(first, second)``: the targets of ``first`` that meet one of ``second``. Two plain paths meet when they are equal, when one
  ends with the other on a path-component boundary, or when one is a folder with a closing slash, other than ``Outputs/``, that holds the
  other. Two entries meet on one path, unless both name a section and the sections differ, and when one is a folder above the other, unless
  its ``endings`` leave the other out. Case does not count, because some disks ignore it. A plain path meets each entry of its path. A run over the
  whole tree meets each write into its tree, except of a file that its own task writes too: there the two writes decide.
* ``collides(one, two)``: two takes meet on one kind and name. A number series is known by the words of its name, and a scratch folder or a temp
  name also meets one below it. Two runs over the whole tree never meet, because such a run takes nothing for itself. ``plan_edges.py``,
  ``plan_write_rules.py`` and ``render_layers.py`` ask this function too.
* ``thing_of(take)``: what a ``Take`` keeps from another task, in one spelling, or None.
* ``overlap(candidate, running)``: ``{task: shared_writes}`` for each running task that has any.

**The sizes**

* ``typed_sizes(plan_dir, project_root, ids)``: ``{path: bytes}`` behind the last of the tasks ``ids`` that writes each file, as ``size_after``
  of ``plan_fields.py`` gives it. It is empty for a plan without a copy. A folder has what its tasks add to it, and it is absent when they add
  nothing. It raises ValueError or OSError for a copy that cannot be read.

What it cannot see: a scratch name with a wildcard that fits another name, a file named in words, a file that only an effect of a task changes, a section that stands inside another one, a path that opens with a fact
without a value, a second section that a run adds to the Output line for a file of the fields copy, and two plain spellings that differ other than by a leading prefix.
"""

from __future__ import annotations

import argparse
import os
import posixpath
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

_CODE_SPAN_RE = re.compile(r"`([^`]+)`")
# The separators between two paths written outside code spans.
_TOKEN_SPLIT_RE = re.compile(r"[\s,;()]+")
# Bold, italic-star and quote marks around such a path. Underscores stay: ``__init__.py``.
_TOKEN_WRAPPERS = "*\"'"
_OUTPUT_LINE_RE = re.compile(r"^\s*\*\*Output:\*\*")
_EXTENSION_RE = re.compile(r"\.[A-Za-z0-9]+\Z")
# A later word of a span is a file only when its extension holds a letter: ``2.1`` is not one.
_FILE_WORD_RE = re.compile(r"\.[A-Za-z0-9]*[A-Za-z][A-Za-z0-9]*\Z")
_ABBREVIATIONS = frozenset({"e.g", "i.e"})
# An Output value that declares no write at all: it opens with ``none`` or ``n/a``.
_NO_OUTPUT_RE = re.compile(r"(?:none|n/a)(?=\s*(?:$|[(.,;:–—]|-\s))", re.IGNORECASE)
# A code span that opens with one of these is a command, and it names no write.
_COMMAND_WORDS = frozenset({
    "bash", "claude", "gh", "git", "make", "node", "npm", "npx", "powershell",
    "pwsh", "py", "pytest", "python", "python3", "ruff", "sh", "uv",
})
_LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+")
_PARENTHETICAL_RE = re.compile(r"\([^()]*\)")
# What a fields copy that somebody edited by hand can raise.
_BROKEN = (TypeError, KeyError, IndexError, AttributeError, ArithmeticError, RecursionError)
_CITATION_RE = re.compile(r"\{(?:fact|claim|census):")
FOLDERS = ("scratch", "temp name")  # the kinds of `takes` whose names are paths
# The words of a number series that say only that it is one, beside `NO_NAME` of `plan_moving_rules.py`.
_SERIES_WORDS = frozenset({"table", "list"})


class Entry(NamedTuple):
    """A typed write target."""

    path: str
    section: str = ""
    split: tuple = ()
    names_from: str = ""
    endings: tuple = ()

    def __str__(self):
        return f"{self.path} (section: {self.section})" if self.section else self.path


class Take(NamedTuple):
    """A shared thing that a task takes."""

    kind: str
    name: str
    place: str = ""

    def __str__(self):
        return f"{self.kind}: {self.name}"


def takes_of(up, key=None) -> dict[Take, str]:
    """{Take: its name as typed} of a task. The name of a ``Take`` holds the value of each fact. ``key`` spells a path from the project root."""
    import scaffold_plan as sp
    found = {}
    for take in sp._rows(up["task"], "takes"):
        if sp._is_text(take.get("kind")) and sp._is_text(take.get("name")):
            name = " ".join(sp._plain_text(take["name"], up).split())
            place = (key(name) if key else sp._file_key(name, up)) if take["kind"] in FOLDERS else ""
            found.setdefault(Take(take["kind"], name, place), " ".join(take["name"].split()))
    return found


class Typed(set):
    """The targets of a task with a fields copy. An empty set says that the task writes nothing."""

    only_line: tuple = ()
    only_copy: tuple = ()


def normalise_path(path: str) -> str:
    """Forward slashes, no leading ``./``, no surrounding space."""
    path = path.strip().replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    return path


def looks_like_path(token: str) -> bool:
    """A code span is a path when it holds a slash or ends in an extension."""
    token = token.strip()
    if not token or " " in token:
        return False
    return "/" in token or "\\" in token or bool(_EXTENSION_RE.search(token))


def span_path(span: str) -> str | None:
    """The path a code span names, or ``None``. A span names a path when its first word looks
    like one, so the text the plan writer puts after a path inside the span does not hide it."""
    words = span.split(None, 1)
    return words[0] if words and looks_like_path(words[0]) else None


def output_paths(text: str) -> set[str] | None:
    """Paths in a task file's ``**Output:**`` line; ``None`` when no such line exists."""
    for line in text.splitlines():
        if _OUTPUT_LINE_RE.match(line):
            return {normalise_path(p) for t in _CODE_SPAN_RE.findall(line) if (p := span_path(t)) is not None}
    return None


def _file_words(text: str) -> list[str]:
    """The words of ``text`` that name a file or a folder: an extension, or a closing slash."""
    words = (
        normalise_path(w.lstrip(_TOKEN_WRAPPERS).rstrip(_TOKEN_WRAPPERS + ".:"))
        for w in _TOKEN_SPLIT_RE.split(text)
    )
    return [w for w in words
            if w.strip("/") and w.casefold() not in _ABBREVIATIONS
            and (w.endswith("/") or _FILE_WORD_RE.search(w))]


def _span_targets(span: str) -> list[str]:
    """Every path one code span of an ``**Output:**`` value can name.

    The first word counts as ``output_paths`` reads it. A later word counts when
    it names a file or a folder, so ``and/or`` in prose is not a path. A later
    word with no slash takes the folder of the span's first path.
    """
    found: list[str] = []
    folder = ""
    head = span.split(None, 1)
    if head and head[0].casefold() in _COMMAND_WORDS:
        return found
    first = span_path(span)
    if first is not None:
        found.append(normalise_path(first))
        span = span.split(None, 1)[1] if len(span.split(None, 1)) > 1 else ""
    for word in _file_words(span):
        if found and not folder and "/" in found[0]:
            folder = found[0].rsplit("/", 1)[0]
        found.append(f"{folder}/{word}" if folder and "/" not in word else word)
    return found


def _output_value(text: str) -> list[str] | None:
    """The ``**Output:**`` value, with the list under an empty one or one that ends in a colon.

    ``None`` with no Output line.
    """
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = _OUTPUT_LINE_RE.match(line)
        if not m:
            continue
        value = line[m.end():].strip()
        if value and not value.endswith(":"):
            return [value]
        items: list[str] = []
        for rest in lines[i + 1:]:
            if _LIST_ITEM_RE.match(rest):
                items.append(_LIST_ITEM_RE.sub("", rest))
            elif items and rest[:1].isspace():
                items.append(rest.strip())
            elif rest.strip():
                break
        return [value, *items] if value else items
    return None


def write_targets(text: str, keep_locators: bool = False, *, task_file: Path | None = None) -> set | None:
    """Every path a task's ``**Output:**`` value can write, for a disjointness check.

    With ``task_file`` the fields copy beside it counts too, when it holds the task.

    Wider than ``output_paths``, which names the declared set: a conditional
    split pair written inside a span counts here, and so does a path written
    with no code span. ``None`` when no Output line exists. ``keep_locators``
    keeps a folder that only says where the named files go.
    """
    if task_file is not None:
        try:
            typed = _typed_targets(text, task_file)
        except _BROKEN as exc:
            raise ValueError(f"{task_file}: the fields copy beside this task holds a value of a wrong type: {type(exc).__name__}: {exc}. Build the plan again") from exc
        if typed is not None:
            return typed
    values = _output_value(text)
    if values is None:
        return None
    found = {path for value in values for span in _CODE_SPAN_RE.findall(value) for path in _span_targets(span)}
    outside = [_CODE_SPAN_RE.sub(" ", value) for value in values]
    if declares_no_output(text):  # a parenthetical there explains; it names no write
        outside = [_PARENTHETICAL_RE.sub(" ", value) for value in outside]
    words = [word for value in outside for word in _file_words(value)]
    found |= {word for word in words if "/" in word}
    if not found:
        found = set(words)
    found = {path for path in found if path.casefold() != "n/a"}
    return found if keep_locators else found - _locator_folders(found)


def _locator_folders(targets: set[str]) -> set[str]:
    """Folders that only say where the named files go, so they cover no write of their own.

    A folder is one when the set also holds a bare file name, or a file under it.
    An ``Outputs/`` folder is kept: it covers nothing (``folder_covers``).
    """
    files = [path for path in targets if not path.endswith("/")]
    bare = any("/" not in path for path in files)
    return {
        folder for folder in targets
        if folder.endswith("/") and not _is_outputs_folder(folder)
        and (bare or any(f"/{folder}" in f"/{path}" for path in files))
    }


def _is_outputs_folder(folder: str) -> bool:
    return folder.rstrip("/").rsplit("/", 1)[-1] == "Outputs"


def folder_covers(folder: str, path: str) -> bool:
    """Whether a write target with a trailing slash holds ``path``.

    ``Outputs/`` never does: every task writes its own report there.
    """
    return folder.endswith("/") and not _is_outputs_folder(folder) and f"/{folder}" in f"/{path}"


def _typed_targets(text: str, task_file: Path) -> Typed | None:
    """The targets of a task from the fields copy beside its file, or None when no copy of version 2 holds the task."""
    import scaffold_plan as sp
    import typed_surfaces
    from lint_gate_checks_verify import _lint_project_root
    from plan_edges import paths_of
    from render_rows import is_outputs_path
    path, context = Path(os.path.abspath(task_file)), SimpleNamespace()
    if fault := typed_surfaces.copy_fault(context, path.parent):
        file, line, reason = fault
        raise ValueError(f"{file}:{line}: this fields copy cannot be used, because {reason}. Build the plan again")
    if typed_surfaces.copy_of(context, path.parent) is None:
        return None
    typed = typed_surfaces.typed_task(context, path, text.splitlines())
    if typed is None:
        return None
    root = _lint_project_root(path.parent.parent.parent)
    up, found = {**typed.up, "config": None, "site": sp.Site(Path(os.path.abspath(root)), None, [])}, Typed()
    told = {}  # each path that the Output line shows, by its key

    def key(name):
        name = name.strip().replace("\\", "/")
        if is_outputs_path(posixpath.normpath(name)):
            name = f"{path.parent.as_posix()}/{name}"
        return sp._file_key(name, up)

    def add(name, folder=False, **parts):
        """A name that the run finds out, as in `docs/{fact:part}`, can be any file of its folder."""
        if (cited := _CITATION_RE.search(name)) and (above := name[:cited.start()].replace("\\", "/").rpartition("/")[0]):
            name, folder, parts = above, True, {}
        folder = folder or name.strip().endswith(("/", "\\"))
        found.add(Entry(f"{key(name)}/" if folder else key(name), **parts))

    for out in sp._rows(up["task"], "outputs"):
        if not sp._is_text(out.get("path")):
            continue
        goes = out.get("action") in ("delete", "move")  # it takes the whole file away
        section = "" if goes or not sp._is_text(out.get("section")) else " ".join(sp._plain_text(out["section"], up).split())
        source = "" if goes or not sp._is_text(out.get("names_from")) else re.sub(r"^\{?(?:fact:)?|\}$", "", out["names_from"].strip()).strip()
        told[_fold(key(out["path"]))] = None  # the spelling with a citation
        for one in paths_of(out["path"], up):
            told[_fold(key(one))] = one
            if source and (names := _names_of(sp._cited(f"fact:{source}", up, up["task"]))):
                for name in names:
                    add(name if sp._below(key(name), key(one)) else posixpath.join(key(one), name.replace("\\", "/")), section=section, names_from=source)
                continue
            split = [name for part in sp._split_paths({**out, "path": one}) for name in paths_of(part, up)]
            told.update((_fold(key(name)), None) for name in split)
            is_folder = bool(source) or one.endswith(("/", "\\"))
            add(one, is_folder, section=section, split=tuple(map(key, split)), names_from=source,
                endings=tuple(sp._spec_strings(out.get("endings"))) if is_folder else ())
            for name in split:
                add(name)
        if out.get("action") == "move" and sp._is_text(out.get("moved_from")):
            for name in paths_of(out["moved_from"], up):
                add(name)
    entries = tuple(found)
    line, spans = _line_paths(text, told, key)
    found.only_line = tuple(sorted(path for path in line if not any(_line_names(entry, path) for entry in entries)))
    if _output_value(text):
        found.only_copy = tuple(sorted(path for fold, path in told.items() if path and "{" not in path and fold not in spans
                                       and not any(paths_meet(fold, _fold(shown)) for shown in line)))
    found.update(found.only_line)
    found.update(takes_of(up, key))
    return found


def _line_paths(text: str, told, key) -> tuple[set[str], set[str]]:
    """(the paths of the Output line that no code span of a typed path covers, the typed paths that it shows), each from the project root."""
    if declares_no_output(text):
        return set(), set()
    values, shown, found = _output_value(text) or [], set(), set()
    has_span = any(_CODE_SPAN_RE.search(value) for value in values)
    for value in values:
        for span in _CODE_SPAN_RE.findall(value):
            if (fold := _fold(key(span))) in told:
                shown.add(fold)
            else:
                found.update(_span_targets(span))
        found.update(word for word in _file_words(_CODE_SPAN_RE.sub(" ", value)) if "/" in word or not has_span)
    found = {path for path in found - _locator_folders(found) if path.casefold() != "n/a" and not (path.endswith("/") and _is_outputs_folder(path))}
    keys = {f"{key(path)}/" if path.endswith("/") else key(path) for path in found}
    return {path for path in keys if _fold(path) not in told}, shown | {fold for fold in map(_fold, keys) if fold in told}


def _line_names(entry: Entry, path: str) -> bool:
    """A path of the Output line that names a typed target or a file below it. The line can leave folders out at the front."""
    if path.endswith("/"):
        return entry.path.endswith("/") and not entry.endings and _holds(_fold(entry.path), _fold(path))
    return paths_meet(_fold(entry.path), _fold(path)) or (entry.path.endswith("/") and _holds(_fold(entry.path), _fold(path)) and not _left_out(entry, path))


def _names_of(fact) -> list[str]:
    """The file names that the value of a fact holds, or [] when it names none."""
    value = (fact or {}).get("value")
    if isinstance(value, list):
        return value if all(isinstance(name, str) and name.strip() and not _CITATION_RE.search(name) for name in value) else []
    return _file_words(value) if isinstance(value, str) and not _CITATION_RE.search(value) else []


def target_paths(targets: set) -> set[str]:
    """The paths of a set of targets, without what the task takes."""
    return {target.path if isinstance(target, Entry) else target for target in targets if not isinstance(target, Take)}


def _fold(path: str) -> str:
    return path.rstrip("/").casefold()


def _holds(folder: str, path: str) -> bool:
    """A folder above a path. Both start at the project root."""
    return folder == "." and not path.startswith("../") or path.startswith(f"{folder}/")


def _left_out(folder: Entry, inner: Entry | str) -> bool:
    """The endings of a folder leave out a path below it, or each file of another folder."""
    from file_checks import has_ending
    path = inner if isinstance(inner, str) else inner.path
    if not folder.endings:
        return False
    if path.endswith("/"):
        others = inner.endings if isinstance(inner, Entry) else ()
        return bool(others) and not any(one.endswith(two) or two.endswith(one) for one in folder.endings for two in others)
    return bool(posixpath.splitext(path)[1]) and not has_ending(path, folder.endings)


def _section_name(entry: Entry) -> str:
    """The section of an entry without its marks."""
    from render_layers import _section
    return _section({"section": entry.section.replace("*", "")}).strip("\"'\u201c\u201d\u2018\u2019# ")


def _entries_meet(one: Entry, two: Entry) -> bool:
    first, second = _fold(one.path), _fold(two.path)
    if first == second:
        own, other = _section_name(one), _section_name(two)
        return not (own and other and own != other) and not (one.path.endswith("/") and two.path.endswith("/") and _left_out(one, two))
    return (_holds(first, second) and not _left_out(one, two)) or (_holds(second, first) and not _left_out(two, one))


def _plain_meets(entry: Entry, path: str) -> bool:
    """A path of an Output line can lack folders at its front, or have more of them."""
    def holds(folder, inner, is_folder):
        parts = folder.split("/")
        return f"/{folder}/" in f"/{inner}" or (is_folder and any(inner.startswith(f"{'/'.join(parts[k:])}/") for k in range(len(parts))))

    if path.endswith("/") and _is_outputs_folder(path):
        return False  # it says where a task writes its report
    own, other, is_folder = _fold(entry.path), _fold(path), entry.path.endswith("/")
    return (paths_meet(own, other) or holds(other, own, path.endswith("/"))
            or (holds(own, other, is_folder) and not _left_out(entry, path)))


def thing_of(take: Take) -> tuple | None:
    """A take in one spelling. A number series is known by its words, so `decision ids` and `the table of decisions` are one.

    A run over the whole tree gives None: it only reads, so two of them can stand side by side.
    """
    from plan_moving_rules import NO_NAME
    if take.kind == "whole tree run":
        return None
    if take.kind in FOLDERS:
        return take.kind, _fold(posixpath.normpath(normalise_path(take.place or take.name)))
    name = normalise_path(take.name).rstrip("/").lower()
    if take.kind == "number":
        words = {word.rstrip("s") for word in re.findall(r"[^\W_]+", name)} - NO_NAME - _SERIES_WORDS
        return take.kind, frozenset(words) or name
    return take.kind, name


def collides(one: Take, two: Take) -> bool:
    """Two tasks cannot take these two things at the same time."""
    mine, other = thing_of(one), thing_of(two)
    if one.kind in FOLDERS and two.kind in FOLDERS:
        return mine[1] == other[1] or _holds(mine[1], other[1]) or _holds(other[1], mine[1])
    return mine is not None and mine == other


def _in_tree(run: Take, target) -> bool:
    """A write goes into the tree that a task runs over, by the reading of ``plan_edges.py``. A plain path can lack the front of the tree."""
    from plan_edges import Out, Write, _runs_over, _shares, _whole
    path, endings = (target.path, target.endings) if isinstance(target, Entry) else (target, ())
    if run.kind != "whole tree run" or (isinstance(target, str) and path.endswith("/") and _is_outputs_folder(path)):
        return False
    key = _fold(posixpath.normpath(os.path.expanduser(path).replace("\\", "/")))
    out = Out(Write("", key, "new"), path, tuple(map(str.casefold, endings)))
    return any(_shares(use._replace(look=_whole(_fold(use.look.key))), out, None)
               or (isinstance(target, str) and use.look.key != "." and _plain_meets(Entry(f"{use.look.key}/"), path)) for use in _runs_over([run]))


def _files_of(targets: set) -> set[str]:
    return set(map(_fold, target_paths(targets)))


def _meet(one, two) -> bool:
    if isinstance(one, Take) and isinstance(two, Take):
        return collides(one, two)
    if isinstance(one, Take) or isinstance(two, Take):
        return _in_tree(one, two) if isinstance(one, Take) else _in_tree(two, one)
    if isinstance(one, Entry):
        return _entries_meet(one, two) if isinstance(two, Entry) else _plain_meets(one, two)
    if isinstance(two, Entry):
        return _plain_meets(two, one)
    return paths_meet(one, two) or folder_covers(one, two) or folder_covers(two, one)


def shared_writes(first: set, second: set) -> set:
    """The targets of ``first`` that meet a target of ``second``: one path, a folder that holds the other, one shared thing, or a write into the tree of a run."""
    both = _files_of(first) & _files_of(second)

    def is_told(one, two):
        """Both tasks write the file, so their two writes decide, and not a run that one of them starts."""
        return isinstance(one, Take) and not isinstance(two, Take) and bool(_files_of({two}) & both)

    return {one for one in first if any(not is_told(one, two) and not is_told(two, one) and _meet(one, two) for two in second)}


def declares_no_output(text: str) -> bool:
    """Whether the ``**Output:**`` value opens with ``none`` or ``n/a``."""
    values = _output_value(text)
    if not values:
        return False
    value = values[0].replace("`", "").replace("*", "").strip()
    return bool(_NO_OUTPUT_RE.match(value))


def overlap(candidate: set, running: dict[str, set]) -> dict[str, set]:
    """Candidate targets that meet a running task's target, only for tasks with at least one."""
    shared = {name: shared_writes(candidate, paths) for name, paths in running.items()}
    return {name: paths for name, paths in shared.items() if paths}


def empty_set_token(paths: list[Path], flag: str) -> tuple[list[Path], str | None]:
    """Map a sole ``none`` (any case) to the empty list.

    Returns the paths and ``None``, or the paths and an error line when ``none``
    sits beside other paths, because the caller cannot tell which was meant.
    """
    if not any(str(p).lower() == "none" for p in paths):
        return paths, None
    if len(paths) == 1:
        return [], None
    return paths, f"error: {flag} none is the empty set and cannot be combined with other paths"


def _cmd_overlap(args: argparse.Namespace) -> int:
    from plan_copies import check_folders, copies_of
    running, problem = empty_set_token(args.running, "--running")
    if problem:
        print(problem)
        return 2
    texts = {}
    for path in [args.candidate, *running]:
        try:
            texts[str(path)] = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            print(f"error: {path}: {exc}" if isinstance(exc, UnicodeDecodeError) else f"error: {exc}")
            return 2
    try:
        for folder in {Path(name).resolve().parent for name in texts}:
            if copies_of(folder):
                check_folders(folder.parent.parent)
        parsed = {name: write_targets(text, task_file=Path(name)) for name, text in texts.items()}
    except (OSError, ValueError) as exc:
        print(f"error: {exc}")
        return 2
    missing = [name for name, paths in parsed.items() if paths is None]
    if missing:
        for name in missing:
            print(f"error: no **Output:** line in {name}")
        return 2
    unread = [name for name, paths in parsed.items() if not paths and not isinstance(paths, Typed) and not declares_no_output(texts[name])]
    if unread:
        for name in unread:
            print(f"error: no output path parsed in {name}")
        return 2
    candidate = parsed.pop(str(args.candidate))
    print(f"candidate output paths: {len(target_paths(candidate))}")
    print(f"running tasks: {len(parsed)}, output paths: {sum(len(target_paths(p)) for p in parsed.values())}")
    for name, paths in {str(args.candidate): candidate, **parsed}.items():
        for side, single in (("the **Output:** line", getattr(paths, "only_line", ())), ("the fields copy", getattr(paths, "only_copy", ()))):
            for path in single:
                print(f"note: only {side} of {name} names {path}. Both sides count here. Make them agree")
    shared = overlap(candidate, parsed)
    if not shared:
        print("disjoint: no running task shares an output path")
        return 0
    for name, paths in shared.items():
        print(f"shared with {name}: {len(paths)}")
        for path in sorted(map(str, paths)):
            print(f"  {path}")
    return 1


def paths_meet(a: str, b: str) -> bool:
    """Equal, or one ends with the other on a path-component boundary."""
    if a == b:
        return True
    longer, shorter = (a, b) if len(a) > len(b) else (b, a)
    return longer.endswith("/" + shorter)


def typed_sizes(plan_dir: Path, project_root: Path, ids) -> dict[str, int]:
    """{path from the project root: its bytes behind the last of the tasks ``ids`` that writes it}, from the fields copies of a plan."""
    try:
        return _sizes_behind(plan_dir, project_root, ids)
    except _BROKEN as exc:
        raise ValueError(f"{plan_dir}: a fields copy of this plan holds a value of a wrong type: {type(exc).__name__}: {exc}. Build the plan again") from exc


def _sizes_behind(plan_dir, project_root, ids):
    import scaffold_plan as sp
    from parse_plans import EXEC_DIR_PREFIX, META_DIR_PREFIX
    from plan_fields import _plain, _walk, spec_from_copies
    from plan_sizes import _sizes, keep_sizes
    spec = spec_from_copies(plan_dir)
    if spec is None:
        return {}
    root, folder = Path(os.path.abspath(project_root)), Path(os.path.abspath(plan_dir))
    folder = folder.parent if folder.name.startswith((EXEC_DIR_PREFIX, META_DIR_PREFIX)) else folder
    # The walk looks for the Recovery files below this folder, which can have another name than the plan.
    config, spec["plan_name"] = {**(sp._found_config(root) or {}), "_plans_dir": folder.parent}, folder.name
    walk, last = list(_walk(spec, config, root)), {}
    keep_sizes(walk)
    ids = {name.replace("-META-", "-") for name in ids}  # the task files of a Meta plan leave the word out
    for up in (up for kind, _at, up in walk if kind == "task" and sp._numbered_id(up, up["task"]).replace("-META-", "-") in ids):
        for out in sp._rows(up["task"], "outputs"):
            for path in (out.get("path"), out.get("moved_from") if out.get("action") == "move" else None):
                if sp._is_text(path):
                    last[sp._file_key(_plain(path, up), up)] = (path, up["task"], path.endswith(("/", "\\")) or sp._is_text(out.get("names_from")))
    sizes = {key: (round(_sizes(walk, path, task, root, config)[0]), is_folder) for key, (path, task, is_folder) in last.items()}
    return {key: size for key, (size, is_folder) in sizes.items() if size or not is_folder}
