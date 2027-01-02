#!/usr/bin/env python3
"""Keep what each typed command printed, and compare the real things before and after the commands.

* `written_paths(copies, before=None)`: the files of the copies that a command made, changed or deleted, as paths from the project root. `before` is a
  `listing` of the copies, and the state that `make_copy` left when it is absent. A file with the same bytes as before is not changed, and a
  file that git ignores does not count.
* `real_things(repos, *, bodies_dir=None, abbrev="")`: a reading of `git status` of each real repository, of the settings file of the user and of the
  file list of the plugin cache. `changed_things(before, after)` names the paths in which two readings differ. It starts no write.
* `RealChange(paths)`: a real thing changed while the commands ran. `paths` holds the names.
* `read_files(command, *, copies, folder="", shell="bash")`: the files that a command reads, as sorted paths from the project root, an absent one too.
  None: nobody can list them. It lists those of `grep`, `wc` and `ls`, of a part that only reads a pipe, and of the two native tools. It leaves out `.git`.
* `tree_of(repos, *, bodies_dir=None, abbrev="")`: one hash over the commit and the changed and new files of the repositories.
* `real_texts(text, copies)`: a text with the real path of a repository for that of its copy, in the spelling that the text has.
* `store(session, records, *, folder, abbrev, repositories=None, typed=None, at="lint")`: write the run record of a session and return its path.
* `read_runs(folder, abbrev, session)`: the run record as a dict. None: it is absent, nobody can read it, or it has another format.

Both readings and the hash leave out the files of the bodies folder whose names begin with `{Abbrev}-`, because several authors write there.

The run record is `{Abbrev}-{session}-Runs.json`:

| Key | Holds |
|---|---|
| `version`, `session` | the number of this format, and the id such as `S01-02` |
| `repositories` | the commit of each repository, by its path from the project root |
| `records` | one record for each typed command |
| `counts` | `typed`, `ran`, `not_run` and `passed` |

A record holds `field`, `id`, `task`, `command`, `folder` and `shell`, each key of a result of `run_one`, `commit`, `date`, `files` or `tree`, `states` with one text per state,
and `not_run` with the reason or null. `writes` names the files that the command wrote. Above 64 KiB `output` and `errors` are cut, `cut` is true, `bytes`
keeps the full size, and `judged` is a hash over what the plan expected and the state of the task, because nobody can judge a cut text again.
`files` holds `[path, hash]` for each file that the command reads, and `absent` in place of the hash of an absent one. The run holds while this list is the same, a
commit or not. A command whose files nobody can list has `tree` in its place, the hash of `tree_of`, and runs again behind each change and each commit.

What nobody can see here: a second change of a file that `git status` names already, a program outside the repositories that changed, and a file that git
ignores. So neither a comparison nor `tree` speaks of them.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import filecmp
import hashlib
import json
import os
import re
import shlex
from pathlib import Path

from run_commands import _is_native
from run_copies import CopyError, _names, git, listing
from run_programs import _in_copies

VERSION = 1
MOST_KEPT = 64 * 1024
OWN_KEYS = {"version", "session", "repositories", "records", "counts"}
PASSES_PIPE = {"wc", "sort", "uniq", "head", "tail", "cut", "tr"}
QUOTED_RE = re.compile(r"""'[^']*'|"(?:\\.|[^"\\])*"|\\.""", re.DOTALL)


class RealChange(Exception):
    """A real thing changed while the commands ran. Nothing may be stored behind it."""

    def __init__(self, paths):
        self.paths = list(paths)
        super().__init__(f"these changed while the commands ran, so a command left its copy or somebody else wrote there: {', '.join(self.paths)}")


def from_root(path, root):
    """A path with slashes from the project root, or the full one when no relative path leads there."""
    try:
        return Path(os.path.relpath(path, root)).as_posix()
    except ValueError:
        return Path(path).as_posix()


# ---- what a command wrote

def written_paths(copies, before=None):
    """The files that changed in the copies, sorted, as paths from the project root."""
    first = listing(copies, first=True)
    before, now = first if before is None else before, listing(copies)
    found = [name for name in {*before, *now} if before.get(name) != now.get(name)]
    found = [name for name in found if not _is_same(name, first, before, now, copies)]
    ignored = _ignored(found, copies) if found else set()
    return sorted(from_root(name, copies.root) for name in found if name not in ignored)


def _is_same(name, first, before, now, copies):
    """A command wrote the bytes that stood there already."""
    if name not in first or name not in now or before.get(name) != first[name] or not isinstance(now[name][0], int):
        return False
    try:
        return filecmp.cmp(name, copies.place(name), shallow=False)
    except OSError:
        return False


def _ignored(names, copies):
    """The names that git ignores. The real repository answers, because a command may have changed the `.git` folder of the copy."""
    found, names = set(), set(names)
    for name in names:  # a cache of a test runner brings a rule that hides all of it
        place = copies.place(name)
        top = max((copy for copy in copies.values() if place.is_relative_to(copy)), key=lambda copy: len(copy.parts))
        for above in place.parents:
            if above == top:
                break
            if f"{(Path(name).parents[place.parents.index(above)]).as_posix()}/.gitignore" in names and _hides_all(above / ".gitignore"):
                found.add(name)
                break
    left = [name for name in names if name not in found]
    for repo in sorted(copies, key=lambda repo: -len(repo.parts)):
        own = [name for name in left if Path(name).is_relative_to(repo)]
        left = [name for name in left if name not in own]
        below = [Path(name).relative_to(repo).as_posix() for name in own]
        if below:
            data = b"".join(os.fsencode(name) + b"\0" for name in below)
            hit = set(_names(git(repo, "check-ignore", "-z", "--stdin", fails=False, data=data) or b""))
            found.update(name for name, short in zip(own, below, strict=True) if short in hit)
    return found


def _hides_all(path):
    try:
        lines = [line.strip() for line in path.read_text(encoding="utf-8", errors="replace").splitlines()]
    except OSError:
        return False
    return next((line for line in lines if line and not line.startswith("#")), "") == "*"


# ---- the real things

def _own_files(repo, bodies_dir, abbrev):
    """A test for a path of a repository: an author writes this file in the bodies folder."""
    bodies = Path(os.path.realpath(bodies_dir)) if bodies_dir else None
    if bodies is None or not abbrev or not bodies.is_relative_to(repo):
        return lambda name: False
    above = "" if bodies == repo else f"{bodies.relative_to(repo).as_posix()}/"
    front = f"{above}{abbrev}-"
    return lambda name: os.path.normcase(name).startswith(os.path.normcase(front)) and "/" not in name[len(front):]


def _status(repo, bodies_dir, abbrev):
    """{path: the two letters of git} for each changed and each new file of a real repository."""
    skips = _own_files(repo, bodies_dir, abbrev)
    rows = _names(git(repo, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all"))
    return {row[3:]: row[:2] for row in rows if not skips(row[3:])}


def _hash(path):
    """The hash of the bytes of a file, `absent` or `unread`."""
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except (FileNotFoundError, NotADirectoryError):
        return "absent"
    except OSError:
        return "unread"


def real_things(repos, *, bodies_dir=None, abbrev=""):
    from install_check import default_config_dir
    found, home = {}, Path(os.path.abspath(default_config_dir()))
    for repo in repos:
        found.update({(Path(repo) / name).as_posix(): letters for name, letters in _status(Path(repo), bodies_dir, abbrev).items()})
    found[(home / "settings.json").as_posix()] = _hash(home / "settings.json")
    cache = home / "plugins" / "cache"
    for above, _folders, names in os.walk(cache):
        found.update(dict.fromkeys(((Path(above) / name).as_posix() for name in names), "there"))
    return found


def changed_things(before, after):
    return sorted(name for name in {*before, *after} if before.get(name) != after.get(name))


def commit_of(repo):
    """The commit of a repository, or an empty text before the first one."""
    return os.fsdecode(git(repo, "rev-parse", "--verify", "--quiet", "HEAD", fails=False) or b"").strip()


def tree_of(repos, *, bodies_dir=None, abbrev=""):
    whole = hashlib.sha256()
    for repo in sorted(map(Path, repos)):
        skips = _own_files(repo, bodies_dir, abbrev)
        rows = [f"{repo.as_posix()} {commit_of(repo)}"]
        rows += [f"{letters} {name} {_hash(repo / name)}" for name, letters in sorted(_status(repo, bodies_dir, abbrev).items())]
        staged = _names(git(repo, "diff", "--cached", "--raw", "-z", "--no-renames", "--no-abbrev", "--no-ext-diff", fails=False) or b"")
        rows += [f"{row} {name}" for row, name in zip(staged[::2], staged[1::2], strict=False) if not skips(name)]
        whole.update("".join(f"{row}\0" for row in rows).encode("utf-8", errors="surrogateescape"))
    return whole.hexdigest()


# ---- the names of the copies in a text

def real_texts(text, copies):
    for repo, copy in sorted(copies.items(), key=lambda pair: -len(pair[1].parts)):
        front, parts = copy.anchor.rstrip("\\/"), copy.parts[1:]
        drive = rf"(?:{re.escape(front)}|(?P<msys>/{re.escape(front[:1])}))" if re.fullmatch(r"[A-Za-z]:", front) else re.escape(front)
        wanted = drive + "".join(r"[\\/]+" + re.escape(part) for part in parts)

        def swap(match, repo=repo):
            real = repo.as_posix()
            if match.groupdict().get("msys"):
                return f"/{real[0].lower()}{real[2:]}" if real[1:2] == ":" else real
            return real.replace("/", "\\\\" if "\\\\" in match[0] else "\\") if "\\" in match[0] else real
        text = re.sub(rf"{wanted}(?![\w-]|\.\w)", swap, text, flags=re.IGNORECASE if os.name == "nt" else 0)
    return text


# ---- the run record

def runs_path(folder, abbrev, session):
    return Path(folder) / f"{abbrev}-{session}-Runs.json"


def read_runs(folder, abbrev, session):
    try:
        data = json.loads(runs_path(folder, abbrev, session).read_bytes().decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    sound = isinstance(data, dict) and data.get("version") == VERSION and isinstance(data.get("records"), list)
    return data if sound and all(isinstance(row, dict) for row in data["records"]) else None


def _kept(text):
    """The start of a text that fits, whole signs only."""
    data = str(text).encode("utf-8", errors="replace")
    return str(text) if len(data) <= MOST_KEPT else data[:MOST_KEPT].decode("utf-8", errors="ignore")


def _cut(record):
    short = {key: _kept(record.get(key) or "") for key in ("output", "errors")}
    return {**record, **short, "cut": True} if any(short[key] != (record.get(key) or "") for key in short) else record


def store(session, records, *, folder, abbrev, repositories=None, typed=None, at="lint"):
    """Write the record whole. At `lint` only the keys of this format stay. Later each other key of the file stays too."""
    from atomic_replace import write_text_atomic
    records = [_cut(record) for record in records]
    ran = [record for record in records if not record.get("not_run")]
    passed = [record for record in ran if record.get("states") and all(told == "passed" for told in record["states"].values())]
    old = {} if at == "lint" else read_runs(folder, abbrev, session) or {}
    data = {**{key: value for key, value in old.items() if key not in OWN_KEYS}, "version": VERSION, "session": session, "repositories": repositories or {}, "records": records,
            "counts": {"typed": len(records) if typed is None else typed, "ran": len(ran), "not_run": len(records) - len(ran), "passed": len(passed)}}
    path = runs_path(folder, abbrev, session)
    write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True).encode("utf-8", errors="replace").decode("utf-8") + "\n")
    return path


# ---- the files that a command reads

def read_files(command, *, copies, folder="", shell="bash"):
    from lint_gate_notes import shell_stages
    place = copies.place(Path(copies.root, folder or "."))
    if place is None or not place.is_dir():
        return None
    try:
        if _is_native(command):
            found = _native_files(command, place, copies)
        elif str(shell).strip().lower().removesuffix(".exe") in ("pwsh", "powershell"):
            return None
        else:
            text = _in_copies(command, copies)
            stages = shell_stages(text) if not re.search(r"`|\$[\w({]|<\(|<<", _unquoted(text)) else None
            if not stages or not stages[0]:
                return None
            found = set()
            for k, stage in enumerate(stages[0]):
                own = _stage_files(stage, place, piped=k > 0 and not stages[1])
                if own is None:
                    return None
                found |= own
    except (OSError, ValueError, RecursionError, CopyError):
        return None
    if found is None:
        return None
    names = set()
    for path in found:
        real = _real_of(Path(os.path.abspath(path)), copies)
        if not any(part.lower() == ".git" for part in real.parts):
            names.add(from_root(real, copies.root))
    return sorted(names)


def _real_of(path, copies):
    """The real path for a path of a copy. Any other path stays."""
    above = max((pair for pair in copies.items() if path.is_relative_to(pair[1])), key=lambda pair: len(pair[1].parts), default=None)
    return path if above is None else above[0] / path.relative_to(above[1])


def _native_files(command, place, copies):
    from lint_gate_glob_tool import parse_glob_call, run_glob_call
    from lint_gate_grep_tool import grep_call_files, parse_grep_call
    from lint_verification_gates import resolve_argv
    words, _told = resolve_argv(_in_copies(command, copies))
    if not words or re.match(r"\s*\w+\s*\(", command):
        return None
    words = [word for word in words if not word.startswith("head_limit=")]
    is_glob = words[0] == "Glob"
    params, _told = (parse_glob_call if is_glob else parse_grep_call)(words)
    if params is None:
        return None
    target = Path(os.path.abspath(place / (params["path"] or ".")))
    if not target.exists() or not any(target.is_relative_to(own) for own in copies.values()):
        return {target}
    if is_glob:
        done, _told = run_glob_call(params, cwd=place, limit=None)
        found = {place / line for line in done["stdout"].splitlines() if line.strip()} if done else None
        return found or None  # an empty list does not say what the tool looked at
    files, told = grep_call_files(words, cwd=place)
    return None if told else set(files)


def _stage_files(stage, place, piped):
    """The files of one command of a line, or None. A command behind a pipe may read this pipe alone."""
    from lint_gate_grep_tool import _shell_expand, shell_grep_files
    from lint_verification_gates import _gate_read_paths
    from typed_gates import ExtractedCommand
    split = _without_redirects(stage)
    if split is None:
        return None
    argv, inputs = ([shlex.split(word)[0] for word in words] for words in split)
    argv = argv[1:] if argv[:1] == ["!"] else argv
    if not argv:
        return None
    rows = _gate_read_paths(ExtractedCommand(file="", path=Path(), line=0, block="", command=shlex.join(argv)), place)
    if not rows:
        plain = [word for word in argv[1:] if not re.match(r"-|\+?\d+$", word)]
        reads_pipe = argv[0] == "tr" or (argv[0] == "grep" and len(plain) <= 1) or (argv[0] in PASSES_PIPE and not plain)
        if not reads_pipe or not (piped or inputs):
            return None
        return {place / name for name in inputs}
    found, there = {place / name for name in inputs}, 0
    for path, admits in rows:
        names = _shell_expand(from_root(path, place), place)
        if names is None:
            return None
        for full in (place / one for one in names):
            if full.is_dir():
                below = [Path(above, one) for above, _folders, files in os.walk(full) for one in files]
                below = [one for one in below if admits is None or admits(one.relative_to(full).as_posix())]
                found.update(below)
                there += len(below)
            else:
                found.add(full)
                there += full.exists()
    if argv[0] == "grep" and shell_grep_files(argv, cwd=place, text=shlex.join(argv))[0] != there:
        return None
    return found


def _unquoted(text):
    """A shell text without its quoted parts. What a shell replaces between double quotes stays."""
    return QUOTED_RE.sub(lambda part: "".join(re.findall(r"\\.|(\$[\w({]|`)", part[0], re.DOTALL)) if part[0][0] == '"' else "", text)


def _without_redirects(stage):
    """(the words of a command as they are typed, the files behind `<`), or None when nobody can tell them apart. A quoted sign is a text."""
    from lint_gate_notes import _split
    kept, inputs, rest = [], [], iter(_split(stage))
    for word in rest:
        typed = stage[word.start:word.end]
        form = re.fullmatch(r"(?:\d*|&)(>>?|<)(.*)", typed, re.DOTALL) if word.kind == "redirect" else None
        if form is None:
            if re.search(r"[<>]", _unquoted(typed)):
                return None
            kept.append(typed)
            continue
        behind = None if form[2] else next(rest, None)
        target = form[2] or (stage[behind.start:behind.end] if behind else "")
        if not target or target[0] in "<>(" or (form[1] == "<" and target[0] == "&"):
            return None
        if form[1] == "<":
            inputs.append(target)
    return kept, inputs



def file_hashes(paths, copies):
    held = copies.cache.setdefault("hashes", {})
    found = []
    for path in paths:
        if path not in held:
            place = copies.place(Path(copies.root, path))
            try:
                held[path] = hashlib.sha256(place.read_bytes()).hexdigest()[:16] if place and place.is_file() else "ignored" if _is_ignored(path, copies) else "absent"
            except OSError:
                held[path] = "unread"
        if held[path] != "ignored":
            found.append([path, held[path]])
    return found


def _is_ignored(path, copies):
    """The real repository ignores a path."""
    full = Path(os.path.abspath(Path(copies.root, path)))
    repo = max((repo for repo in copies if full.is_relative_to(repo) and full != repo), key=lambda repo: len(repo.parts), default=None)
    return repo is not None and git(repo, "check-ignore", "-q", "--", str(full), fails=False) is not None
