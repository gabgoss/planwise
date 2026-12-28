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
folders share a name, parent folders are added until the two differ. The
Attached column names the lesson that stores the same script. It reads CRLF as
LF, and it counts a stored folder only when a lesson file has its id.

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
import hashlib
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
    ((".ps1", ".psm1"), _POWERSHELL_ARGUMENTS),
    ((".sh", ".bash", ".zsh"), _SHELL_ARGUMENTS),
    ((".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx"), _JAVASCRIPT_ARGUMENTS),
)

FLAG_PATTERNS = (
    ("abs-path", _ABS_PATH_RE),
    ("session-id", re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")),
    ("bookkeeping-id", re.compile(r"\b(?:LL|BB|BLI)-\d")),
    ("argparse", None),  # takes_arguments decides, by file suffix
    ("main-guard", re.compile(r"""if __name__ == ["']__main__["']""")),
)
ENTRY_FLAGS = {"argparse", "main-guard"}
BLOCKING_FLAGS = {"abs-path", "session-id", "bookkeeping-id"}

_SESSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_SUFFIX_RE = re.compile(r"""\*?\.?([^\s.*?\[\]{}/\\:,;"'<>|]+)""")
_LESSON_DIR_RE = re.compile(r"LL-(\d+)")
_LESSON_FILE_RE = re.compile(r"LL-(\d+)\b.*\.(?i:md)")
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
    """The docstring line of a Python file, else the first `#` comment line. A shebang is neither."""
    lines = text.splitlines()
    found = _docstring_line(lines) if suffix in PYTHON_SUFFIXES else ""
    if not found:
        comments = (line.strip() for line in lines)
        found = next(
            (c for c in comments if c.startswith("#") and not c.startswith("#!") and c.strip("# \t")),
            "",
        )
    return " ".join(found.split())[:FIRST_LINE_MAX].rstrip()


def takes_arguments(text: str, suffix: str) -> bool:
    """True when the text reads its arguments in a form of the language that `suffix` names."""
    own = [pattern for suffixes, pattern in ARGUMENT_PATTERNS if suffix in suffixes]
    return any(pattern.search(text) for pattern in own or [pattern for _, pattern in ARGUMENT_PATTERNS])


def find_flags(text: str, suffix: str) -> list:
    return [
        name for name, pattern in FLAG_PATTERNS
        if (takes_arguments(text, suffix) if pattern is None else pattern.search(text))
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


def describe(path: Path, root: Path, prefix: str, attachments: dict) -> dict | None:
    """The row of one candidate, or None when it is no regular file."""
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
    return {
        "path": f"{prefix}/{path.relative_to(root).as_posix()}",
        "root": str(root),
        "lines": None if data is None else count_lines(data if text is None else text),
        "bytes": info.st_size if data is None else len(data),
        "mtime": modified(info.st_mtime),
        "first_line": first_line(text or "", suffix),
        "flags": flags,
        "reusable_shaped": is_reusable_shaped(flags),
        "attached": None if data is None else attachments.get(_digest(data)),
    }


def _digest(data: bytes) -> bytes:
    """One value for a script and for the copy whose line endings git converted."""
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).digest()


def _lesson_numbers(lessons_dir: Path) -> set:
    """The number of every lesson file in the lessons folder and its archive."""
    numbers = set()
    for folder in (lessons_dir, lessons_dir / "Archive"):
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    lesson = _LESSON_FILE_RE.fullmatch(entry.name)
                    if lesson and entry.is_file():
                        numbers.add(int(lesson.group(1)))
        except FileNotFoundError:
            continue
        except OSError:
            _note("UNREADABLE", folder)
    return numbers


def stored_scripts(lessons_dir) -> dict:
    """{digest: lesson id} of every file below `{lessons_dir}/Scripts/LL-{NNN}/` whose lesson exists."""
    if lessons_dir is None:
        return {}
    scripts = Path(lessons_dir) / "Scripts"
    if _is_folder_link(scripts):
        _note("LINK NOT FOLLOWED", scripts)
        return {}
    numbers = _lesson_numbers(Path(lessons_dir))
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
                    found.setdefault(_digest(path.read_bytes()), f"LL-{int(lesson.group(1)):03d}")
            except OSError:
                _note("UNREADABLE", path)
    return found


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
            row["attached"] or "-",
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
    attachments = stored_scripts(lessons_dir) if candidates else {}
    rows = [describe(path, roots[key], prefixes[key], attachments) for path, key in candidates.values()]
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
