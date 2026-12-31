#!/usr/bin/env python3
"""Pin a git tree's state at both ends of a read window, and compare the pins.

A verification task records which tree it read. It takes the stamps as its
first action and again as its last. When the two stamp sets differ, the tree
moved during the read, so the read is redone rather than adjudicated
(`references/verify-backlog-citation-freshness.md` section 12.2 and 12.3).

Usage:
    tree_pin.py stamp --repo <path> [--subtree <path>]... --out <file>
    tree_pin.py compare <file> --repo <path>
    tree_pin.py digest --repo <dir> -- <path>...

`stamp` records the HEAD sha, the current branch, and the
`git status --porcelain -- <subtree>` output of each subtree (the whole tree
when no `--subtree` is given). It also records the SHA-256 of every file
the subtree's status names (untracked files listed one by one), so a path
that was already dirty and is edited again still reads as a difference.
It writes the stamps as JSON to `--out`.
It refuses an `--out` path inside the stamped repository, so the stamp file
can never change the status it records.

`compare` re-takes the same stamps and prints each differing field.

`digest` prints one line per path and writes no file. The same files give the
same line, whoever committed them and on whatever branch:

    <sha256> files=<n> <path>
    absent <path>

The hash covers the name and the bytes of each file that git lists at or below
the path, tracked or untracked, in the order of their names. The files of
another repository below the path, or around it, count too, also when git
ignores that repository. A second worktree of the same repository does not
count, and neither does a leftover of a worktree that is gone. `digest` leaves out the other files that git ignores. A path that git ignores itself is an error,
because its line would never change. A link counts by its target. A relative
path starts at `--repo`.

What `digest` cannot see: the mode of a file, an empty folder, and an ignored
file beside the listed ones. It reads the bytes on the disk, so a checkout
with other line ends has another hash.

Exit codes: 0 stamps written, stamps equal, or every digest printed; 1 the
stamps differ; 2 usage error, git error, an `--out` path inside the
repository, or a path of `digest` that is empty, ignored or outside it.
Stdout is LF-only text.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

WHOLE_TREE = "."
DETACHED = "(detached)"
MISSING = "(missing)"


class PinError(Exception):
    """A stamp could not be taken or read."""


def _emit(lines: list[str]) -> None:
    """Write lines to stdout with LF endings on every platform."""
    if not lines:
        return
    sys.stdout.buffer.write(("\n".join(lines) + "\n").encode("utf-8", "surrogateescape"))
    sys.stdout.flush()


def _run_git(repo: Path, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    """Run one git command in `repo`, whatever its exit code."""
    try:
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=False, env=env)
    except OSError as exc:
        raise PinError(f"git could not start: {exc}") from exc


def _git(repo: Path, *args: str) -> str:
    """Run one git command in `repo` and return its stdout with LF endings."""
    proc = _run_git(repo, *args)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace").strip()
        raise PinError(f"git {' '.join(args)} failed: {err}")
    return proc.stdout.decode("utf-8", "replace").replace("\r\n", "\n")


def repo_toplevel(repo: Path) -> Path:
    """Return the resolved top-level directory of the repository at `repo`."""
    return Path(_git(repo, "rev-parse", "--show-toplevel").strip()).resolve()


def take_stamps(repo: Path, subtrees: list[str]) -> dict:
    """Take the HEAD, branch and per-subtree status stamps of `repo`."""
    subtrees = list(subtrees) or [WHOLE_TREE]
    head = _git(repo, "rev-parse", "HEAD").strip()
    branch = _git(repo, "branch", "--show-current").strip() or DETACHED
    top = repo_toplevel(repo)
    status = {}
    hashes = {}
    for sub in subtrees:
        status[sub] = _git(repo, "status", "--porcelain", "--", sub)
        hashes[sub] = dirty_hashes(repo, top, sub)
    return {"head": head, "branch": branch, "subtrees": subtrees, "status": status, "hashes": hashes}


def dirty_paths(repo: Path, sub: str) -> list[str]:
    """Return every modified, staged or untracked file path under `sub`, repo-root relative."""
    raw = _git(repo, "status", "--porcelain", "-z", "--untracked-files=all", "--", sub)
    tokens = raw.split("\0")
    paths: list[str] = []
    index = 0
    while index < len(tokens):
        entry = tokens[index]
        index += 1
        if len(entry) < 4:
            continue
        paths.append(entry[3:])
        if "R" in entry[:2] or "C" in entry[:2]:
            index += 1  # the rename or copy source follows as its own token
    return sorted(set(paths))


def dirty_hashes(repo: Path, top: Path, sub: str) -> dict[str, str]:
    """Map each dirty path under `sub` to the SHA-256 of its bytes, or `(missing)`."""
    out: dict[str, str] = {}
    for rel in dirty_paths(repo, sub):
        target = top / rel
        try:
            out[rel] = hashlib.sha256(target.read_bytes()).hexdigest()
        except OSError:
            out[rel] = MISSING
    return out


def _digest_git(repo: Path, *args: str, codes: tuple = (0,)) -> subprocess.CompletedProcess:
    """Run one git command for `digest`: no glob in a path, and no repository from the environment."""
    from check_identifier_leaks import git_env
    literal = () if args[0] == "check-ignore" else ("--literal-pathspecs",)  # `check-ignore` refuses it, and reads no glob
    proc = _run_git(repo, *literal, *args, env=git_env())
    if proc.returncode not in codes:
        raise PinError(f"git {' '.join(args)} failed: {proc.stderr.decode('utf-8', 'replace').strip()}")
    return proc


def _owner(folder: Path) -> Path:
    """The top folder of the repository that holds `folder`."""
    raw = _digest_git(folder, "rev-parse", "--show-toplevel").stdout.decode("utf-8", "surrogateescape")
    return Path(raw.rstrip("\r\n")).resolve()


def _on_disk(repo: Path, path: str) -> Path:
    """The full path behind a typed one. The folders above it are resolved, and the entry itself is not followed when it is a link."""
    if not path.strip():
        raise PinError("a path is empty")
    base = os.path.abspath(repo)
    if "\\" in path and (os.name == "nt" or not os.path.lexists(os.path.join(base, path))):
        path = path.replace("\\", "/")
    full = os.path.normpath(os.path.join(base, path))
    if os.path.lexists(full) and not os.path.islink(full):
        return Path(os.path.realpath(full))  # on Windows this is also the spelling that git knows
    return Path(os.path.realpath(os.path.dirname(full)), os.path.basename(full))


def _files_below(owner: Path, target: Path) -> set[Path]:
    """The files on the disk that the repository `owner` lists at or below `target`, and those of each repository below it."""
    rel = os.path.relpath(target, owner).replace(os.sep, "/")
    raw = _digest_git(owner, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", rel).stdout
    found: set[Path] = set()
    for name in raw.decode("utf-8", "surrogateescape").split("\0"):
        full = owner / name
        if not name:
            continue
        if full.is_symlink() or full.is_file():
            found.add(full)
        elif full != owner and os.path.lexists(full / ".git") and _is_other(full, owner):  # git lists another repository as one entry
            found |= _files_below(full, full)
    for inner in _ignored_repositories(owner, target) if target.is_dir() and not target.is_symlink() else ():
        found |= _files_below(inner, inner)
    return found


def _shared_folder(repo: Path) -> Path:
    """The git folder that all worktrees of a repository share."""
    raw = _digest_git(repo, "rev-parse", "--git-common-dir").stdout.decode("utf-8", "surrogateescape")
    return Path(os.path.realpath(repo / raw.rstrip("\r\n")))


def _is_other(repo: Path, owner: Path) -> bool:
    """`repo` is a repository of its own: no second worktree of `owner`, and no leftover whose `.git` file names no folder that stands."""
    link = repo / ".git"
    if link.is_file():
        named = link.read_text(encoding="utf-8", errors="surrogateescape").partition("gitdir:")[2].strip()
        if not named or not (repo / named).exists():
            return False
    return _shared_folder(repo) != _shared_folder(owner)


def _ignored_repositories(owner: Path, target: Path) -> list[Path]:
    """The top folder of each other repository in the folders at or below `target` that `owner` ignores. A worktree of `owner` itself is none."""
    rel = os.path.relpath(target, owner).replace(os.sep, "/")
    raw = _digest_git(owner, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory", "--", rel).stdout
    found = []
    for name in raw.decode("utf-8", "surrogateescape").split("\0"):
        if not name.endswith("/"):
            continue
        # For a path inside an ignored folder git names that folder, and what stands beside the path does not count.
        start = target if (owner / name) in target.parents else owner / name
        for base, folders, names in os.walk(start) if start == target or target in start.parents else ():
            if ".git" in folders or ".git" in names:
                folders.clear()
                if _is_other(Path(base), owner):
                    found.append(Path(base))
    return found


def digest_line(repo: Path, top: Path, path: str) -> str:
    """Return the line of one path: `<sha256> files=<n> <path>`, or `absent <path>`. `top` is the top folder of `repo`."""
    target = _on_disk(repo, path)
    if target != top and top not in target.parents:
        raise PinError(f"{path} is outside the repository {top.as_posix()}")
    if not os.path.lexists(target):
        return f"absent {path}"
    folder = target.is_dir() and not target.is_symlink()
    owner = _owner(target if folder else target.parent)
    files = _files_below(owner, target)
    if not files and (not folder or (target != owner and _digest_git(
            owner, "check-ignore", "-q", "--", "./" + os.path.relpath(target, owner).replace(os.sep, "/"), codes=(0, 1)).returncode == 0)):
        raise PinError(f"git lists no file for {path}, because it ignores the path or keeps its own data there. A digest cannot watch it")
    names = {os.path.relpath(full, top).replace(os.sep, "/").encode("utf-8", "surrogateescape"): full for full in files}
    whole = hashlib.sha256()
    for name in sorted(names):
        try:
            data = (os.readlink(names[name]).replace(os.sep, "/").encode("utf-8", "surrogateescape") if names[name].is_symlink()
                    else names[name].read_bytes())
        except OSError as exc:
            raise PinError(f"cannot read {names[name].as_posix()}: {exc}") from exc
        whole.update(name + b"\0" + hashlib.sha256(data).digest())
    return f"{whole.hexdigest()} files={len(names)} {path}"


def is_inside(path: Path, root: Path) -> bool:
    """True when `path` resolves to `root` or to a location below it."""
    resolved = path.resolve()
    return resolved == root or root in resolved.parents


def diff_stamps(before: dict, after: dict) -> list[str]:
    """Return one line per differing field; an empty list means the stamps are equal."""
    out: list[str] = []
    for key in ("head", "branch"):
        if before.get(key) != after.get(key):
            out.append(f"differs: {key}: {before.get(key)} -> {after.get(key)}")
    for sub in before.get("subtrees", []):
        old = set(before.get("status", {}).get(sub, "").splitlines())
        new = set(after.get("status", {}).get(sub, "").splitlines())
        for line in sorted(new - old):
            out.append(f"differs: status {sub}: + {line}")
        for line in sorted(old - new):
            out.append(f"differs: status {sub}: - {line}")
        if "hashes" not in before:
            continue  # a stamp file written before content hashes were recorded
        old_hashes = before["hashes"].get(sub, {})
        new_hashes = after.get("hashes", {}).get(sub, {})
        for rel in sorted(set(old_hashes) | set(new_hashes)):
            if old_hashes.get(rel) != new_hashes.get(rel):
                out.append(f"differs: content {sub}: {rel}")
    return out


def cmd_stamp(args: argparse.Namespace) -> int:
    """Write the stamps of `--repo` to `--out`."""
    repo = Path(args.repo)
    out = Path(args.out)
    top = repo_toplevel(repo)
    if is_inside(out, top):
        _emit([f"error: --out {out.as_posix()} is inside the stamped repository {top.as_posix()}"])
        return 2
    stamps = take_stamps(repo, args.subtree or [])
    stamps["repo"] = top.as_posix()
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(stamps, handle, indent=2, sort_keys=True)
        handle.write("\n")
    dirty = sum(len(v.splitlines()) for v in stamps["status"].values())
    _emit([
        f"stamped: head {stamps['head']}",
        f"stamped: branch {stamps['branch']}",
        f"stamped: subtrees {', '.join(stamps['subtrees'])} ({dirty} status lines)",
        f"stamp file: {out.as_posix()}",
    ])
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    """Re-take the stamps recorded in the stamp file and print every difference."""
    path = Path(args.stamp_file)
    try:
        before = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PinError(f"cannot read stamp file {path.as_posix()}: {exc}") from exc
    if not isinstance(before, dict) or "subtrees" not in before:
        raise PinError(f"stamp file {path.as_posix()} holds no stamps")
    after = take_stamps(Path(args.repo), before["subtrees"])
    lines = diff_stamps(before, after)
    if lines:
        _emit(lines + [f"stamps differ: {len(lines)} field(s); redo the read"])
        return 1
    _emit([f"stamps equal: head {after['head']}, branch {after['branch']}"])
    return 0


def cmd_digest(args: argparse.Namespace) -> int:
    """Print the digest line of each path."""
    repo = Path(args.repo)
    top = _owner(repo)
    _emit([digest_line(repo, top, path) for path in args.paths])
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the three-mode argument parser."""
    parser = argparse.ArgumentParser(description="Pin and compare a git tree's state.")
    modes = parser.add_subparsers(dest="mode", required=True)
    stamp = modes.add_parser("stamp", help="write the stamps to a file outside the repository")
    stamp.add_argument("--repo", required=True, help="the repository to stamp")
    stamp.add_argument("--subtree", action="append", help="a subtree path; repeatable")
    stamp.add_argument("--out", required=True, help="the stamp file, outside the repository")
    stamp.set_defaults(func=cmd_stamp)
    compare = modes.add_parser("compare", help="re-take the stamps and compare")
    compare.add_argument("stamp_file", help="a file written by `stamp`")
    compare.add_argument("--repo", required=True, help="the repository to re-stamp")
    compare.set_defaults(func=cmd_compare)
    digest = modes.add_parser("digest", help="print one hash per path over the files below it")
    digest.add_argument("--repo", required=True, help="the repository, or a folder of it where relative paths start")
    digest.add_argument("paths", nargs="+", metavar="path", help="a file or a folder; write `--` in front of the first one")
    digest.set_defaults(func=cmd_digest)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Parse the arguments and run one mode."""
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except PinError as exc:
        _emit([f"error: {exc}"])
        return 2


if __name__ == "__main__":
    sys.exit(main())
