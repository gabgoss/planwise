#!/usr/bin/env python3
"""List authoring-repo identifiers that leaked into content-bearing artifacts.

Predicate. A shipped artifact carries no name that resolves only inside an
authoring repository. Four pattern families find the candidates, and each hit
is reported under its family name:

  external-id     an external bookkeeping identifier: a lesson, backlog,
                  plugin-backlog or decision prefix followed by a digit, or
                  one of the first four prefixes glued to a capitalised word
                  or a digit (the file-name spelling).
  structure-name  a literal sprint or session folder name with a numeral.
  plan-abbrev     the plan-artifact shape: two to five capitals, a hyphen,
                  then a meta-session, consolidated-context or task-ordinal
                  segment.
  review-finding  a review-finding citation, matched across line breaks.

Two private families find what a public repository must not hold. They run only
when ``--family`` names them, so a call without them reports the four above:

  home-path       a user folder below ``<drive>:/Users``, ``/home`` or
                  ``/Users``, with forward, backward or doubled backward
                  slashes, or below ``/c/Users`` as Git Bash writes it.
  user-name       the ``user.name`` and the local part of ``user.email`` that
                  git gives in the folder of the first path, and the name of
                  the system user. Each counts as a whole word in any letter
                  case. The run reads them from the machine once. A name under
                  4 characters is skipped, and a ``NOTE:`` line says so.

A placeholder of ``PLACEHOLDER_NAMES`` never counts in either family. No output
line holds a found name: a home-path hit prints the folder above the name, and
a found name prints as ``<user>``, also inside a printed path or error.

Generic placeholders never match: a brace-wrapped abbreviation, a
brace-wrapped sprint number and an identifier prefix followed by a brace
placeholder all hold a brace where every family needs a numeral or a capital.

Input. One or more files or directories (a directory is walked), an optional
``--plans-index <path>`` and any number of ``--exempt`` zones. With the plans
index, each plan-abbrev hit is looked up through
``parse_plans.parse_index_table``: an abbreviation the index lists is a
``leak``, any other is a ``sample``. Every other hit, and every hit when no
index is given, prints as a ``candidate``.

Exempt zones. ``--exempt <zone>`` exempts a file or directory from every
family. ``--exempt <zone>=<family>`` exempts it from that one family, and the
hits of the other families inside it are listed. ``--exempt
<zone>=<family>:<n>`` also expects n hit lines of that family in the zone. A
hit belongs to the first zone that holds its file and covers its family. Hits
inside a zone are not listed. Each zone instead prints its hit-line count per
family, so an emptied or mistyped zone shows zero, and a wrong expected count
prints ``zone <path>: expected <n>, found <m>``.

Diff mode. ``--diff <base>`` reads only the lines that a change added since
the merge base of ``<base>`` and HEAD: committed, staged and unstaged lines,
and each untracked file in full. It finds the git repository from the paths,
not from the working directory, and refuses paths of two repositories. A path
is good when it is on disk or in the diff, so a deleted or renamed file
counts. The file text is scanned, never the patch text, and a match is
reported when any line it spans is an added line. ``--extra <regex>`` adds a
pattern of the caller's own, reported under the family name ``extra``.
``--family <name>`` limits the built-in families to the named ones, and is the
only way to run a private family. Both repeat and also work without ``--diff``. ``--expect-files <n>`` needs ``--diff`` and fails on
another count of changed files, a deleted, exempt, binary or non-file path
(a gitlink or a folder) included. An ``--exempt`` zone may name the ``extra``
family too, and an ``--extra`` pattern that matches whitespace alone is refused.

Exit contract. 0 when no ``leak`` and no ``candidate`` remains outside the
exempt zones. 1 otherwise, with each hit printed as file, line, family, class
and token, and also for a wrong ``--expect-files`` count. 2 on a usage error,
an unreadable path, a plans index that is unreadable or holds no rows, or a bad
base, path, pattern, family or zone. 3 when an expected zone count is wrong,
which wins over exit 1.

What it cannot see. It cannot tell an inline-defined label (a compact name
defined in the parenthetical it appears in) from a citation, so that judgment
is left to a reader. It cannot resolve a structure name or an identifier
against a repository, so families other than plan-abbrev stay unclassified.
Without ``--diff`` it reads files on disk, not a diff, so it reports
pre-existing hits too. It sees no test-run tag unless an ``--extra`` pattern
names it, and an expected zone count does not say which hit changed. It
skips files that hold a NUL byte, and counts them in the summary. home-path
sees no relative path, no folder behind a host name in a URL and no folder
whose name starts with a sign, such as ``<name>`` or ``*``. It cannot tell a
web address below ``/home/`` from a folder. user-name knows only the
person at this machine, and no single word of a git name that has two.

Rule enforced: ``references/artifact-self-containment.md`` §4 (the identifier
families) and §4.3 (plan-structure names and the plans-index lookup).
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import getpass
import os
import re
import subprocess
import unicodedata
from pathlib import Path
from typing import NamedTuple

from parse_plans import parse_index_table

FAMILIES = (
    ("external-id", re.compile(r"(LL-[0-9]|BB-[0-9]|BLI-[0-9]|PLG-[0-9]|\bD-[0-9]|\b(LL|BB|BLI|PLG)([A-Z][a-z]|[0-9]))")),
    ("structure-name", re.compile(r"Sprint-[0-9]|Session-[0-9]")),
    ("plan-abbrev", re.compile(r"\b[A-Z]{2,5}-(META-S[0-9]|Consolidated-Context|S[0-9]{2}-[0-9]{2}-)")),
    ("review-finding", re.compile(r"Finding[\s#-]*F?[0-9]|\b(closeout|pre-commit)\s+review\b")),
)
# Names that stand for any user. They are compared with their letter case folded.
PLACEHOLDER_NAMES = frozenset({
    "<user>", "{user}", "$user", "%username%", "user", "username", "you", "me", "name", "runner", "root", "admin",
    "administrator", "ubuntu", "public", "default", "shared",
})
HIDDEN_NAME = "<user>"
MIN_NAME_LENGTH = 4
# A root starts a path: "docs/home/x" and "example.com/home/x" are no user folder, and "file:///home/<name>" is one.
_PATH_START = r"(?<![\w.~}%*)\]/\\])"
_SEPARATOR = r"(?:\\*/+|\\+)"
# Behind a forward slash only a forward slash separates, so the "\n" of the source text "/home/\n" starts no name.
HOME_ROOT = (
    rf"(?:(?:(?<![A-Za-z0-9])[A-Za-z]:|{_PATH_START}(?:/mnt|/cygdrive)?/[A-Za-z]){_SEPARATOR}(?i:users){_SEPARATOR}"
    rf"|(?:(?<=://)|{_PATH_START})\\*/(?:home|Users)\\*/+"
    rf"|{_PATH_START}\\{{1,2}}(?:home|Users){_SEPARATOR}"
    rf"|{_PATH_START}(?:\\{{2,4}}|//)(?i:wsl(?:\$|\.localhost)){_SEPARATOR}[^/\\\r\n]+{_SEPARATOR}home{_SEPARATOR})"  # a Linux folder as Windows sees it
)
_PLACEHOLDER_WORDS = "|".join(sorted(name for name in PLACEHOLDER_NAMES if name.isalpha()))
# The match ends before the name, so a hit never carries it.
HOME_PATTERN = re.compile(rf"{HOME_ROOT}(?=\w)(?!(?i:{_PLACEHOLDER_WORDS})(?![.+\-]*\w))")
HOME_FOLDER = re.compile(rf"({HOME_ROOT})[^/\\\r\n]+")


class MachineNames:
    """The names of the git user and the system user, in the place of a compiled pattern.

    ``finditer`` reads the names on its first call. ``load`` reads them again for a given folder.
    """

    def __init__(self):
        self._counted: re.Pattern | None = None
        self._hidden: re.Pattern | None = None
        self._loaded = False
        self.note = ""

    def load(self, folder: Path) -> None:
        """Read the names once, with git started in ``folder``, and set ``note`` for a short or missing name."""
        local, _at, domain = git_value(folder, "user.email").partition("@")
        # The private address of GitHub is `<number>+<handle>`. Elsewhere the text behind the plus is a tag.
        handle = local.partition("+")[2 if domain == "users.noreply.github.com" and "+" in local else 0]
        found = {git_value(folder, "user.name"), local, handle, system_user()}
        names = {unicodedata.normalize("NFC", " ".join(name.split())) for name in found}
        names = {name for name in names if re.search(r"\w", name) and name.casefold() not in PLACEHOLDER_NAMES}
        counted = {name for name in names if len(name) >= MIN_NAME_LENGTH}
        self._counted = name_pattern(counted)
        # A single letter identifies nobody, and hiding it would garble the printed paths.
        self._hidden = name_pattern({name for name in names if len(name) > 1})
        self.note = ""
        if counted != names:
            self.note = f"NOTE: user-name skips a name of this machine under {MIN_NAME_LENGTH} characters"
        elif not names:
            self.note = "NOTE: user-name has no name to search for: git and the system give none or a placeholder"
        self._loaded = True

    def finditer(self, text: str):
        """Return an iterator over the matches of the names in ``text``."""
        if not self._loaded:
            self.load(Path.cwd())
        return self._counted.finditer(text) if self._counted else iter(())

    def hide(self, text: str) -> str:
        """Return ``text`` with each name of the machine replaced, the short ones included."""
        return self._hidden.sub(HIDDEN_NAME, text) if self._hidden else text


MACHINE_NAMES = MachineNames()
HOME_FAMILY = "home-path"
USER_FAMILY = "user-name"
# The families that run only when a caller names them. scan_text takes this constant as its ``families``.
PRIVATE_FAMILIES = ((HOME_FAMILY, HOME_PATTERN), (USER_FAMILY, MACHINE_NAMES))
FAMILY_NAMES = tuple(name for name, _ in (*FAMILIES, *PRIVATE_FAMILIES))
EXTRA_FAMILY = "extra"
WHITESPACE_SAMPLE = " \t\r\n" * 8
CLASSES = ("leak", "sample", "candidate")
SKIP_DIRS = frozenset({".git", "__pycache__", "node_modules", ".pytest_cache", ".ruff_cache", ".mypy_cache"})
# Variables that point git at a repository. A caller inside a git hook sets them, and the child must not read them.
GIT_REPO_VARS = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_PREFIX",
    "GIT_NAMESPACE",
)
HUNK_HEADER = re.compile(r"^@@ -[0-9]+(?:,[0-9]+)? \+([0-9]+)(?:,([0-9]+))? @@", re.MULTILINE)


class UsageError(Exception):
    """A bad option, path, pattern, base or zone. The run exits 2."""


class Zone(NamedTuple):
    label: str
    root: Path
    family: str | None
    expected: int | None


class DiffPlan(NamedTuple):
    root: Path
    merge_base: str
    changed: list[str]
    reads: list[tuple[Path, set[int] | None]]
    added_lines: int


def iter_files(targets: list[Path]):
    """Yield each target file, and every file under each target directory, in path order."""
    for target in targets:
        if target.is_file():
            yield target
            continue
        for path in sorted(target.rglob("*")):
            if path.is_file() and not SKIP_DIRS.intersection(path.relative_to(target).parts[:-1]):
                yield path


def scan_text(text: str, families=FAMILIES, extras=()) -> list[tuple[int, str, str, int]]:
    """Return sorted, de-duplicated ``(line, family, token, last_line)`` hits for one file's text.

    The span of a match is measured without its leading and trailing whitespace, so a pattern that
    takes the line break before its name never moves the hit to the line above. ``PRIVATE_FAMILIES``
    is a valid ``families`` too, and the token of its hits never holds the found name.
    """
    seen: set[tuple[int, str, str, int]] = set()
    patterns = [*families, *((EXTRA_FAMILY, pattern) for pattern in extras)]
    for family, pattern in patterns:
        for match in pattern.finditer(text):
            start, end = match.start(), match.end()
            while start < end and text[start].isspace():
                start += 1
            while end > start and text[end - 1].isspace():
                end -= 1
            if start == end:
                continue
            line = text.count("\n", 0, start) + 1
            last = text.count("\n", 0, end - 1) + 1
            token = HIDDEN_NAME if family == USER_FAMILY else " ".join(match.group(0).split())
            seen.add((line, family, token, last))
    return sorted(seen)


def load_plans_index(path: Path) -> set[str]:
    """Return the abbreviations a plans index lists. Raise ValueError when it holds no rows."""
    rows = parse_index_table(path.read_text(encoding="utf-8")).rows
    if not rows:
        raise ValueError(f"plans index holds no rows: {path}")
    abbrevs: set[str] = set()
    for row in rows:
        abbrevs.add(row.abbrev)
        abbrevs.add(row.abbrev.partition("-")[0])
    return abbrevs


def classify(family: str, token: str, abbrevs: set[str] | None) -> str:
    """Return ``leak`` or ``sample`` for a looked-up plan-abbrev hit, else ``candidate``."""
    if abbrevs is None or family != "plan-abbrev":
        return "candidate"
    return "leak" if token.partition("-")[0] in abbrevs else "sample"


def parse_zone(raw: str) -> Zone:
    """Parse one ``--exempt`` argument. A typing error raises UsageError and never becomes a plain zone."""
    if Path(raw).exists() or "=" not in raw:
        return Zone(raw, Path(raw).resolve(), None, None)
    typed, _, spec = raw.rpartition("=")
    family, colon, count = spec.partition(":")
    if family not in (*FAMILY_NAMES, EXTRA_FAMILY):
        raise UsageError(f"unknown family in exempt zone: {raw}")
    expected = None
    if colon:
        if not (count.isascii() and count.isdigit()):
            raise UsageError(f"expected count is not a number in exempt zone: {raw}")
        expected = int(count)
    return Zone(typed, Path(typed).resolve(), family, expected)


def zone_of(path: Path, family: str, zones: list[Zone]) -> int | None:
    """Return the position of the first exempt zone that holds ``path`` and covers ``family``, or None."""
    for position, zone in enumerate(zones):
        if zone.family not in (None, family):
            continue
        if path == zone.root or zone.root in path.parents:
            return position
    return None


def git_env() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if key not in GIT_REPO_VARS}


def run_git(root: Path, *args: str) -> subprocess.CompletedProcess:
    command = ["git", "--literal-pathspecs", "-c", "core.quotepath=off", *args]
    try:
        return subprocess.run(command, cwd=root, capture_output=True, env=git_env(), check=False)
    except OSError as exc:
        raise UsageError(f"cannot run git: {exc}") from exc


def git_value(folder: Path, key: str) -> str:
    """Return the value that git gives for ``key`` in ``folder``, or an empty text without git or a value."""
    try:
        done = run_git(folder, "config", "--get", key)
    except UsageError:
        return ""
    return done.stdout.decode("utf-8", errors="replace").strip() if done.returncode == 0 else ""


def system_user() -> str:
    """Return the name of the system user, or an empty text when the system gives none."""
    try:
        return getpass.getuser()
    except (ImportError, KeyError, OSError):
        return ""


def name_pattern(names: set[str]) -> re.Pattern | None:
    """Return a pattern that finds each name as a whole word in any letter case, or None without a name."""
    forms = {form for name in names for form in (name, unicodedata.normalize("NFD", name))}
    if not forms:
        return None
    words = (r"\s+".join(map(re.escape, form.split())) for form in sorted(forms, key=lambda form: (-len(form), form)))
    return re.compile(rf"(?<!\w)(?:{'|'.join(words)})(?!\w)", re.IGNORECASE)


def nearest_folder(path: Path) -> Path:
    """Return the nearest existing folder of ``path``, so a deleted file still finds its repository."""
    current = path.resolve()
    while not current.is_dir() and current.parent != current:
        current = current.parent
    return current


def repo_root(folder: Path) -> Path | None:
    try:
        done = subprocess.run(
            ["git", "-C", str(folder), "rev-parse", "--show-toplevel"],
            capture_output=True, env=git_env(), check=False,
        )
    except OSError as exc:
        raise UsageError(f"cannot run git: {exc}") from exc
    if done.returncode != 0:
        return None
    return Path(done.stdout.decode("utf-8", errors="replace").strip()).resolve()


def split_z(data: bytes) -> list[str]:
    return [item for item in data.decode("utf-8", errors="replace").split("\0") if item]


def parse_name_status(tokens: list[str]) -> list[tuple[str, str, str]]:
    """Return ``(status letter, old path, new path)`` for each record of ``--name-status -z``."""
    records = []
    position = 0
    while position < len(tokens):
        status = tokens[position]
        if status[0] in "RC":
            records.append((status[0], tokens[position + 1], tokens[position + 2]))
            position += 3
        else:
            records.append((status[0], tokens[position + 1], tokens[position + 1]))
            position += 2
    return records


def added_line_numbers(root: Path, merge_base: str, old: str, new: str) -> set[int]:
    """Return the line numbers that a change added to one file, read from the ``-U0`` hunk headers."""
    names = [old] if old == new else [old, new]
    done = run_git(
        root, "diff", "-M", "--no-ext-diff", "--no-textconv", "--no-color", "-U0", merge_base, "--", *names
    )
    if done.returncode != 0:
        raise UsageError(f"git diff failed for {new}: {done.stderr.decode('utf-8', errors='replace').strip()}")
    added: set[int] = set()
    for match in HUNK_HEADER.finditer(done.stdout.decode("utf-8", errors="replace")):
        start = int(match.group(1))
        count = 1 if match.group(2) is None else int(match.group(2))
        added.update(range(start, start + count))
    return added


def plan_diff(base: str, targets: list[Path]) -> DiffPlan:
    """Resolve the repository, the merge base, the changed files and the added lines of each."""
    found = [repo_root(nearest_folder(target)) for target in targets]
    roots = {entry for entry in found if entry is not None}
    if len(roots) != len(set(found)) or not roots:
        raise UsageError("a path is not inside a git repository")
    if len(roots) != 1:
        raise UsageError("the paths belong to more than one git repository")
    root = next(iter(roots))
    if base.startswith("-"):
        raise UsageError(f"bad base: {base}")
    done = run_git(root, "merge-base", base, "HEAD")
    if done.returncode != 0:
        raise UsageError(f"bad base: {base}")
    merge_base = done.stdout.decode("utf-8", errors="replace").strip()
    specs = []
    for target in targets:
        try:
            specs.append(target.resolve().relative_to(root).as_posix())
        except ValueError as exc:
            raise UsageError(f"path is outside its repository: {target}") from exc
    pathspec = [] if "." in specs else ["--", *specs]
    listing = run_git(
        root, "diff", "-M", "--no-ext-diff", "--no-textconv", "--no-color", "--name-status", "-z", merge_base, *pathspec
    )
    if listing.returncode != 0:
        raise UsageError(f"git diff failed: {listing.stderr.decode('utf-8', errors='replace').strip()}")
    records = parse_name_status(split_z(listing.stdout))
    untracked = run_git(root, "ls-files", "--others", "--exclude-standard", "-z", *pathspec)
    if untracked.returncode != 0:
        raise UsageError(f"git ls-files failed: {untracked.stderr.decode('utf-8', errors='replace').strip()}")
    records += [("U", name, name) for name in split_z(untracked.stdout)]
    known = {name for _, old, new in records for name in (old, new)}
    for target, spec in zip(targets, specs):
        inside = spec == "." or any(name == spec or name.startswith(spec + "/") for name in known)
        if not target.exists() and not inside:
            raise UsageError(f"unreadable path, on no disk and in no diff: {target}")
    reads: list[tuple[Path, set[int] | None]] = []
    added_total = 0
    for status, old, new in records:
        # A gitlink, a folder or a path that is gone has no text to read. It still counts as changed.
        if status == "D" or SKIP_DIRS.intersection(Path(new).parts[:-1]) or not (root / new).is_file():
            continue
        added = None if status in ("A", "U") else added_line_numbers(root, merge_base, old, new)
        reads.append((root / new, added))
        added_total += len(added) if added is not None else line_count(root / new)
    return DiffPlan(root, merge_base, [new for _, _, new in records], reads, added_total)


def line_count(path: Path) -> int:
    try:
        data = path.read_bytes()
    except OSError:
        return 0
    return 0 if b"\0" in data else len(data.decode("utf-8", errors="replace").splitlines())


def shown(path: Path) -> str:
    try:
        return path.relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="List authoring-repo identifiers in content-bearing artifacts (artifact-self-containment.md §4, §4.3)."
    )
    parser.add_argument("paths", nargs="+", help="files or directories to scan")
    parser.add_argument("--plans-index", help="plans index file; classifies plan-abbrev hits as leak or sample")
    parser.add_argument(
        "--exempt",
        action="append",
        default=[],
        help="exempt zone (file or directory); repeatable. <zone>=<family> limits it to one family, "
        "<zone>=<family>:<n> also expects n hit lines (exit 3 on another count)",
    )
    parser.add_argument("--diff", metavar="BASE", help="read only the lines added since the merge base of BASE and HEAD")
    parser.add_argument("--extra", action="append", default=[], help="extra pattern, reported as the extra family; repeatable")
    parser.add_argument(
        "--family",
        action="append",
        default=[],
        help="limit the built-in families to this one; repeatable. "
        "home-path and user-name run only when named here",
    )
    parser.add_argument("--expect-files", type=int, metavar="N", help="with --diff, fail unless N files changed")
    return parser


def prepare(args: argparse.Namespace):
    """Validate the options and return ``(zones, families, extras, abbrevs)``. Raise UsageError on a bad one."""
    zones = [parse_zone(raw) for raw in args.exempt]
    if args.diff is None and args.expect_files is not None:
        raise UsageError("--expect-files needs --diff")
    if args.diff is not None and any(zone.expected is not None for zone in zones):
        raise UsageError("an expected zone count describes the whole tree and cannot be used with --diff")
    for name in args.family:
        if name not in FAMILY_NAMES:
            raise UsageError(f"unknown family: {name}")
    families = tuple(entry for entry in FAMILIES if not args.family or entry[0] in args.family)
    families += tuple(entry for entry in PRIVATE_FAMILIES if entry[0] in args.family)
    extras = []
    for raw in args.extra:
        try:
            pattern = re.compile(raw, re.MULTILINE)
        except re.error as exc:
            raise UsageError(f"bad --extra pattern {raw!r}: {exc}") from exc
        if pattern.search(""):
            raise UsageError(f"--extra pattern matches the empty string: {raw!r}")
        # A match is trimmed of whitespace and dropped when nothing is left, so such a pattern would report nothing.
        if pattern.search(WHITESPACE_SAMPLE):
            raise UsageError(f"--extra pattern matches whitespace alone, which is never reported: {raw!r}")
        extras.append(pattern)
    abbrevs = None
    if args.plans_index:
        try:
            abbrevs = load_plans_index(Path(args.plans_index))
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            raise UsageError(f"unreadable plans index: {exc}") from exc
    return zones, families, tuple(extras), abbrevs


def hider(named: list[str], targets: list[Path]):
    """Return the function that takes a user's name out of a printed text. Without a private family it changes nothing."""
    if HOME_FAMILY not in named and USER_FAMILY not in named:
        return str
    if USER_FAMILY not in named:
        return lambda text: HOME_FOLDER.sub(rf"\g<1>{HIDDEN_NAME}", text)
    MACHINE_NAMES.load(nearest_folder(targets[0]))
    return lambda text: MACHINE_NAMES.hide(HOME_FOLDER.sub(rf"\g<1>{HIDDEN_NAME}", text))


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    targets = [Path(raw) for raw in args.paths]
    hide = hider(args.family, targets)
    try:
        zones, families, extras, abbrevs = prepare(args)
        if args.diff is None:
            missing = [raw for raw, target in zip(args.paths, targets) if not target.exists()]
            if missing:
                raise UsageError(f"unreadable path: {', '.join(missing)}")
            plan = None
            work = [(path, None) for path in iter_files(targets)]
        else:
            plan = plan_diff(args.diff, targets)
            work = plan.reads
    except UsageError as exc:
        print(hide(f"error: {exc}"), file=sys.stderr)
        return 2
    if USER_FAMILY in args.family and MACHINE_NAMES.note:
        print(MACHINE_NAMES.note)
    names = tuple(name for name, _ in families) + ((EXTRA_FAMILY,) if extras else ())
    zone_seen = [{name: set() for name in ((zone.family,) if zone.family else names)} for zone in zones]
    outside_seen: dict[str, set[tuple[Path, int]]] = {name: set() for name in names}
    class_counts = dict.fromkeys(CLASSES, 0)
    scanned = skipped = 0
    if plan is not None:
        short = plan.merge_base[:12]
        print(f"diff {hide(args.diff)} (merge base {short}): {len(plan.changed)} files changed, {plan.added_lines} added lines read")
    for path, added in work:
        try:
            data = path.read_bytes()
        except OSError as exc:
            print(hide(f"error: unreadable path: {exc}"), file=sys.stderr)
            return 2
        if b"\0" in data:
            skipped += 1
            continue
        scanned += 1
        hits = scan_text(data.decode("utf-8", errors="replace"), families, extras)
        if added is not None:
            hits = [hit for hit in hits if any(number in added for number in range(hit[0], hit[3] + 1))]
        resolved = path.resolve()
        for line, family, token, _ in hits:
            position = zone_of(resolved, family, zones)
            if position is not None:
                zone_seen[position][family].add((resolved, line))
                continue
            outside_seen[family].add((resolved, line))
            verdict = classify(family, token, abbrevs)
            class_counts[verdict] += 1
            print(f"{hide(shown(path))}:{line}: [{family}] {verdict}: {hide(token)}")
    wrong_zone = False
    for position, zone in enumerate(zones):
        label = hide(zone.label)
        counts = {name: len(seen) for name, seen in zone_seen[position].items()}
        detail = " ".join(f"{name}={counts[name]}" for name in counts)
        print(f"zone {label}: {detail} total={sum(counts.values())}")
        if zone.expected is not None and counts[zone.family] != zone.expected:
            print(f"zone {label}: expected {zone.expected}, found {counts[zone.family]}")
            wrong_zone = True
    lines_detail = " ".join(f"{name}={len(outside_seen[name])}" for name in names)
    print(f"lines outside zones: {lines_detail}")
    wrong_files = False
    if plan is not None and args.expect_files is not None and args.expect_files != len(plan.changed):
        print(f"files: expected {args.expect_files}, found {len(plan.changed)}")
        wrong_files = True
    classes_detail = " ".join(f"{name}={class_counts[name]}" for name in CLASSES)
    print(f"summary: {scanned} files scanned, {skipped} binary skipped; {classes_detail}")
    if wrong_zone:
        return 3
    return 1 if class_counts["leak"] or class_counts["candidate"] or wrong_files else 0


if __name__ == "__main__":
    sys.exit(main())
