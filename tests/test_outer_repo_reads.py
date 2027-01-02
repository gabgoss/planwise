#!/usr/bin/env python3
"""Flag a plugin test that reads a path above the plugin repo root.

The plugin repo ships on its own. A test that climbs out of the repo reads a
file the plugin repo does not hold. Outside the authoring project that file is
absent, and a skip guard turns the test into a silent skip.

`outer_reads(root)` walks every `<root>/tests/**/*.py` except `tests/fixtures/`
and reports each file that climbs above `root`. The path reader follows a path
through assignments, in order: `parents[N]`, runs of `.parent`, nested
`os.path.dirname`, a `..` join, `Path.cwd()`, a name that holds a path, a name
used inside a function, and an absolute path that a file function or a file
method reads. The real-tree test requires the flagged set to equal a reviewed
allowlist exactly, so a new outer read and a stale allowlist entry both fail.
Every skip guard in an allowlisted file, for any cause, names the checkout state
in its reason. The skip reader sees `skipUnless`, `skipIf`, `skipif`, `skip`,
`self.skipTest`, `pytest.skip`, `pytest.importorskip` and a raised `SkipTest`.

A test file that holds a frozen contract carries a marker comment, and the walk
requires the marked files to equal the reviewed list `FROZEN_CONTRACT_FILES`.
No marked file holds a skip guard of any form.

CI checks the plugin repo out alone, so a guarded outer read skips there. The
suite log of the full run holds one line for each skip reason. The CI step
`Every skip is reviewed` passes that log to this file with `--skip-report`. The
skips of the run must equal the reviewed list of its platform, so a guarded
outer read whose path the reader cannot follow still fails there. A new test
that skips on one CI platform needs a new entry in `REVIEWED_CI_SKIPS` in the
same pull request.

Residual gaps:
- A new file that holds a frozen contract, with neither a marker nor a list entry, still passes.
- The gate cannot tell a frozen source from a living one, and it does not check that an allowlisted source is living.
- The path reader misses a path computed at run time, a loop over `.parents`, a name held on `self` or `cls`,
  a name imported from another file, a tuple assignment, a join with a part that is not a literal,
  and a relative literal that is read from the current folder.
- An absolute path is flagged where a file function or a file method reads it, not where it is only data.
  Many tests use absolute paths as sample data.
- The walk reads the plugin's tests/ folder only. Check a read in hooks_wip/, tooling/ or labs_wip/ by hand.
- The CI step misses a test that checks the path in an `if` and asserts nothing.
- pytest reports a raised `SkipTest` at its own `_pytest/unittest.py`, not at the test file.
  The CI step still fails on it, but it names that path. An allowlisted file must use a decorator.

Dev-only: lives in tests/, which does not ship.

Run with:  python -m pytest tests/test_outer_repo_reads.py -q -rs
CI step:   python -B tests/test_outer_repo_reads.py --skip-report <suite log>
"""

import ast
import io
import re
import sys
import tempfile
import tokenize
import unittest
from pathlib import Path
from typing import NamedTuple

PLUGIN_REPO = Path(__file__).resolve().parents[1]

# Reviewed outer reads. Each key is a test file that reads above the repo root
# on purpose, because its subject lives in the authoring project. The value
# names that subject. Re-review the list whenever it changes. An entry goes when its read goes.
ALLOWED_OUTER_READS = {
    "tests/test_section_citations.py": "living source: outer .claude/rules/ and CLAUDE.md",
}

# Every skip guard in an allowlisted file names the checkout state in its reason.
SKIP_REASON_PHRASE = "checked out alone"

# A skip guard by name, to the position of its reason among the positional arguments.
# `skipif` of pytest takes its reason by keyword only. A reason is read from these keywords too.
SKIP_REASON_AT = {
    "skipUnless": 1,
    "skipIf": 1,
    "skipTest": 0,
    "skip": 0,
    "SkipTest": 0,
    "importorskip": 2,
    "skipif": None,
}
REASON_KEYWORDS = ("reason", "msg")

# The fixture folder holds sample trees, not tests, so the walk leaves it out.
EXCLUDED_DIRS = ("tests/fixtures/",)

# A test file that holds a frozen contract carries this marker as a comment.
# The value names the contract. The walk of `frozen_contract_problems` must find the same files.
FROZEN_MARKER = "# frozen-contract:"
FROZEN_CONTRACT_FILES = {
    "tests/test_scaffolding_agents.py": "STATUS_FIELDS and AGENT_READS, the handoff contract of the scaffolding agents",
}

# Skips that CI reports for the full run, one set for each platform, as (file, reason).
# The log must hold these skips and the allowlisted skip, no fewer and no more.
REVIEWED_CI_SKIPS = {
    "win32": {
        ("tests/test_atomic_replace.py", "Windows has no owner, group and other permission bits"),
        ("tests/test_auto_run.py", "Windows has no executable bit"),
        ("tests/test_gitignore_entry.py", "POSIX file modes only"),
        ("tests/test_migrate_backlog_index.py", "POSIX permission modes do not apply on Windows"),
        ("tests/test_plan_decisions.py", "Windows gets no change of the mode"),
        ("tests/test_plan_decisions.py", "only POSIX has a umask that binds"),
        ("tests/test_plan_decisions.py", "only POSIX has these modes, and they do not bind the user root"),
        ("tests/test_run_proofs.py", "a symbolic link to a file needs a right on Windows"),
        ("tests/test_run_trees.py", "a link to a file needs a right on Windows"),
        ("tests/test_update_backlog_create_lock.py", "Windows refuses to delete an open lock file"),
        (
            "tests/test_feedback_post.py",
            "the fake's Windows wrapper is a .cmd shim, which the driver skips by design",
        ),
    },
    "linux": {
        ("tests/test_atomic_replace.py", "a held file blocks a rename on Windows only"),
        ("tests/test_atomic_replace.py", "a held file blocks a replace on Windows only"),
        ("tests/test_auto_run.py", "only Windows reads a path without regard to case"),
        (
            "tests/test_config_gen_feedback_keys.py",
            "the checked writer translates newlines per platform",
        ),
        (
            "tests/test_doctor_probes.py",
            "step 7 matches drive-letter paths only, so a POSIX tmp_path is never flagged",
        ),
        ("tests/test_doctor_probes.py", "a Git-Bash drive path only names a project on Windows"),
        ("tests/test_parse_lessons.py", "the extended-length prefix exists only on Windows"),
        ("tests/test_plan_build_checks.py", "this system tells two spellings of one name apart"),
        ("tests/test_plan_built_checks.py", "this system tells two spellings of one name apart"),
        ("tests/test_plan_copies.py", "this system tells two spellings of one name apart"),
        ("tests/test_recovery_artifact_cleanup.py", "junctions exist only on Windows"),
        ("tests/test_run_programs.py", "Windows PowerShell stands on Windows only"),
        ("tests/test_spawn_clauses.py", "only Windows has the shell cmd"),
        ("tests/test_spawn_clauses.py", "only the shells of Windows write in a code page"),
        ("tests/test_task_file_places.py", "this system tells two spellings of one name apart"),
    },
}

ABSOLUTE = re.compile(r"[A-Za-z]:[\\/]|[\\/]")
KEEPS_LEVEL = {"Path", "PurePath", "str", "fspath", "abspath", "realpath", "normpath"}
KEEPS_LEVEL_METHODS = {"resolve", "absolute", "as_posix", "with_name", "with_suffix"}
READ_METHODS = {
    "read_text", "read_bytes", "open", "is_file", "is_dir", "exists", "iterdir", "glob", "rglob", "stat",
}
READ_FUNCTIONS = {"open", "isfile", "isdir", "exists", "listdir", "scandir", "walk"}


class Walk(NamedTuple):
    scanned: int
    flagged: dict
    unparsed: list


class Spot(NamedTuple):
    """A path as its level below the repo root. `low` is the lowest level it passed."""

    level: int
    low: int
    absolute: bool = False


def _called(func):
    return func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")


def _move(spot, steps):
    level = spot.level + steps
    return spot if spot.absolute else Spot(level, min(spot.low, level))


def _as_spot(value):
    if isinstance(value, str) and ABSOLUTE.match(value):
        return Spot(0, 0, absolute=True)
    return value if isinstance(value, Spot) else None


def _join(spot, parts):
    for part in parts:
        if _as_spot(part) is not None:
            spot = _as_spot(part)
        elif isinstance(part, str):
            for name in re.split(r"[\\/]", part):
                if name not in ("", "."):
                    spot = _move(spot, -1 if name == ".." else 1)
        else:
            return None
    return spot


class PathReader:
    """Follow path values through assignments, in order. An unknown value is None."""

    def __init__(self, source, depth):
        self.depth = depth
        self.lines = set()
        self.functions = []
        names = {}
        self.block(ast.parse(source).body, names, names)
        while self.functions:
            function, outer = self.functions.pop()
            args = function.args
            params = [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]
            local = {**outer, **{p.arg: None for p in params if p is not None}}
            self.block(function.body, local, local)

    def spot(self, node, names):
        return _as_spot(self.value(node, names))

    def value(self, node, names):
        if isinstance(node, ast.Constant):
            return node.value if isinstance(node.value, (str, int)) else None
        if isinstance(node, ast.Name):
            return Spot(self.depth, self.depth) if node.id == "__file__" else names.get(node.id)
        if isinstance(node, ast.Attribute):
            if node.attr == "pardir":
                return ".."
            base = self.spot(node.value, names) if node.attr == "parent" else None
            return None if base is None else _move(base, -1)
        if isinstance(node, ast.Subscript) and getattr(node.value, "attr", "") == "parents":
            base = self.spot(node.value.value, names)
            index = self.value(node.slice, names)
            return _move(base, -index - 1) if base is not None and isinstance(index, int) and index >= 0 else None
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            base = self.spot(node.left, names)
            return None if base is None else _join(base, [self.value(node.right, names)])
        return self.call(node, names) if isinstance(node, ast.Call) else None

    def call(self, node, names):
        name = _called(node.func)
        if name in ("cwd", "getcwd"):
            return Spot(0, 0)
        args = [self.value(arg, names) for arg in node.args]
        first = _as_spot(args[0]) if args else None
        if first is not None and name == "dirname":
            return _move(first, -1)
        if first is not None and (name in KEEPS_LEVEL or name == "join"):
            return _join(first, args[1:])
        base = self.spot(node.func.value, names) if isinstance(node.func, ast.Attribute) else None
        if base is not None and name == "joinpath":
            return _join(base, args)
        return base if name in KEEPS_LEVEL_METHODS else None

    def check(self, expression, names):
        for node in ast.walk(expression):
            if not isinstance(node, ast.expr) or isinstance(node, ast.Name):
                continue
            spot = self.spot(node, names)
            if spot is not None and spot.low < 0:
                parts = [self.spot(child, names) for child in ast.iter_child_nodes(node)]
                if not any(part is not None and part.low < 0 for part in parts):
                    self.lines.add(node.lineno)
            if isinstance(node, ast.Call):
                read = None
                if isinstance(node.func, ast.Attribute) and node.func.attr in READ_METHODS:
                    read = self.spot(node.func.value, names)
                if read is None and _called(node.func) in READ_FUNCTIONS and node.args:
                    read = self.spot(node.args[0], names)
                if read is not None and read.absolute:
                    self.lines.add(node.lineno)

    def bind(self, target, value, names):
        if isinstance(target, ast.Name):
            names[target.id] = value
            return
        for node in ast.walk(target):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                names[node.id] = None

    def block(self, body, names, outer):
        """Read statements in order. `outer` holds the names that a nested function sees."""
        for statement in body:
            for child in ast.iter_child_nodes(statement):
                if isinstance(child, (ast.expr, ast.arguments, ast.withitem)):
                    self.check(child, names)
                if isinstance(child, ast.withitem) and child.optional_vars is not None:
                    self.bind(child.optional_vars, None, names)
            if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
                names[statement.name] = None
                self.functions.append((statement, outer))
                continue
            if isinstance(statement, ast.ClassDef):
                self.block(statement.body, dict(names), outer)
                continue
            if isinstance(statement, ast.Assign):
                for target in statement.targets:
                    self.bind(target, self.value(statement.value, names), names)
            elif isinstance(statement, ast.AnnAssign) and statement.value is not None:
                self.bind(statement.target, self.value(statement.value, names), names)
            elif isinstance(statement, (ast.AugAssign, ast.For, ast.AsyncFor)):
                self.bind(statement.target, None, names)
            for field in ("body", "orelse", "finalbody"):
                self.block(getattr(statement, field, []), names, outer)
            for part in [*getattr(statement, "handlers", []), *getattr(statement, "cases", [])]:
                self.block(part.body, names, outer)


def outer_reads_in_source(source, depth):
    """Return the line numbers where the source climbs above the repo root.

    `depth` is the number of path parts of the file below the root, so
    `tests/test_x.py` has depth 2. `__file__` sits at level `depth`, each
    `.parent` or `..` goes one level up, and a level below 0 is above the root.
    `Path.cwd()` counts as the root, so only a climb from it is flagged. An
    absolute path is flagged where a file function or a file method reads it.
    """
    return sorted(PathReader(source, depth).lines)


def _reason_of(node, position):
    reason = None
    for keyword in node.keywords:
        if keyword.arg in REASON_KEYWORDS:
            reason = keyword.value
    if reason is None and position is not None and len(node.args) > position:
        reason = node.args[position]
    if isinstance(reason, ast.Constant) and isinstance(reason.value, str):
        return reason.value
    return None


def skip_reasons(source):
    """Return the reason text of every skip guard in the source, in source order.

    A guard whose reason is not a literal string gives None, and so does a bare
    `@pytest.mark.skip` or a raised `SkipTest` without a call.
    """
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            name = _called(node.func)
            if name in SKIP_REASON_AT:
                found.append((node.lineno, node.col_offset, _reason_of(node, SKIP_REASON_AT[name])))
        elif isinstance(node, ast.Raise):
            if node.exc is not None and not isinstance(node.exc, ast.Call) and _called(node.exc) == "SkipTest":
                found.append((node.lineno, node.col_offset, None))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            for decorator in node.decorator_list:
                if not isinstance(decorator, ast.Call) and _called(decorator) == "skip":
                    found.append((decorator.lineno, decorator.col_offset, None))
    return [reason for _line, _column, reason in sorted(found, key=lambda entry: entry[:2])]


def _test_sources(root):
    """Yield (relative path, path) of each test file under `<root>/tests/` that the walk reads."""
    root = Path(root)
    for path in sorted((root / "tests").rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if any(rel.startswith(folder) for folder in EXCLUDED_DIRS):
            continue
        yield rel, path


def outer_reads(root):
    """Walk `<root>/tests/**/*.py` and return what climbs above `root`."""
    root = Path(root)
    scanned = 0
    flagged = {}
    unparsed = []
    for rel, path in _test_sources(root):
        scanned += 1
        try:
            source = path.read_text(encoding="utf-8")
            hits = outer_reads_in_source(source, len(path.relative_to(root).parts))
        except (SyntaxError, UnicodeDecodeError):
            unparsed.append(rel)
            continue
        if hits:
            flagged[rel] = hits
    return Walk(scanned, flagged, unparsed)


def allowlist_problems(walk, allowed):
    """Messages for a flagged file that is not in the list, and for an entry whose file is not flagged."""
    problems = [
        f"{rel}: reads above the repo root and is not in the reviewed list"
        for rel in sorted(set(walk.flagged) - set(allowed))
    ]
    problems += [
        f"{rel}: is in the reviewed list but the walk does not flag it, so the entry is stale"
        for rel in sorted(set(allowed) - set(walk.flagged))
    ]
    return problems


def skip_phrase_problems(rel, source):
    """Messages for a file without a skip guard, or a guard whose reason lacks the phrase."""
    reasons = skip_reasons(source)
    if not reasons:
        return [f"{rel}: holds no skip guard, so the outer read is unguarded"]
    problems = []
    for reason in reasons:
        if reason is None:
            problems.append(f"{rel}: has a skip guard whose reason is not a literal")
        elif SKIP_REASON_PHRASE not in reason:
            problems.append(f"{rel}: skip reason {reason!r} does not say {SKIP_REASON_PHRASE!r}")
    return problems


def frozen_contract_problems(root, listed):
    """Messages for a marked file that is not listed, a listed file without a marker, and a marked file with a skip guard.

    The marker counts only as a comment, so a marker inside a string does not.
    """
    marked = set()
    problems = []
    for rel, path in _test_sources(root):
        try:
            source = path.read_text(encoding="utf-8")
            tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
            guards = skip_reasons(source)
        except (SyntaxError, UnicodeDecodeError, tokenize.TokenError):
            continue
        if not any(t.type == tokenize.COMMENT and t.string.startswith(FROZEN_MARKER) for t in tokens):
            continue
        marked.add(rel)
        if guards:
            problems.append(f"{rel}: holds a frozen contract and a skip guard, so the contract can skip")
    problems += [
        f"{rel}: carries the frozen-contract marker and is not in the reviewed list"
        for rel in sorted(marked - set(listed))
    ]
    problems += [
        f"{rel}: is in the reviewed list but carries no frozen-contract marker"
        for rel in sorted(set(listed) - marked)
    ]
    return problems


SKIP_LINE = re.compile(r"^SKIPPED \[(\d+)\] (.+?\.py):(\d+): (.*?)\s*$")


def _under_tests(path):
    """Keep a reported path from its last `tests/` folder, or the whole path when it has none."""
    parts = path.replace("\\", "/").split("/")
    folders = [index for index, part in enumerate(parts[:-1]) if part == "tests"]
    return "/".join(parts[folders[-1]:]) if folders else "/".join(parts)


def skips_in_report(text):
    """Return (file, reason) for each `SKIPPED [n] <path>.py:<line>: <reason>` line of a pytest report."""
    found = []
    for line in text.splitlines():
        match = SKIP_LINE.match(line)
        if match:
            found.append((_under_tests(match.group(2)), match.group(4)))
    return found


def skip_report_problems(text, platform):
    """Messages for a skip report whose skips differ from the reviewed list of the platform.

    A skip is fine when the platform list names it, or when it is a skip of an
    allowlisted file whose reason holds the phrase. An empty report fails,
    because the reviewed entries and the allowlisted file did not skip.
    """
    reviewed = REVIEWED_CI_SKIPS.get(platform)
    if reviewed is None:
        return [f"no reviewed skip list for the platform {platform!r}"]
    seen = set(skips_in_report(text))
    problems = []
    for rel, reason in sorted(seen - reviewed):
        if rel in ALLOWED_OUTER_READS and SKIP_REASON_PHRASE in reason:
            continue
        problems.append(f"{rel}: skip {reason!r} is not in the reviewed list")
    problems += [f"{rel}: reviewed skip {reason!r} did not skip" for rel, reason in sorted(reviewed - seen)]
    skipped_files = {rel for rel, _reason in seen}
    problems += [
        f"{rel}: allowlisted file did not skip, so its outer read is not guarded here"
        for rel in sorted(set(ALLOWED_OUTER_READS) - skipped_files)
    ]
    return problems


def skip_report_main(argv):
    """The CI step: read the suite log, print the number of skips and each problem, return the exit code."""
    sys.stdout.reconfigure(errors="backslashreplace")
    log = Path(argv[argv.index("--skip-report") + 1])
    text = log.read_text(encoding="utf-8", errors="replace")
    print(f"{len(skips_in_report(text))} skip line(s) in {log.as_posix()} on {sys.platform}")
    problems = skip_report_problems(text, sys.platform)
    for problem in problems:
        print(f"::error::{problem}")
    return 1 if problems else 0


KNOWN_BAD = (
    "import unittest\n"
    "from pathlib import Path\n"
    'CONTRACT = Path(__file__).resolve().parents[3] / "x.md"\n'
    '@unittest.skipUnless(CONTRACT.is_file(), "outside")\n'
    "class T(unittest.TestCase):\n"
    "    pass\n"
)

KNOWN_GOOD = (
    "import unittest\n"
    "from pathlib import Path\n"
    'CONTRACT = Path(__file__).resolve().parents[1] / "x.md"\n'
    '@unittest.skipUnless(CONTRACT.is_file(), "outside")\n'
    "class T(unittest.TestCase):\n"
    "    pass\n"
)

# (label, source that climbs, lines flagged, the same form one level lower), all read at depth 2.
CLIMBS = (
    (
        "a path held in a name first",
        "from pathlib import Path\nHERE = Path(__file__).resolve()\nROOT = HERE.parents[2]\nX = ROOT / 'x.md'\n",
        [3],
        "from pathlib import Path\nHERE = Path(__file__).resolve()\nROOT = HERE.parents[1]\nX = ROOT / 'x.md'\n",
    ),
    (
        "PLUGIN_REPO.parent",
        "from pathlib import Path\nPLUGIN_REPO = Path(__file__).resolve().parents[1]\nOUTER = PLUGIN_REPO.parent\n",
        [3],
        "from pathlib import Path\nPLUGIN_REPO = Path(__file__).resolve().parents[0]\nOUTER = PLUGIN_REPO.parent\n",
    ),
    (
        "three nested os.path.dirname",
        "import os\nX = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))\n",
        [2],
        "import os\nX = os.path.dirname(os.path.dirname(__file__))\n",
    ),
    (
        "a .. join with a slash",
        "from pathlib import Path\nX = Path(__file__).parent / '..' / '..' / 'x.md'\n",
        [2],
        "from pathlib import Path\nX = Path(__file__).parent / '..' / 'x.md'\n",
    ),
    (
        "a .. join with os.path.join",
        "import os\nX = os.path.join(os.path.dirname(__file__), '..', '..', 'x.md')\n",
        [2],
        "import os\nX = os.path.join(os.path.dirname(__file__), '..', 'x.md')\n",
    ),
    (
        "Path.cwd().parent",
        "from pathlib import Path\nX = Path.cwd().parent\n",
        [2],
        "from pathlib import Path\nX = Path.cwd() / 'x.md'\n",
    ),
    (
        "an absolute path that a file method reads",
        "from pathlib import Path\nX = Path('C:/work/CLAUDE.md').read_text()\n",
        [2],
        "def show(text):\n    return text\nX = show('C:/work/CLAUDE.md')\n",
    ),
    (
        "a mixed chain .parent.parents[1]",
        "from pathlib import Path\nX = Path(__file__).parent.parents[1]\n",
        [2],
        "from pathlib import Path\nX = Path(__file__).parent.parents[0]\n",
    ),
    (
        "a climb inside a function from a module-level name",
        "from pathlib import Path\nHERE = Path(__file__).resolve().parents[1]\ndef load():\n    return HERE.parent / 'x.md'\n",
        [4],
        "from pathlib import Path\nHERE = Path(__file__).resolve().parents[1]\ndef load(HERE):\n    return HERE.parent / 'x.md'\n",
    ),
)

PHRASE_REASON = "plugin repo checked out alone"

# (label, a guard without the phrase, the same guard with it).
SKIPS = (
    (
        "self.skipTest",
        "import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.skipTest('outside')\n",
        f"import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.skipTest('{PHRASE_REASON}')\n",
    ),
    (
        "pytest.skip",
        "import pytest\ndef test_a():\n    pytest.skip('outside')\n",
        f"import pytest\ndef test_a():\n    pytest.skip('{PHRASE_REASON}')\n",
    ),
    (
        "pytest.importorskip",
        "import pytest\nyaml = pytest.importorskip('yaml')\n",
        f"import pytest\nyaml = pytest.importorskip('yaml', reason='{PHRASE_REASON}')\n",
    ),
    (
        "a raised SkipTest",
        "import unittest\ndef helper():\n    raise unittest.SkipTest('outside')\n",
        f"import unittest\ndef helper():\n    raise unittest.SkipTest('{PHRASE_REASON}')\n",
    ),
)

SKIP_UNLESS = "import unittest\n@unittest.skipUnless(True, 'outside')\nclass T(unittest.TestCase):\n    pass\n"


def _plant(scratch, files):
    for rel, text in files.items():
        target = Path(scratch) / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


def _report(entries, platform_skips=()):
    """Report text in the measured shape: one SKIPPED line for each (file, reason)."""
    lines = ["short test summary info"]
    for number, (rel, reason) in enumerate([*entries, *platform_skips], start=10):
        lines.append(f"SKIPPED [1] {rel}:{number}: {reason}")
    lines.append("1 failed, 40 passed, 9 skipped in 12.34s")
    return "\n".join(lines) + "\n"


ALLOWED_SKIP = [("tests/test_section_citations.py", f"the outer files are absent: {PHRASE_REASON}")]


class TestKnownArms(unittest.TestCase):
    def test_known_bad_outer_read_is_flagged(self):
        self.assertEqual([3], outer_reads_in_source(KNOWN_BAD, depth=2))

    def test_known_good_repo_read_is_not_flagged(self):
        self.assertEqual([], outer_reads_in_source(KNOWN_GOOD, depth=2))

    def test_parent_hops_are_read_at_the_same_height(self):
        two = "from pathlib import Path\nX = Path(__file__).resolve().parent.parent\n"
        three = "from pathlib import Path\nX = Path(__file__).resolve().parent.parent.parent\n"
        self.assertEqual([], outer_reads_in_source(two, depth=2))
        self.assertEqual([2], outer_reads_in_source(three, depth=2))

    def test_depth_moves_the_root(self):
        source = "from pathlib import Path\nX = Path(__file__).parents[2]\n"
        self.assertEqual([], outer_reads_in_source(source, depth=3))
        self.assertEqual([2], outer_reads_in_source(source, depth=2))

    def test_unrelated_parents_index_is_not_flagged(self):
        source = "X = other.parents[9]\nY = some.parent.parent.parent.parent\n"
        self.assertEqual([], outer_reads_in_source(source, depth=2))

    def test_skip_reason_reader_sees_both_decorator_shapes(self):
        source = (
            "import pytest, unittest\n"
            '@unittest.skipUnless(True, "plugin repo checked out alone")\n'
            "def a(): pass\n"
            '@pytest.mark.skipif(True, reason="elsewhere")\n'
            "def b(): pass\n"
        )
        self.assertEqual(["plugin repo checked out alone", "elsewhere"], skip_reasons(source))

    def test_bad_arm_skip_reason_lacks_the_phrase(self):
        self.assertEqual(["outside"], skip_reasons(KNOWN_BAD))
        self.assertNotIn(SKIP_REASON_PHRASE, skip_reasons(KNOWN_BAD)[0])

    def test_each_climbing_form_is_flagged(self):
        for label, bad, lines, _good in CLIMBS:
            with self.subTest(form=label):
                self.assertEqual(lines, outer_reads_in_source(bad, depth=2))

    def test_each_form_inside_the_repo_is_not_flagged(self):
        for label, _bad, _lines, good in CLIMBS:
            with self.subTest(form=label):
                self.assertEqual([], outer_reads_in_source(good, depth=2))

    def test_each_skip_form_without_the_phrase_is_a_problem(self):
        for label, without, _with in SKIPS:
            with self.subTest(form=label):
                problems = skip_phrase_problems("tests/test_x.py", without)
                self.assertEqual(1, len(problems), problems)
                self.assertTrue(problems[0].startswith("tests/test_x.py:"), problems)

    def test_each_skip_form_with_the_phrase_passes(self):
        for label, _without, with_phrase in SKIPS:
            with self.subTest(form=label):
                self.assertEqual([], skip_phrase_problems("tests/test_x.py", with_phrase))


class TestPlantedFile(unittest.TestCase):
    def test_a_planted_outer_read_and_the_fixtures_folder(self):
        with tempfile.TemporaryDirectory() as scratch:
            tests = Path(scratch) / "tests"
            (tests / "fixtures").mkdir(parents=True)
            (tests / "test_ok.py").write_text(KNOWN_GOOD, encoding="utf-8")
            (tests / "test_probe_outer.py").write_text(KNOWN_BAD, encoding="utf-8")
            (tests / "fixtures" / "sample.py").write_text(KNOWN_BAD, encoding="utf-8")
            (tests / "test_broken.py").write_text("def (:\n", encoding="utf-8")
            walk = outer_reads(scratch)
        self.assertEqual(3, walk.scanned)
        self.assertEqual({"tests/test_probe_outer.py": [3]}, walk.flagged)
        self.assertEqual(["tests/test_broken.py"], walk.unparsed)

    def test_a_stale_allowlist_entry_is_reported(self):
        with tempfile.TemporaryDirectory() as scratch:
            _plant(scratch, {"tests/test_plain.py": KNOWN_GOOD, "tests/test_outer.py": KNOWN_BAD})
            walk = outer_reads(scratch)
        stale = {"tests/test_plain.py": "no longer reads outside", "tests/test_outer.py": "living source"}
        problems = allowlist_problems(walk, stale)
        self.assertEqual(1, len(problems), problems)
        self.assertIn("tests/test_plain.py", problems[0])
        self.assertIn("stale", problems[0])
        unlisted = allowlist_problems(walk, {})
        self.assertEqual(1, len(unlisted), unlisted)
        self.assertIn("tests/test_outer.py", unlisted[0])
        self.assertEqual([], allowlist_problems(walk, {"tests/test_outer.py": "living source"}))


class TestFrozenContract(unittest.TestCase):
    MARKED = f"{FROZEN_MARKER} no skip guard may enter this file.\nTABLE = (1, 2)\n"

    def test_a_skip_guard_in_a_frozen_contract_file_is_reported(self):
        guards = [(label, with_phrase) for label, _without, with_phrase in SKIPS] + [("skipUnless", SKIP_UNLESS)]
        for label, guard in guards:
            with self.subTest(form=label), tempfile.TemporaryDirectory() as scratch:
                _plant(scratch, {"tests/test_pinned.py": self.MARKED + guard})
                problems = frozen_contract_problems(scratch, {"tests/test_pinned.py": "the table"})
                self.assertEqual(1, len(problems), problems)
                self.assertIn("tests/test_pinned.py", problems[0])
                self.assertIn("skip guard", problems[0])

    def test_a_marked_file_that_is_not_listed_is_reported(self):
        with tempfile.TemporaryDirectory() as scratch:
            _plant(scratch, {"tests/test_pinned.py": self.MARKED})
            problems = frozen_contract_problems(scratch, {})
        self.assertEqual(1, len(problems), problems)
        self.assertIn("tests/test_pinned.py", problems[0])
        self.assertIn("not in the reviewed list", problems[0])

    def test_a_listed_file_without_the_marker_is_reported(self):
        with tempfile.TemporaryDirectory() as scratch:
            _plant(scratch, {"tests/test_pinned.py": "TABLE = (1, 2)\n"})
            problems = frozen_contract_problems(scratch, {"tests/test_pinned.py": "the table"})
        self.assertEqual(1, len(problems), problems)
        self.assertIn("tests/test_pinned.py", problems[0])
        self.assertIn("no frozen-contract marker", problems[0])

    def test_a_frozen_contract_file_without_a_skip_guard_passes(self):
        in_a_string = f'NOTE = "{FROZEN_MARKER} only text"\n' + SKIP_UNLESS
        with tempfile.TemporaryDirectory() as scratch:
            _plant(scratch, {"tests/test_pinned.py": self.MARKED, "tests/test_text_only.py": in_a_string})
            problems = frozen_contract_problems(scratch, {"tests/test_pinned.py": "the table"})
        self.assertEqual([], problems)


class TestRealTree(unittest.TestCase):
    def test_flagged_set_equals_the_allowlist(self):
        walk = outer_reads(PLUGIN_REPO)
        self.assertGreater(walk.scanned, 0, "the walk saw no test files")
        self.assertEqual([], walk.unparsed, f"test files the walk could not parse: {walk.unparsed}")
        self.assertEqual(
            [],
            allowlist_problems(walk, ALLOWED_OUTER_READS),
            "tests that read above the plugin repo root differ from the reviewed list",
        )

    def test_allowlisted_skip_guards_name_the_checkout_state(self):
        for rel in ALLOWED_OUTER_READS:
            with self.subTest(file=rel):
                source = (PLUGIN_REPO / rel).read_text(encoding="utf-8")
                self.assertEqual([], skip_phrase_problems(rel, source))

    def test_frozen_contract_files_match_the_list_and_hold_no_skip_guard(self):
        self.assertEqual([], frozen_contract_problems(PLUGIN_REPO, FROZEN_CONTRACT_FILES))


class TestSkipReport(unittest.TestCase):
    def test_the_skip_report_of_a_real_run_is_read(self):
        sys.path.insert(0, str(PLUGIN_REPO / "tools"))
        try:
            import suite
        finally:
            sys.path.remove(str(PLUGIN_REPO / "tools"))
        planted = {
            "tests/test_probe_skiptest.py": (
                "import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n"
                "        self.skipTest('reason skipTest')\n"
            ),
            "tests/test_probe_pytestskip.py": "import pytest\ndef test_a():\n    pytest.skip('reason pytest.skip')\n",
            "tests/test_probe_importorskip.py": (
                "import pytest\npytest.importorskip('no_such_module_probe', reason='reason importorskip')\n"
                "def test_a():\n    pass\n"
            ),
            "tests/test_probe_skipunless.py": (
                "import unittest\nclass T(unittest.TestCase):\n    @unittest.skipUnless(False, 'reason skipUnless')\n"
                "    def test_a(self):\n        pass\n"
            ),
        }
        with tempfile.TemporaryDirectory() as scratch:
            _plant(scratch, planted)
            # The scratch folder is the child's rootdir, with an ini of its own. Under this
            # repo's ini the child walked the system temp folder above the targets, and on CI
            # (2026-12-22) a folder another test deleted mid-walk failed the collection.
            Path(scratch, "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
            targets = [str(Path(scratch) / rel) for rel in planted]
            saved = suite.CACHE, suite.REPO
            suite.CACHE, suite.REPO = Path(scratch) / "cache", Path(scratch)
            try:
                result = suite.run_pytest(targets, workers=1, record_deps=False, label="probe")
                text = Path(result["log"]).read_text(encoding="utf-8", errors="replace")
            finally:
                suite.CACHE, suite.REPO = saved
        self.assertEqual(0, result["returncode"], text)
        self.assertEqual(
            {
                ("tests/test_probe_skiptest.py", "reason skipTest"),
                ("tests/test_probe_pytestskip.py", "reason pytest.skip"),
                ("tests/test_probe_importorskip.py", "reason importorskip"),
                ("tests/test_probe_skipunless.py", "reason skipUnless"),
            },
            set(skips_in_report(text)),
            text,
        )

    def test_an_unreviewed_skip_is_reported(self):
        for platform, reviewed in REVIEWED_CI_SKIPS.items():
            with self.subTest(platform=platform):
                text = _report(sorted(reviewed), [*ALLOWED_SKIP, ("tests/test_new.py", "nobody looked at this")])
                problems = skip_report_problems(text, platform)
                self.assertEqual(1, len(problems), problems)
                self.assertIn("tests/test_new.py", problems[0])
        self.assertEqual(1, len(skip_report_problems("", "darwin")))

    def test_a_reviewed_entry_that_did_not_skip_is_reported(self):
        for platform, reviewed in REVIEWED_CI_SKIPS.items():
            with self.subTest(platform=platform):
                missing = min(reviewed)
                text = _report(sorted(reviewed - {missing}), ALLOWED_SKIP)
                problems = skip_report_problems(text, platform)
                self.assertEqual(1, len(problems), problems)
                self.assertIn(missing[0], problems[0])
                self.assertIn("did not skip", problems[0])
            with self.subTest(platform=platform, case="the allowlisted file"):
                problems = skip_report_problems(_report(sorted(reviewed)), platform)
                self.assertEqual(1, len(problems), problems)
                self.assertIn("allowlisted file did not skip", problems[0])

    def test_an_empty_skip_report_is_reported(self):
        for platform, reviewed in REVIEWED_CI_SKIPS.items():
            with self.subTest(platform=platform):
                self.assertEqual(len(reviewed) + len(ALLOWED_OUTER_READS), len(skip_report_problems("", platform)))

    def test_the_reviewed_skips_pass(self):
        for platform, reviewed in REVIEWED_CI_SKIPS.items():
            with self.subTest(platform=platform):
                self.assertEqual([], skip_report_problems(_report(sorted(reviewed), ALLOWED_SKIP), platform))
            with self.subTest(platform=platform, shape="backslash paths"):
                backslashed = [(rel.replace("/", "\\"), reason) for rel, reason in sorted(reviewed)]
                allowed = [(rel.replace("/", "\\"), reason) for rel, reason in ALLOWED_SKIP]
                self.assertEqual([], skip_report_problems(_report(backslashed, allowed), platform))


if __name__ == "__main__":
    if "--skip-report" in sys.argv:
        sys.exit(skip_report_main(sys.argv))
    unittest.main()
