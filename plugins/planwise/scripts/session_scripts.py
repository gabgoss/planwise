#!/usr/bin/env python3
"""Enumerate the script files a session wrote, so the session-close lesson capture can classify each one.

The script reads only. It writes no file and starts no script that it lists.

Usage:
    session_scripts.py [--config CONFIG] [--session NAME] [--scratchpad DIR ...]
                       [--project-root DIR ...] [--ext .py,.ps1,...] [--json]

Two routes find a candidate, and a script that both routes find is listed once:

    --scratchpad DIR    every file below DIR whose suffix is in --ext. A linked
                        folder is named and not entered.
    --project-root DIR  every file whose suffix is in --ext and that the git
                        repository of DIR does not hold yet: the untracked files
                        and the newly added ones. A file inside a nested
                        repository is left out. An ignored file is not listed,
                        and an IGNORED line names its place.

With --config, each `lessons.script_dirs` entry joins the scratchpad list. The
text {session} in an entry becomes the --session value. A relative entry starts
at the project root, and a leading ~ is the user's home folder. A suffix may
carry a leading *, as in *.py.

The Path column starts with the name of the scanned folder. When two scanned
folders share a name, parent folders are added until the two differ.

With --config, the Attached column names the lesson that a script was captured
in, live or archived:

    LL-NNN              a lesson records or stores the same content
    LL-NNN (changed)    the newest lesson that was captured from this path. Its
                        record holds other content, so the script changed since

The record is the `captured-scripts:` list of a lesson, which `capture_record.py`
defines. It stays when the stored script is deleted. CRLF reads as LF, and a
stored folder counts only when a lesson file has its id. With --json,
`attached` holds the id alone, and `attached_changed` is true for the second form.

The flag `secret` names a file that holds a value shaped like a credential. It
knows common forms only, so its absence is no proof. The value is never printed:
a first line that holds one, or that may hold one, reads as empty.

Lines printed before the table:

    Auto capture: on|off   the `lessons.auto_capture_scripts` setting (--config only)
    NO SESSION: ENTRY      the entry holds {session} and --session is absent
    MISSING: DIR           the scratchpad folder does not exist
    IGNORED: PATH          git ignores this file, or this folder with at least one
                           file whose suffix is in --ext. Name a folder in
                           `lessons.script_dirs` to list its files.

With --json, stdout holds the JSON object alone: `auto_capture`, `missing` and
`ignored` carry three of these lines, and NO SESSION goes to stderr.

Lines printed to stderr:

    NOT A GIT REPO: DIR    git failed for this --project-root, so it was skipped
    UNREADABLE: PATH       a file or a folder that could not be read
    UNREADABLE: PATH (no known text encoding)
                           the row has no first line and no flags
    UNREADABLE: TEXT       a warning of git, such as a folder that it cannot open
    LINK NOT FOLLOWED: PATH
                           a symbolic link or a junction to a folder
    BAD RECORD: PATH       the `captured-scripts:` record of this lesson was not read, or
                           one of its lines was not. `lesson_scripts.py --check` says why

After BAD RECORD, or UNREADABLE with the path of a lesson file, a script that the
lesson recorded may show no lesson.
    NOT A FOLDER NAME in lessons.script_dirs: ENTRY
                           the entry was skipped
    NOT A SUFFIX in lessons.script_extensions: ENTRY
                           the entry was skipped
    NO USABLE SUFFIX in lessons.script_extensions: TEXT
                           the default list applies
    Warning: TEXT          the config loader replaced a setting (--config only)

Exit codes: 0 = every named scratchpad folder was scanned; 1 = a scratchpad
folder does not exist (the table still covers the others), or the config could
not be read (REFUSED on stderr, no table); 2 = a refused argument.
"""
from __future__ import annotations

import argparse
import codecs
import contextlib
import json
import os
import re
import stat
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

DEFAULT_EXTENSIONS = (".py", ".ps1", ".sh", ".ts", ".js", ".mjs", ".cjs")
PYTHON_SUFFIXES = (".py", ".pyw")
POWERSHELL_SUFFIXES = (".ps1", ".psm1")
SHELL_SUFFIXES = (".sh", ".bash", ".zsh")
SESSION_TOKEN = "{session}"
FIRST_LINE_MAX = 80

# A letter after `%` is a format code. A letter, a colon and string escapes up to
# a quote or the end of the line are a label. Neither one is a drive.
_ABS_PATH_RE = re.compile(
    r"""(?<!%)\b[A-Za-z]:(?!(?:\\[ntr0abfv])+(?:["'`]|\r?$))[\\/]|(?i:/Users/|/home/|/tmp/)""", re.MULTILINE
)

_MODULES = r"(?:argparse|optparse|getopt|click|typer|docopt|fire)\b"
_GAP = r"(?:[ \t]|\\\r?\n)"  # a backslash continues a Python line
_PYTHON_ARGUMENTS = re.compile(
    rf"""(?:^|[;:]){_GAP}*(?:"""
    rf"""from{_GAP}+{_MODULES}[\w.]*{_GAP}+import\b"""
    rf"""|import{_GAP}+(?:[\w.]+(?:{_GAP}+as{_GAP}+\w+)?{_GAP}*,{_GAP}*)*{_MODULES}"""
    rf"""|from{_GAP}+sys{_GAP}+import{_GAP}*(?:\([^)]*|(?:[^(\r\n;#\\]|\\\r?\n)*)\bargv\b"""
    rf""")|\b(?:import_module|__import__)\(\s*["']{_MODULES}|\bsys\.argv\b""",
    re.MULTILINE,
)
_POWERSHELL_ARGUMENTS = re.compile(r"^[ \t]*param\s*\(|\$args\b", re.MULTILINE | re.IGNORECASE)
# `${#name}` is the length of a variable. `${#}` is the number of arguments.
_SHELL_ARGUMENTS = re.compile(
    r"\$[1-9@*#]|\$\{(?:[#!]?[1-9@*]|#\})|(?<![\w-])getopts?(?![\w-])"
)
_JAVASCRIPT_ARGUMENTS = re.compile(r"\b(?:process\.argv|parseArgs|Deno\.args|Bun\.argv)\b")
# What takes arguments, by file suffix. Any other suffix uses every pattern.
ARGUMENT_PATTERNS = (
    (PYTHON_SUFFIXES, _PYTHON_ARGUMENTS),
    (POWERSHELL_SUFFIXES, _POWERSHELL_ARGUMENTS),
    (SHELL_SUFFIXES, _SHELL_ARGUMENTS),
    ((".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx"), _JAVASCRIPT_ARGUMENTS),
)

# Values that look like a credential. The patterns lean toward a hit. Each one reads a
# long line in linear time: a name is tried from its first character only, an unquoted
# value and a search for a digit have a bound, and a quoted value ends at the next quote
# of its kind.
_PASSWORD_WORDS = frozenset(["password", "passwd", "passphrase"])  # the value may hold spaces
_LAST_WORDS = frozenset(["pass", "pwd"])  # such a word counts as the last part of a name only
_OTHER_WORDS = frozenset(["secret", "token", "apikey", "accesskey", "privatekey", "credential"])
# A name with such a last part describes a secret and does not hold one.
_HARMLESS_ENDS = frozenset(["file", "path", "dir", "name", "count", "type", "prefix", "pattern", "re", "id"])
_NAME = re.compile(r"(?<![\w-])(?=[\w-]*?(?:pass|pwd|secret|token|key|credential))[\w-]+", re.IGNORECASE)
_NAME_BREAK = re.compile(r"[-_]+|(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
# `$ecret123456` is a value, so a plain `$NAME` has capitals only. A nested `${NAME}` is
# the whole default and has none of its own, because a default may hold the secret.
_PLACEHOLDER = re.compile(
    r"\$[A-Z_][A-Z0-9_]*|\$(?i:env):\w+|\$\{(?:[^{}\r\n]*|\w+:?[-=]\$\{\w+\})\}|\$\((?:[^()\r\n]|\([^()\r\n]*\))*\)"
    r"|\{[A-Za-z_][\w.-]*\}|<[A-Za-z_][\w.-]*>|%\w+%"
)
# A closing quote or bracket may follow the name, and a type may stand before the `=`.
# `==`, `!=`, `<=` and `>=` compare, so they do not match.
_ASSIGN = r"""[\\"'`\])}]{0,4}[ \t]*(?::[\w.\[\]|, \t]{1,60}=|:=|=>|[:=])(?![:=>])[ \t]*"""
_NO_CALL = r"(?![\w.]+\([^\r\n]{0,200}\))"
# An operator of the shell ends the value, unless it is escaped.
_SHELL_VALUE = _NO_CALL + r"""(?P<value>[^\s;&|()<>"'`](?:\\[;&|()<>]|[^\s;&|()<>]){7,199})"""
_TEXT_VALUE = _NO_CALL + r"""(?P<value>[^\s"'`]\S{7,199})"""


def _quoted(character: str, least: int) -> str:
    return (
        r"""[a-z]{0,2}(?P<quote>\\?(?:"{3}|'{3}|["'`]))"""
        rf"(?P<value>(?:(?!(?P=quote)){character}){{{least},}})(?P=quote)"
    )


def _tails(before: str) -> dict:
    """{is_password: the pattern of a quoted value}, for the text that follows a name."""
    forms = {True: r"(?:\\[^\r\n]|[^\r\n\\])", False: r"(?:\\\S|[^\s\\])"}
    return {key: re.compile(before + _quoted(form, 8), re.IGNORECASE) for key, form in forms.items()}


_LITERAL = _tails(_ASSIGN + r"(?:\(\s*)?")
_ARGUMENT = _tails("")
_OPTION = _tails(r"(?:[ \t]+|=)")
_OPTION_UNQUOTED = re.compile(r"(?:[ \t]+|=)(?=[^\s;&|()<>]{0,99}?[0-9])" + _SHELL_VALUE)
_SHELL_ASSIGNMENT = re.compile(r"\+?=" + _SHELL_VALUE)
_COMMENT_VALUE = re.compile(_ASSIGN + r"(?=\S{0,99}?[0-9])" + _TEXT_VALUE)
# The table prints the first line, so there every value counts.
_ANY_QUOTED = re.compile(_ASSIGN + r"(?:\(\s*)?" + _quoted(r"(?:\\[^\r\n]|[^\r\n\\])", 1), re.IGNORECASE)
_ANY_UNQUOTED = re.compile(_ASSIGN + r"(?:\(\s*)?" + _NO_CALL + r"(?P<value>\S{1,200})")

_COMMENT = re.compile(r"(?:^|(?<=[ \t]))(?:#|//)[^\r\n]*", re.MULTILINE)
_NAME_ARGUMENT = re.compile(
    r"""(?P<quote>\\?["'`])(?:[\w-]+\.)*(?P<name>[\w-]+)(?P=quote)[ \t]*,\s*"""
)
_KNOWN_SECRETS = (
    re.compile(r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----"),
    re.compile(
        r"(?:AKIA|ASIA)[A-Z0-9]{16}|gh[pousr]_[A-Za-z0-9]{36}|github_pat_\w{22}|glpat-[\w-]{20}"
        r"|AIza[\w-]{35}|xox[abprs]-[A-Za-z0-9-]{10}"
        # `task-` ends in the same three characters, and `\n` in a string may stand before a key.
        r"|(?:(?<![A-Za-z0-9])|(?<=\\[nrt]))(?:sk-[\w-]{20}|(?:sk_live|sk_test|rk_live)_[A-Za-z0-9]{16})"
    ),
    re.compile(r"Bearer[ \t]+[\w.~+/=-]{20}", re.IGNORECASE),
    re.compile(r"(?i:Basic)[ \t]+(?=[a-z0-9+/]*[A-Z])(?=[A-Z+/]*[a-z0-9])[A-Za-z0-9+/]{12}"),
)
_URL_PASSWORD = re.compile(r"(?<=[A-Za-z0-9+.-])://[^\s/?#:@\"'`]*:(?P<value>[^\s/?#@\"'`]+)@")
_SECURE_STRING = re.compile(
    r"ConvertTo-SecureString(?:[ \t]+-\w+)*:?[ \t]*(?:\([ \t]*)?" + _quoted(r"[^\r\n]", 1), re.IGNORECASE
)
_CURL = re.compile(r"(?<![\w-])curl(?![\w-])(?:[\\`]\r?\n|[^\r\n])*", re.IGNORECASE)  # with its continued lines
_CURL_OPTION = r"(?:-u|--user(?![\w-]))"
_CURL_USER = r"(?<![\w-])" + _CURL_OPTION + r"""(?:\\?["'])?(?:[\\`]\r?\n|[ \t])*(?:[=,](?:[\\`]\r?\n|[ \t])*)?"""
_CURL_PASSWORDS = (
    re.compile(
        _CURL_USER + r"""(?P<quote>\\?["'])[^\s:"']{1,200}:(?P<value>(?:(?!(?P=quote))[^\r\n]){4,})(?P=quote)"""
    ),
    re.compile(
        _CURL_USER + r"""[^\s:"']{1,200}:(?P<quote>\\?["'])(?P<value>(?:(?!(?P=quote))[^\r\n]){4,})(?P=quote)"""
    ),
    re.compile(
        r"""(?P<quote>\\?["'])""" + _CURL_OPTION
        + r"""[ \t]*(?:=[ \t]*)?[^\s:"']{1,200}:(?P<value>(?:(?!(?P=quote))[^\r\n]){4,})(?P=quote)"""
    ),
    re.compile(_CURL_USER + r"""[^\s:"']{1,200}:(?:\\?["'])?(?P<value>(?:[\\`][;&|()<>]|[^\s"';&|()<>]){4,200})"""),
)


def _is_password(name: str) -> bool | None:
    """True for the name of a password, False for the name of another secret, None for any other name."""
    parts = [part for part in _NAME_BREAK.split(name) if part]
    if not parts or parts[-1].lower() in _HARMLESS_ENDS:
        return None
    parts = [part.lower().rstrip("0123456789") for part in parts]
    # `api_key`, `apiKey` and `apikey` are one word.
    words = {"".join(parts[i:i + size]) for i in range(len(parts)) for size in (1, 2)}
    if parts[-1] in _LAST_WORDS or words & _PASSWORD_WORDS:
        return True
    return False if words & _OTHER_WORDS else None


def _secret_names(text: str):
    """Yield (name, end, is_password) for each name of a secret."""
    for found in _NAME.finditer(text):
        name = found.group()
        names = [name]
        if text[found.start() - 1:found.start()] == "\\" and name[0] in "nrt":
            names.append(name[1:])  # the letter belongs to a string escape such as `\n`
        for name in names:
            password = _is_password(name)
            if password is not None:
                yield name, found.end(), password
                break


def _is_value(found) -> bool:
    """True when a pattern matched and its value is no whole placeholder."""
    if not found:
        return False
    placeholder = _PLACEHOLDER.match(found.string, found.start("value"))
    # The text of `$(...)` and `${...}` may hold a space or a quote, where the match ends too early.
    rest = found.string[placeholder.end():found.end("value")] if placeholder else ""
    if "quote" not in found.re.groupindex and found.re is not _URL_PASSWORD:
        # Such a value has no closing sign, so it may take in the quote or the punctuation behind it.
        rest = rest.strip("\\\"'`(),.;:]}&|<>")
    return not placeholder or bool(rest)


def _option_secret(text: str, name: str, end: int, password: bool) -> bool:
    if not re.match(r"--?[A-Za-z]", name):
        return False
    return _is_value(_OPTION[password].match(text, end)) or _is_value(_OPTION_UNQUOTED.match(text, end))


def _may_print_secret(line: str) -> bool:
    """The wider test for the `First line` column."""
    return any(
        _is_value(_ANY_QUOTED.match(line, end) or _ANY_UNQUOTED.match(line, end))
        or _option_secret(line, name, end, password)
        for name, end, password in _secret_names(line)
    )


FLAG_PATTERNS = (
    ("abs-path", _ABS_PATH_RE),
    ("session-id", re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")),
    ("bookkeeping-id", re.compile(r"\b(?:LL|BB|BLI)-\d")),
    ("secret", None),  # holds_secret decides, by file suffix
    ("argparse", None),  # takes_arguments decides, by file suffix
    ("main-guard", re.compile(r"""if __name__ == ["']__main__["']""")),
)
ENTRY_FLAGS = {"argparse", "main-guard"}
BLOCKING_FLAGS = {"abs-path", "session-id", "bookkeeping-id", "secret"}

_SESSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_SUFFIX_RE = re.compile(r"""\*?\.?([^\s.*?\[\]{}/\\:,;"'<>|]+)""")
_LESSON_DIR_RE = re.compile(r"LL-(\d+)")
_DOCSTRING_OPEN_RE = re.compile(r"""[rRuU]?(\"{3}|'{3}|"|')""")
_JUNCTION_TAG = 0xA0000003  # Python 3.10 has no Path.is_junction
_TEXT_MARKS = (
    (codecs.BOM_UTF8, "utf-8"),
    (codecs.BOM_UTF16_LE, "utf-16-le"),
    (codecs.BOM_UTF16_BE, "utf-16-be"),
)
# Settings of every git call. A file monitor would start a daemon in the
# repository, and a line-ending warning is about no file that git cannot read.
_GIT_SETTINGS = ("-c", "core.fsmonitor=false", "-c", "core.safecrlf=false")
# Variables that point git at another repository than the one `-C` names.
_GIT_REDIRECTS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_PREFIX")


def _note(label: str, value) -> None:
    print(f"{label}: {value}", file=sys.stderr)


def _dir_key(path) -> str:
    return os.path.normcase(os.path.realpath(path))


def _file_key(path: Path) -> str:
    """One key per directory entry, so a link and its target stay two files."""
    return os.path.join(_dir_key(path.parent), os.path.normcase(path.name))


def parse_suffix(value) -> str | None:
    """The lower-case suffix with its leading dot, or None when the value is no suffix."""
    match = _SUFFIX_RE.fullmatch(value.strip()) if isinstance(value, str) else None
    return f".{match.group(1).lower()}" if match else None


def config_extensions(entries: list) -> set:
    """The suffixes of `lessons.script_extensions`. An entry that is no suffix is named."""
    found = set()
    for entry in entries:
        suffix = parse_suffix(entry)
        if suffix is None:
            shown = entry if isinstance(entry, str) and entry.strip() else repr(entry)
            _note("NOT A SUFFIX in lessons.script_extensions", shown)
        else:
            found.add(suffix)
    if not found:
        _note("NO USABLE SUFFIX in lessons.script_extensions",
              f"the default list applies: {','.join(DEFAULT_EXTENSIONS)}")
    return found or set(DEFAULT_EXTENSIONS)


def _wanted(name: str, extensions: set) -> bool:
    return os.path.splitext(name)[1].lower() in extensions


# --- finding the candidates ----------------------------------------------------


def _is_folder_link(path) -> bool:
    """True for a symbolic link or a junction that leads to a folder."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    linked = stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) == _JUNCTION_TAG
    return linked and os.path.isdir(path)


def walk_files(root: Path, skip: tuple = ()):
    """Every file below `root` in a fixed order, without the folders named in `skip`.

    A folder that cannot be read is named, and so is a linked folder, which is not entered.
    """
    def unreadable(exc: OSError) -> None:
        _note("UNREADABLE", exc.filename)

    for folder, dirs, files in os.walk(root, onerror=unreadable):
        for name in sorted(files):
            yield Path(folder) / name
        names, dirs[:] = sorted(set(dirs).difference(skip)), []
        for name in names:
            if _is_folder_link(os.path.join(folder, name)):
                _note("LINK NOT FOLLOWED", Path(folder) / name)
            else:
                dirs.append(name)


def _git(directory: str, *args: str) -> tuple | None:
    """(output, warning lines) of one read-only git command, or None when git fails."""
    env = {key: value for key, value in os.environ.items() if key not in _GIT_REDIRECTS}
    env["GIT_OPTIONAL_LOCKS"] = "0"  # without it `git status` may rewrite the index
    env["LC_ALL"] = "C"  # one language for the warnings
    try:
        result = subprocess.run(
            ["git", "-C", directory, *_GIT_SETTINGS, *args],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    lines = result.stderr.decode("utf-8", errors="replace").splitlines()
    return result.stdout, [line.strip() for line in lines if line.strip()]


def _in_nested_repo(toplevel: Path, relative: str) -> bool:
    folder = toplevel
    for part in relative.split("/")[:-1]:
        folder = folder / part
        if os.path.lexists(folder / ".git"):
            return True
    return False


def git_toplevel(directory: str) -> Path | None:
    """The top folder of the repository that holds `directory`, or None when git fails."""
    answer = _git(directory, "rev-parse", "--show-toplevel")
    return None if answer is None else Path(os.fsdecode(answer[0].rstrip(b"\r\n")))


def _holds_script(place: Path, extensions: set) -> bool:
    """True when an ignored file, or one file below an ignored folder, has a wanted suffix."""
    if _is_folder_link(place):
        _note("LINK NOT FOLLOWED", place)
        return False
    if not place.is_dir():
        return _wanted(place.name, extensions)
    return any(_wanted(path.name, extensions) for path in walk_files(place, skip=(".git",)))


def repository_files(directory: str, toplevel: Path, extensions: set) -> tuple | None:
    """(new files, ignored places with a script) of one repository, or None when git fails."""
    # `matching` names an ignored folder once, where `traditional` names each of its files. Only an
    # equal file counts as renamed, so a new script that resembles a deleted one still reads as added.
    answer = _git(
        directory, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored=matching",
        "--find-renames=100%",
    )
    if answer is None:
        return None
    status, warnings = answer
    for line in warnings:
        _note("UNREADABLE", line)
    files, ignored = [], []
    entries = iter(status.split(b"\0"))
    for entry in entries:
        code = entry[:2]
        if b"R" in code or b"C" in code:
            next(entries, None)  # a rename or a copy carries its old path as one more field
        # Only a path of `git add -N` can be the new name of a rename in the work tree.
        added = b"A" in code or code[1:] in (b"R", b"C")
        relative = os.fsdecode(entry[3:])
        path = toplevel / relative
        if code == b"!!":
            if _holds_script(path, extensions):
                ignored.append(path)
        elif code == b"??" or (added and os.path.lexists(path)):
            if _in_nested_repo(toplevel, relative):
                continue
            if _is_folder_link(path):
                _note("LINK NOT FOLLOWED", path)
            elif _wanted(relative, extensions):
                files.append(path)
    return sorted(files), sorted(ignored)


# --- describing one candidate --------------------------------------------------


def decode(data: bytes) -> str | None:
    """The text of a script without its byte order mark, or None when no known encoding fits."""
    if data.startswith(codecs.BOM_UTF32_LE):  # it opens with the mark of UTF-16 LE
        return None
    for mark, encoding in _TEXT_MARKS:
        if data.startswith(mark):
            return data[len(mark):].decode(encoding, errors="replace")
    return None if b"\0" in data else data.decode("utf-8", errors="replace")


def count_lines(content: str | bytes) -> int:
    if not content:
        return 0
    newline = "\n" if isinstance(content, str) else b"\n"
    return content.count(newline) + (0 if content.endswith(newline) else 1)


def modified(timestamp: float) -> str | None:
    """The local time as text, or None when the platform cannot convert the timestamp."""
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(timestamp))
    except (OSError, OverflowError, ValueError):
        return None


def _docstring_line(lines: list) -> str:
    """The first non-empty line of a Python module docstring, or an empty string."""
    for index, line in enumerate(lines):
        code = line.strip()
        if not code or code.startswith("#"):
            continue
        opened = _DOCSTRING_OPEN_RE.match(code)
        if not opened:
            return ""
        quote = opened.group(1)
        rest = [code[opened.end():]]
        if len(quote) == 3:
            rest += lines[index + 1:]
        for text in rest:
            body, closed, _ = text.partition(quote)
            if body.strip():
                return body.strip()
            if closed:
                return ""
        return ""
    return ""


def first_line(text: str, suffix: str) -> str:
    """The docstring line of a Python file, else the first `#` comment line. A shebang is neither.

    A line that holds a secret, or that may hold one, is left out, because the table prints this text.
    """
    lines = text.splitlines()
    found = _docstring_line(lines) if suffix in PYTHON_SUFFIXES else ""
    if not found:
        comments = (line.strip() for line in lines)
        found = next(
            (c for c in comments if c.startswith("#") and not c.startswith("#!") and c.strip("# \t")),
            "",
        )
    if holds_secret(found, suffix) or _may_print_secret(found):
        return ""
    return " ".join(found.split())[:FIRST_LINE_MAX].rstrip()


def holds_secret(text: str, suffix: str) -> bool:
    """True when a value in the text looks like a credential."""
    shell = suffix in SHELL_SUFFIXES
    if shell:
        text = re.sub(r"`([^`\r\n]*)`", r"$(\1)", text)  # both forms run a command
    if any(pattern.search(text) for pattern in _KNOWN_SECRETS):
        return True
    if any(_is_value(found) for pattern in (_URL_PASSWORD, _SECURE_STRING) for found in pattern.finditer(text)):
        return True
    for command in _CURL.finditer(text):
        if any(_is_value(found) for pattern in _CURL_PASSWORDS for found in pattern.finditer(command.group())):
            return True
    for name, end, password in _secret_names(text):
        if _is_value(_LITERAL[password].match(text, end)):
            return True
        if shell and _is_value(_SHELL_ASSIGNMENT.match(text, end)):
            return True
        if (shell or suffix in POWERSHELL_SUFFIXES) and _option_secret(text, name, end, password):
            return True
    for argument in _NAME_ARGUMENT.finditer(text):
        password = _is_password(argument["name"])
        if password is not None and _is_value(_ARGUMENT[password].match(text, argument.end())):
            return True
    return any(
        _is_value(_COMMENT_VALUE.match(comment.group(), end))
        for comment in _COMMENT.finditer(text)
        for _, end, _ in _secret_names(comment.group())
    )


def takes_arguments(text: str, suffix: str) -> bool:
    """True when the text reads its arguments in a form of the language that `suffix` names."""
    own = [pattern for suffixes, pattern in ARGUMENT_PATTERNS if suffix in suffixes]
    return any(pattern.search(text) for pattern in own or [pattern for _, pattern in ARGUMENT_PATTERNS])


def find_flags(text: str, suffix: str) -> list:
    by_suffix = {"argparse": takes_arguments, "secret": holds_secret}
    return [
        name for name, pattern in FLAG_PATTERNS
        if (by_suffix[name](text, suffix) if pattern is None else pattern.search(text))
    ]


def is_reusable_shaped(flags) -> bool:
    return bool(ENTRY_FLAGS.intersection(flags)) and not BLOCKING_FLAGS.intersection(flags)


def _shadows(root: Path, prefix: str, other: Path, other_prefix: str) -> bool:
    """True when a path under `prefix` can read the same as a path of another place under `other_prefix`."""
    if not f"{other_prefix}/".startswith(f"{prefix}/"):
        return False
    return root / other_prefix[len(prefix) + 1:] != other


def root_prefixes(roots: dict) -> dict:
    """{key: path prefix}: the folder's own name, with parents added until no two rows can read alike."""
    names = {key: [root.anchor.replace("\\", "/").rstrip("/"), *root.parts[1:]] for key, root in roots.items()}
    depths = dict.fromkeys(roots, 1)
    while True:
        prefixes = {key: "/".join(names[key][-depths[key]:]) for key in roots}
        clashing = set()
        for one, root in roots.items():
            for two, other in roots.items():
                if one != two and _shadows(root, prefixes[one], other, prefixes[two]):
                    clashing |= {one, two}
        growing = [key for key in clashing if depths[key] < len(names[key])]
        if not growing:
            return prefixes
        for key in growing:
            depths[key] += 1


def describe(path: Path, root: Path, prefix: str, find_lesson) -> dict | None:
    """The row of one candidate, or None when it is no regular file. `lesson_finder` makes `find_lesson`."""
    try:
        info = path.stat()
    except OSError:
        _note("UNREADABLE", path)
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    try:
        data = path.read_bytes()
        text = decode(data)
        if text is None:
            _note("UNREADABLE", f"{path} (no known text encoding)")
    except OSError:
        _note("UNREADABLE", path)
        data = text = None
    suffix = path.suffix.lower()
    flags = find_flags(text or "", suffix)
    attached, changed = (None, False) if data is None else find_lesson(path, data)
    return {
        "path": f"{prefix}/{path.relative_to(root).as_posix()}",
        "root": str(root),
        "lines": None if data is None else count_lines(data if text is None else text),
        "bytes": info.st_size if data is None else len(data),
        "mtime": modified(info.st_mtime),
        "first_line": first_line(text or "", suffix),
        "flags": flags,
        "reusable_shaped": is_reusable_shaped(flags),
        "attached": attached,
        "attached_changed": changed,
    }


def _lesson_id(number: int) -> str:
    return f"LL-{number:03d}"


def _lesson_files(lessons_dir: Path) -> list:
    """`(number, path)` of every lesson file in the lessons folder and its archive, by number.

    A file that is listed but cannot be opened is in the list too.
    """
    encoding, errors = sys.stdout.encoding, sys.stdout.errors
    from parse_lessons import lesson_files, unreadable_lesson_files

    # That import sets stdout to UTF-8 and strict. `main` needs the console's encoding and no error.
    with contextlib.suppress(AttributeError):
        sys.stdout.reconfigure(encoding=encoding, errors=errors)
    found = []
    for folder in (lessons_dir, lessons_dir / "Archive"):
        try:
            found += lesson_files(folder, None) + unreadable_lesson_files(folder, None)
            readable = folder.is_dir() or not os.path.lexists(folder)
        except OSError:
            readable = False
        if not readable:
            _note("UNREADABLE", folder)
    return sorted(found)


def recorded_scripts(lessons: list, read) -> tuple:
    """`({content digest: lesson id}, {source digest: lesson id})` of the records that `read` finds.

    `lessons` is in the order of the numbers, so the newest lesson wins where two hold one digest.
    """
    contents: dict = {}
    sources: dict = {}
    for number, path in lessons:
        try:
            records, malformed = read(path.read_bytes().decode("utf-8"))
        except (OSError, UnicodeDecodeError):
            _note("UNREADABLE", path)
            continue
        if malformed:
            _note("BAD RECORD", path)
        for record in records:
            contents[record.content] = sources[record.source] = _lesson_id(number)
    return contents, sources


def stored_scripts(lessons_dir: Path, numbers: set, digest) -> dict:
    """{digest: lesson id} of every file below `{lessons_dir}/Scripts/LL-{NNN}/` whose lesson exists."""
    scripts = lessons_dir / "Scripts"
    if _is_folder_link(scripts):
        _note("LINK NOT FOLLOWED", scripts)
        return {}
    found: dict = {}
    for folder in sorted(scripts.glob("LL-*")):
        lesson = _LESSON_DIR_RE.fullmatch(folder.name)
        if not lesson or int(lesson.group(1)) not in numbers or not folder.is_dir():
            continue
        if _is_folder_link(folder):
            _note("LINK NOT FOLLOWED", folder)
            continue
        for path in walk_files(folder):
            try:
                if path.is_file():
                    found.setdefault(digest(path.read_bytes()), _lesson_id(int(lesson.group(1))))
            except OSError:
                _note("UNREADABLE", path)
    return found


def lesson_finder(lessons_dir):
    """A function of a script's path and bytes that gives `(lesson id or None, changed)`.

    Equal content comes first, from a record and then from a stored folder. A script with other
    content takes the newest lesson that was captured from its path, and `changed` is True.
    """
    if lessons_dir is None:
        return lambda _path, _data: (None, False)
    # Imported here, as in `_lesson_files`, so the script runs with no config when it is copied alone.
    import capture_record

    lessons = _lesson_files(Path(lessons_dir))
    contents, sources = recorded_scripts(lessons, capture_record.read)
    numbers = {number for number, _path in lessons}
    contents = {**stored_scripts(Path(lessons_dir), numbers, capture_record.digest), **contents}

    def find(path: Path, data: bytes) -> tuple:
        same = contents.get(capture_record.digest(data))
        earlier = None if same else sources.get(capture_record.source_key(path))
        return same or earlier, earlier is not None

    return find


# --- printing ------------------------------------------------------------------


def _cell(value) -> str:
    text = "".join(char if char.isprintable() else "?" for char in str(value))
    return text.replace("|", "\\|") or "-"


def render_table(rows: list) -> str:
    out = [
        "| # | Path | Lines | Bytes | Modified | First line | Flags | Reusable-shaped | Attached |",
        "|---|------|------:|------:|----------|------------|-------|-----------------|----------|",
    ]
    for number, row in enumerate(rows, 1):
        cells = (
            number,
            row["path"],
            "-" if row["lines"] is None else row["lines"],
            row["bytes"],
            row["mtime"] or "-",
            row["first_line"],
            ", ".join(row["flags"]),
            "yes" if row["reusable_shaped"] else "no",
            f"{row['attached']} (changed)" if row["attached_changed"] else row["attached"] or "-",
        )
        out.append("| " + " | ".join(_cell(cell) for cell in cells) + " |")
    return "\n".join(out)


# --- the command line ----------------------------------------------------------


def _session_name(value: str) -> str:
    if not _SESSION_RE.fullmatch(value):
        raise argparse.ArgumentTypeError(
            f"{value!r} is not a subfolder name: use letters, digits, '.', '_' and '-', "
            "and start with a letter or a digit"
        )
    return value


def _extension_list(value: str) -> set:
    extensions = set()
    for part in filter(str.strip, value.split(",")):
        suffix = parse_suffix(part)
        if suffix is None:
            raise argparse.ArgumentTypeError(f"{part!r} is not a suffix, such as .py")
        extensions.add(suffix)
    if not extensions:
        raise argparse.ArgumentTypeError("name at least one suffix, such as .py")
    return extensions


def resolve_script_dirs(entries: list, session: str | None, project_root: Path) -> tuple:
    """(folders, entries that need a session name)."""
    folders, no_session = [], []
    for entry in entries:
        if not isinstance(entry, str) or not entry.strip():
            _note("NOT A FOLDER NAME in lessons.script_dirs", repr(entry))
            continue
        if SESSION_TOKEN in entry:
            if session is None:
                no_session.append(entry)
                continue
            entry = entry.replace(SESSION_TOKEN, session)
        folders.append(str(project_root / os.path.expanduser(entry.strip())))
    return folders, no_session


def main(argv: list | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--config", type=Path, help="config.yaml; read its lessons: block")
    p.add_argument("--session", type=_session_name, metavar="NAME",
                   help="the session's own subfolder name; replaces {session} in lessons.script_dirs")
    p.add_argument("--scratchpad", action="extend", nargs="+", default=[], metavar="DIR",
                   help="a folder to walk (repeatable)")
    p.add_argument("--project-root", action="extend", nargs="+", default=[], metavar="DIR",
                   help="a folder in a git repository; list its untracked and newly added files (repeatable)")
    p.add_argument("--ext", type=_extension_list, metavar="LIST",
                   help=f"comma-separated suffixes (default: {','.join(DEFAULT_EXTENSIONS)})")
    p.add_argument("--json", action="store_true", help="print one JSON object instead of the table")
    args = p.parse_args(argv)

    # A path or a first line can hold a character that the console encoding lacks.
    with contextlib.suppress(AttributeError):
        sys.stdout.reconfigure(errors="replace")

    extensions = args.ext
    scratchpads = list(args.scratchpad)
    auto_capture, no_session, lessons_dir = None, [], None
    if args.config is not None:
        # Imported here, so the script runs with no config and no loader.
        import config_loader

        try:
            config = config_loader.load_config(config_path=args.config)
        except Exception as exc:  # noqa: BLE001 -- the YAML parser's own error class is optional
            _note("REFUSED", f"cannot read the config {args.config}: {exc}")
            return 1
        lessons = config_loader.get_lessons_config(config)
        auto_capture = lessons["auto_capture_scripts"]
        folders, no_session = resolve_script_dirs(
            lessons["script_dirs"], args.session, Path(config["_project_root"]).resolve()
        )
        scratchpads += folders
        if extensions is None:
            extensions = config_extensions(lessons["script_extensions"])
        lessons_dir = config.get("_lessons_dir")
    if extensions is None:
        extensions = set(DEFAULT_EXTENSIONS)

    # Each dict is keyed by the real path, so two spellings of one folder count once.
    scanned, missing, not_a_repo, roots, ignored = {}, {}, {}, {}, {}
    candidates: dict = {}
    for directory in scratchpads:
        key = _dir_key(directory)
        if not os.path.isdir(directory):
            missing.setdefault(key, directory)
            continue
        if key in scanned:
            continue
        scanned[key] = directory
        roots[key] = Path(directory).resolve()
        for path in walk_files(roots[key]):
            if _wanted(path.name, extensions):
                candidates.setdefault(_file_key(path), (path, key))
    repositories: dict = {}
    for directory in args.project_root:
        key = _dir_key(directory)
        toplevel = git_toplevel(directory)
        top_key = None if toplevel is None else _dir_key(toplevel)
        if toplevel is not None and top_key not in repositories:
            repositories[top_key] = repository_files(directory, toplevel, extensions)
        found = repositories.get(top_key)
        if found is None:
            if key not in not_a_repo:
                _note("NOT A GIT REPO", directory)
            not_a_repo.setdefault(key, directory)
            continue
        scanned.setdefault(key, directory)
        roots.setdefault(top_key, toplevel)
        for path in found[0]:
            candidates.setdefault(_file_key(path), (path, top_key))
        for place in found[1]:
            ignored.setdefault(_file_key(place), str(place))

    prefixes = root_prefixes(roots)
    find_lesson = lesson_finder(lessons_dir if candidates else None)
    rows = [describe(path, roots[key], prefixes[key], find_lesson) for path, key in candidates.values()]
    rows = [row for row in rows if row is not None]

    if args.json:
        for entry in no_session:
            _note("NO SESSION", entry)
        print(json.dumps({
            "scanned": list(scanned.values()),
            "missing": list(missing.values()),
            "not_a_repo": list(not_a_repo.values()),
            "ignored": list(ignored.values()),
            "auto_capture": auto_capture,
            "scripts": rows,
        }, indent=2))
    else:
        if auto_capture is not None:
            print(f"Auto capture: {'on' if auto_capture else 'off'}")
        for entry in no_session:
            print(f"NO SESSION: {entry}")
        for directory in missing.values():
            print(f"MISSING: {directory}")
        for place in ignored.values():
            print(f"IGNORED: {place}")
        print(render_table(rows))
        print(f"Session scripts: {len(rows)} candidates in {len(scanned)} directories.")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
