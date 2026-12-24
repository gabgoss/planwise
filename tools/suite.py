#!/usr/bin/env python3
"""Run the plugin test suite once per tree state, one run at a time per machine.

Dev-repo tool. This is the one entry point for running this repo's tests from a
Claude Code session or a script.

A suite result is a function of the tree, so the runner:

- fingerprints the tree (every tracked and untracked, non-ignored file of this
  repo, the authoring project's CLAUDE.md files and .claude/rules/ when this repo is
  nested in one, and the Python, pytest and xdist versions)
- returns a stored result when one exists for that fingerprint
- holds a machine-wide lock while pytest runs, so concurrent sessions queue
  instead of each loading the suite into memory. A waiting caller re-reads the
  cache when it gets the lock, because the run it waited on usually stored the
  answer
- runs pytest in parallel with pytest-xdist (`--dist loadfile`, so a file's
  tests stay in one worker and keep their order). Without xdist installed it
  runs in one process and says how to install it
- stores a result only when the fingerprint after the run equals the one before
  it. A tree edited mid-run is reported but never cached

Modes:
    --changed (default)  only the test files the working-tree change affects
    --full               every test file. Also records the dependency map that
                         --changed selects from (tools/suite_deps.py) when the
                         map is missing or older than 12 hours, or when
                         --record-deps is given. Recording costs about 18% of
                         a full run (258 s against 219 s, 4 workers, 2026-10-22)

Workers: half the logical cores by default, at least 4 and at most 16. Measured
2026-12-24 on a 32-core machine, 232 test files took 324 s at 4 workers, 210 s at
8 and 157 s at 16. Measured 2026-10-22 on a 12-core, 7.8 GB machine, a full run
peaked at 530-600 MiB for the whole process tree at 4 workers and 860 MiB at 6.
Half the cores leaves room for the other sessions of the machine. Pass -n to change it.

--changed selects a test file when it changed, when the map has no entry for it
(a new file), when it depends on a changed file, or when it listed a folder in
which a file was added or deleted. A changed script also counts every script
that imports it, directly or through other scripts, because a subprocess runs
code the map cannot see. --changed escalates to --full when the change touches
the test harness itself (conftest.py, pytest.ini, this runner) or no map exists.
--changed is a per-task gate. --full stays the gate before a commit: the map
misses a test that only reads a module-level constant another file imported.

Exit codes: pytest's own (0 pass, 1 failures, 2+ errors), 0 when --changed
selects nothing, and 75 when another run held the lock past --wait seconds.

Usage, from anywhere (the runner locates the repo from its own path):
    python -B tools/suite.py                  # affected tests only
    python -B tools/suite.py --full           # whole suite
    python -B tools/suite.py --list           # print the --changed selection, run nothing
    python -B tools/suite.py --full --no-cache
    python -B tools/suite.py --since <rev>    # changes since <rev>, not since HEAD
"""

import argparse
import ast
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / "tools"
TESTS = REPO / "tests"
SCRIPTS_REL = "plugins/planwise/scripts"
CACHE = REPO / ".pytest_cache" / "planwise-suite"
DEPS = CACHE / "deps.json"
OUTER = REPO.parent.parent if REPO.parent.name == "cloned-repos" else None
# The authoring project's instruction files that tests/test_section_citations.py reads.
OUTER_INSTRUCTIONS = ("CLAUDE.md", "cloned-repos/CLAUDE.md", ".githooks/CLAUDE.md")

# A change to any of these changes how every test runs, so --changed runs everything.
HARNESS = frozenset({"conftest.py", "tests/conftest.py", "pytest.ini", "tools/suite.py", "tools/suite_deps.py"})

# True where the file system folds case (Windows): git's index case, a test's own spelling and a
# dependency map written in another case then all name the same file, so select() compares
# lower-cased paths there. On a case-sensitive file system the compare stays exact.
FOLD_CASE = os.path.normcase("A") == "a"


def default_workers(cores):
    """Half the logical cores, at least 4 and at most 16. An unknown count reads as 4 workers."""
    return min(16, max(4, (cores or 0) // 2))


DEFAULT_WORKERS = default_workers(os.cpu_count())
DEFAULT_WAIT = 300
DEPS_MAX_AGE_S = 12 * 3600
EXIT_BUSY = 75
KEEP_RESULTS = 200
# Targets on the command line past this many characters get a notice: Windows refuses a
# command line longer than 32,767 characters with WinError 206.
ARGV_NOTICE_CHARS = 30000

_SUMMARY = re.compile(r"\b(passed|failed|error|errors|skipped|deselected|no tests ran)\b.* in [\d.]+s")
# The word that opens a failure line of pytest's short test summary. Under pytest 9 a failing
# unittest subTest prints only SUBFAILED(key='...') <id>, and a subtests-fixture breach prints
# SUBFAILED[row] (...) <id>. Group 1 is FAILED or ERROR, whose id follows at once. Group 2 is
# SUBFAILED, whose free-text label comes first.
_FAILED = re.compile(r"^(?:(FAILED|ERROR) |(SUBFAILED))")
# The id of a test: "<path>.py", then optional "::<name>" parts up to a "[". A parametrized part
# "[<params>]" can hold spaces, " - " and "]", so _node_id reads it apart from this head.
_ID_HEAD = re.compile(r"[^\s\[]+?\.py(?:::[^\s\[]+)?")
# The header above the failure lines, which pytest prints once. Captured test output can hold it too.
_SUMMARY_HEADER = re.compile(r"^=+ short test summary info =+$")
# The summary line counts the failures the failure lines must account for.
_FAILED_COUNT = re.compile(r"\b(\d+) failed\b")
_ERROR_COUNT = re.compile(r"\b(\d+) errors?\b")


# --------------------------------------------------------------------- git

def _git(root, *args):
    out = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, check=True
    ).stdout
    return out.decode("utf-8", "surrogateescape")


def _outer_extras():
    """The authoring project's files that tests read: OUTER_INSTRUCTIONS and .claude/rules/."""
    if OUTER is None:
        return []
    paths = [OUTER / name for name in OUTER_INSTRUCTIONS]
    rules = OUTER / ".claude" / "rules"
    if rules.is_dir():
        paths.extend(sorted(p for p in rules.rglob("*") if p.is_file()))
    return [p for p in paths if p.is_file()]


def _rel(path):
    return os.path.relpath(path, REPO).replace(os.sep, "/")


# ------------------------------------------------------------- fingerprint

def fingerprint():
    """SHA-256 over every input that can change a test result."""
    h = hashlib.sha256()
    try:
        import pytest
        import xdist
        versions = f"{sys.version}|{pytest.__version__}|{xdist.__version__}"
    except ImportError as exc:
        versions = f"{sys.version}|{exc}"
    h.update(versions.encode())
    names = sorted(set(filter(None, _git(REPO, "ls-files", "-co", "--exclude-standard", "-z").split("\0"))))
    files = [(name, REPO / name) for name in names]
    files += [(_rel(p), p) for p in _outer_extras()]
    for name, path in files:
        h.update(name.encode("utf-8", "surrogateescape") + b"\0")
        try:
            h.update(hashlib.sha256(path.read_bytes()).digest())
        except (FileNotFoundError, IsADirectoryError, PermissionError):
            h.update(b"<absent>")
    return h.hexdigest()


# ------------------------------------------------------------------- cache

def _result_path(key):
    return CACHE / f"result-{key}.json"


def load_result(key):
    try:
        return json.loads(_result_path(key).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None


def store_result(key, result):
    CACHE.mkdir(parents=True, exist_ok=True)
    tmp = _result_path(key).with_suffix(".tmp")
    tmp.write_text(json.dumps(result, indent=1), encoding="utf-8")
    os.replace(tmp, _result_path(key))
    old = sorted(CACHE.glob("result-*.json"), key=lambda p: p.stat().st_mtime)
    for path in old[:-KEEP_RESULTS]:
        path.unlink(missing_ok=True)


# -------------------------------------------------------------------- lock

class MachineLock:
    """An OS file lock on <cache>/run.lock. The OS drops it when the holder dies."""

    def __init__(self, path):
        self.path = path
        self.handle = None

    def try_acquire(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self.path, "a+b")  # noqa: SIM115 - held open for the lock's lifetime
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        self.handle = handle
        return True

    def release(self):
        if self.handle is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
        finally:
            self.handle.close()
            self.handle = None


def _holder_path():
    return CACHE / "run.holder.json"


def _describe_holder():
    try:
        info = json.loads(_holder_path().read_text(encoding="utf-8"))
        return f"pid {info.get('pid')}, {info.get('mode')} run, started {info.get('started')}"
    except (FileNotFoundError, ValueError):
        return "unknown holder"


# --------------------------------------------------------------- selection

def changed_paths(since):
    """(changed, added_or_deleted) as repo-relative paths, against `since`."""
    changed, structural = set(), set()
    for line in _git(REPO, "diff", "--name-status", "--no-renames", since).splitlines():
        status, _, path = line.partition("\t")
        changed.add(path)
        if status[:1] in ("A", "D"):
            structural.add(path)
    for path in filter(None, _git(REPO, "ls-files", "-o", "--exclude-standard", "-z").split("\0")):
        changed.add(path)
        structural.add(path)
    if OUTER is not None:
        scope = [*OUTER_INSTRUCTIONS, ".claude/rules"]
        for line in _git(OUTER, "diff", "--name-status", "--no-renames", "HEAD", "--", *scope).splitlines():
            status, _, path = line.partition("\t")
            rel = _rel(OUTER / path)
            changed.add(rel)
            if status[:1] in ("A", "D"):
                structural.add(rel)
        for path in filter(None, _git(OUTER, "ls-files", "-o", "--exclude-standard", "-z", "--", *scope).split("\0")):
            rel = _rel(OUTER / path)
            changed.add(rel)
            structural.add(rel)
    return changed, structural


def script_importers(scripts_dir):
    """module -> the set of script modules that import it directly."""
    stems = {p.stem for p in scripts_dir.glob("*.py")}
    importers = {stem: set() for stem in stems}
    for path in scripts_dir.glob("*.py"):
        try:
            tree = ast.parse(path.read_bytes())
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name.split(".")[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module.split(".")[0]]
            else:
                continue
            for name in names:
                if name in importers and name != path.stem:
                    importers[name].add(path.stem)
    return importers


def expand_with_importers(changed, scripts_dir=None, scripts_rel=SCRIPTS_REL):
    """Add every script that transitively imports a changed script."""
    scripts_dir = scripts_dir or REPO / scripts_rel
    importers = script_importers(scripts_dir)
    prefix = scripts_rel + "/"
    todo = [p[len(prefix):-3] for p in changed if p.startswith(prefix) and p.endswith(".py") and "/" not in p[len(prefix):]]
    seen = set(todo)
    while todo:
        for parent in importers.get(todo.pop(), ()):
            if parent not in seen:
                seen.add(parent)
                todo.append(parent)
    return set(changed) | {f"{prefix}{stem}.py" for stem in seen}


def _ancestors(path):
    parts = path.split("/")[:-1]
    return {"/".join(parts[:i]) for i in range(1, len(parts) + 1)}


def select(test_files, deps, changed, structural):
    """The test files a change affects. `deps` is the merged map from a full run.

    Where FOLD_CASE is true every side is compared lower-cased. The fold is str.lower and runs
    after _ancestors, because os.path.normcase also turns '/' into '\\'. The returned names are
    the originals.
    """
    fold = str.lower if FOLD_CASE else (lambda text: text)
    changed_key = {fold(path) for path in changed}
    walked_targets = set()
    for path in structural:
        walked_targets |= {fold(folder) for folder in _ancestors(path)}
    deps_key = {fold(test): entry for test, entry in deps.items()}
    selected = []
    for test in test_files:
        entry = deps_key.get(fold(test))
        if (
            fold(test) in changed_key
            or entry is None
            or changed_key.intersection(fold(path) for path in entry["files"])
            or walked_targets.intersection(fold(path) for path in entry["dirs"])
        ):
            selected.append(test)
    return selected


def merge_deps(parts_dir):
    merged = {}
    for part in sorted(parts_dir.glob("deps-*.json")):
        for test, entry in json.loads(part.read_text(encoding="utf-8")).items():
            slot = merged.setdefault(test, {"files": set(), "dirs": set()})
            slot["files"].update(entry["files"])
            slot["dirs"].update(entry["dirs"])
    return merged


def _deps_stale():
    try:
        return time.time() - DEPS.stat().st_mtime > DEPS_MAX_AGE_S
    except FileNotFoundError:
        return True


def load_deps():
    try:
        raw = json.loads(DEPS.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None
    return {t: {"files": set(e["files"]), "dirs": set(e["dirs"])} for t, e in raw.items()}


# --------------------------------------------------------------------- run

def _have_xdist():
    return importlib.util.find_spec("xdist") is not None


def _pytest_reads_argfiles():
    """True when this interpreter's pytest, which runs the child, reads @<file> (8.2 on).

    An older pytest takes the targets on the command line, as before. The floor lives here,
    not in pytest.ini, because every other run rooted at that ini passes no argument file.
    """
    try:
        import pytest
    except ImportError:
        return False
    found = re.match(r"(\d+)\.(\d+)", pytest.__version__)
    return bool(found) and (int(found[1]), int(found[2])) >= (8, 2)


def _argfile_encoding():
    """The encoding and error handler argparse reads an @file with, in this Python.

    From 3.12 on it uses the filesystem encoding; before 3.12, the locale encoding. The
    pytest child and its xdist workers are this same interpreter with this environment, and
    run_pytest sets PYTHONUTF8 to this interpreter's UTF-8 mode, the one setting that changes
    both encodings, so each of them reads what this writes.
    """
    if sys.version_info >= (3, 12):
        return sys.getfilesystemencoding(), sys.getfilesystemencodeerrors()
    import locale
    return locale.getpreferredencoding(False), "strict"


def split_targets(targets):
    """(file lines, command-line targets) for pytest, which runs with cwd=REPO.

    A target under REPO is written relative to it: shorter, and free of the characters of
    the folders above the repo. argparse reads a leading '@' as another argument file, in
    the file and on the command line alike, and a leading '-' as an option, so such a
    target gets a './' prefix. A target goes to the file only when it is one line to
    str.splitlines(), which argparse splits the file with, and when it survives an encode
    and decode round trip in the @file encoding, so a lossy error handler such as 'replace'
    never writes a wrong path. Any other target stays on the command line on its own.
    """
    encoding, errors = _argfile_encoding()
    lines, direct = [], []
    for target in targets:
        try:
            target = str(Path(target).relative_to(REPO))
        except ValueError:
            pass
        if target.startswith(("@", "-")):
            target = os.curdir + os.sep + target
        try:
            exact = target.encode(encoding, errors).decode(encoding, errors) == target
        except (UnicodeError, LookupError):
            exact = False
        (lines if exact and target.splitlines() == [target] else direct).append(target)
    return lines, direct


def _node_id(rest):
    """The test id that `rest` starts with and that the line fixes, or None.

    The id ends at the end of the line or before " - <message>". A parametrized part
    "[<params>]" may hold spaces and " - ", so it closes at the first "]" that ends the line
    or comes before " - ". A param that holds "] - " is cut short there, which leaves the file
    part, the only part a subset selection reads, intact.
    """
    head = _ID_HEAD.match(rest)
    if head is None:
        return None
    tail = rest[head.end():]
    if not tail.startswith("["):
        return head.group() if tail == "" or tail.startswith(" - ") else None
    for at, char in enumerate(tail):
        if char == "]" and (at + 1 == len(tail) or tail.startswith(" - ", at + 1)):
            return rest[:head.end() + at + 1]
    return None


def _failed_id(line):
    """The test id a short-summary failure line names, or None when it does not fix one.

    FAILED and ERROR put the id right after the word. SUBFAILED puts a free-text label first,
    and the label can hold any of ")", "]", quotes, " - " and node-id shapes. So the id is
    taken only when the line holds one candidate for it: a place after a space where an id
    starts and whose file exists under REPO. Two candidates with different ids, or none, give
    None, and the caller counts the line as unattributed rather than guess.
    """
    word = _FAILED.match(line)
    if word is None:
        return None
    if word.group(1):
        return _node_id(line[word.end():])
    candidates = set()
    for space in re.finditer(" ", line[word.end():]):
        found = _node_id(line[word.end() + space.end():])
        if found is None:
            continue
        try:
            exists = (REPO / found.split("::")[0]).is_file()
        except (OSError, ValueError):
            exists = False
        if exists:
            candidates.add(found)
    return candidates.pop() if len(candidates) == 1 else None


def _named_failures(lines):
    """The test ids named by the failure lines under the last "short test summary info" header.

    Only that block is read. Failure-shaped lines in captured test output sit above it, and a
    copy of the header printed by a test sits above the real one, which comes last. A run with
    no header names nothing. The result keeps one entry per line, so a test named twice
    (SUBFAILED and FAILED) counts twice, as the summary line counts it.
    """
    headers = [at for at, line in enumerate(lines) if _SUMMARY_HEADER.match(line)]
    if not headers:
        return []
    return [name for name in map(_failed_id, lines[headers[-1] + 1:]) if name]


def run_pytest(targets, workers, record_deps, label):
    CACHE.mkdir(parents=True, exist_ok=True)
    log = CACHE / f"last-{label}.log"
    # The child and its xdist workers take this interpreter's UTF-8 mode, so each reads the
    # @file in the encoding _argfile_encoding names. The workers re-read the file and start
    # with no -X flag, so the mode travels in the environment, which they inherit.
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8=str(sys.flags.utf8_mode))
    cmd = [sys.executable, "-B", "-m", "pytest", "-q", "-rfEs", "-c", str(REPO / "pytest.ini")]
    if workers >= 2 and _have_xdist():
        cmd += ["-n", str(workers), "--dist", "loadfile"]
    parts_dir = CACHE / "deps-parts"
    if record_deps:
        parts_dir.mkdir(exist_ok=True)
        for old in parts_dir.glob("deps-*.json"):
            old.unlink()
        env["SUITE_DEPS_DIR"] = str(parts_dir)
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(TOOLS), env.get("PYTHONPATH")]))
        cmd += ["-p", "suite_deps"]
    # The targets go in a file that pytest reads as one @<file> argument, one per line.
    # Measured 2026-12-21: 249 targets on the command line passed Windows's 32,767-character
    # limit, and the run failed to start with WinError 206. Bytes, LF only, so no path ends
    # in \r, in the encoding the child's argparse reads the file with.
    if _pytest_reads_argfiles():
        lines, direct = split_targets(targets)
    else:
        lines, direct = [], list(targets)
        if sum(len(t) + 1 for t in direct) > ARGV_NOTICE_CHARS:
            print(f"the command line holds {len(direct)} test targets, and Windows refuses one longer "
                  f"than 32,767 characters. pytest reads them from a file from 8.2 on: {sys.executable} "
                  "-m pip install -U pytest", flush=True)
    if lines:
        encoding, errors = _argfile_encoding()
        argfile = CACHE / f"last-{label}.args"
        argfile.write_bytes("".join(f"{line}\n" for line in lines).encode(encoding, errors))
        cmd.append(f"@{argfile}")
    cmd += direct
    start = time.monotonic()
    with open(log, "wb") as out:
        code = subprocess.run(cmd, cwd=REPO, env=env, stdout=out, stderr=subprocess.STDOUT, check=False).returncode
    duration = round(time.monotonic() - start, 1)
    text = log.read_text(encoding="utf-8", errors="replace")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    found = next((line.strip("= ") for line in reversed(lines) if _SUMMARY.search(line)), None)
    summary = found or f"pytest exit {code}, no summary line"
    matched = _named_failures(lines)
    failed = sorted(set(matched))
    # Failures the summary counts that no line named. The matched ids stay undeduplicated: a
    # subtests-fixture breach prints a SUBFAILED line and a FAILED line, and the summary counts both.
    if found is not None:
        expected = sum(int(n) for pattern in (_FAILED_COUNT, _ERROR_COUNT) for n in pattern.findall(found))
        unattributed = max(0, expected - len(matched))
    else:
        unattributed = 1 if code == 1 else 0
    # A failing run that names no test (no header, or counts the lines do not show) keeps a
    # non-zero count, so no stored result of it answers a subset as green.
    if code == 1 and not matched:
        unattributed = max(unattributed, 1)
    if record_deps and code in (0, 1):
        merged = merge_deps(parts_dir)
        if merged:
            payload = {t: {"files": sorted(e["files"]), "dirs": sorted(e["dirs"])} for t, e in sorted(merged.items())}
            DEPS.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
    return {"returncode": code, "summary": summary, "failed": failed, "unattributed": unattributed,
            "duration_s": duration, "log": str(log)}


def _report(mode, fp, result, note):
    print(f"suite {mode}: {result['summary']}")
    print(f"  tree {fp[:12]} | {note} | {result['duration_s']} s | log {result['log']}")
    for node in result["failed"]:
        print(f"  FAILED {node}")
    if result.get("unattributed"):
        print(f"  {result['unattributed']} failure(s) not matched to a test id; read the log")


# -------------------------------------------------------------------- main

def _test_files():
    return sorted(_rel(p) for p in TESTS.glob("test_*.py"))


def plan_changed(since):
    """(targets, reason). targets None means escalate to the full suite."""
    deps = load_deps()
    if deps is None:
        return None, "no dependency map yet"
    changed, structural = changed_paths(since)
    hit = sorted(changed & HARNESS)
    if hit:
        return None, f"harness changed: {', '.join(hit)}"
    expanded = expand_with_importers(changed)
    return select(_test_files(), deps, expanded, structural), f"{len(changed)} changed path(s)"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--full", action="store_true", help="run every test file")
    mode.add_argument("--changed", action="store_true", help="run only affected test files (default)")
    parser.add_argument("--list", action="store_true", help="print the --changed selection and exit")
    parser.add_argument("--since", default="HEAD", help="git revision the change is measured from (default HEAD)")
    parser.add_argument("--no-cache", action="store_true", help="ignore a stored result and run")
    parser.add_argument("--record-deps", action="store_true", help="refresh the dependency map on this full run")
    parser.add_argument("-n", "--workers", type=int, default=DEFAULT_WORKERS, help=f"xdist workers (default {DEFAULT_WORKERS})")
    parser.add_argument("--wait", type=int, default=DEFAULT_WAIT, help=f"seconds to wait for another run's lock (default {DEFAULT_WAIT})")
    args = parser.parse_args(argv)

    full = args.full
    targets, reason = (None, "requested") if full else plan_changed(args.since)
    if targets is None:
        full = True
    if args.list:
        print(f"full suite ({reason})" if full else f"{len(targets)} test file(s) ({reason})")
        for test in targets or ():
            print(f"  {test}")
        return 0
    if not full and not targets:
        print(f"suite changed: no affected test files ({reason})")
        return 0

    fp = fingerprint()
    mode_name = "full" if full else "changed"
    key_full = f"{fp}-full"
    key = key_full if full else f"{fp}-changed-{hashlib.sha256(chr(0).join(targets).encode()).hexdigest()[:16]}"

    def cached():
        if args.no_cache:
            return None
        hit = load_result(key)
        if hit is None and not full:
            whole = load_result(key_full)
            # A full result for this tree answers any subset of it, when its failure list is
            # complete. A result with failures no line named (or no count at all, as a result
            # stored before the count existed) cannot say which subset they belong to, so the
            # subset runs.
            if whole is not None and not (whole["returncode"] in (0, 1) and whole.get("unattributed") != 0):
                mine = [n for n in whole["failed"] if n.split("::")[0] in targets]
                hit = dict(whole, failed=mine, returncode=1 if mine else 0 if whole["returncode"] in (0, 1) else whole["returncode"])
        return hit

    hit = cached()
    if hit is not None:
        _report(mode_name, fp, hit, "cached result for this tree")
        return hit["returncode"]

    lock = MachineLock(CACHE / "run.lock")
    deadline = time.monotonic() + args.wait
    announced = False
    while not lock.try_acquire():
        if not announced:
            print(f"waiting for another suite run ({_describe_holder()})", flush=True)
            announced = True
        if time.monotonic() >= deadline:
            print(f"suite {mode_name}: another run still holds the lock after {args.wait} s. "
                  "Re-run this command later; a finished run's result is read from the cache.")
            return EXIT_BUSY
        time.sleep(2)
    try:
        hit = cached()
        if hit is not None:
            _report(mode_name, fp, hit, "result stored by the run this call waited for")
            return hit["returncode"]
        _holder_path().write_text(json.dumps({
            "pid": os.getpid(), "mode": mode_name, "started": time.strftime("%Y-%m-%d %H:%M:%S"),
        }), encoding="utf-8")
        run_targets = [str(TESTS)] if full else [str(REPO / t) for t in targets]
        workers = args.workers if full else min(args.workers, len(targets) // 4)
        if workers >= 2 and not _have_xdist():
            print("pytest-xdist is not installed, so this run uses one process. A full run then takes "
                  f"381-553 s instead of about 240 s. Install it: {sys.executable} -m pip install pytest-xdist",
                  flush=True)
        result = run_pytest(run_targets, workers, record_deps=full and (args.record_deps or _deps_stale()), label=mode_name)
        result["files"] = len(_test_files()) if full else len(targets)
        after = fingerprint()
        if after == fp:
            store_result(key, result)
            note = f"{result['files']} file(s), {reason}, stored"
        else:
            note = f"{result['files']} file(s), {reason}, NOT stored: the tree changed during the run"
        _report(mode_name, fp, result, note)
        return result["returncode"]
    finally:
        _holder_path().unlink(missing_ok=True)
        lock.release()


if __name__ == "__main__":
    sys.exit(main())
