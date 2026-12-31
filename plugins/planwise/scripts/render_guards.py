"""The checks that a task left other things alone: the protected files and the line ends of each file it writes.

`render_checks.py` puts `guard_checks` into `CHECK_SOURCES`, so this module imports that script only inside its functions.

* `guard_checks(env, up)` returns the rows of `protected_checks` and behind them those of `line_end_checks`. Each command runs from the project
  root in bash, and its After value is compared with its Before value.
* `protected_checks(env, up)` writes `tree_pin.py digest` for the paths of `untouched`, one command for each repository. A path that git does not list, because
  it ignores the path, keeps its own data there or has no repository around it, gets `cksum` instead. Git answers that question on the disk of today.
  A path that a task of the same layer writes gets a line with the owner and no command, and so does a folder that holds the files of the session.
* `line_end_checks(env, up)` writes `byte_tally.py --class-only` for the text and code files of `outputs`. All edited and moved files share one command
  in both blocks, and all created files one in the After block. An output with a condition or a split, and a folder, has a command of its own.
  When a file moves, the command prints numbers instead of paths, so the two outputs are equal text on correct work.

What it cannot see: a task of the same layer that changes a protected file and names it nowhere, a file that git ignores inside a protected folder with
listed files, and a binary file with an unknown ending that does not exist yet.
"""

import os
import posixpath
import re
import shlex
import sys
from collections import namedtuple
from pathlib import Path

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from render_rows import is_outputs_path, plan_text, printed_ids, session_dir, task_id
from render_tables import _joined, code

OPEN_RE = re.compile(r"\{(?:census|link|fact|claim):")  # a value that nobody knows before the run
SAME = "the lines of the Before block"


def guard_checks(env, up):
    """A source of `CHECK_SOURCES`: the hash of the protected paths and the line ends of the written files."""
    return [*protected_checks(env, up), *line_end_checks(env, up)]


def _paths(value, env, up):
    """The paths that a value names. The citation of a value of the run reads as the runner fills it."""
    from plan_edges import paths_of
    place = task_id(env.spec, env.sprint, env.session, env.task)
    return [plan_text(path, env.typed_plan, f"{place}, `path`", env.project_root, True, env.typed_task) if OPEN_RE.search(path) else path for path in paths_of(value, up)]


def _shown(path):
    return code(" ".join(path.split()))


def _word(path, env):
    """A path as one word of bash. A path that is one value of the run can be a list, so it stands without quotes."""
    from render_checks import shell_word
    path = path.replace("\\", "/")
    return path if re.fullmatch(r"\{(?:census|link|fact|claim):[^{}]+\}", path) else shell_word(path, env)


def _compared(name, before, after, early, late, fails, env, *, more=(), when=""):
    """The rows of a check whose After value is compared with its Before value: one row, or two when each block has a command of its own."""
    from render_checks import Row, _built_place, check_row
    more = [*more, *_built_place(env)]
    first = check_row(name, before, [early], more=more).before
    second = check_row(name, after, late, fails=fails, more=[("when", when), *more]).after
    return [Row(before, first, second)] if before == after else [Row(before, first, None), Row(after, None, second)]


# ---------------------------------------------------------------- the protected paths

def _peers(env, up):
    """The names around each other task of the same layer."""
    from render_order import layers
    from scaffold_plan import _rows
    own = env.task["number"]
    layer = next((numbers for numbers in layers(env.session["tasks"]).values() if own in numbers), [])
    return [{**up, "task": task} for task in _rows(up["session"], "tasks") if task.get("number") in layer and task.get("number") != own]


def _is_listed(full, repository):
    """`tree_pin.py digest` can watch a path: git does not ignore it, and lists a file below a folder that holds one."""
    from plan_fields import _git
    rel = Path(os.path.relpath(full, repository)).as_posix()
    if ".git" in rel.split("/"):
        return False
    if rel == ".":
        return True
    if _git(repository, "check-ignore", "-z", "--stdin", text=f"{rel}\0" + ("" if full.is_file() else f"{rel}/\0")):
        return False
    if not full.is_dir() or not any(files for _above, _below, files in os.walk(full)):
        return True
    return _git(repository, "--literal-pathspecs", "ls-files", "-z", "-c", "-o", "--exclude-standard", "--", rel) != []


def _watched(path, key, env, up):
    """(the word of `--repo`, the word of the path) for the digest of a path, or (None, its word) when git cannot answer for it."""
    from plan_fields import _from_root, repository_of
    root, word = up["site"].root, _word(path if is_outputs_path(path) or path.startswith("~") else key, env)
    if OPEN_RE.search(key):
        return ".", word
    full = Path(os.path.abspath(root / os.path.expanduser(key)))
    repository = repository_of(full)
    if repository is None or not _is_listed(full, repository):
        return None, word
    if repository == repository_of(root):
        return ".", word
    if is_outputs_path(path):  # the folder of the plan is known only at the run
        return '"{run:plan_root}"', shlex.quote(f"{session_dir(env.sprint, env.session)}/{path}")
    return shlex.quote(_from_root(repository, root)), shlex.quote(_from_root(full, repository))


def protected_checks(env, up):
    """The rows on the paths of `untouched`: one command for each repository, and a line for each path without a check."""
    from plan_edges import Use, _outs, _shares, _whole
    from render_checks import Row
    from scaffold_plan import _below, _file_key, _is_text, _numbered_id, _rows
    found = {}
    for row in _rows(up["task"], "untouched"):
        for path in _paths(row["path"], env, up) if _is_text(row.get("path")) else ():
            found.setdefault(_file_key(path, up), path)
    if not found:
        return []
    root, session = up["site"].root, posixpath.dirname(_file_key("Outputs", up))
    outs = [(name, out) for peer in _peers(env, up) for name in [_numbered_id(peer, peer["task"])] for out in _outs(peer, name)]
    groups, told = {}, []
    for key, path in found.items():
        owners = list(dict.fromkeys(printed_ids(name, env.typed_plan) for name, out in outs if _shares(Use(_whole(key), path), out, root)))
        if owners:
            does, last = ("writes", "That task owns") if len(owners) == 1 else ("write", "Those tasks own")
            told.append(f"Protected: {_shown(path)} has no check here, because {_joined(owners)} {does} there in the same layer. {last} the change.")
        elif key == "." or _below(session, key) is not None:
            told.append(f"Protected: {_shown(path)} has no check here, because the run writes its own files there. Compare the other files below it by hand.")
        else:
            plain = posixpath.normpath(path.replace("\\", "/"))
            repository, word = _watched(plain, key, env, up)
            groups.setdefault(repository, []).append(word)
    rows = []
    for repository, words in groups.items():
        files = " ".join(words)
        command = (f"find -H {files} -type f -print0 | xargs -0 cksum | LC_ALL=C sort" if repository is None
                   else f'python -B "{{plugin_root}}/scripts/tree_pin.py" digest --repo {repository} -- {files}')
        rows += _compared(f"protected {len(rows) + 1}", command, command, "exit 0", ["exit 0", SAME], "a file that changed", env)
    return [*rows, *(Row(None, None, line) for line in told)]


# ---------------------------------------------------------------- the line ends

CLASS = 'python -B "{plugin_root}/scripts/byte_tally.py" --class-only'
OTHER_ENDS = "a file with other line ends"
NEW_LINES = "`none` may become `crlf` or `lf`"
# Files that hold no lines, although `path_kind` takes an unknown ending for code.
BINARY_ENDINGS = {".7z", ".avif", ".bin", ".bmp", ".bz2", ".class", ".dat", ".db", ".dll", ".dmg", ".doc", ".docx", ".dylib", ".eot", ".exe", ".gz", ".iso", ".jar", ".mov",
                  ".mp3", ".mp4", ".msi", ".npy", ".npz", ".o", ".obj", ".ods", ".odt", ".ogg", ".otf", ".parquet", ".pickle", ".pkl", ".ppt", ".pptx", ".pyc", ".rar", ".so",
                  ".sqlite", ".sqlite3", ".tar", ".tgz", ".tif", ".tiff", ".ttf", ".wasm", ".wav", ".webm", ".webp", ".whl", ".woff", ".woff2", ".xls", ".xlsx", ".xz", ".zip", ".zst"}

# A file or a folder that the task writes: `old` is its path before the work, or None for a new one, and `line_ends` the typed class or None.
Written = namedtuple("Written", "path old line_ends out")


def _holds_lines(path, up):
    """A text or code file. The disk of today can show a zero byte, as git does to find a binary file."""
    from scaffold_plan import _file_key, path_kind
    if path_kind(path) not in ("text", "code") or Path(path).suffix.lower() in BINARY_ENDINGS:
        return False
    try:
        with open(up["site"].root / os.path.expanduser(_file_key(path, up)), "rb") as handle:
            return b"\0" not in handle.read(8000)
    except (OSError, ValueError):  # it does not exist yet
        return True


def _written(env, up):
    """[Written] for each file and folder of `outputs`, each one once. The new place of a move and a new file win over an edit of the same path."""
    from scaffold_plan import _file_key, _is_text, _rows
    found = {}
    for out in _rows(up["task"], "outputs"):
        action = out.get("action")
        if not _is_text(out.get("path")) or action not in ("create", "edit", "move"):
            continue
        paths = _paths(out["path"], env, up)
        olds = _paths(out["moved_from"], env, up) if action == "move" and _is_text(out.get("moved_from")) else paths if action == "edit" else []
        olds = olds if len(olds) == len(paths) else [olds[0] if olds else None] * len(paths)
        for path, old in zip(paths, olds, strict=True):
            path, old = path.replace("\\", "/"), old and old.replace("\\", "/")
            ends = out["line_ends"] if out.get("line_ends") in ("crlf", "lf") else None
            key, other = _file_key(path, up), found.get(_file_key(path, up))
            if other is None or (action != "edit" and other.path == other.old):
                found[key] = Written(path, old, ends or (other.line_ends if other else None), out)
            elif ends and not other.line_ends:
                found[key] = other._replace(line_ends=ends)
    return list(found.values())


def line_end_checks(env, up):
    """The rows on the line ends of the files that the task writes."""
    from render_checks import SPLITS, check_row
    from scaffold_plan import _is_text, _split_paths
    place = f"{task_id(env.spec, env.sprint, env.session, env.task)}, `outputs`, `when`"
    kept, new, folders, parts = {}, {}, [], []
    for one in _written(env, up):
        when = plan_text(one.out["when"], env.typed_plan, place, env.project_root, task=env.typed_task) if _is_text(one.out.get("when")) else ""
        if one.path.endswith("/"):
            folders.append((one, when))
            continue
        pieces = [part for part in _split_paths({**one.out, "path": one.path}) if _holds_lines(part, up)]
        if pieces:
            parts.append((one, pieces, " and ".join(filter(None, (when, SPLITS)))))
        if _holds_lines(one.path, up) and (one.old is None or _holds_lines(one.old, up)):
            # An edited file stands there without its condition too. A split takes the whole file away.
            at_all = "" if one.old == one.path else when
            condition = " and ".join(filter(None, (at_all, f"the task does not split {one.path}" if pieces else "")))
            (new if one.old is None else kept).setdefault(condition, []).append(one)
    rows, count = [], 0

    def name():
        nonlocal count
        count += 1
        return f"line ends {count}"

    def created(command, expect, when, more=()):
        from render_checks import _built_place
        rows.append(check_row(name(), command, expect, fails="a file with mixed line ends", more=[("when", when), *more, *_built_place(env)], before=False, measured=False))

    for when, files in sorted(kept.items(), key=lambda row: bool(row[0])):
        rows += _kept_rows(name(), files, when, env)
    for when, files in sorted(new.items(), key=lambda row: bool(row[0])):
        created(f"{CLASS} {' '.join(_word(one.path, env) for one in files)}", ["exit 0"], when)
    for one, pieces, when in parts:
        source = [] if one.old is None else [f"{one.line_ends} in each line"] if one.line_ends else [f"the class that the Before block shows for {one.old}, in each line"]
        created(f"{CLASS} {' '.join(_word(part, env) for part in pieces)}", ["exit 0", *source], when)
    for one, when in folders:
        finds = _find(one, env)
        if finds is None:
            continue
        more = [("files", _listed(one.out, env, up))]
        if one.old is None:
            created(finds[1], ["exit 0", "or a `mixed` line only for a file that the task does not write"] if more[0][1] else ["exit 0"], when, more)
            continue
        late = [f"{one.line_ends} in each line of a file that the task writes"] if one.line_ends else [SAME, "and no `mixed` in a new line", NEW_LINES]
        rows += _compared(name(), *finds, "a line for each file", late, OTHER_ENDS, env, more=more, when=when if one.old != one.path else "")
    return rows


def _kept_rows(name, files, when, env):
    """The rows of the edited and the moved files with one condition."""
    before, after = (f"{CLASS} {' '.join(_word(path, env) for path in paths)}" for paths in ([one.old for one in files], [one.path for one in files]))
    has_moved = before != after
    if has_moved:  # the number of the file and its class
        before, after = (f"{command} | grep -onE '[a-z]+$'" for command in (before, after))
    typed = [f"`{n}:{one.line_ends}` for {one.path}" if has_moved else f"`{one.path} {one.line_ends}`" for n, one in enumerate(files, 1) if one.line_ends]
    if len(typed) == len(files):
        late = typed
    else:
        # A file that was mixed before the work ends the command with 1 also when the task left its line ends alone.
        late = [SAME, *(f"but {text}" for text in typed), *([] if has_moved else ["also with exit 1"]), NEW_LINES]
    return _compared(name, before, after, "a line for each file", late, OTHER_ENDS, env, when=when)


def _find(one, env):
    """(the Before command, the After command) over the files below a folder, or None when it gets no file with lines.

    A new folder keeps the exit code of the script. A moved one prints the name of each file without its folder."""
    from scaffold_plan import _spec_strings, path_kind
    has_moved = one.old is not None and one.old != one.path
    endings = [ending for ending in _spec_strings(one.out.get("endings")) if ending == "none" or (path_kind(f"x{ending}") in ("text", "code") and ending.lower() not in BINARY_ENDINGS)]
    if not endings and not has_moved:
        return None
    names = " -o ".join("! -name '*.*'" if ending == "none" else f"-name {shlex.quote(f'*{ending}')}" for ending in endings)
    names = f" \\( {names} \\)" if len(endings) > 1 else f" {names}" if names else ""
    tail = " | grep -oE '[^/]+$' | LC_ALL=C sort" if has_moved else "" if one.old is None else " | LC_ALL=C sort"
    return tuple(f"find {_word(path, env)} -type f{names} -print0 | xargs -0 {CLASS}{tail}" for path in (one.old or one.path, one.path))


def _listed(out, env, up):
    """The names of the files that the task writes into a folder, from `names_from`, or ""."""
    from scaffold_plan import _is_text
    if not _is_text(out.get("names_from")):
        return ""
    name = out["names_from"].strip()
    place = f"{task_id(env.spec, env.sprint, env.session, env.task)}, `names_from`"
    return plan_text(name if name.startswith("{") else f"{{fact:{name}}}", env.typed_plan, place, up["site"].root, task=env.typed_task)
