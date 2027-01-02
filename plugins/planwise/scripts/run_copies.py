#!/usr/bin/env python3
"""Copy today's repositories into a scratch folder, so that a command of a plan can harm nothing.

* `open_copies(repos, *, root)`: a context manager. It makes one copy per repository, yields them as `Copies` and removes them at its end, behind
  an error and a stop of the user too. Behind a kill the scratch folder stays, and no later call removes it.
* `make_copy(repo, *, scratch, base=None)`: the path of one copy below a scratch folder of this process, at the place that the repository has below `base`.
* `restore_copies(copies)`: put each copy, and the two folders that stand in for the home and the temp folder, back to the state that `make_copy`
  and `open_copies` left. An error names a folder that is no copy of this process, and a file that nobody can bring back.
* `listing(copies, first=False)`: {the real path of a file: its stamp} for the copies as they are now, or as they were made. It leaves out the files of git.
* `child_environment(copies)`: the variables of a command that runs in a copy.
* `git(folder, *args)`: what one git call of these scripts prints. It starts without the inherited variables that begin with `GIT_`.
* `_inside(path, scratch)`: the path to write to. Each write and each removal in a scratch folder goes through it.
* `_free(copies, key, field)`: the same for a path from the project root, which may not lead out of a copy or into `.git`. `_put(copies, files, field)` writes files there.
* `_remove(path, scratch, notes=None, *, entry=False)`: the one function that removes. With `entry` a link at the path itself goes, and its target stays.

A copy holds the commit, the branches, the tags and the index of its repository, and each tracked or untracked file byte for byte. It has a
`.git` folder of its own, no remote and no hook, and it reads the objects of the real repository. `git status --porcelain` prints the same there.
Each state of a repository:

| State | In the copy |
|---|---|
| a linked worktree | a `.git` folder of its own |
| staged, changed, new and deleted files | the same |
| a file that git ignores, an empty folder | absent |
| a repository inside another one | a copy of its own when `repos` names it, else left out with a note |
| a submodule | left out with a note |
| a linked file | a file with the bytes of its target, and a note |
| a linked folder, a link without a target | left out with a note |

The one way to remove refuses, and then removes nothing: a path outside a scratch folder of this process, a link or a path below one, and a path
that is or holds a real repository. A link that a command left in a copy goes as an entry, and its target stays. A file that is still open
is tried again, and then a note names the folder.

`restore_copies` starts no git and trusts nothing in a copy, because a command may have changed the `.git` folder of it. It removes each entry that was
not there or has another stamp, and takes the file from the real repository again. The files of `.git` stand in the memory of this process.

What nobody can see here: a second name (a hard link) that a command gives to a real file, and a process that still writes while the removal runs.
On Windows also a file that a command changed while it kept the size and the time of it.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import contextlib
import os
import re
import shutil
import site
import stat
import subprocess
import tempfile
import time
from pathlib import Path

from recovery_surfaces import is_link

# No command gets these. Without a key a paid call that a script hides fails.
DROPPED = {"CLAUDE_CONFIG_DIR", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "GH_TOKEN", "GITHUB_TOKEN",
           # These four name folders of the real home, and without them a program takes the scratch one.
           "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME",
           "SSH_AUTH_SOCK", "SSH_ASKPASS"}  # the keys of the user
# A port of this machine at which nobody answers. A program that follows these variables reaches no other machine, and still a server of this one.
CLOSED = "http://127.0.0.1:9"
PROXIES = {**dict.fromkeys(("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"), CLOSED), "NO_PROXY": "localhost,127.0.0.1,::1"}
# The folders and files in which programs keep their logins, below the scratch home.
LOGINS = {"GH_CONFIG_DIR": ".config/gh", "DOCKER_CONFIG": ".docker", "NPM_CONFIG_USERCONFIG": ".npmrc",
          **({"APPDATA": "AppData/Roaming", "LOCALAPPDATA": "AppData/Local"} if os.name == "nt" else {})}
# The settings of git that decide how a file reads. The scratch home lacks those of the user, so each copy holds them itself.
KEPT_SETTINGS = re.compile(r"core\.(?:autocrlf|eol|safecrlf|filemode|symlinks|ignorecase|precomposeunicode|sparsecheckout|sparsecheckoutcone|excludesfile|attributesfile)|filter\..*")
TRIES, PAUSE = 6, 0.25  # the tries of a removal, and the seconds between two of them

_MADE = set()  # the scratch folders of this process
_REAL = set()  # the repositories that this process copied
_COPIED = {}  # {the path of a copy: its `_Made`}
# A commit needs a name, and no command gets a variable of git. The empty helper drops that of the machine, and `false` ends each call of ssh.
GIT_CONFIG = b"[user]\n\tname = Plan Check\n\temail = plan-check@example.invalid\n[credential]\n\thelper =\n[core]\n\tsshCommand = false\n"


class CopyError(Exception):
    """A copy cannot be made, or a path is not free for a write or a removal. No command may run behind it."""


class Copies(dict):
    """{the real path of a repository: the path of its copy}.

    `root` is the project root and `scratch` the folder of this process. `home` and `temp` stand in place of the folders of the user. `notes`
    holds a line for each thing that a copy lacks. `cache` belongs to the scripts that read the copies.
    """

    def __init__(self, root, scratch):
        super().__init__()
        self.root, self.scratch, self.notes, self.cache = root, scratch, [], {}
        self.home, self.temp = scratch / "home", scratch / "tmp"

    def place(self, path):
        """The path in the copies for a full path in a real repository or in the scratch folder, or None for any other path."""
        full = Path(os.path.abspath(path))
        if full.is_relative_to(self.scratch):
            return full
        above = max((repo for repo in self if full.is_relative_to(repo)), key=lambda repo: len(repo.parts), default=None)
        return None if above is None else self[above] / full.relative_to(above)


# ---- the rules that keep the real tree safe

def _inside(path, scratch):
    """The full path for a write or a removal below a scratch folder of this process. A link at it or above it, and any other place, is a CopyError."""
    top, full = Path(os.path.abspath(scratch)), Path(os.path.abspath(path))
    if top not in _MADE:
        raise CopyError(f"{top} is no scratch folder of this process, so nothing there is written or removed")
    if full == top or not full.is_relative_to(top):
        raise CopyError(f"{full} lies outside the scratch folder {top}, so nothing there is written or removed")
    parts = full.relative_to(top).parts
    for own in (top.joinpath(*parts[:n]) for n in range(len(parts) + 1)):
        try:
            linked = is_link(own)
        except OSError as exc:
            raise CopyError(f"{own} cannot be examined ({exc.strerror or exc}), so nothing there is written or removed") from exc
        if linked:
            raise CopyError(f"{own} is a link, so nothing there is written or removed")
    return full


def _remove(path, scratch, notes=None, *, entry=False):
    """Remove a file or a folder below a scratch folder of this process, or this folder itself. Returns False, with a note, when a part of it stays.

    With `entry` the path may be a link itself. Then only the link goes. A link above it is refused all the same.
    """
    top, full = Path(os.path.abspath(scratch)), Path(os.path.abspath(path))
    if full == top:
        _inside(top / "-", top)  # the same questions for the folder itself
    elif entry:
        full = (top if full.parent == top and _inside(top / "-", top) else _inside(full.parent, top)) / full.name
    else:
        full = _inside(full, top)
    if held := next((repo for repo in _REAL if repo.is_relative_to(full)), None):
        raise CopyError(f"{full} is or holds the real repository {held}, so nothing there is removed")
    left = None
    for k in range(TRIES):
        time.sleep(PAUSE if k else 0)
        left = _clear(full)
        if left is None:
            return True
    if notes is not None:
        notes.append(f"the scratch folder {full} could not be removed whole, because {left} stays. Remove it by hand")
    return False


def _free(copies, key, field, told="nothing is written there"):
    """The checked path in the copies for a path from the project root."""
    try:
        full = copies.place(Path(copies.root, key))
        top = max((own for own in copies.values() if full and full.is_relative_to(own) and full != own), key=lambda own: len(own.parts), default=None)
        if top is None:
            raise CopyError(f"{key} leads out of the copies")
        if any(re.fullmatch(r"\.git|git~\d+", part, re.IGNORECASE) for part in full.relative_to(top).parts):
            raise CopyError(f"{key} leads into a folder of git")
        return _inside(full, copies.scratch)
    except (CopyError, OSError, ValueError) as exc:
        raise CopyError(f"{field}: {exc}, so {told}") from exc


def _put(copies, files, field):
    """Write `{path: bytes, or None for one that goes}`. Each path is checked before the first write."""
    places = {key: _free(copies, key, field) for key in files}
    for key, data in files.items():
        place = _inside(places[key], copies.scratch)
        try:
            if os.path.lexists(place) and not _remove(place, copies.scratch):  # a second name of the file would get the bytes too
                raise CopyError(f"{field}: {key} cannot be replaced in its copy")
            if data is not None:
                if place.parent not in copies.values():
                    _inside(place.parent, copies.scratch).mkdir(parents=True, exist_ok=True)
                _inside(place, copies.scratch).write_bytes(data)
        except OSError as exc:
            raise CopyError(f"{field}: {key} cannot be written in its copy: {exc}") from exc
    return list(places.values())


def _clear(path):
    """Remove an entry and, for a real folder, what it holds. Returns the first path that stays, or None. It never follows a link."""
    try:
        if is_link(path):
            try:
                os.unlink(path)
            except OSError:
                os.rmdir(path)  # some links to a folder go this way only, and their target stays
            return None
        mode = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError:
        return path
    left = None
    try:
        if not stat.S_ISDIR(mode.st_mode):
            try:
                os.unlink(path)
            except PermissionError:
                if mode.st_nlink > 1:  # the flag belongs to each name of the file, and one of them may be real
                    return path
                os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
                os.unlink(path)
            return None
        os.chmod(path, stat.S_IRWXU)
        with os.scandir(path) as entries:
            names = [entry.path for entry in entries]
        for name in names:
            left = _clear(Path(name)) or left
        if left is None:
            os.rmdir(path)
    except FileNotFoundError:
        return None
    except OSError:
        return left or path
    return left


# ---- git

def _without_git(env):
    return {key: value for key, value in env.items() if not key.upper().startswith("GIT_")}


def git(folder, *args, fails=True, data=b""):
    """The bytes that a git call prints in a folder, with `data` as its input. A failure is a CopyError, or None without `fails`. It runs no hook and keeps the index as it is."""
    words = ["git", "--no-optional-locks", "-c", "core.quotepath=off", "-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}", "-c", "core.longpaths=true"]
    try:
        # A repository that lacks objects must not ask its server for them.
        done = subprocess.run([*words, "-C", str(folder), *args], capture_output=True, input=data, check=False,
                              env={**_without_git(os.environ), "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"})
    except OSError as exc:
        raise CopyError(f"git does not run: {exc}") from exc
    if done.returncode:
        if not fails:
            return None
        lines = done.stderr.decode("utf-8", errors="replace").strip().splitlines()
        told = next((line for line in lines if re.match(r"(?:fatal|error):", line)), lines[0] if lines else f"exit {done.returncode}")
        raise CopyError(f"`git {args[0]}` failed in {folder}: {told}")
    return done.stdout


def _names(data):
    """The texts between the NUL bytes of a git output."""
    return [os.fsdecode(part) for part in data.split(b"\0") if part]


def _line(data):
    return os.fsdecode(data or b"").rstrip("\r\n")


def _git_file(repo, name):
    """The full path of a file of git, which lies elsewhere for a linked worktree."""
    return Path(os.path.abspath(repo / _line(git(repo, "rev-parse", "--git-path", name))))


def _settings(repo):
    """{key: value} of the settings that decide how a file reads, from each config but the one of the machine."""
    kept, rows = {}, _names(git(repo, "config", "--list", "--includes", "--show-scope", "-z"))
    for scope, row in zip(rows[::2], rows[1::2], strict=False):
        key, _sign, value = row.partition("\n")
        if scope not in ("system", "command") and KEPT_SETTINGS.fullmatch(key):
            kept[key] = os.path.expanduser(value) if key.endswith("sfile") else value
    usual = Path(os.environ.get("XDG_CONFIG_HOME") or Path(os.path.expanduser("~")) / ".config") / "git"
    for key, name in (("core.excludesfile", "ignore"), ("core.attributesfile", "attributes")):
        if key not in kept and (usual / name).is_file():
            kept[key] = (usual / name).as_posix()
    return kept


# ---- the copy

def make_copy(repo, *, scratch, base=None, known=(), notes=None):
    """Copy one repository into `scratch`, a folder of `open_copies`, and return the path of the copy.

    `base` is the folder from which the relative place counts, and the folder above the repository when it is absent. `known` holds the other
    repositories that get a copy, so no note names them. An error leaves what it made, and the end of `open_copies` removes it.
    """
    repo, notes = Path(os.path.realpath(repo)), [] if notes is None else notes
    base = Path(os.path.realpath(base)) if base else repo.parent
    if not (repo / ".git").exists():
        raise CopyError(f"{repo} holds no `.git`, so it is no repository that can be copied")
    if not repo.is_relative_to(base):
        raise CopyError(f"{repo} does not lie below {base}, so it has no relative place there")
    top = Path(os.path.abspath(scratch))
    if top.is_relative_to(repo):
        raise CopyError(f"the scratch folder {top} lies in the repository {repo}. Point TEMP to another folder")
    drive = re.sub(r"\W+", "-", repo.drive).strip("-")
    copy = _inside(Path(top, "tree", drive, repo.relative_to(base)), top)
    if copy.exists() and (not copy.is_dir() or any(copy.iterdir())):
        raise CopyError(f"{copy} is not empty, so no copy of {repo} goes there")
    _REAL.add(repo)
    try:
        sources = _make(repo, copy, top, {Path(os.path.realpath(own)) for own in known}, notes)
        _COPIED[copy] = _Made(repo, copy, top, sources)
    except OSError as exc:
        raise CopyError(f"the copy of {repo} cannot be made: {exc}") from exc
    return copy


def _make(repo, copy, scratch, known, notes):
    copy.parent.mkdir(parents=True, exist_ok=True)
    git(scratch, "clone", "--quiet", "--shared", "--no-checkout", "--origin", "origin", "--", str(repo), str(copy))
    git(copy, "symbolic-ref", "--delete", "refs/remotes/origin/HEAD", fails=False)  # the clone makes this name on its own
    # The clone names the local branches `origin/...` too, and `--prune` takes those out that the repository does not have.
    git(copy, "fetch", "--quiet", "--prune", "--update-head-ok", "origin", "+refs/remotes/*:refs/remotes/*", "+refs/heads/*:refs/heads/*", "+refs/tags/*:refs/tags/*")
    for row in _line(git(repo, "for-each-ref", "--format=%(refname) %(symref)", "refs/remotes")).split("\n"):
        name, _space, target = row.partition(" ")
        if target:  # the fetch made a plain name of it
            git(copy, "symbolic-ref", name, target)
    for name in _line(git(copy, "remote")).split("\n"):
        if name:  # `git remote remove` would take the branches of the remote too
            git(copy, "config", "--local", "--remove-section", f"remote.{name}")
    branch = _line(git(repo, "symbolic-ref", "-q", "HEAD", fails=False))
    if branch:
        git(copy, "symbolic-ref", "HEAD", branch)
    else:
        git(copy, "update-ref", "--no-deref", "HEAD", _line(git(repo, "rev-parse", "--verify", "HEAD")))
    for key, value in {**_settings(repo), **({"core.longpaths": "true"} if os.name == "nt" else {})}.items():
        git(copy, "config", "--local", key, value)

    inner = _inside(copy / ".git", scratch)
    index = _git_file(repo, "index")
    for source in (index, *index.parent.glob("sharedindex.*")):
        if source.is_file():
            shutil.copyfile(source, _inside(inner / source.name, scratch))
    for name in ("exclude", "attributes", "sparse-checkout"):
        if (source := _git_file(repo, f"info/{name}")).is_file():
            target = _inside(inner / "info" / name, scratch)
            target.parent.mkdir(exist_ok=True)
            shutil.copyfile(source, target)
    return _copy_files(repo, copy, scratch, known, notes)


def _copy_files(repo, copy, scratch, known, notes):
    """Copy each tracked and each untracked file that exists, and return {path: (its real file, the stamp of it)}. No link is copied."""
    sources = {}
    seen, made = {repo: False}, {}  # {a folder: whether it is a link or lies below one}, and {a folder: the checked one of the copy}

    def linked(folder):
        if folder not in seen:
            seen[folder] = linked(folder.parent) or is_link(folder)
            if seen[folder] and not seen[folder.parent]:
                notes.append(f"the linked folder {folder} is not in the copy")
        return seen[folder]

    for name in dict.fromkeys(_names(git(repo, "ls-files", "-z", "-c", "-o", "--exclude-standard"))):
        source = repo / name
        if linked(source.parent):
            continue
        if source.is_dir():
            if is_link(source):
                linked(source)
            elif source not in known:
                notes.append(f"{source} is a submodule or another repository, and it is not in the copy. A `repos` entry brings it")
            continue
        link = is_link(source)
        if not source.exists():
            if link:
                notes.append(f"the link {source} has no target, and it is not in the copy")
            continue
        if source.parent not in made:
            folder = copy if source.parent == repo else _inside(copy / source.parent.relative_to(repo), scratch)
            folder.mkdir(parents=True, exist_ok=True)
            made[source.parent] = folder
        try:
            stamp = _source_stamp(source)
            shutil.copy2(source, made[source.parent] / source.name)
        except FileNotFoundError as exc:
            if os.path.lexists(source):  # Windows says the same of a target path that is too long
                raise CopyError(f"{source} does not reach the copy: {exc}. A shorter path in TEMP can help") from exc
            continue  # somebody deleted it behind the listing
        sources[name] = source, stamp
        if link:
            notes.append(f"the link {source} is a plain file in the copy")
    return sources


# ---- the way back

def _source_stamp(path):
    held = os.stat(path)
    return held.st_size, held.st_mtime_ns


def _stamp(held):
    """What tells a changed file. Linux also gives the time of the last change, which no program can set."""
    return (held.st_size, held.st_mtime_ns, held.st_mode, *(() if os.name == "nt" else (held.st_ctime_ns,)))


def _listing(top, skip=()):
    """({path: stamp} of the files and links below a folder, the paths of its folders). It follows no link, and `skip` holds the paths that it leaves out."""
    files, folders, open_ones = {}, set(), [""]
    while open_ones:
        above = open_ones.pop()
        try:
            with os.scandir(top / above) as entries:
                for entry in entries:
                    name = f"{above}/{entry.name}" if above else entry.name
                    if name in skip:
                        continue
                    held = entry.stat(follow_symlinks=False)
                    if entry.is_symlink() or (getattr(held, "st_file_attributes", 0) & 0x400 and is_link(entry.path)):
                        files[name] = ("link",)
                    elif stat.S_ISDIR(held.st_mode):
                        folders.add(name)
                        open_ones.append(name)
                    else:
                        files[name] = _stamp(held)
        except OSError:
            folders.discard(above)
            files[above] = ("unread",)
    return files, folders


class _Made:
    """What `make_copy` left in one copy."""

    def __init__(self, repo, copy, scratch, sources):
        self.repo, self.copy, self.scratch, self.sources = repo, copy, scratch, sources
        self.files, self.folders = _listing(copy, {".git"})
        self.git_seen = _listing(copy / ".git")
        self.git = {name: ((copy / ".git" / name).read_bytes(), os.lstat(copy / ".git" / name)) for name in self.git_seen[0]}

    def _clear(self, path):
        if not _remove(path, self.scratch, entry=True):
            raise CopyError(f"{path} could not be removed, so the copy of {self.repo} is not as it was")

    def restore(self, inner):
        """Bring the copy back. `inner` holds the paths of the other copies below it."""
        if is_link(self.copy) or (self.copy.exists() and not self.copy.is_dir()):
            self._clear(self.copy)
        _inside(self.copy, self.scratch).mkdir(parents=True, exist_ok=True)
        folders = self.folders | {Path(*Path(name).parts[:n]).as_posix() for name in inner for n in range(1, len(Path(name).parts))}
        files, found = _listing(self.copy, {".git", *inner})
        gone = [name for name in found if name not in folders]
        gone += [name for name, stamp in files.items() if stamp != self.files.get(name)]
        for name in sorted(gone, key=lambda name: name.count("/")):
            if os.path.lexists(self.copy / name):  # it can lie in a folder that went before it
                self._clear(self.copy / name)
        checked = set()
        for name in [name for name, stamp in self.files.items() if files.get(name) != stamp]:
            source, stamp = self.sources.get(name, (None, None))
            try:
                if source is None or _source_stamp(source) != stamp:
                    raise CopyError(f"{source or self.repo / name} changed since its copy was made, so the copy cannot be brought back")
                target = self.copy / name
                if target.parent not in checked:
                    if target.parent != self.copy:
                        _inside(target.parent, self.scratch).mkdir(parents=True, exist_ok=True)
                    checked.add(target.parent)
                shutil.copy2(source, _inside(target, self.scratch))
                self.files[name] = _stamp(os.lstat(target))
            except OSError as exc:
                raise CopyError(f"{source} cannot be copied again: {exc}") from exc
        self._restore_git()

    def _restore_git(self):
        own = self.copy / ".git"
        if not is_link(own) and own.is_dir() and _listing(own) == self.git_seen:
            return
        self._clear(own)
        own.mkdir()
        for name in sorted(self.git_seen[1]):
            _inside(own / name, self.scratch).mkdir(parents=True, exist_ok=True)
        for name, (data, held) in self.git.items():
            target = _inside(own / name, self.scratch)
            target.write_bytes(data)
            os.utime(target, ns=(held.st_atime_ns, held.st_mtime_ns))
            os.chmod(target, stat.S_IMODE(held.st_mode))
        self.git_seen = _listing(own)


def _made_ones(copies):
    """The `_Made` of each copy, the outer ones first. Any other folder is a CopyError."""
    found = []
    for repo, copy in copies.items():
        made = _COPIED.get(Path(copy))
        if made is None or made.repo != repo or made.scratch != copies.scratch or made.scratch not in _MADE:
            raise CopyError(f"{copy} is no copy that this process made of {repo}, so nothing there is changed")
        found.append(made)
    return sorted(found, key=lambda made: len(made.copy.parts))


def _inner(made, others):
    return {other.copy.relative_to(made.copy).as_posix() for other in others if other is not made and other.copy.is_relative_to(made.copy)}


def restore_copies(copies):
    """Undo each change in the copies: a commit, a stage, a changed, a new, a deleted and an ignored file, a link and a changed `.git`."""
    found = _made_ones(copies)
    try:
        for made in found:
            made.restore(_inner(made, found))
        _renew(copies)
    except OSError as exc:
        raise CopyError(f"a copy cannot be brought back: {exc}") from exc


def _renew(copies):
    """An empty temp folder, and a home folder that holds the config of git only. A program that is still open can keep a file there."""
    for folder in (copies.home, copies.temp):
        _remove(folder, copies.scratch, entry=True)
        _inside(folder, copies.scratch).mkdir(exist_ok=True)
    config = copies.home / ".gitconfig"
    _remove(config, copies.scratch, entry=True)
    _inside(config, copies.scratch).write_bytes(GIT_CONFIG)


def listing(copies, first=False):
    """{the real path of a file with slashes: its stamp} for each file of the copies, as it is now or, with `first`, as it was made."""
    found, rows = _made_ones(copies), {}
    for made in found:
        inner = _inner(made, found)
        files = made.files if first else _listing(made.copy, {".git", *inner})[0]
        rows.update({f"{made.repo.as_posix()}/{name}": stamp for name, stamp in files.items()})
    return rows


# ---- all copies

def _bases(repos):
    """{a repository: the folder from which its place counts}. Those of one drive share a folder, so they keep their places to each other."""
    found = {}
    for drive in {repo.drive.lower() for repo in repos}:
        own = [repo for repo in repos if repo.drive.lower() == drive]
        base = Path(os.path.commonpath(own))
        found.update(dict.fromkeys(own, base.parent if base in own else base))
    return found


@contextlib.contextmanager
def open_copies(repos, *, root):
    """Copy the repositories of these paths, yield the `Copies`, and remove them at the end. `root` is the project root."""
    from plan_fields import repository_of
    found = {}
    for path in repos:
        repo = repository_of(os.path.realpath(path))
        if repo is None:
            raise CopyError(f"{path} lies in no repository, so no command can run in a copy of it")
        found[repo] = True
    # The outer one first, because a clone needs an empty place.
    found = sorted(found, key=lambda repo: len(repo.parts))
    copies = None
    try:
        try:
            scratch = Path(os.path.realpath(tempfile.mkdtemp(prefix="planwise-runs-")))
            _MADE.add(scratch)
            copies = Copies(Path(os.path.realpath(root)), scratch)
            copies.home.mkdir()
            copies.temp.mkdir()
            (copies.home / ".gitconfig").write_bytes(GIT_CONFIG)
        except OSError as exc:
            raise CopyError(f"no scratch folder can be made: {exc}") from exc
        bases = _bases(found)
        for repo in found:
            copies[repo] = make_copy(repo, scratch=scratch, base=bases[repo], known=found, notes=copies.notes)
        yield copies
    finally:
        for copy in (copies or {}).values():
            _COPIED.pop(copy, None)
        if copies is not None and _remove(copies.scratch, copies.scratch, copies.notes):
            _MADE.discard(copies.scratch)


def child_environment(copies):
    """The variables of a command that runs in a copy: those of this process without git, keys, logins and the real home, and with a closed proxy.

    A program that ignores the proxy variables, such as one with a socket of its own, still reaches the network.
    """
    env = {key: value for key, value in _without_git(os.environ).items() if key.upper() not in DROPPED | set(PROXIES) | set(LOGINS)}
    env.update({name: str(copies.home / place) for name, place in LOGINS.items()})
    env.update(PROXIES)
    env.update({name.lower(): value for name, value in PROXIES.items()})  # some programs read only these
    base = os.environ.get("PYTHONUSERBASE") or site.getuserbase()  # a test runner that stands there must be found
    env.update(dict.fromkeys(("HOME", "USERPROFILE"), str(copies.home)))
    env.update(dict.fromkeys(("TEMP", "TMP", "TMPDIR"), str(copies.temp)))
    # Playwright keeps its browsers beside the settings of the user, where the moved folders hide them.
    above = os.environ.get("LOCALAPPDATA" if os.name == "nt" else "XDG_CACHE_HOME") or os.path.expanduser("~/Library/Caches" if sys.platform == "darwin" else "~/.cache")
    browsers = os.path.join(above, "ms-playwright")
    if "PLAYWRIGHT_BROWSERS_PATH" not in env and os.path.isdir(browsers):
        env["PLAYWRIGHT_BROWSERS_PATH"] = browsers
    env["PLAYWRIGHT_SKIP_BROWSER_GC"] = "1"  # an install removes the browsers that no known project uses
    return {**env, "PYTHONUSERBASE": str(base), "PYTHONDONTWRITEBYTECODE": "1"}
