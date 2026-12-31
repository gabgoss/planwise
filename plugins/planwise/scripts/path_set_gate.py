#!/usr/bin/env python3
"""Path-set gate: changed - extractor_allowed - environment_expect must be empty.

Usage:
    python -B path_set_gate.py <changed-list|-> <extractor-allowed-list> <environment-expect-list>
    python -B path_set_gate.py list --since SHA [--repo DIR] [--out FILE] -- PATH...
    python -B path_set_gate.py list --commit SHA [--commit SHA ...] [--repo DIR] [--out FILE] -- PATH...

The first form compares three lists. Each list holds one path per line.
Carriage returns are stripped so a list written in text mode on Windows still
compares equal.

The `list` form builds one such list for the paths under PATH. With `--since`
it holds the paths that differ from HEAD, the untracked paths and the paths of
every commit in SHA..HEAD. With `--commit` it holds the paths of the named
commits only, such as the commits of another session. The list is sorted, names
each path once and ends each line with LF. Each path is relative to the
repository root. A rename lists both names. An ignored file is not listed, and
neither is a file of a repository nested under PATH.
A merge commit lists the files that differ from every parent. A merge of two
parents also lists each file that differs from an automatic re-merge, which
needs git 2.36 or later. PATH is relative to DIR (default: the working
directory). FILE is relative to the working directory, and the list goes to
stdout without `--out`. The count goes to stderr as `listed=N`. A `--since`
run refuses a PATH that git cannot see into, because it is ignored or belongs
to another repository. It prints a `Warning:` line for a PATH that matches no
file.

`-h` or `--help` prints this text to stdout and exits 0. `list -h` prints the options
of `list`.

Exit codes of the compare form: 0 no unexpected path, 1 unexpected paths (printed),
2 usage or an unreadable list. Exit codes of `list`: 0 the list is written,
2 usage, a bad SHA, a blind PATH, a git failure or an unwritable FILE. Every exit 2 on a
failure prints an `Error:` line to stderr, so exit 1 always means a real finding.
"""
import argparse
import os
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

# The user's git config must not change which paths are listed or how they are spelled.
GIT = ["git", "-c", "diff.relative=false", "-c", "log.follow=false"]
# Every commit listing: paths only, both names of a rename, no commit dropped by path pruning.
LOG = [
    "log", "--name-only", "--format=", "-z", "--no-renames", "--no-show-signature",
    "--root", "--full-history",
]
REMERGE = "--diff-merges=remerge"


class ListError(Exception):
    """The path list could not be built or written."""


class _ListParser(argparse.ArgumentParser):
    def error(self, message):
        raise ListError(message)


def _git(repo, *args):
    """Run one git command in repo. Raise ListError on any failure."""
    try:
        done = subprocess.run([*GIT, "-C", repo, *args], capture_output=True, check=False)
    except OSError as exc:
        raise ListError(f"git could not run: {exc}") from exc
    if done.returncode != 0:
        detail = " ".join(done.stderr.decode("utf-8", "replace").split())
        raise ListError(f"git {args[0]} failed: {detail}")
    return done


def _commit(repo, rev, flag):
    """Return the full SHA of the commit rev names."""
    if rev.startswith("-"):
        raise ListError(f"{flag} {rev} is not a commit")
    return _git(repo, "rev-parse", "--verify", f"{rev}^{{commit}}").stdout.decode("ascii").strip()


def _commit_runs(repo, revs, spec):
    """Run the commit listings over revs. Return the runs and the warning bytes."""
    runs = [_git(repo, *LOG, "--cc", *revs, *spec)]
    # `--cc` omits a file that a merge set back to one parent's content. The re-merge
    # diff holds it. Git prints a message into the path list for a larger merge.
    try:
        runs.append(_git(repo, *LOG, "--min-parents=2", "--max-parents=2", REMERGE, *revs, *spec))
    except ListError as exc:
        if "--diff-merges" not in str(exc):
            raise
        return runs, (
            b"Warning: this git has no re-merge diff (it needs git 2.36), so a file that a "
            b"merge set back to one parent's content may be missing from the list\n"
        )
    return runs, b""


def _paths_of(runs):
    return sorted({path for run in runs for path in run.stdout.split(b"\0") if path})


def check_paths(repo, paths):
    """Refuse a PATH git cannot see into. Return a warning for a PATH that matches nothing."""
    top = _git(repo, "rev-parse", "--show-toplevel").stdout
    notes = b""
    for path in paths:
        tracked = _git(repo, "ls-files", "-z", "--", path).stdout
        here = os.path.join(repo, path)
        if not os.path.exists(here):
            if not tracked:
                notes += f"Warning: {path} matches no file, so check its spelling\n".encode()
            continue
        folder = here if os.path.isdir(here) else os.path.dirname(here)
        if _git(folder, "rev-parse", "--show-toplevel").stdout != top:
            raise ListError(f"{path} is in another git repository. Pass that repository with --repo")
        if not tracked and _is_ignored(repo, path):
            raise ListError(f"git ignores {path}, so no write under it is listed")
    return notes


def _is_ignored(repo, path):
    done = subprocess.run(
        [*GIT, "-C", repo, "check-ignore", "-q", "--", path], capture_output=True, check=False
    )
    return done.returncode == 0


def list_since(repo, since, paths):
    """Return the sorted paths (bytes) written under paths since a commit, and the warning bytes."""
    base = _commit(repo, since, "--since")
    notes = check_paths(repo, paths)
    spec = ["--", *paths]
    runs = [
        _git(repo, "diff", "--name-only", "-z", "--no-renames", "HEAD", *spec),
        _git(repo, "ls-files", "--others", "--exclude-standard", "--full-name", "-z", *spec),
    ]
    logs, more = _commit_runs(repo, [f"{base}..HEAD"], spec)
    runs += logs
    return _paths_of(runs), notes + more + b"".join(run.stderr for run in runs)


def list_commits(repo, commits, paths):
    """Return the sorted paths (bytes) the named commits wrote under paths, and the warning bytes."""
    shas = [_commit(repo, rev, "--commit") for rev in commits]
    runs, notes = _commit_runs(repo, ["--no-walk", *shas], ["--", *paths])
    return _paths_of(runs), notes + b"".join(run.stderr for run in runs)


def run_list(argv):
    """The `list` subcommand. Return its exit code."""
    cut = argv.index("--") if "--" in argv else len(argv)
    parser = _ListParser(prog="path_set_gate.py list", allow_abbrev=False)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--since", metavar="SHA")
    source.add_argument("--commit", action="append", metavar="SHA")
    parser.add_argument("--repo", default=".", metavar="DIR")
    parser.add_argument("--out", metavar="FILE")
    try:
        args = parser.parse_args(argv[:cut])
        paths = argv[cut + 1:]
        if not paths:
            raise ListError("no path given. Write the paths after `--`")
        if args.commit:
            listed, warnings = list_commits(args.repo, args.commit, paths)
        else:
            listed, warnings = list_since(args.repo, args.since, paths)
        data = b"".join(path + b"\n" for path in listed)
        try:
            if args.out is None:
                sys.stdout.buffer.write(data)
                sys.stdout.flush()
            else:
                Path(args.out).write_bytes(data)
        except OSError as exc:
            raise ListError(f"cannot write the list: {exc}") from exc
    except ListError as exc:
        print(f"Error: path_set_gate list: {exc}", file=sys.stderr)
        return 2
    print(f"listed={len(listed)}", file=sys.stderr)
    sys.stderr.write(warnings.decode("utf-8", "replace"))
    return 0


def read_paths(text):
    """Return the set of non-blank paths in text, with line endings stripped."""
    return {ln.strip() for ln in text.splitlines() if ln.strip()}


def unexpected(changed, allowed, expected):
    """Return the sorted paths in changed that neither list explains."""
    return sorted(changed - allowed - expected)


def main(argv):
    if argv[:1] in (["-h"], ["--help"]):
        print(__doc__)
        return 0
    # An option marks the subcommand, so a compare-form input file named `list` still reads.
    if argv[:1] == ["list"] and (argv[1:] == ["-h"] or any(arg.startswith("--") for arg in argv[1:])):
        return run_list(argv[1:])
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        if argv[0] == "-":
            changed_text = sys.stdin.read()
        else:
            changed_text = Path(argv[0]).read_text(encoding="utf-8-sig")
        allowed_text = Path(argv[1]).read_text(encoding="utf-8-sig")
        expected_text = Path(argv[2]).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"Error: path_set_gate cannot read an input list: {exc}", file=sys.stderr)
        return 2
    changed = read_paths(changed_text)
    allowed = read_paths(allowed_text)
    expected = read_paths(expected_text)
    extra = unexpected(changed, allowed, expected)
    print(
        f"changed={len(changed)} allowed={len(allowed)} expected={len(expected)} "
        f"unexpected={len(extra)}"
    )
    for path in extra:
        print(f"UNEXPECTED: {path}")
    return 1 if extra else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
