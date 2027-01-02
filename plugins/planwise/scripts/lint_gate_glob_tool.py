#!/usr/bin/env python3
"""Decide a native ``Glob`` tool call written as a verification gate.

A task file may state a gate as ``Glob pattern='**/*.py' path='src'``. That is
not a program the operating system can run. This module decides such a call
in-process. It starts no subprocess and writes nothing.

Three functions:

``parse_glob_call(argv)``
    Turns the argument vector of a ``Glob name=value ...`` line into a
    parameter dict, or says why the call is refused. It accepts ``pattern`` and
    ``path`` and refuses every other parameter by name.

``run_glob_call(params, cwd, timeout, limit)``
    Lists the matching files and returns ``(result, refusal)``. Exactly one of
    the two is None. ``result`` has the shape ``run_command`` returns for a
    run: one POSIX path per line, and returncode 1 when nothing matches.
    ``limit`` is the longest list it returns, ``RESULT_LIMIT`` by default. None
    lists every matching file.

``measured_value(params, stdout)``
    Reads the number of listed files.

Measured semantics the module reproduces:

* The tool lists every file under ``path``, hidden files, files under ``.git``
  and gitignored files included.
* The tool does not enter a linked folder (a symlink or a junction).
* A pattern with no slash matches the file name at any depth.
* The tool cuts its list at 100 files.

A call whose answer the linter cannot know is refused, never guessed:

* A call with no ``path``, or with ``path`` naming the working folder (``.``,
  ``..``). The tool then searches from the session folder, which the plan does
  not name.
* A matching symbolic link to a file. Whether the tool lists it is not
  measured.
* A pattern that holds a slash and does not start with ``**/``. Whether the
  tool anchors it at ``path`` or at the project root depends on the build.
* A ``**/`` pattern that matches a file only when the folders above ``path``
  count, for the same reason.
* More than 100 matching files, or more than ``limit``.
* A directory that cannot be read.
"""

import os
import re
import time
import warnings
from pathlib import Path

from lint_gate_grep_tool import _translate_glob, locate_relative_path
from recovery_surfaces import is_link

PARAMETERS = frozenset({"pattern", "path"})
RESULT_LIMIT = 100
DEFAULT_TIMEOUT_SECONDS = 30

_NEGATED_CLASSES = ("[!", "[^")


def _compile(pattern):
    """Return ``(regex, anchored, refusal)`` for a ``pattern`` parameter."""
    shown = f"the Glob pattern {pattern!r}"
    if pattern != pattern.strip():
        return None, False, f"{shown} starts or ends with white space"
    if "\\" in pattern:
        return None, False, f"{shown} holds a backslash, whose reading depends on the platform"
    if pattern.startswith("!"):
        return None, False, f"{shown} is negated, which the in-process matcher does not decide"
    if pattern.endswith("/"):
        return None, False, f"{shown} names a directory, and the tool lists files"
    anchored = "/" in pattern
    if anchored:
        if not pattern.startswith("**/"):
            return None, False, (
                f"{shown} holds a slash and does not start with **/, so the folder the "
                "tool anchors it at depends on the build"
            )
        if any("**" in segment and segment != "**" for segment in pattern.split("/")):
            return None, False, f"{shown} writes ** inside a name, which the matcher does not decide"
        if any(opener in pattern for opener in _NEGATED_CLASSES):
            return None, False, f"{shown} holds a negated class, which the matcher does not decide"
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            return re.compile(_translate_glob(pattern)), anchored, None
    except (ValueError, re.error, Warning, RecursionError, OverflowError) as exc:
        return None, False, f"{shown} cannot be translated ({exc})"


def parse_glob_call(argv):
    """Return ``(params, None)`` for a decidable call, else ``(None, reason)``."""
    if not argv or argv[0] != "Glob":
        return None, "the command is not a Glob tool call"
    raw = {}
    for token in argv[1:]:
        name, separator, value = token.partition("=")
        if not separator:
            return None, f"the Glob argument {token!r} is not written name=value"
        if name not in PARAMETERS:
            return None, f"the Glob parameter {name!r} is not one the gate linter decides"
        if name in raw:
            return None, f"the Glob parameter {name!r} is given twice"
        raw[name] = value

    pattern = raw.get("pattern")
    if not pattern:
        return None, "the Glob call names no pattern"
    if not raw.get("path"):
        return None, (
            "the Glob call names no path, so the tool would search the session folder, "
            "which the plan does not name"
        )
    parts = Path(raw["path"]).parts
    if not parts or parts[0] == "..":
        return None, (
            f"the Glob path {raw['path']!r} is read from the session folder, which the "
            "plan does not name"
        )
    regex, anchored, refusal = _compile(pattern)
    if refusal is not None:
        return None, refusal
    return {"pattern": pattern, "path": raw["path"], "regex": regex, "anchored": anchored}, None


def _raise(error):
    raise error


def run_glob_call(params, cwd=None, timeout=DEFAULT_TIMEOUT_SECONDS, limit=RESULT_LIMIT):
    """List the matching files and return ``(result, refusal)``; exactly one is None."""
    base = Path(cwd) if cwd is not None else Path.cwd()
    target = Path(params["path"])
    if not target.is_absolute():
        located = locate_relative_path(target, base)
        if located is None:
            return None, (
                f"the Glob path {params['path']!r} does not exist under {base} or any parent"
            )
        target = located / target
    elif not target.exists():
        return None, f"the Glob path {params['path']!r} does not exist"
    if not target.is_dir():
        return None, f"the Glob path {params['path']!r} is not a directory"

    regex, anchored = params["regex"], params["anchored"]
    deadline = time.monotonic() + timeout
    found = []
    seen = 0
    try:
        for root, dirs, names in os.walk(target, onerror=_raise):
            if time.monotonic() > deadline:
                return None, f"the Glob listing did not finish within {timeout} seconds"
            dirs[:] = [name for name in dirs if not is_link(Path(root) / name)]
            for name in names:
                if time.monotonic() > deadline:
                    return None, f"the Glob listing did not finish within {timeout} seconds"
                path = Path(root) / name
                seen += 1
                subject = path.relative_to(target).as_posix() if anchored else name
                if not regex.fullmatch(subject):
                    if anchored and regex.fullmatch(Path(os.path.abspath(path)).as_posix()):
                        return None, (
                            f"the Glob pattern {params['pattern']!r} names a folder of the path "
                            "itself or above it, so the matches depend on the folder the tool "
                            "anchors the pattern at"
                        )
                    continue
                if is_link(path):
                    return None, (
                        f"the Glob pattern matches the symbolic link {path.as_posix()!r}, "
                        "and whether the tool lists one is not measured"
                    )
                found.append(path.as_posix())
                if limit is not None and len(found) > limit:
                    return None, (
                        f"the Glob call matches more than {limit} files, where the "
                        "tool cuts its list"
                    )
    except OSError as exc:
        return None, f"a folder under the Glob path could not be read ({exc.strerror or exc})"

    return {
        "executed": True,
        "searched": seen,
        "returncode": 0 if found else 1,
        "stdout": "".join(line + "\n" for line in sorted(found)),
        "stderr": f"searched {seen} files\n",
    }, None


def measured_value(params, stdout):
    """Return the number of listed files, or None when there is no call to read."""
    if not params:
        return None
    return len([line for line in stdout.split("\n") if line])
