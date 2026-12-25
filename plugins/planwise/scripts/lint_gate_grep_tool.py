#!/usr/bin/env python3
"""Decide a native ``Grep`` tool call written as a verification gate.

A task file may state a gate as ``Grep pattern='...' path='...'
output_mode='count'``. That is the notation the native-tool-use reference
recommends, and it is not a program the operating system can run. This module
decides such a call in-process with Python ``re``. It starts no subprocess for
the search itself. The one subprocess it may start is the read-only ``git``
query that lists a directory's files, and that query goes through the same
policy and hardening as every other ``git`` gate.

Eight functions, none of which writes anything:

``parse_grep_call(argv)``
    Turns the argument vector of a ``Grep name=value ...`` line into a
    parameter dict, or says why the call is refused. It accepts ``pattern``,
    ``path``, ``output_mode``, ``glob``, ``-i``, ``-n`` and ``multiline``. It
    refuses every other parameter by name, a ``glob`` it cannot translate, and
    a pattern Python ``re`` cannot compile or that uses syntax the ripgrep
    engine behind the tool rejects.

``run_grep_call(params, cwd, timeout)``
    Searches and returns ``(result, refusal)``. Exactly one of the two is None.
    ``result`` has the shape ``run_command`` returns for a run.

``measured_value(params, stdout)``
    Reads the single number the call's output represents.

``locate_relative_path(path, base)``
    Returns the first of ``base`` and its parents under which a relative path
    exists, or None. Check 18 of the linter shares it.

``grep_call_files(argv, cwd)``
    Lists the files a ``Grep`` call covers from its ``path`` and ``glob`` alone,
    so a call refused for another parameter still has a known file set.

``saw_no_file(result)``
    True when an executed search read no file, so its empty output says
    nothing about the subject.

``shell_grep_files(argv, cwd, timeout)``
    Counts the files a shell ``grep`` stage would read, without running it. The
    count is None when it cannot be told.

``shell_grep_words(arguments)``
    Says which arguments of a shell ``grep`` hold a pattern and which a file.

Measured semantics the module reproduces:

* A relative ``path`` resolves against the first of the working directory and
  its parents under which it exists, the same rule the linter's Check 18 uses
  for a diff gate's path. ``locate_relative_path`` holds that rule.
* A file ``path`` searches that file, and ``glob`` does not filter it.
* A directory inside a git work tree searches the files git lists with
  ``ls-files -co --exclude-standard``: hidden files are searched and ignored
  files are not. A directory outside git is walked, every file.
* A directory that git ignores, named as ``path``, is searched: its files are
  walked, unless it holds its own ``.gitignore``, as a tool cache does. A
  submodule or a nested repository under ``path`` is listed by its own rules.
* A file with a NUL byte in its first 8 KiB is binary and is skipped.
* Count mode reports the number of matching LINES per file, not occurrences.
  In ``multiline`` mode it reports the number of matches. A file with no match
  prints nothing, so an empty result is a measured zero.

A pattern is compiled once and run over file text, so a pattern with
catastrophic backtracking cannot be interrupted. The timeout is checked
between files only.
"""

import os
import re
import subprocess
import time
import warnings
from bisect import bisect_right
from fnmatch import fnmatchcase
from glob import glob as expand_wildcards
from pathlib import Path

from lint_gate_git_policy import git_refusal, hardened_git_argv_env
from recovery_surfaces import is_link

PARAMETERS = frozenset({"pattern", "path", "output_mode", "glob", "-i", "-n", "multiline"})
OUTPUT_MODES = ("content", "count", "files_with_matches")
DEFAULT_OUTPUT_MODE = "files_with_matches"
DEFAULT_TIMEOUT_SECONDS = 30
BINARY_PROBE_BYTES = 8192

_REJECTED_AS_RIPGREP_ONLY = "uses ripgrep-only syntax that the in-process matcher cannot decide"

# POSIX character classes inside a bracket expression, and the Python class
# body each one stands for. A class not listed here makes the gate UNCERTAIN.
POSIX_CLASSES = {
    "space": r"\s",
    "digit": "0-9",
    "alpha": "A-Za-z",
    "alnum": "A-Za-z0-9",
    "upper": "A-Z",
    "lower": "a-z",
    "punct": r"!-/:-@\[-`{-~",
    "blank": r" \t",
}
# A bracket term: ``[:name:]``, ``[=x=]`` or ``[.x.]``.
_BRACKET_TERM_RE = re.compile(r"\[([:=.])([^\]]*?)\1\]")


def translate_posix_classes(pattern: str, bare_term_is_error: bool = True):
    """Replace each ``[:name:]`` class inside a bracket expression with its
    Python equivalent.

    Python ``re`` has no POSIX classes. It reads ``[[:space:]]`` as a set of
    the characters ``[ : s p a c e`` followed by a literal ``]``, and it reads
    the negated form ``[^[:alnum:]]`` the same way with no warning. ``grep``
    and the ripgrep engine both read a class, so the pattern is translated
    before Python compiles it.

    Returns ``(pattern, None)``, or ``(pattern, reason)`` when the pattern holds
    a class the translation does not know, an equivalence class (``[=x=]``) or
    a collating symbol (``[.x.]``).

    A class outside a bracket expression, such as a bare ``[:space:]``, splits
    the two engines. ``grep`` rejects it, so ``bare_term_is_error`` returns a
    reason. The ripgrep engine reads it as the set of its characters, which is
    also what Python reads, so with ``bare_term_is_error`` off it passes
    through unchanged.
    """
    out = []
    index = 0
    inside = False
    length = len(pattern)
    while index < length:
        char = pattern[index]
        if not inside:
            if char == "\\" and index + 1 < length:
                out.append(pattern[index:index + 2])
                index += 2
                continue
            if char == "[":
                bare = _BRACKET_TERM_RE.match(pattern, index)
                if bare and bare_term_is_error:
                    return pattern, (
                        f"'{bare.group(0)}' sits outside "
                        "a bracket expression, which grep rejects"
                    )
                inside = True
                out.append(char)
                index += 1
                # A leading '^' and a leading ']' belong to the bracket's set.
                if index < length and pattern[index] == "^":
                    out.append("^")
                    index += 1
                if index < length and pattern[index] == "]":
                    out.append(r"\]")
                    index += 1
                continue
            out.append(char)
            index += 1
            continue
        term = _BRACKET_TERM_RE.match(pattern, index)
        if term:
            kind, name = term.group(1), term.group(2)
            if kind != ":":
                return pattern, f"bracket term '{term.group(0)}' is not simulated"
            if name not in POSIX_CLASSES:
                return pattern, f"character class '[:{name}:]' is not simulated"
            out.append(POSIX_CLASSES[name])
            index = term.end()
            continue
        if char == "]":
            inside = False
        out.append(char)
        index += 1
    return "".join(out), None


def _parse_bool(name, value, default):
    """Return ``(flag, refusal)`` for a ``true`` or ``false`` parameter."""
    if value is None:
        return default, None
    lowered = value.lower()
    if lowered == "true":
        return True, None
    if lowered == "false":
        return False, None
    return None, f"Grep parameter {name!r} takes true or false, not {value!r}"


def _python_only_construct(pattern, multiline):
    """Name a construct Python ``re`` accepts and the ripgrep engine rejects.

    The tool refuses these with an error, so deciding them in-process would
    report a measurement for a call that never produces one. A newline in a
    pattern is one such construct unless ``multiline`` is on: Python compiles
    it and never matches, which would read as a measured zero.
    """
    index, length = 0, len(pattern)
    in_class = False
    after_quantifier = False
    previous_open_group = False
    while index < length:
        char = pattern[index]
        if char == "\n" and not multiline:
            return "a newline without multiline"
        if char == "\\":
            following = pattern[index + 1] if index + 1 < length else ""
            if following == "n" and not multiline:
                return "a newline without multiline"
            if not in_class and following and following in "123456789":
                return "a backreference"
            index += 2
            after_quantifier = False
            previous_open_group = False
            continue
        if in_class:
            if char == "]":
                in_class = False
            index += 1
            continue
        if char == "[":
            in_class = True
            index += 1
            if index < length and pattern[index] == "^":
                index += 1
            if index < length and pattern[index] == "]":
                index += 1
            after_quantifier = False
            previous_open_group = False
            continue
        if char == "(":
            rest = pattern[index + 1:index + 4]
            if rest.startswith(("?=", "?!", "?<=", "?<!")):
                return "a lookaround"
            if rest.startswith("?>"):
                return "an atomic group"
            if rest.startswith("?("):
                return "a conditional group"
            previous_open_group = True
            after_quantifier = False
            index += 1
            continue
        if char in "*+?}":
            if char == "+" and after_quantifier:
                return "a possessive quantifier"
            if char == "?" and previous_open_group:
                previous_open_group = False
                after_quantifier = False
            elif char == "?" and after_quantifier:
                after_quantifier = False
            else:
                after_quantifier = True
                previous_open_group = False
            index += 1
            continue
        after_quantifier = False
        previous_open_group = False
        index += 1
    return None


def _compile_pattern(pattern, ignore_case, multiline):
    """Return ``(regex, refusal)``.

    A POSIX class inside a bracket expression is translated first, because
    the ripgrep engine reads ``[[:space:]]`` as a class and Python does not.
    """
    construct = _python_only_construct(pattern, multiline)
    if construct is not None:
        return None, f"the Grep pattern {_REJECTED_AS_RIPGREP_ONLY} ({construct})"
    translated, reason = translate_posix_classes(pattern, bare_term_is_error=False)
    if reason is not None:
        return None, f"the Grep pattern {_REJECTED_AS_RIPGREP_ONLY} ({reason})"
    flags = re.MULTILINE | re.DOTALL if multiline else 0
    if ignore_case:
        flags |= re.IGNORECASE
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            return re.compile(translated, flags), None
    except (re.error, Warning, RecursionError, OverflowError) as exc:
        return None, f"the Grep pattern {_REJECTED_AS_RIPGREP_ONLY} ({exc})"


def _brace_alternatives(glob, start):
    """Split the brace group opening at ``glob[start]``; return ``(alternatives, next)``."""
    depth = 0
    pieces = []
    current = start + 1
    index = start
    while index < len(glob):
        char = glob[index]
        if char == "\\":
            index += 2
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                pieces.append(glob[current:index])
                return pieces, index + 1
        elif char == "," and depth == 1:
            pieces.append(glob[current:index])
            current = index + 1
        index += 1
    raise ValueError("an unclosed { group")


_MAX_WILDCARDS = 3


def _translate_glob(glob):
    """Translate gitignore-style glob text into regular expression text."""
    # Each wildcard multiplies the backtracking of one match, and no timeout
    # interrupts a match, so a glob that could stall is not decided.
    segments = glob.split("/")
    if (
        sum(segment == "**" for segment in segments) > _MAX_WILDCARDS
        or any(segment != "**" and segment.count("*") > _MAX_WILDCARDS for segment in segments)
    ):
        raise ValueError("too many wildcards")
    out = []
    index, length = 0, len(glob)
    while index < length:
        char = glob[index]
        if char == "\\" and index + 1 < length:
            out.append(re.escape(glob[index + 1]))
            index += 2
        elif char == "*":
            if glob.startswith("**/", index):
                out.append("(?:.*/)?")
                index += 3
            elif glob.startswith("**", index):
                out.append(".*")
                index += 2
            else:
                out.append("[^/]*")
                index += 1
        elif char == "?":
            out.append("[^/]")
            index += 1
        elif char == "[":
            end = glob.find("]", index + 2)
            if end < 0:
                raise ValueError("an unclosed [ class")
            body = glob[index + 1:end]
            if body.startswith("!"):
                body = "^" + body[1:]
            out.append("[" + body.replace("\\", "\\\\") + "]")
            index = end + 1
        elif char == "{":
            alternatives, index = _brace_alternatives(glob, index)
            out.append("(?:" + "|".join(_translate_glob(alt) for alt in alternatives) + ")")
        else:
            out.append(re.escape(char))
            index += 1
    return "".join(out)


def _compile_glob(glob):
    """Return ``(regex, anchored, refusal)`` for a ``glob`` parameter."""
    if not glob.strip() or glob != glob.strip() or any(ch.isspace() for ch in glob):
        return None, False, "the Grep glob is empty or holds more than one glob"
    if glob.startswith("!"):
        return None, False, "the Grep glob is negated, which the in-process matcher does not decide"
    if glob.endswith("/"):
        return None, False, "the Grep glob names a directory, which the in-process matcher does not decide"
    anchored = "/" in glob
    body = glob.removeprefix("/")
    try:
        return re.compile(_translate_glob(body)), anchored, None
    except (ValueError, re.error) as exc:
        return None, False, f"the Grep glob {glob!r} cannot be translated ({exc})"


def parse_grep_call(argv):
    """Return ``(params, None)`` for a decidable call, else ``(None, reason)``."""
    if not argv or argv[0] != "Grep":
        return None, "the command is not a Grep tool call"
    raw = {}
    for token in argv[1:]:
        name, separator, value = token.partition("=")
        if not separator:
            return None, f"the Grep argument {token!r} is not written name=value"
        if name not in PARAMETERS:
            return None, f"the Grep parameter {name!r} is not one the gate linter decides"
        if name in raw:
            return None, f"the Grep parameter {name!r} is given twice"
        raw[name] = value

    pattern = raw.get("pattern")
    if not pattern:
        return None, "the Grep call names no pattern"
    output_mode = raw.get("output_mode", DEFAULT_OUTPUT_MODE)
    if output_mode not in OUTPUT_MODES:
        return None, (
            f"the Grep output_mode {output_mode!r} is not one of "
            f"{', '.join(OUTPUT_MODES)}"
        )

    flags = {}
    for name, default in (("-i", False), ("-n", True), ("multiline", False)):
        flags[name], refusal = _parse_bool(name, raw.get(name), default)
        if refusal is not None:
            return None, refusal

    regex, refusal = _compile_pattern(pattern, flags["-i"], flags["multiline"])
    if refusal is not None:
        return None, refusal

    glob_regex, anchored, refusal = None, False, None
    glob = raw.get("glob")
    if glob is not None:
        glob_regex, anchored, refusal = _compile_glob(glob)
        if refusal is not None:
            return None, refusal

    return {
        "pattern": pattern,
        "regex": regex,
        "path": raw.get("path") or None,
        "output_mode": output_mode,
        "glob": glob,
        "glob_regex": glob_regex,
        "glob_anchored": anchored,
        "ignore_case": flags["-i"],
        "line_numbers": flags["-n"],
        "multiline": flags["multiline"],
    }, None


def _run_git(args, directory, timeout):
    """Run one admitted, hardened ``git`` query; return ``(completed, refusal)``."""
    argv = ["git", "-C", str(directory), *args]
    refusal = git_refusal(argv)
    if refusal is not None:
        return None, refusal
    run_argv, run_env = hardened_git_argv_env(argv)
    try:
        completed = subprocess.run(
            run_argv, env=run_env, capture_output=True, timeout=max(timeout, 1), check=False
        )
    except subprocess.TimeoutExpired:
        return None, "the git file listing did not finish in time"
    except OSError as exc:
        return None, f"git could not be started ({exc.strerror or exc})"
    return completed, None


def _has_git_marker(directory):
    return any((candidate / ".git").exists() for candidate in (directory, *directory.parents))


def _walk_files(directory):
    found = []
    for root, _dirs, names in os.walk(directory):
        found.extend(Path(root) / name for name in names)
    return sorted(found)


def _directory_files(directory, timeout):
    """List the files a directory search covers; return ``(files, refusal)``."""
    if not _has_git_marker(directory):
        return _walk_files(directory), None
    inside, refusal = _run_git(["rev-parse", "--is-inside-work-tree"], directory, timeout)
    if refusal is not None:
        return None, f"{refusal}, so .gitignore could not be honoured"
    if inside.returncode != 0:
        detail = inside.stderr.decode("utf-8", errors="replace").strip()
        return None, f"git could not read the work tree ({detail}), so .gitignore could not be honoured"
    if inside.stdout.strip() != b"true":
        return _walk_files(directory), None
    listing, refusal = _run_git(["ls-files", "-co", "--exclude-standard", "-z"], directory, timeout)
    if refusal is not None:
        return None, refusal
    if listing.returncode != 0:
        detail = listing.stderr.decode("utf-8", errors="replace").strip()
        return None, f"the git file listing failed ({detail})"
    names = [n for n in listing.stdout.decode("utf-8", errors="replace").split("\0") if n]
    if not names:
        ignored, refusal = _is_ignored(directory, timeout)
        if refusal is not None:
            return None, refusal
        if ignored and not (directory / ".gitignore").exists():
            walked = _walk_files(directory)
            return [p for p in walked if ".git" not in p.relative_to(directory).parts], None
    files = set()
    for name in names:
        path = directory / name
        # git lists a submodule or a nested repository as one entry.
        if path.is_dir() and not is_link(path):
            inner, refusal = _directory_files(path, timeout)
            if refusal is not None:
                return None, refusal
            files.update(inner)
        else:
            files.add(path)
    return sorted(files), None


def _is_ignored(directory, timeout):
    """Return ``(ignored, refusal)``: whether git ignores ``directory`` itself or a
    folder above it. ``git`` lists no file of such a folder."""
    prefix, refusal = _run_git(["rev-parse", "--show-prefix"], directory, timeout)
    if refusal is not None:
        return False, refusal
    # "matching" names a folder only when a rule ignores the folder. The default
    # also names one whose every file a rule ignores, such as logs under "*.log".
    # A user's "status.showUntrackedFiles=no" would make "matching" fail.
    status, refusal = _run_git(
        ["status", "--porcelain", "--ignored=matching", "--untracked-files=normal", "-z", "--", "."],
        directory, timeout,
    )
    if refusal is not None:
        return False, refusal
    if status.returncode != 0:
        detail = status.stderr.decode("utf-8", errors="replace").strip()
        return False, f"git status failed ({detail}), so .gitignore could not be honoured"
    inside = prefix.stdout.decode("utf-8", errors="replace").strip()
    entries = status.stdout.decode("utf-8", errors="replace").split("\0")
    return any(
        entry.startswith("!! ") and entry.endswith("/") and inside.startswith(entry[3:])
        for entry in entries
    ), None


def _glob_admits(params, directory, path):
    regex = params["glob_regex"]
    if regex is None:
        return True
    if params["glob_anchored"]:
        return regex.fullmatch(path.relative_to(directory).as_posix()) is not None
    return regex.fullmatch(path.name) is not None


def _matches_in(text, params):
    """Return ``(count, [(line_number, line_text)])`` for one file's text."""
    regex = params["regex"]
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if not params["multiline"]:
        hits = [(n, line) for n, line in enumerate(lines, start=1) if regex.search(line)]
        return len(hits), hits
    starts = [0]
    for match in re.finditer("\n", text):
        starts.append(match.end())
    spanned = set()
    count = 0
    for match in regex.finditer(text):
        count += 1
        first = bisect_right(starts, match.start())
        last = bisect_right(starts, max(match.end() - 1, match.start()))
        spanned.update(range(first, last + 1))
    return count, [(n, lines[n - 1]) for n in sorted(spanned) if n <= len(lines)]


def locate_relative_path(path, base):
    """Return the first of ``base`` and its parents under which ``path`` exists.

    Returns None when the path exists under none of them. A gate with no
    stated directory runs from one the plan does not name, usually the project
    root, so the path itself locates the directory it is relative to. The
    nearest directory wins, so a path that resolves under ``base`` never moves.
    """
    base = Path(base)
    for candidate in (base, *base.parents):
        if (candidate / path).exists():
            return candidate
    return None


def _locate_target(path, base):
    """Return ``(target, refusal)`` for a call's ``path`` parameter."""
    if not path:
        return base, None
    target = Path(path)
    if not target.is_absolute():
        located = locate_relative_path(target, base)
        if located is None:
            return None, f"the Grep path {path!r} does not exist under {base} or any parent"
        return located / target, None
    if not target.exists():
        return None, f"the Grep path {path!r} does not exist"
    return target, None


def _covered_files(target, params, timeout):
    """Return ``(files, refusal)``: the files a search of ``target`` covers.

    A file target is searched itself, and ``glob`` does not filter it.
    """
    if not target.is_dir():
        return [target], None
    files, refusal = _directory_files(target, timeout)
    if refusal is not None:
        return None, refusal
    return [p for p in files if p.is_file() and _glob_admits(params, target, p)], None


def grep_call_files(argv, cwd=None):
    """Return ``(files, None)`` for the files a ``Grep`` call covers, else
    ``(None, reason)``.

    Reads only ``path``, ``glob`` and ``type``. Every other argument, the
    pattern included, is ignored, so a call that ``parse_grep_call`` refuses for
    one of them still lists its files.
    """
    target, params, refusal = _call_target(argv, cwd)
    if refusal is not None:
        return None, refusal
    return _covered_files(target, params, DEFAULT_TIMEOUT_SECONDS)


def name_filter(regex, anchored):
    """Say which files under a call's ``path`` its glob admits, by their path
    relative to it. None admits every file. Windows matches names without case."""
    if regex is None:
        return lambda relative: True
    if os.name == "nt":
        regex = re.compile(regex.pattern, regex.flags | re.IGNORECASE)
    return lambda relative: regex.fullmatch(
        relative if anchored else relative.rsplit("/", 1)[-1]
    ) is not None


def grep_call_scope(argv, cwd=None):
    """Return ``(target, admits)`` for a ``Grep`` call whose files can be listed,
    else None. ``admits`` is the ``name_filter`` of its glob."""
    target, params, refusal = _call_target(argv, cwd)
    if refusal is not None:
        return None
    return target, name_filter(params["glob_regex"], params["glob_anchored"])


def _call_target(argv, cwd):
    """Return ``(target, params, refusal)`` from a ``Grep`` call's ``path``,
    ``glob`` and ``type``."""
    if not argv or argv[0] != "Grep":
        return None, None, "the command is not a Grep tool call"
    raw = {}
    for token in argv[1:]:
        name, separator, value = token.partition("=")
        if separator and name in ("path", "glob", "type"):
            if name in raw:
                return None, None, f"the Grep parameter {name!r} is given twice"
            raw[name] = value
    if "type" in raw:
        return None, None, "the Grep parameter 'type' selects files by a list this module does not hold"
    params = {"glob_regex": None, "glob_anchored": False}
    if "glob" in raw:
        params["glob_regex"], params["glob_anchored"], refusal = _compile_glob(raw["glob"])
        if refusal is not None:
            return None, None, refusal
    base = Path(cwd) if cwd is not None else Path.cwd()
    target, refusal = _locate_target(raw.get("path"), base)
    return target, params, refusal


def saw_no_file(result):
    """True when ``result`` is an executed search that read no file."""
    return result is not None and bool(result.get("executed")) and result.get("searched") == 0


def run_grep_call(params, cwd=None, timeout=DEFAULT_TIMEOUT_SECONDS):
    """Search and return ``(result, refusal)``; exactly one is None."""
    base = Path(cwd) if cwd is not None else Path.cwd()
    target, refusal = _locate_target(params["path"], base)
    if refusal is not None:
        return None, refusal

    deadline = time.monotonic() + timeout
    is_directory = target.is_dir()
    files, refusal = _covered_files(target, params, timeout)
    if refusal is not None:
        return None, refusal

    mode = params["output_mode"]
    out = []
    searched = skipped = 0
    for path in files:
        if time.monotonic() > deadline:
            return None, f"the Grep search did not finish within {timeout} seconds"
        try:
            data = path.read_bytes()
        except OSError:
            skipped += 1
            continue
        if b"\0" in data[:BINARY_PROBE_BYTES]:
            continue
        searched += 1
        count, hits = _matches_in(data.decode("utf-8", errors="replace"), params)
        if not count:
            continue
        label = path.as_posix()
        if mode == "files_with_matches":
            out.append(label)
        elif mode == "count":
            out.append(f"{label}:{count}")
        else:
            for number, text in hits:
                text = text.rstrip("\r")
                head = f"{label}:" if is_directory else ""
                if params["line_numbers"]:
                    head += f"{number}:"
                out.append(head + text)

    stderr = f"searched {searched} files"
    if skipped:
        stderr += f"; {skipped} unreadable"
    return {
        "executed": True,
        "searched": searched,
        "returncode": 0 if out else 1,
        "stdout": "".join(line + "\n" for line in out),
        "stderr": stderr + "\n",
    }, None


# GNU grep options that take an argument, short and long.
_SHELL_SHORT_WITH_VALUE = "efmABCdD"
_SHELL_LONG_WITH_VALUE = frozenset({
    "--regexp", "--file", "--include", "--exclude", "--exclude-dir", "--exclude-from",
    "--max-count", "--after-context", "--before-context", "--context", "--directories",
    "--devices", "--binary-files", "--label", "--group-separator",
})


def _shell_grep_options(arguments):
    """Split a shell ``grep`` argument list into its file-selecting parts.

    Returns ``(operands, name_rules, folder_globs, recursive, follow_links,
    patterns_at, operands_at)``. ``operands`` holds the file and folder operands
    without the pattern, and ``name_rules`` holds ``(is_include, glob)`` in the
    order given, with ``(None, file)`` for an ``--exclude-from``. ``patterns_at``
    and ``operands_at`` place them, as ``shell_grep_words`` returns them. GNU grep
    reads an option wherever it stands, so an operand may precede one.
    """
    operands, name_rules, folder_globs = [], [], []
    patterns_at, operands_at = [], []
    pattern_given = recursive = follow = False
    index = 0
    while index < len(arguments):
        token = arguments[index]
        index += 1
        if token == "--":
            operands.extend(arguments[index:])
            operands_at.extend((at, "") for at in range(index, len(arguments)))
            break
        options = []
        if token.startswith("--"):
            name, equals, value = token.partition("=")
            place = (index - 1, name + equals)
            if not equals and name in _SHELL_LONG_WITH_VALUE and index < len(arguments):
                value, place = arguments[index], (index, "")
                index += 1
            options.append((name, value, place))
        elif token.startswith("-") and len(token) > 1:
            for position, letter in enumerate(token[1:], start=1):
                if letter not in _SHELL_SHORT_WITH_VALUE:
                    options.append(("-" + letter, "", None))
                    continue
                value = token[position + 1:]
                place = (index - 1, token[:position + 1])
                if not value and index < len(arguments):
                    value, place = arguments[index], (index, "")
                    index += 1
                options.append(("-" + letter, value, place))
                break
        else:
            operands.append(token)
            operands_at.append((index - 1, ""))
        for name, value, place in options:
            if name in ("-e", "--regexp"):
                pattern_given = True
                patterns_at.append(place)
            elif name in ("-f", "--file"):
                pattern_given = True
                patterns_at.append(None)
            elif name in ("-r", "--recursive"):
                recursive = True
            elif name in ("-R", "--dereference-recursive"):
                recursive = follow = True
            elif name in ("-d", "--directories"):
                recursive = value == "recurse"
            elif name in ("--include", "--exclude"):
                name_rules.append((name == "--include", value))
            elif name == "--exclude-dir":
                folder_globs.append(value.rstrip("/"))
            elif name == "--exclude-from":
                name_rules.append((None, value))
    if not pattern_given:
        patterns_at = operands_at[:1]
        operands, operands_at = operands[1:], operands_at[1:]
    return operands, name_rules, folder_globs, recursive, follow, patterns_at, operands_at


def shell_grep_words(arguments):
    """Say which words of a shell ``grep`` argument list hold a pattern and which
    a file or folder.

    Returns ``(patterns, files)``. Each entry is ``(index, prefix)``: the word,
    and the text that stands before the value in it, such as ``-e`` in ``-efoo``.
    A pattern read from a file is None. ``arguments`` holds no redirection, which
    only the raw command text can tell from a quoted ``>``.
    """
    parts = _shell_grep_options(arguments)
    return parts[5], parts[6]


def shell_grep_recurses(arguments):
    """True when a shell ``grep`` argument list reads the files under a folder."""
    return _shell_grep_options(arguments)[3]


# A redirection word as shlex leaves it: "2>/dev/null", ">", "2>&1", "<file".
_SHELL_REDIRECT_RE = re.compile(r"^(?:\d*|&)(>{1,2}|<)(.*)$")
_SHELL_WILDCARD_RE = re.compile(r"[*?\[]")
# A brace group or an expansion, whose words only a shell can give.
_SHELL_UNKNOWN_RE = re.compile(r"[{$`]")


def _shell_operands(words):
    """Return ``(files, inputs)``: the operands, and the targets of ``<``.

    An output redirection and its target are dropped.
    """
    files, inputs = [], []
    pending = None
    for word in words:
        if pending is not None:
            if pending == "<":
                inputs.append(word)
            pending = None
            continue
        redirect = _SHELL_REDIRECT_RE.match(word)
        if redirect is None:
            files.append(word)
        elif not redirect.group(2):
            pending = redirect.group(1)
        elif redirect.group(1) == "<":
            inputs.append(redirect.group(2))
    return files, inputs


# A quoted or escaped part of a command, which bash reads as no syntax.
_SHELL_QUOTED_RE = re.compile(r'''\\.|'[^']*'|"(?:\\.|[^"\\])*"''', re.DOTALL)
# What bash runs as more than one command, or writes out as more than one word.
_SHELL_COMPOUND_RE = re.compile(
    r";|&&|\|\||(?<![<>&])&(?![<>&])|\(|\)|<<|\n|\{[^\s{}]*(?:,|\.\.)[^\s{}]*\}"
)
# An expansion, which bash performs outside quotes and inside double quotes.
_SHELL_EXPANSION_RE = re.compile(r"\$[A-Za-z0-9_{(?#*@!$-]|`")


def _shell_text_words(argv, text):
    """Return ``(words, inputs)`` for the first stage ``argv`` of the command
    ``text``, its redirections taken out, or None when bash would pass grep other
    words than these. Only the text tells a quoted ``>`` or brace from a live one.
    """
    masked = _SHELL_QUOTED_RE.sub(lambda match: "q" * len(match.group()), text)
    expandable = _SHELL_QUOTED_RE.sub(
        lambda match: match.group() if match.group().startswith('"') else "q" * len(match.group()),
        text,
    )
    if _SHELL_COMPOUND_RE.search(masked) or _SHELL_EXPANSION_RE.search(expandable):
        return None
    forms = masked.split()
    if len(forms) < len(argv):
        return None
    words, inputs, pending = [], [], None
    for word, form in zip(argv, forms):
        if pending is not None:
            if pending == "<":
                inputs.append(word)
            pending = None
            continue
        if _SHELL_REDIRECT_RE.match(form) is None:
            # A redirection that touches a word splits it in bash, and not here.
            if "<" in form or ">" in form:
                return None
            words.append(word)
            continue
        operator, target = _SHELL_REDIRECT_RE.match(word).groups()
        if not target:
            pending = operator
        elif operator == "<":
            inputs.append(target)
    return words, inputs


# The home folder, and the drive form Git Bash gives a Windows path.
_SHELL_DRIVE_RE = re.compile(r"^/([A-Za-z])(?=/|$)")


def _shell_rooted(word, base):
    """Return ``word`` as grep receives it, or None when that cannot be told.

    Git Bash reads ``/c/x`` as ``C:/x``. Its other rooted paths are mount points
    that nothing here can follow.
    """
    if word in ("-", "/dev/null"):
        return word
    if word.startswith("~"):
        expanded = os.path.expanduser(word).replace(os.sep, "/")
        return expanded if (base / expanded).exists() else None
    if os.name != "nt" or not word.startswith("/") or word.startswith("//"):
        return word
    drive = _SHELL_DRIVE_RE.match(word)
    if drive is None:
        return None
    return drive.group(1).upper() + ":" + (word[2:] or "/")


def _shell_same_case(pattern, match):
    """True when each wildcard part of ``pattern`` matches its part of ``match``
    with case, as bash does and a Windows listing does not."""
    return all(
        not _SHELL_WILDCARD_RE.search(part) or _shell_glob_matches(name, part)
        for part, name in zip(pattern.split("/"), match.split("/"))
    )


def _shell_expand(operand, base):
    """Return the operands a shell passes for ``operand``, or None when unknown.

    A wildcard that matches nothing stays as typed, as a shell leaves it.
    """
    if (base / operand).exists():
        return [operand]
    if _SHELL_UNKNOWN_RE.search(operand):
        return None
    if _SHELL_WILDCARD_RE.search(operand):
        found = expand_wildcards(operand.replace("[^", "[!"), root_dir=base)
        names = sorted(match.replace(os.sep, "/") for match in found)
        matches = [name for name in names if _shell_same_case(operand, name)]
        if matches:
            return matches
    return [operand]


def _shell_rules(name_rules, base):
    """Replace each ``--exclude-from`` entry with one exclude rule per line."""
    rules = []
    for include, value in name_rules:
        if include is not None:
            rules.append((include, value))
            continue
        lines = (base / value).read_text(encoding="utf-8", errors="replace").splitlines()
        rules.extend((False, line) for line in lines if line)
    return rules


def _shell_parts(operand):
    """Every trailing part of an operand, the whole operand first."""
    parts = operand.split("/")
    return ["/".join(parts[index:]) for index in range(len(parts))]


def _shell_glob_matches(name, glob):
    return fnmatchcase(name, glob.replace("[^", "[!"))


def _shell_admits_name(names, name_rules):
    """Apply ``--include`` and ``--exclude`` to one file, known by ``names``.

    The last rule that matches decides. A file that no rule matches is read,
    unless the first rule is an ``--include``.
    """
    admitted = not (name_rules and name_rules[0][0])
    for include, glob in name_rules:
        if any(_shell_glob_matches(name, glob) for name in names):
            admitted = include
    return admitted


def _shell_skips_folder(names, folder_globs):
    return any(_shell_glob_matches(name, glob) for name in names for glob in folder_globs)


def _reraise(error):
    raise error


def _shell_tree_count(folder, name_rules, folder_globs, follow, deadline):
    """Count the files a recursive ``grep`` reads under ``folder``."""
    count, entered = 0, set()
    for root, dirs, names in os.walk(folder, followlinks=follow, onerror=_reraise):
        if time.monotonic() > deadline:
            raise TimeoutError("the file count did not finish in time")
        if follow:
            real = os.path.realpath(root)
            if real in entered:
                dirs[:] = []
                continue
            entered.add(real)
        dirs[:] = [
            name for name in dirs
            if not _shell_skips_folder([name], folder_globs)
            and (follow or not is_link(Path(root) / name))
        ]
        for name in names:
            path = Path(root) / name
            if not follow and is_link(path):
                continue
            if path.is_file() and _shell_admits_name([name], name_rules):
                count += 1
    return count


def _shell_stage(argv, text):
    """Return the file-selecting parts of a shell ``grep`` stage, its operands
    and the targets of ``<``, or None when the text gives grep other words."""
    arguments, redirected = argv[1:], None
    if text is not None:
        read = _shell_text_words(argv, text)
        if read is None:
            return None
        arguments, redirected = read[0][1:], read[1]
    words, rules, folder_globs, recursive, follow, _, _ = _shell_grep_options(arguments)
    typed, inputs = _shell_operands(words) if redirected is None else (words, redirected)
    return rules, folder_globs, recursive, follow, typed, inputs


def shell_grep_scope(argv, text=None):
    """Return ``(operands, recursive, admits)`` for the paths a shell ``grep``
    stage names, or None when it reads only standard input or its words cannot
    be told.

    Each operand is ``(path, named)``, where ``named`` says ``--include`` and
    ``--exclude`` let grep read that path as a file. ``admits`` says the same of
    a file found under a folder operand, by its path relative to the folder.
    """
    stage = _shell_stage(argv, text)
    if stage is None:
        return None
    rules, folder_globs, recursive, _, typed, inputs = stage
    if not typed:
        typed = ["."] if recursive else inputs
    elif "-" in typed:
        # "-" is standard input, which a "<" redirection names.
        typed = [word for word in typed if word != "-"] + inputs
    if not typed:
        return None
    fold = str.lower if os.name == "nt" else str
    folded = [(include, fold(glob)) for include, glob in rules if include is not None]
    skipped = [fold(glob) for glob in folder_globs]

    def admits(relative):
        *folders, name = fold(relative).split("/")
        return _shell_admits_name([name], folded) and not _shell_skips_folder(folders, skipped)

    operands = [
        (word, _shell_admits_name([fold(part) for part in _shell_parts(word)], folded))
        for word in typed
    ]
    return operands, recursive, admits


def shell_grep_files(argv, cwd=None, timeout=DEFAULT_TIMEOUT_SECONDS, text=None):
    """Return ``(count, missing_operands)`` for a shell ``grep`` stage.

    ``count`` is the number of files GNU grep would read, and grep is never
    run. It is None when it cannot be told: a brace group or an expansion in an
    operand, a home or Git Bash path that does not resolve, an unreadable folder
    or ``--exclude-from`` file, or a walk past ``timeout``.

    ``text`` is the command ``argv`` was split from, with ``argv`` as its first
    stage. With it, a brace list or an expansion anywhere in the command, or a
    second command beside grep, gives no count, and only an unquoted redirection
    is taken out. Without it, every word that looks like one is.

    A folder operand without recursion reads no file. Recursion with no operand
    reads ``.``. ``--include`` and ``--exclude`` match a file found by recursion
    on its base name, and a file named as an operand on any trailing part of
    that operand, as ``--exclude-dir`` does for a folder operand. A wildcard
    operand is expanded, an output redirection is no operand, and the target of
    ``<`` is read when grep has no file operand.
    """
    stage = _shell_stage(argv, text)
    if stage is None:
        return None, []
    rules, folder_globs, recursive, follow, typed, inputs = stage
    base = Path(cwd) if cwd is not None else Path.cwd()
    deadline = time.monotonic() + timeout
    implicit = recursive and not typed
    count, missing, unknown = 0, [], False
    try:
        name_rules = _shell_rules(rules, base)
        operands = ["."] if implicit else []
        for word in typed:
            rooted = _shell_rooted(word, base)
            expanded = None if rooted is None else _shell_expand(rooted, base)
            if expanded is None:
                unknown = True
            else:
                operands.extend(expanded)
        for operand in operands:
            if operand in ("-", "/dev/null"):
                continue
            path = base / operand
            if path.is_dir():
                # The implicit "." is never skipped. A folder typed as an operand is.
                if recursive and (
                    implicit or not _shell_skips_folder(_shell_parts(operand), folder_globs)
                ):
                    count += _shell_tree_count(path, name_rules, folder_globs, follow, deadline)
            elif not path.exists():
                missing.append(operand)
            elif _shell_admits_name(_shell_parts(operand), name_rules):
                count += 1
        # "-" is standard input. With no "<" file behind it, nothing can be told.
        if "-" in typed and not inputs:
            unknown = True
        if "-" in typed or (not typed and not recursive):
            for source in inputs:
                source = _shell_rooted(source, base)
                if source is None:
                    unknown = True
                elif (base / source).is_file():
                    count += 1
                elif source != "/dev/null":
                    missing.append(source)
    except OSError:
        return None, missing
    return None if unknown else count, missing


def measured_value(params, stdout):
    """Read the number a call's output represents, or None when unreadable.

    Count mode sums the field after the last colon of each ``path:N`` line.
    Every other mode is the number of output lines. An empty output is zero:
    a file with no match prints nothing.
    """
    if not params:
        return None
    lines = stdout.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if params["output_mode"] != "count":
        return len(lines)
    total = 0
    for line in lines:
        try:
            total += int(line.rsplit(":", 1)[-1])
        except ValueError:
            return None
    return total
