"""Refuse a commit that removes a literal a test module outside the commit still asserts.

Dev-repo tool. The plugin repo's `.githooks/pre-commit` runs it with
`--staged`. It moves the CI failure of a broken literal pin to commit time.

What it reads, in order. Every read is of the index, because the index is what
the commit records:

1. The staged diff of the shipped tree (`git diff --cached -U0 --find-renames`).
   A candidate is each string constant that `ast` finds on a removed line of
   the HEAD blob of a `plugins/planwise/scripts/**/*.py` file (f-string parts
   included), and each backticked span on a removed line of a
   `plugins/planwise/**/*.md` file. A deleted file removes every line. A HEAD
   blob that does not parse gives the quoted strings of its removed lines
   instead, with a warning on stderr.
2. Each candidate is stripped and must be at least 8 characters. A candidate
   with more than one sentence also gives each sentence of 3 words or more.
3. Every test module under `tests/` in the index, minus `tests/fixtures/` and
   minus each module the staged change touches. A module that holds a candidate
   is a hit, unless the reviewed `KEEP` list names the pair.
4. A hit whose candidate still exists in the staged shipped tree, in a file of
   its own kind, is dropped. A script literal survives in a string constant of a
   staged shipped `.py` file, or in the text of one that does not parse (with a
   warning on stderr). A markdown span survives in a staged shipped `.md`
   file (`git grep --cached -F`). A flag that survives in the parser while its
   help sentence goes is not a broken pin. A script message that only a
   reference still quotes is.

Exit codes: 0 with one note line when no hit remains; 1 on a hit, naming the
module, the literal and its source file, then the remedy; 2 when git fails, or
a candidate exists while the index holds no test module.

Known misses: a pin on a fragment shorter than a sentence, a literal built at
run time, a span moved to another markdown file, and a module the same commit
already touches.

Usage (any working directory; the repo is this file's parent folder):
    python -B tools/check_removed_literal_pins.py --staged
"""

from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SHIPPED = "plugins/planwise"
SCRIPTS_PREFIX = "plugins/planwise/scripts/"
MIN_LENGTH = 8
MIN_SENTENCE_WORDS = 3
SPAN_RE = re.compile(r"`([^`\n]+)`")
QUOTED_RE = re.compile(r"""(["'])((?:\\.|(?!\1)[^\\\n])*)\1""")
SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+\d+(?:,\d+)? @@", re.MULTILINE)
ESCAPED_CHARS = ("\\", '"', "'", "\n", "\r", "\t")
NAME = "check_removed_literal_pins"
PY, MD = "py", "md"

# Reviewed hits: (test module, literal) -> the reason the pin stays valid after
# the literal leaves the shipped tree. Add an entry only after reading the test,
# and only for a hit sorted "keep". A test in tests/test_check_removed_literal_pins.py
# fails on an entry whose module no longer holds its literal.
KEEP: dict[tuple[str, str], str] = {
    ("tests/test_derived_surface.py", "CREATE (plan-time estimate)"):
        "The text is a Role cell the render still writes and a sentence the write-back builds from PLAN_TIME_FLAG.",
    ("tests/test_estimate_reconcile.py", "CREATE (plan-time estimate)"):
        "The text is a Role cell value the reconciler still accepts, built from PLAN_TIME_FLAG by the render.",
    ("tests/test_generate_backlog_index_budget.py", "(century"):
        "The text is a call argument built from a local name, not an assertion on the reader's old warning.",
    ("tests/test_migrate_lessons_support.py", "(century"):
        "The text is a tuple over a local list, not an assertion on the reader's old warning.",
    ("tests/test_promotion_log.py", "(century"):
        "The text is a method call on a local path, not an assertion on the reader's old warning.",
    ("tests/test_lint_gate_checks_verify.py", "Session-01/"):
        "the folder of a fixture path the test builds (Session-01/Outputs/...), not text of the plan handler",
    ("tests/test_lint_verification_gates.py", "Session-01/"):
        "the folder of a sample path in a linted line (Session-01/Outputs/...), not text of the plan handler",
    ("tests/test_closeout_session.py", r"^\| \d+ \|"):
        "The start of the test's own pattern for a numbered row of a plan file, not text of the render engine.",
    ("tests/test_plan_build_chain.py", r"^\| \d+ \|"):
        "The start of the test's own pattern for the self row of a task file, not text of the render engine.",
    ("tests/test_render_criteria.py", "### Sprint-01 Complete When:"):
        "The text is a heading that the render still writes: the template gives its form, and the sprint gives its number.",
    ("tests/test_refusal_contract.py", ".question"):
        "The text is the attribute `question` of a refusal object, not the payload key that the answer step named.",
    ("tests/test_plan_project_checks.py", ".question"):
        "The text is the start of the attribute `questions` of a loaded check file, not the payload key that the answer step named.",
    ("tests/test_plan_sample_runs.py", ".question"):
        "The text is the start of the function name `question_failures`, not the payload key that the answer step named.",
    ("tests/test_upgrade_preflight.py", ".question"):
        "The text is the start of the function name `question_steps`, not the payload key that the answer step named.",
}


class ReadError(Exception):
    """A read the check depends on failed, so its answer would be blind."""


def _git(repo: Path, *args: str, ok: tuple[int, ...] = (0,), stdin: bytes | None = None) -> bytes:
    result = subprocess.run(
        ["git", "-c", "core.quotepath=off", "-C", str(repo), *args],
        input=stdin, capture_output=True, check=False,
    )
    if result.returncode not in ok:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise ReadError(f"git {' '.join(args[:3])} exited {result.returncode}: {detail}")
    return result.stdout


def _decode(data: bytes) -> str:
    return data.decode("utf-8-sig", "replace")


def _str_constants(source: str) -> list[str] | None:
    """Every str constant in a Python source, or None when it does not parse."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def _read_blobs(repo: Path, shas: list[str]) -> list[bytes]:
    """The content of each blob, in order, from one `git cat-file --batch` call."""
    if not shas:
        return []
    out = _git(repo, "cat-file", "--batch", stdin=("\n".join(shas) + "\n").encode("ascii"))
    blobs: list[bytes] = []
    pos = 0
    while pos < len(out):
        header_end = out.index(b"\n", pos)
        header = out[pos:header_end].split()
        if len(header) != 3:
            raise ReadError(f"git cat-file --batch: unexpected header {out[pos:header_end]!r}")
        size = int(header[2])
        blobs.append(out[header_end + 1:header_end + 1 + size])
        pos = header_end + 1 + size + 1
    if len(blobs) != len(shas):
        raise ReadError(f"git cat-file --batch returned {len(blobs)} blobs for {len(shas)} ids")
    return blobs


def _index_entries(repo: Path, pathspec: str) -> list[tuple[str, str]]:
    """(blob id, path) of each index entry under a pathspec."""
    listing = _decode(_git(repo, "ls-files", "-s", "-z", "--", pathspec))
    entries = []
    for entry in listing.split("\0"):
        if entry and "\t" in entry:
            meta, path = entry.split("\t", 1)
            entries.append((meta.split()[1], path))
    return entries


def tokens(literal: str) -> list[str]:
    """The whole literal and, when it has more than one sentence, each sentence long enough to pin."""
    whole = literal.strip()
    found = [whole] if len(whole) >= MIN_LENGTH else []
    parts = [part.strip() for part in SENTENCE_SPLIT_RE.split(whole)]
    if len(parts) > 1:
        for part in parts:
            if len(part) >= MIN_LENGTH and len(part.split()) >= MIN_SENTENCE_WORDS and part not in found:
                found.append(part)
    return found


def _staged_entries(repo: Path, *pathspec: str) -> list[tuple[str, str, str]]:
    """(status letter, old path, new path) for each staged change."""
    raw = _decode(_git(repo, "diff", "--cached", "--name-status", "-z", "--find-renames", "--no-ext-diff",
                       "--", *pathspec))
    fields = raw.split("\0")
    entries = []
    i = 0
    while i < len(fields) and fields[i]:
        status = fields[i][0]
        if status in "RC":
            entries.append((status, fields[i + 1], fields[i + 2]))
            i += 3
        else:
            entries.append((status, fields[i + 1], fields[i + 1]))
            i += 2
    return entries


def _removed_lines(repo: Path, status: str, old: str, new: str, line_count: int) -> set[int]:
    """The HEAD line numbers the staged change removes from one file."""
    if status == "D":
        return set(range(1, line_count + 1))
    paths = (old, new) if old != new else (old,)
    diff = _decode(_git(repo, "diff", "--cached", "-U0", "--find-renames", "--no-ext-diff", "--no-color",
                        "--", *paths))
    removed: set[int] = set()
    for match in HUNK_RE.finditer(diff):
        start = int(match.group(1))
        count = 1 if match.group(2) is None else int(match.group(2))
        removed.update(range(start, start + count))
    return removed


def _unquote(match: re.Match[str]) -> str:
    """The value a quoted string spells, escapes decoded; its raw text when it does not evaluate."""
    try:
        value = ast.literal_eval(match.group(0))
    except (SyntaxError, ValueError):
        return match.group(2)
    return value if isinstance(value, str) else match.group(2)


def _escaped(token: str) -> str:
    """The token as a plain string literal would spell it in source."""
    return token.encode("unicode_escape").decode("ascii").replace('"', '\\"')


def _py_literals(path: str, source: str, lines: list[str], removed: set[int]) -> list[str]:
    """The str constants on removed lines; the quoted strings of those lines when the blob does not parse."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError) as exc:
        print(f"{NAME}: warning: the HEAD blob of {path} does not parse ({exc}); "
              f"reading the quoted strings of its removed lines instead", file=sys.stderr)
        return [_unquote(match) for number in sorted(removed) if 1 <= number <= len(lines)
                for match in QUOTED_RE.finditer(lines[number - 1])]
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            end = node.end_lineno or node.lineno
            if removed.intersection(range(node.lineno, end + 1)):
                found.append(node.value)
    return found


def candidates(repo: Path) -> dict[str, dict[str, list[str]]]:
    """Each candidate token mapped to the shipped files it was removed from, by kind."""
    found: dict[str, dict[str, list[str]]] = {}

    def add(literal: str, kind: str, source: str) -> None:
        for token in tokens(literal):
            sources = found.setdefault(token, {}).setdefault(kind, [])
            if source not in sources:
                sources.append(source)

    for status, old, new in _staged_entries(repo, SHIPPED):
        if status not in "MTRD":
            continue
        if old.startswith(SCRIPTS_PREFIX) and old.endswith(".py"):
            kind = PY
        elif old.startswith(SHIPPED + "/") and old.endswith(".md"):
            kind = MD
        else:
            continue
        source = _decode(_git(repo, "cat-file", "blob", f"HEAD:{old}"))
        lines = source.split("\n")
        removed = _removed_lines(repo, status, old, new, len(lines))
        if not removed:
            continue
        if kind == PY:
            for literal in _py_literals(old, source, lines, removed):
                add(literal, PY, old)
        else:
            for number in sorted(removed):
                if 1 <= number <= len(lines):
                    for span in SPAN_RE.findall(lines[number - 1]):
                        add(span, MD, old)
    return found


def _touched_paths(repo: Path) -> set[str]:
    touched: set[str] = set()
    for _, old, new in _staged_entries(repo):
        touched.update((old, new))
    return touched


class _Module:
    """One test module's text, with its str constants parsed on first need."""

    def __init__(self, text: str):
        self.text = text
        self._parsed = False
        self._constants: list[str] | None = None

    def holds(self, token: str) -> bool:
        if token in self.text:
            return True
        if not any(char in token for char in ESCAPED_CHARS):
            return False
        if not self._parsed:
            self._constants = _str_constants(self.text)
            self._parsed = True
        if self._constants is None:
            # The module does not parse, so search its text for the token as a string literal spells it.
            return _escaped(token) in self.text
        return any(token in value for value in self._constants)


def _index_test_modules(repo: Path) -> list[tuple[str, _Module]]:
    """Every test module the index holds, minus tests/fixtures/, as the commit will record it."""
    entries = [(sha, path) for sha, path in _index_entries(repo, "tests")
               if path.endswith(".py") and not path.startswith("tests/fixtures/")]
    blobs = _read_blobs(repo, [sha for sha, _ in entries])
    return [(path, _Module(_decode(blob))) for (_, path), blob in zip(entries, blobs)]


class _StagedTree:
    """Survival checks against the staged shipped tree, one kind at a time."""

    def __init__(self, repo: Path):
        self.repo = repo
        self._constants: list[str] | None = None
        self._unparsed: list[str] = []

    def _py_constants(self) -> list[str]:
        if self._constants is None:
            entries = [(sha, path) for sha, path in _index_entries(self.repo, SHIPPED) if path.endswith(".py")]
            self._constants = []
            for (_, path), blob in zip(entries, _read_blobs(self.repo, [sha for sha, _ in entries])):
                text = _decode(blob)
                constants = _str_constants(text)
                if constants is None:
                    # Its literals still ship, so search its text rather than drop them.
                    print(f"{NAME}: warning: the staged {path} does not parse; "
                          f"searching its text for surviving literals", file=sys.stderr)
                    self._unparsed.append(text)
                else:
                    self._constants.extend(constants)
        return self._constants

    def _in_py(self, token: str) -> bool:
        if any(token in value for value in self._py_constants()):
            return True
        escaped = _escaped(token)
        return any(token in text or escaped in text for text in self._unparsed)

    def _in_markdown(self, token: str) -> bool:
        if "\n" in token or "\r" in token:
            return False
        result = subprocess.run(
            ["git", "-C", str(self.repo), "grep", "--cached", "-q", "-F", "-e", token,
             "--", f"{SHIPPED}/*.md"],
            capture_output=True, check=False,
        )
        if result.returncode not in (0, 1):
            raise ReadError(f"git grep --cached exited {result.returncode}")
        return result.returncode == 0

    def survives(self, token: str, kinds: dict[str, list[str]]) -> bool:
        """True when the token still exists in a staged file of every kind it was removed from."""
        for kind in kinds:
            if kind == PY and not self._in_py(token):
                return False
            if kind == MD and not self._in_markdown(token):
                return False
        return True


def find_hits(repo: Path, keep: dict[tuple[str, str], str]) -> tuple[int, list[tuple[str, str, list[str]]]]:
    """(candidate count, hits) where a hit is (module, token, source files)."""
    found = candidates(repo)
    if not found:
        return 0, []
    modules = _index_test_modules(repo)
    if not modules:
        raise ReadError(f"{len(found)} candidate literal(s) and no test module under tests/ in the index")
    touched = _touched_paths(repo)
    hits: list[tuple[str, str, list[str]]] = []
    for rel, module in modules:
        if rel in touched:
            continue
        for token, kinds in found.items():
            if (rel, token) not in keep and module.holds(token):
                hits.append((rel, token, [source for sources in kinds.values() for source in sources]))
    if hits:
        tree = _StagedTree(repo)
        alive = {token: tree.survives(token, found[token]) for token in {token for _, token, _ in hits}}
        hits = [hit for hit in hits if not alive[hit[1]]]
    return len(found), hits


def stale_keep_entries(repo: Path, keep: dict[tuple[str, str], str]) -> list[tuple[str, str]]:
    """KEEP entries whose module is gone from disk or no longer holds the literal."""
    stale = []
    for module, literal in keep:
        path = repo / module
        if not path.is_file() or not _Module(_decode(path.read_bytes())).holds(literal):
            stale.append((module, literal))
    return stale


def _show(token: str, limit: int = 160) -> str:
    shown = token.replace("\r", "\\r").replace("\n", "\\n")
    return shown if len(shown) <= limit else shown[:limit] + "..."


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=(__doc__ or NAME).splitlines()[0])
    parser.add_argument("--staged", action="store_true", required=True,
                        help="check the staged change against the test modules in the index")
    parser.parse_args(argv)
    try:
        count, hits = find_hits(REPO, KEEP)
    except ReadError as exc:
        print(f"{NAME}: cannot run the check: {exc}", file=sys.stderr)
        return 2
    if not hits:
        print(f"{NAME}: {count} removed literal(s) checked; no untouched test module asserts one")
        return 0
    print(f"{NAME}: the staged change removes literals that a test module outside the commit still asserts:")
    for module, token, sources in hits:
        print(f'  {module} asserts "{_show(token)}" (removed from {", ".join(sources)})')
    print(f"Add each module to this commit and adjust or invert its assertion, or add a reviewed "
          f"KEEP entry in tools/{NAME}.py when the pin stays valid.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
