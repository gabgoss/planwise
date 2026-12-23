#!/usr/bin/env python3
"""Shared config loader for planwise plugin scripts.

Enhanced fork of the backlog skill's config_loader — uses upward search from cwd
to find config.yaml in the project root (vs the original's skill-relative path).
Do not sync back to .claude/skills/backlog/scripts/config_loader.py.

Pass --config <path> to specify the config file explicitly (overrides search).
"""

import argparse
import math
import re
import sys
from pathlib import Path

from install_check import main_checkout_root

# Try yaml import; fall back to regex extraction
try:
    import yaml

    HAS_YAML = True
except ImportError:
    HAS_YAML = False


# The Master Plan `**Status:**` vocabulary: exactly the values shipped writers
# emit. `load_config` supplies it as `plan_statuses` when the config has no
# such list, so the plans index generator always has a vocabulary to check
# against.
DEFAULT_PLAN_STATUSES = (
    "NOT_STARTED",
    "PLANNING",
    "READY_TO_EXECUTE",
    "REVIEWED",
    "APPROVED",
    "NEEDS_FIXES",
    "IN_PROGRESS",
    "BLOCKED",
    "COMPLETE",
    "CLOSED",
)

# The kinds a lesson's `enforced-by:` answer may name. `load_config` supplies
# it as `lesson_check_kinds` when the config has no such list. The template's
# `lesson_check_kinds:` block carries the same four values.
DEFAULT_LESSON_CHECK_KINDS = ("hook", "test", "lint", "script")

# The folder `load_config` uses for each `project.<key>` directory when the
# key is absent, null or empty. This table is the one place those fallbacks
# live: the loader reads it, and the upgrade backfill writes the same values
# into a config that lacks the key, so the backfill changes no behavior.
# `lessons_dir` and `archive_dir` are deliberately absent: an absent
# `lessons_dir` means the lessons stages are skipped, and an absent
# `archive_dir` derives from `backlog_dir`.
PROJECT_DIR_DEFAULTS = {
    "plans_dir": "Plans",
    "backlog_dir": "Backlog",
    "feedback_dir": "Feedback/Feedback-Drafts",
}

# The build folder for plan bodies sits inside the plans folder. It has no
# config key: it derives from `project.plans_dir`.
PLAN_BUILD_DIRNAME = "Plan-Build"


# Every planwise config.yaml opens with a top-level `project:` mapping (the
# first block config.yaml.template renders). It is the discriminator the
# upward walk uses to tell this project's config from an unrelated file that
# merely shares the name.
_PLANWISE_CONFIG_MARKER = re.compile(r"^project:[ \t]*(#.*)?$", re.MULTILINE)


def _is_planwise_config(candidate: Path) -> bool:
    """True when `candidate` is a planwise config.yaml, not a foreign one.

    find_config_upward() reads directories this project does not own — every
    ancestor of the invocation directory, and each ancestor's immediate
    children. Any `config.yaml` an unrelated tool left in that chain would
    otherwise be resolved and read as this project's, which then reports
    another project's plans with no warning. A file without the marker is
    skipped and the walk continues, so the outcome of "no planwise config
    here" is load_config()'s fail-loud error, never a plausible wrong answer.
    An unreadable candidate is treated as foreign for the same reason.
    """
    try:
        text = candidate.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return False
    return _PLANWISE_CONFIG_MARKER.search(text) is not None


def find_config_upward(start_path: Path, stop_at: Path | None = None) -> Path | None:
    """Walk upward from start_path to find this project's config.yaml.

    At each directory level, checks:
    1. Direct: {dir}/config.yaml
    2. One level down: {dir}/*/config.yaml (finds planwise/config.yaml)

    A candidate is accepted only when _is_planwise_config() recognises it —
    the walk crosses directories this project does not own, and a foreign
    `config.yaml` there must never be read as this project's. The walk
    stops (inclusive) at the first directory that holds a `.git` file or
    folder, which is a checkout root or a linked worktree's root, so a
    worktree without a config never reaches the main checkout's. `stop_at`
    bounds the walk the same way (inclusive) for a caller that knows its
    tree — a test, a tool with a known project root. Without either bound
    the walk runs to the filesystem root.

    Returns the Path to config.yaml if found, or None if not found.
    """
    current = start_path.resolve()
    stop = stop_at.resolve() if stop_at is not None else None
    while True:
        # Direct check
        candidate = current / "config.yaml"
        if candidate.is_file() and _is_planwise_config(candidate):
            return candidate
        # One level down (e.g., planwise/config.yaml)
        try:
            children = sorted(
                p for p in current.iterdir()
                if p.is_dir() and not p.name.startswith(".")
            )
        except OSError:
            children = []
        for subdir in children:
            candidate = subdir / "config.yaml"
            if candidate.is_file() and _is_planwise_config(candidate):
                return candidate
        if current == stop or (current / ".git").exists() or current == current.parent:
            return None
        current = current.parent


class ConfigWriteError(RuntimeError):
    """A config.yaml write produced an unparseable file and was rolled back."""


def write_config_checked(config_path, text: str) -> None:
    """Write `text` to `config_path`, then verify the result still parses.

    Every writer that edits config.yaml routes through here. The writers are
    deliberately *targeted* (regex line splices and text-block appends) so the
    user's comments, key order, and flow styles survive — but a targeted edit
    that goes wrong produces a file that no longer parses, and nothing else in
    the pipeline notices until the NEXT command dies on a raw parser traceback.
    This helper closes that gap: it writes, re-reads, and parses the result; on
    failure it restores the pre-write bytes (or removes the file when it did not
    exist before) and raises ConfigWriteError naming the path.

    When PyYAML is unavailable the parse check degrades to a documented no-op —
    the write proceeds unverified, mirroring the HAS_YAML fallbacks elsewhere in
    this module. Verification needs a real parser: the minimal
    `_parse_yaml_simple` reader above accepts malformed input silently and would
    hand back a false all-clear.
    """
    path = Path(config_path)
    try:
        previous = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        previous = None

    path.write_text(text, encoding="utf-8")

    if not HAS_YAML:
        return

    try:
        yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        if previous is None:
            path.unlink()
            restored = "the file was removed"
        else:
            path.write_text(previous, encoding="utf-8")
            restored = "the file is unchanged"
        raise ConfigWriteError(
            f"{path}: the edited config does not parse as YAML — the write was "
            f"rolled back and {restored}. Parser said: {exc}"
        ) from exc


def find_top_level_block(lines: list[str], key: str) -> tuple[int, int, str] | None:
    """Locate the top-level `key:` block (a header line with no inline value) in YAML lines.

    Returns (header_index, block_end_exclusive, subkey_indent) where:
      * header_index is the index of the `key:` line,
      * block_end_exclusive is the index of the first line AFTER the block
        (the next top-level key, or len(lines) at EOF),
      * subkey_indent is the leading whitespace string used for the block's
        sub-keys (taken from the first indented member, or "  " if none).

    Returns None when no such block exists, which includes a block written as
    an inline flow mapping (`key: {a: 1}`).
    """
    header_idx = None
    for i, line in enumerate(lines):
        if re.match(rf"^{re.escape(key)}:\s*$", line):
            header_idx = i
            break
    if header_idx is None:
        return None

    subkey_indent = "  "
    found_indent = False
    end = len(lines)
    for j in range(header_idx + 1, len(lines)):
        line = lines[j]
        if line.strip() == "" or line.lstrip().startswith("#"):
            # Blank/comment lines belong to the block only if more content
            # follows at sub-key indent; tentatively include and keep scanning.
            continue
        indent_match = re.match(r"^(\s+)\S", line)
        if indent_match:
            if not found_indent:
                subkey_indent = indent_match.group(1)
                found_indent = True
            continue
        # A non-indented, non-blank, non-comment line ends the block.
        end = j
        break

    # Trim trailing blank/comment lines back out of the block so insertions
    # land directly after the last real sub-key.
    while end - 1 > header_idx:
        prev = lines[end - 1]
        if prev.strip() == "" or prev.lstrip().startswith("#"):
            end -= 1
        else:
            break

    return header_idx, end, subkey_indent


def find_context_block(lines: list[str]) -> tuple[int, int, str] | None:
    """Locate the top-level `context:` block; see find_top_level_block().

    This is the shared LOCATE half of the config.yaml `context:`-block text
    surgery: every writer that targets the block — the additive,
    skip-if-present sub-key merge and the replace-or-append splice below —
    locates it this same way, so this is their one shared home. Callers that
    need the SPLICE half (replace-or-append) use splice_context_block(); a
    caller that instead must never overwrite an existing sub-key locates the
    block here and keeps its own skip-if-present loop local.
    """
    return find_top_level_block(lines, "context")


def _block_value_end(text: str, line_end: int, key_indent: int) -> int:
    """Return the offset just past a block-mapping value following a key line.

    `line_end` is the end offset of the matched `key:` line (the position of its
    newline, or EOF); `key_indent` is that line's indent width. Consumes each
    following line indented STRICTLY deeper than the key — deeper-indented
    comment lines included, since they sit inside the block. Stops at the first
    blank line or any line indented at or below the key, so a trailing blank
    line and a comment introducing the NEXT key are never swallowed.

    Returns `line_end` unchanged unless at least one deeper-indented NON-comment
    child was found — a lone comment under a valueless key is the user's note on
    an empty value, not a block mapping, and must survive the rewrite.
    """
    end = line_end
    pos = line_end
    saw_child = False
    while pos < len(text) and text[pos] == "\n":
        nxt = text.find("\n", pos + 1)
        line = text[pos + 1:] if nxt == -1 else text[pos + 1:nxt]
        if not line.strip():
            break
        indent = len(line) - len(line.lstrip())
        if indent <= key_indent:
            break
        if not line.lstrip().startswith("#"):
            saw_child = True
        end = pos + 1 + len(line)
        pos = end
    return end if saw_child else line_end


def _split_inline_comment(s: str) -> tuple[str, str]:
    """Split a YAML value fragment into (body, comment).

    The comment starts at the first `#` that is preceded by whitespace and sits
    outside single- and double-quoted spans. It includes the whitespace run
    before the `#`. The comment is "" when there is none. A quote opens a span
    only at the start of the fragment or after whitespace or one of `[{,:`, so
    an apostrophe inside a plain word does not open one.
    """
    quote = ""
    prev = ""
    for i, ch in enumerate(s):
        if quote:
            if quote == '"' and ch == "\\":
                prev = ch
                continue
            if ch == quote and not (quote == '"' and prev == "\\"):
                quote = ""
        elif ch in "'\"" and (i == 0 or s[i - 1].isspace() or s[i - 1] in "[{,:"):
            quote = ch
        elif ch == "#" and i > 0 and s[i - 1].isspace():
            start = i
            while start > 0 and s[start - 1].isspace():
                start -= 1
            return s[:start], s[start:]
        prev = ch
    return s, ""


def splice_context_block(text: str, values: dict) -> str:
    """Replace-or-append each (key, value) pair against a `context:` block.

    For every key in `values`:
      * If a `key:` line exists ANYWHERE in `text` (the search is a plain
        whole-text regex, not scoped to inside the block — matching a
        top-level key like `plugin_version` works the same way), its value is
        REPLACED IN PLACE. A trailing inline comment on that line is
        preserved unless the new value carries its own inline comment, which
        then replaces it. When the key's own line carries no value (the real value
        lives in an indented block below it — either hand-authored or
        produced by an earlier whole-file re-dump), the entire child block is
        consumed and replaced too, so no orphaned children are left behind.
      * If the key is absent, `{subkey_indent}{key}: {value}` is appended
        directly under the `context:` block (or at end-of-text when no
        `context:` block exists).

    This is a targeted text splice — never a YAML round-trip — so comments,
    key order, and flow styles everywhere else in `text` survive untouched.
    Each value in `values` is rendered VERBATIM (an already-formatted YAML
    literal), not Python-to-YAML converted.

    This function ALWAYS replaces an existing key — it is the opposite policy
    from an additive, skip-if-present merge. A caller that must never
    overwrite an existing sub-key (e.g. a --migrate that must not clobber a
    user's already-calibrated values) does not use this function for that
    policy; it locates the block via find_context_block() and keeps its own
    skip-if-present loop local.
    """
    lines = text.split("\n")
    block = find_context_block(lines)
    subkey_indent = block[2] if block is not None else "  "

    appended: list[str] = []
    for key, value in values.items():
        pattern = re.compile(
            rf"^(?P<indent>\s*){re.escape(key)}:(?P<rest>[^\n]*)$", re.MULTILINE
        )
        m = pattern.search(text)
        if m:
            # Preserve a trailing inline comment on the line (the value is
            # everything up to an unquoted `#`). Splice via slicing rather than
            # re.sub so the replacement is never re-interpreted for backrefs.
            value_part, comment = _split_inline_comment(m.group("rest"))
            # A value that carries its own inline comment supersedes the line's
            # existing comment, so a status comment never accumulates run over run.
            if _split_inline_comment(str(value))[1]:
                comment = ""
            replacement = f"{m.group('indent')}{key}: {value}{comment}"
            end = m.end()
            # An empty value on the key line (once its inline comment is set
            # aside) means the real value may live in an indented block below —
            # consume that block along with the parent line.
            if not value_part.strip():
                end = _block_value_end(text, m.end(), len(m.group("indent")))
            text = text[: m.start()] + replacement + text[end:]
        else:
            appended.append(f"{subkey_indent}{key}: {value}")

    if appended:
        lines = text.split("\n")
        # Recompute the insertion point on the (possibly) mutated text.
        block2 = find_context_block(lines)
        insert_at = block2[1] if block2 is not None else len(lines)
        lines = lines[:insert_at] + appended + lines[insert_at:]
        text = "\n".join(lines)

    return text


# A key is a bare word (letters, digits, underscore, hyphen, dot) or a quoted string.
_YAML_KEY = r"""(?:[a-zA-Z_][\w.-]*|"[^"]*"|'[^']*')"""
_SECTION_RE = re.compile(rf"^({_YAML_KEY}):\s*$")
_TOP_SCALAR_RE = re.compile(rf"^({_YAML_KEY}):\s+(.+)$")
_NESTED_RE = re.compile(rf"^\s+({_YAML_KEY}):\s+(.+)$")
_RESET_RE = re.compile(rf"^({_YAML_KEY}):\s*(.*)$")
# A block scalar header: `>` (folded) or `|` (literal), with an optional `-` or `+` chomp indicator.
_BLOCK_SCALAR_RE = re.compile(r"^([>|])([+-]?)\s*(?:#.*)?$")


def _unquote_key(key: str) -> str:
    """Return `key` without the quotes around it, when it has a matching pair."""
    if len(key) >= 2 and key[0] == key[-1] and key[0] in "\"'":
        return key[1:-1]
    return key


def _read_block_scalar(lines: list, start: int, parent_indent: int, style: str, chomp: str):
    """Read a block scalar whose header sat on line `start - 1` and return (text, next line index).

    The body is every following line that is blank or indented deeper than the header's key.
    `>` folds a run of non-blank lines into one line joined by spaces, and each blank line
    between runs becomes a newline. `|` keeps its lines. Chomping follows YAML: the default
    keeps one final newline, `-` keeps none and `+` keeps every trailing blank line. A folded
    scalar gives no special treatment to a more-indented line, and an explicit indentation
    indicator (`|2`) is not read.
    """
    end = start
    while end < len(lines):
        raw = lines[end]
        if raw.strip() and len(raw) - len(raw.lstrip()) <= parent_indent:
            break
        end += 1
    body = lines[start:end]
    first = next((raw for raw in body if raw.strip()), None)
    block_indent = len(first) - len(first.lstrip()) if first is not None else 0
    content = [raw[block_indent:].rstrip() if raw.strip() else "" for raw in body]
    trailing = 0
    while content and content[-1] == "":
        content.pop()
        trailing += 1
    if style == "|":
        text = "\n".join(content)
    else:
        text, blanks = "", 0
        for piece in content:
            if piece == "":
                blanks += 1
            elif not text and not blanks:
                text = piece
            elif blanks:
                text += "\n" * blanks + piece
                blanks = 0
            else:
                text += " " + piece
    if content:
        text += "" if chomp == "-" else "\n" + ("\n" * trailing if chomp == "+" else "")
    elif chomp == "+":
        text = "\n" * trailing
    return text, end


def _scalar_value(raw: str, lines: list, next_index: int, key_indent: int):
    """Return (value, next line index) for the text after a `key:` on a line.

    A block scalar header reads the lines under it. Anything else is a plain or quoted scalar.
    """
    value = raw.strip()
    block = _BLOCK_SCALAR_RE.match(value)
    if block:
        return _read_block_scalar(lines, next_index, key_indent, block.group(1), block.group(2))
    return _coerce(value.strip("'\"")), next_index


def _read_child_mapping(lines: list, start: int, key_indent: int):
    """Read the `key: value` lines indented under a key-only line, or return None.

    Returns (dict, next line index) when every line under the key is a `key: value` line at
    one indent, one level deep. Any other shape (a list, a deeper level, a stray line) returns
    None, and the caller leaves the key to the older single-level reading.
    """
    children: dict = {}
    child_indent = None
    index = start
    while index < len(lines):
        raw = lines[index]
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            index += 1
            continue
        indent = len(raw) - len(raw.lstrip())
        if indent <= key_indent:
            break
        match = _NESTED_RE.match(raw)
        if match is None or (child_indent is not None and indent != child_indent):
            return None
        child_indent = indent
        children[_unquote_key(match.group(1))], index = _scalar_value(match.group(2), lines, index + 1, indent)
    return (children, index) if children else None


def _parse_yaml_simple(text: str) -> dict:
    """Minimal YAML parser for the config.yaml format when PyYAML is not installed.

    It reads top-level scalars, sections with `key: value` entries one level down, and
    lists. A key may be a bare word with hyphens or dots, or quoted. A value may be a block
    scalar (`>` or `|`). A section entry may itself be a mapping of `key: value` lines one
    level deeper. It does not read flow collections, anchors, multi-line plain or quoted
    scalars, or a mapping nested more than one level below a section entry. Those shapes keep
    the older, lossy reading.
    """
    result: dict = {}
    current_section = None
    lines = text.replace("\r\n", "\n").split("\n")
    index = 0

    while index < len(lines):
        line = lines[index]
        index += 1
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())

        # An indented key with no value, whose lines below are `key: value` pairs, is a
        # mapping inside the current section. Checked before the section-header test below,
        # which reads `stripped` and would turn this key into a new top-level section.
        if indent > 0 and current_section is not None and isinstance(result[current_section], dict):
            sub_match = _SECTION_RE.match(stripped)
            sub = _read_child_mapping(lines, index, indent) if sub_match else None
            if sub is not None:
                result[current_section][_unquote_key(sub_match.group(1))], index = sub
                continue

        # Top-level key with nested content (ends with ':' and no value)
        section_match = _SECTION_RE.match(stripped)
        if section_match:
            current_section = _unquote_key(section_match.group(1))
            result[current_section] = {}
            continue

        # Top-level key with scalar value
        top_match = _TOP_SCALAR_RE.match(stripped)
        if top_match and current_section is None:
            result[_unquote_key(top_match.group(1))], index = _scalar_value(top_match.group(2), lines, index, 0)
            continue

        # Nested key-value under a section. Match against the ORIGINAL line —
        # `stripped` has no leading whitespace, so matching it would silently
        # flatten nested keys to the top level (dropping the whole section).
        nested_match = _NESTED_RE.match(line)
        if nested_match and current_section is not None:
            key = _unquote_key(nested_match.group(1))
            result[current_section][key], index = _scalar_value(nested_match.group(2), lines, index, indent)
            continue

        # List item under a section (also matched against the original line)
        list_match = re.match(r"^\s+-\s+(.+)$", line)
        if list_match and current_section is not None:
            val = list_match.group(1).strip().strip("'\"")
            if not isinstance(result[current_section], list):
                result[current_section] = []
            result[current_section].append(_coerce(val))
            continue

        # Top-level key starting a new context resets section
        reset_match = _RESET_RE.match(stripped)
        if reset_match or re.match(r"^[a-zA-Z_]", stripped):
            current_section = None
            if reset_match:
                key = _unquote_key(reset_match.group(1))
                if reset_match.group(2).strip().strip("'\""):
                    result[key], index = _scalar_value(reset_match.group(2), lines, index, indent)
                else:
                    current_section = key
                    result[key] = {}

    return result


def _coerce(val: str):
    """Coerce string values to int, float, or bool where obvious."""
    if val.lower() in ("true", "yes"):
        return True
    if val.lower() in ("false", "no"):
        return False
    try:
        return int(val)
    except ValueError:
        pass
    try:
        return float(val)
    except ValueError:
        pass
    return val


# The generated index file name for each index family. `load_config` carries the
# same literals as its own `.get(...)` defaults.
INDEX_NAME_DEFAULTS = {
    "plans": "00-Index-Plans.md",
    "backlog": "00-Index-Backlog.md",
    "lessons": "00-Index-LessonsLearned.md",
}


def _nonempty_str(value) -> str | None:
    """Return `value` when it is a non-empty string, else None."""
    return value if isinstance(value, str) and value else None


def _project_block(config) -> dict:
    """Return the `project:` mapping of a parsed config, or {} when the config
    or the block is absent, null, or not a mapping."""
    project = config.get("project") if isinstance(config, dict) else None
    return project if isinstance(project, dict) else {}


def read_config_mapping(config_path: Path) -> dict:
    """Parse a config.yaml into a dict without ever raising or exiting.

    Returns {} when PyYAML is unavailable, the file does not exist (a fresh
    init seeds files before it writes config.yaml), the file cannot be read,
    the YAML is invalid, or the document is not a mapping. Unlike
    `load_config`, this never calls sys.exit(), so it is safe to call before
    config.yaml exists.
    """
    if not HAS_YAML:
        return {}
    try:
        parsed = yaml.safe_load(Path(config_path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def resolve_index_name(config, family: str) -> str:
    """Return the index file name for `family` ("plans", "backlog" or
    "lessons") from an already-parsed config dict.

    Reads `project.index_files.{family}`. A null or scalar `project:` or
    `index_files:` block, a missing key, a null, empty or non-string value,
    and a `config` that is not a dict all return the generated default
    (INDEX_NAME_DEFAULTS). Pure: it reads no file and never raises on
    malformed config, so a caller can pass the result of `read_config_mapping`
    before config.yaml exists.
    """
    if family not in INDEX_NAME_DEFAULTS:
        raise ValueError(
            f"unknown index family {family!r}; expected one of {sorted(INDEX_NAME_DEFAULTS)}"
        )
    index_files = _project_block(config).get("index_files")
    if not isinstance(index_files, dict):
        return INDEX_NAME_DEFAULTS[family]
    return _nonempty_str(index_files.get(family)) or INDEX_NAME_DEFAULTS[family]


def resolve_index_dir(config, family: str, default_root: str, default_dir: str) -> str:
    """Return the directory holding the `family` index, relative to the
    project root, as "<planwise_root>/<family_dir>".

    `project.planwise_root` and `project.{family}_dir` from the parsed
    `config` dict win when they are non-empty strings. Otherwise
    `default_root` / `default_dir` apply (the caller's CLI values).
    """
    if family not in INDEX_NAME_DEFAULTS:
        raise ValueError(
            f"unknown index family {family!r}; expected one of {sorted(INDEX_NAME_DEFAULTS)}"
        )
    project = _project_block(config)
    root = _nonempty_str(project.get("planwise_root")) or default_root
    directory = _nonempty_str(project.get(f"{family}_dir")) or default_dir
    return f"{root}/{directory}"


def resolve_index_target(cfg, family: str) -> tuple[str, str]:
    """Return (directory, file name) for the `family` index of an init/upgrade
    run, where `cfg` is an InitConfig (any object carrying `project_root`,
    `planwise_root`, `plans_dir`, `backlog_dir` and `lessons_dir`).

    The directory is relative to `cfg.project_root`. config.yaml is located
    through `cfg.planwise_root`, since the config lives inside the planwise
    root and cannot name it. When config.yaml is absent, unparsable, or
    silent on a value, the `cfg` values and the generated default name apply,
    which keeps a fresh init (config.yaml not yet written) unchanged.
    """
    config = read_config_mapping(Path(cfg.project_root) / cfg.planwise_root / "config.yaml")
    name = resolve_index_name(config, family)  # validates `family` first
    directory = resolve_index_dir(config, family, cfg.planwise_root, getattr(cfg, f"{family}_dir"))
    return directory, name


def _get_config_path_from_args() -> Path | None:
    """Parse --config argument from sys.argv without consuming other args."""
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--config", type=Path, default=None)
    known, _ = parser.parse_known_args()
    return known.config


def load_config(script_path: Path | None = None, *, config_path: Path | None = None) -> dict:
    """Load config.yaml for the current project.

    Config search order:
    1. --config <path> command-line argument (explicit override)
    2. Search upward from the current working directory for config.yaml,
       stopping at the checkout root
    3. Search upward from script_path (or __file__) for config.yaml,
       stopping at the checkout root

    Args:
        script_path: Path to the calling script. Used as fallback search root.
                     If None, uses __file__.
        config_path: The config.yaml to load, for an in-process caller that
                     has no argv of its own. When given, sys.argv and both
                     upward searches are skipped, and a missing file raises
                     FileNotFoundError instead of exiting the process.

    Returns:
        Parsed config dict with resolved paths.
    """
    if script_path is None:
        script_path = Path(__file__)

    if config_path is not None:
        explicit_config = Path(config_path)
        if not explicit_config.resolve().exists():
            raise FileNotFoundError(f"config.yaml not found at {explicit_config.resolve()}")
    else:
        # 1. Explicit --config argument
        explicit_config = _get_config_path_from_args()
    if explicit_config is not None:
        config_path = explicit_config.resolve()
        if not config_path.exists():
            print(f"Error: config.yaml not found at {config_path}", file=sys.stderr)
            sys.exit(1)
    else:
        # 2. Search upward from cwd
        config_path = find_config_upward(Path.cwd())

        # 3. Fall back: search upward from script location
        if config_path is None:
            config_path = find_config_upward(script_path.resolve().parent)

        if config_path is None:
            print(
                "Error: config.yaml not found. Run '/planwise init' to create it, "
                "or pass --config <path> to specify it explicitly.",
                file=sys.stderr,
            )
            sys.exit(1)

        print(
            f"Warning: --config not provided, found config at {config_path}",
            file=sys.stderr,
        )

    raw = config_path.read_text(encoding="utf-8")

    if HAS_YAML:
        config = yaml.safe_load(raw) or {}
    else:
        config = _parse_yaml_simple(raw)

    # A document that is not a mapping (a list or a scalar) carries no keys.
    if not isinstance(config, dict):
        config = {}

    # Planwise root is the directory containing config.yaml
    planwise_root = config_path.parent

    config["_planwise_root"] = planwise_root
    # Project root is one level above planwise root
    config["_project_root"] = planwise_root.parent

    # Resolve paths relative to planwise root
    # A null or scalar `project:` block reads as an empty mapping, so every
    # directory below falls back to its default.
    project = _project_block(config)

    # Validate project.name when config was found via upward search
    if explicit_config is None:
        project_name = _nonempty_str(project.get("name")) or ""
        if not project_name or "{" in project_name:
            print(
                f"Warning: config at {config_path} has placeholder or missing "
                f"project.name '{project_name}' — may not be the intended config",
                file=sys.stderr,
            )

    # A directory key that is null, empty or not a string falls back to its
    # default, the way `resolve_index_dir` reads the same keys.
    backlog_rel = _nonempty_str(project.get("backlog_dir")) or PROJECT_DIR_DEFAULTS["backlog_dir"]
    config["_backlog_dir"] = planwise_root / backlog_rel
    config["_archive_dir"] = planwise_root / (_nonempty_str(project.get("archive_dir")) or f"{backlog_rel}/Archive")
    config["_index_path"] = config["_backlog_dir"] / resolve_index_name(config, "backlog")

    # Resolve plugin root (fall back if config value is missing or stale)
    plugin_root_val = config.get("plugin_root")
    fallback = Path(__file__).resolve().parent.parent
    if plugin_root_val and Path(plugin_root_val).exists():
        config["_plugin_root"] = Path(plugin_root_val)
    else:
        config["_plugin_root"] = fallback

    # Resolve plans path
    plans_rel = _nonempty_str(project.get("plans_dir")) or PROJECT_DIR_DEFAULTS["plans_dir"]
    config["_plans_dir"] = planwise_root / plans_rel
    config["_plan_build_dir"] = config["_plans_dir"] / PLAN_BUILD_DIRNAME
    config["_plans_index"] = config["_plans_dir"] / resolve_index_name(config, "plans")

    # The simple parser turns an empty top-level key into {}, so anything that
    # is not a non-empty list of strings counts as absent.
    plan_statuses = config.get("plan_statuses")
    if isinstance(plan_statuses, list) and plan_statuses and all(isinstance(s, str) for s in plan_statuses):
        config["plan_statuses"] = list(plan_statuses)
    else:
        if isinstance(plan_statuses, list):
            for entry in plan_statuses:
                if not isinstance(entry, str):
                    print(
                        f"Warning: plan_statuses entry {entry!r} is not a string, "
                        "so the default plan statuses apply. Quote the value in config.yaml.",
                        file=sys.stderr,
                    )
                    break
        config["plan_statuses"] = list(DEFAULT_PLAN_STATUSES)

    # Same rule for the lesson check kinds: only a non-empty list of strings is kept.
    lesson_check_kinds = config.get("lesson_check_kinds")
    if (
        isinstance(lesson_check_kinds, list)
        and lesson_check_kinds
        and all(isinstance(k, str) for k in lesson_check_kinds)
    ):
        config["lesson_check_kinds"] = list(lesson_check_kinds)
    else:
        if isinstance(lesson_check_kinds, list):
            for entry in lesson_check_kinds:
                if not isinstance(entry, str):
                    print(
                        f"Warning: lesson_check_kinds entry {entry!r} is not a string, "
                        "so the default lesson check kinds apply. Quote the value in config.yaml.",
                        file=sys.stderr,
                    )
                    break
        config["lesson_check_kinds"] = list(DEFAULT_LESSON_CHECK_KINDS)

    # Resolve lessons paths (optional)
    lessons_dir = _nonempty_str(project.get("lessons_dir"))
    if lessons_dir:
        config["_lessons_dir"] = planwise_root / lessons_dir
        config["_lessons_index"] = config["_lessons_dir"] / resolve_index_name(config, "lessons")
    else:
        config["_lessons_dir"] = None
        config["_lessons_index"] = None

    # Resolve feedback path. `_feedback_rel` holds the relative value for readers
    # that build a path from it.
    feedback_rel = _nonempty_str(project.get("feedback_dir")) or PROJECT_DIR_DEFAULTS["feedback_dir"]
    config["_feedback_dir"] = resolve_feedback_dir(planwise_root, feedback_rel)
    config["_feedback_rel"] = feedback_rel

    return config


def resolve_feedback_dir(planwise_root, feedback_rel) -> Path:
    """The drafts folder for a planwise root and a `project.feedback_dir` value.

    A project in a linked worktree keeps its drafts in the main checkout, so
    removing the worktree does not delete them. Creates nothing.
    """
    base = main_checkout_root(planwise_root) or Path(planwise_root)
    return base / feedback_rel


def get_scoring_weights(config: dict) -> dict:
    """Extract scoring weights from config, with defaults."""
    scoring = config.get("scoring", {})
    return {
        "priority_high": scoring.get("priority_high", 30),
        "priority_medium": scoring.get("priority_medium", 20),
        "priority_low": scoring.get("priority_low", 10),
        "bug_fix_bonus": scoring.get("bug_fix_bonus", 15),
        "in_progress_bonus": scoring.get("in_progress_bonus", 10),
        "file_count_bonus": scoring.get("file_count_bonus", 5),
        "planning_penalty": scoring.get("planning_penalty", -5),
        "blocks_bonus": scoring.get("blocks_bonus", 20),
        "momentum_bonus": scoring.get("momentum_bonus", 5),
        "age_bonus_per_week": scoring.get("age_bonus_per_week", 1),
        "age_cap": scoring.get("age_cap", 12),
    }


def get_token_saver_config(config: dict) -> dict:
    """Extract the Token Saver budget surface from config, with defaults.

    Mirrors get_scoring_weights: reads the six `context.token_saver*` keys and
    falls back to documented backward-compatible defaults when a key is absent
    (a config that predates the Token Saver surface). The defaults are
    deliberately conservative — never assume the engine is ON and never assume
    a calibrated (non-zero) overhead:

      * token_saver                       -> False  (engine off until enabled)
      * token_saver_session_target        -> 150000 (keeps a Haiku 4.5 runner < its 200K window)
      * token_saver_runner_overhead       -> 0      (0 == not yet calibrated)
      * token_saver_orchestrator_overhead -> 0      (0 == not yet calibrated)
      * token_saver_context_breakdown     -> {}     (no measured breakdown yet)
      * token_saver_overhead_measured_on  -> ""     (never calibrated)

    The no-PyYAML loader may parse the inline-flow breakdown mapping as an
    opaque string; that is harmless because the breakdown is diagnostic only.
    """
    context = config.get("context", {})
    if not isinstance(context, dict):
        context = {}

    breakdown = context.get("token_saver_context_breakdown", {})
    if not isinstance(breakdown, dict):
        breakdown = {}

    return {
        "token_saver": bool(context.get("token_saver", False)),
        "token_saver_session_target": context.get(
            "token_saver_session_target", 150000
        ),
        "token_saver_runner_overhead": context.get(
            "token_saver_runner_overhead", 0
        ),
        "token_saver_orchestrator_overhead": context.get(
            "token_saver_orchestrator_overhead", 0
        ),
        "token_saver_context_breakdown": breakdown,
        "token_saver_overhead_measured_on": context.get(
            "token_saver_overhead_measured_on", ""
        ),
    }


def _as_bool_flag(value, default: bool) -> bool:
    """Coerce a config flag to bool without Python-truthiness surprises.

    YAML users commonly quote booleans (`github_issue: "false"`), which
    `bool(...)` would coerce to True. Recognized string spellings map to
    their boolean meaning; None, unrecognized strings, and other types fall
    back to the documented default.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "yes", "on", "1"):
            return True
        if lowered in ("false", "no", "off", "0"):
            return False
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    return default


def _as_str_flag(value, default: str) -> str:
    """Coerce a config string flag, stripping surrounding whitespace.

    Mirrors `_as_bool_flag`'s convention for the string-valued keys: non-str
    or blank (including all-whitespace) falls back to the documented
    default; otherwise the value is returned STRIPPED, never verbatim. A
    YAML folded/literal scalar or a hand-edited config commonly carries
    invisible leading/trailing whitespace, so returning the raw value would
    silently pass a malformed-looking string on to a consumer that compares
    it against an exact enum or interpolates it into a shell command.
    """
    if not isinstance(value, str) or not value.strip():
        return default
    return value.strip()


def get_upgrade_config(config: dict) -> dict:
    """Extract the `upgrade:` block from config, with conservative defaults.

    Mirrors get_token_saver_config: reads the three `upgrade.*` keys and falls
    back to documented backward-compatible defaults when the block (or a key)
    is absent, explicitly null, or malformed — a config that predates the
    upgrade surface. Defaults are the safe status quo:

      * customization_handoff        -> "report"
      * github_issue                 -> False    (opt-in, interactive only)
      * descope_preserve_paths_edits -> True     (keep today's behavior:
                                                   preserve a paths-only-edited
                                                   de-scoped rule; False opts in
                                                   to removing it)

    `customization_handoff` disposition semantics (consumed by the `--upgrade`
    writer's customization-bearing branch):

      * "report"          — conservative: preserve the installed file in place
                            + write a `.new` sidecar; NO automated transfer,
                            NO adoption. This stays the ABSENT-KEY fallback so
                            configs that predate the key keep the safe
                            pre-existing behavior.
      * "report+relocate" — automated transfer-then-adopt: the customization
                            is verified-written to a dormant preservation file
                            under `{planwise_root}/upgrade-transfers/` first,
                            then shipped is adopted in place. The shipped
                            config.yaml.template pins this value EXPLICITLY —
                            new installs get the automated flow while the
                            absent-key fallback above stays conservative.
      * "report+issue"    — same conservative disposition as "report" for the
                            writer; the extra "+issue" meaning (routing an
                            upstream-tagged customization to a GitHub issue)
                            is interactive/handler-side only and additionally
                            requires `github_issue: true`.
    """
    upgrade = config.get("upgrade", {})
    if not isinstance(upgrade, dict):
        upgrade = {}
    handoff = _as_str_flag(upgrade.get("customization_handoff", "report"), "report")
    return {
        "customization_handoff": handoff,
        "github_issue": _as_bool_flag(upgrade.get("github_issue"), False),
        "descope_preserve_paths_edits": _as_bool_flag(
            upgrade.get("descope_preserve_paths_edits"), True
        ),
    }


_REPO_SHAPE_RE = re.compile(r"[\w.-]+/[\w.-]+")


def get_feedback_config(config: dict) -> dict:
    """Extract the `feedback:` block from config, with conservative defaults.

    Mirrors get_upgrade_config: reads the four `feedback.*` keys and falls
    back to documented backward-compatible defaults when the block (or a key)
    is absent, explicitly null, or malformed — a config that predates the
    feedback surface. Defaults are the safe status quo:

      * enabled             -> False                  (an absent key reads as off; the template writes true)
      * repo                -> "gabgoss/planwise"      (upstream target)
      * include_environment -> True                    (auto-filled Environment block)

      * drafts              -> "notify"                (notify | quiet | off)

    `drafts` is lowercased and stripped when it is a string. A YAML boolean is
    honored: an unquoted `off` (parsed as False) means "off", and an unquoted
    `on` (parsed as True) means "notify". Any other value outside
    the three allowed members, including a non-string or an absent key, becomes
    "notify".

    `repo` additionally must match an `owner/name` shape (see `_REPO_SHAPE_RE`):
    the value is interpolated directly into a `gh` invocation by the feedback
    engine, and a value carrying flags, shell metacharacters, or missing the
    owner/name slash would alter that invocation rather than name a
    repository. A value that fails the shape check falls back to the same
    documented default as an absent or blank value; the feedback handler's
    own docs note this fallback at the point of use, since the engine's
    failure posture is to degrade silently otherwise.
    """
    feedback = config.get("feedback", {})
    if not isinstance(feedback, dict):
        feedback = {}
    repo = _as_str_flag(feedback.get("repo", "gabgoss/planwise"), "gabgoss/planwise")
    if not _REPO_SHAPE_RE.fullmatch(repo):
        repo = "gabgoss/planwise"
    raw_drafts = feedback.get("drafts")
    if isinstance(raw_drafts, bool):
        # An unquoted YAML `off` / `on` parses as a boolean, not a string.
        drafts = "notify" if raw_drafts else "off"
    else:
        drafts = _as_str_flag(raw_drafts, "notify").lower()
    if drafts not in ("notify", "quiet", "off"):
        drafts = "notify"
    return {
        "enabled": _as_bool_flag(feedback.get("enabled"), False),
        "repo": repo,
        "include_environment": _as_bool_flag(feedback.get("include_environment"), True),
        "drafts": drafts,
    }


def get_effective_token_saver_config(config: dict, plan_override=None) -> dict:
    """Overlay an optional per-plan on/off decision onto the project surface.

    The project config carries exactly ONE Token Saver calibration — there is a
    single `/context` measurement per project because the installed plugin+rules
    surface is identical for every plan. A plan may only flip the on/off boolean;
    the measured overheads (runner_overhead, orchestrator_overhead,
    session_target, breakdown, measured_on) ALWAYS come from the project config.

    Args:
        config: the loaded project config dict.
        plan_override: the parsed per-plan decision — True/False when a plan sets
                       one, None when the plan has no override (inherit project).

    Returns:
        The same shape as get_token_saver_config(config), with `token_saver`
        replaced by bool(plan_override) when plan_override is not None and every
        other key left exactly as the project config produced it.
    """
    base = get_token_saver_config(config)
    if plan_override is not None:
        base["token_saver"] = bool(plan_override)
    return base


_TOKEN_SAVER_ADVISORY_VALUES = ("measured", "off")
_RUN_LAYER_STOP_VALUES = frozenset({"off", "on"})
_PLAN_AUTHORING_VALUES = frozenset({"inline", "delegated", "workflow"})


def _as_int_default(value, default: int) -> int:
    """Coerce a config numeric field to int, falling back to `default`.

    Accepts int/float/numeric-string; None, a malformed string, a
    non-finite float (YAML `.inf`, `-.inf`, `.nan`), or any other type
    (dict, list, bool) falls back rather than raising. `bool` is
    excluded even though it is an `int` subclass -- a stray `true`/`false`
    here is a type mismatch, not a numeric value.
    """
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if math.isfinite(value) else default
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return default
    return default


def _as_int_subkey_dict(value, default: dict, keys: tuple) -> dict:
    """Coerce a mapping of int subkeys, one subkey at a time, with fallback.

    Malformed input (not a dict, a missing subkey, or a subkey that does not
    coerce to int) falls back to `default`'s value for THAT subkey only --
    a partially-calibrated capture must not blank out the whole mapping.
    """
    if not isinstance(value, dict):
        value = {}
    return {key: _as_int_default(value.get(key), default[key]) for key in keys}


def get_token_saver_extension_config(config: dict) -> dict:
    """Extract the Token Saver extension keys, with defaults.

    These eight `context:` keys (five `token_saver_*` keys plus
    `run_layer_stop`, `plan_authoring` and `plan_inline_max_sessions`)
    are additive to the six
    `get_token_saver_config` already reads. They live in their own accessor
    rather than being folded into that function, because that function's
    docstring and existing callers assume exactly the original six-key
    shape. Defaults are conservative / uncalibrated sentinels, except
    plan_authoring, whose default is the chosen mode, not the cheapest:

      * token_saver_injection_ceiling       -> 40000 (the doctor
        sweep's per-glob-family worst-case warning ceiling. MUST agree with
        `doctor_sweeps.py`'s `_INJECTION_CEILING_DEFAULT`. Two default sites
        are intentional: doctor_sweeps.py reads the key through a
        self-contained regex reader with no config_loader dependency, by
        design, because that sweep dispatches before this accessor exists
        to import. The two sites must AGREE on the value, not collapse to
        one.)
      * token_saver_session_start_range     -> {min: 0, median: 0, max: 0}
        (calibrate()-written; zeros are the uncalibrated sentinel)
      * token_saver_injected_rules_estimate -> 0
        (calibrate()-written; 0 is the uncalibrated sentinel)
      * token_saver_orchestrator_advisory   -> "measured"
        (enum "measured" | "off"; any other value falls back to
        "measured" rather than silently disabling the advisory)
      * token_saver_session_checkpoint      -> {window: 400000, turns: 194}
        (chosen operating defaults derived from the measured
        accumulation bands, NOT a "top-decile onset" threshold; read by the
        run-handler's session-length checkpoint lever)
      * run_layer_stop                      -> "off"
        (enum "off" | "on"; a YAML boolean maps True -> "on", False -> "off"
        because PyYAML reads a bare `on`/`off` scalar as a bool; any other
        value falls back to "off". off = the shipped loop; on = the run
        handler stops at each dependency layer's Recovery reconcile instead
        of continuing to the next layer)
      * plan_authoring                      -> "workflow"
        (enum "inline" | "delegated" | "workflow"; no boolean mapping,
        because none of the three words is a YAML boolean; any other value
        -- another string, a bool, an int, None -- falls back to
        "workflow". workflow = the plan handler launches the plan-bodies
        workflow with no opt-in question; delegated = the plan handler
        dispatches planwise:plan-author once per session to write the
        bodies; inline = the plan handler writes every task body itself)
      * plan_inline_max_sessions            -> 1
        (a non-negative int: a plan spec with at most this many sessions
        authors its bodies inline, whatever plan_authoring says; 0 turns
        the size gate off. Read through _as_int_default, so a float or a
        numeric string is coerced; a negative value, a bool or a
        non-numeric value falls back to 1)
    """
    context = config.get("context", {})
    if not isinstance(context, dict):
        context = {}

    advisory = context.get("token_saver_orchestrator_advisory", "measured")
    if isinstance(advisory, str) and advisory.strip().lower() in _TOKEN_SAVER_ADVISORY_VALUES:
        advisory = advisory.strip().lower()
    else:
        advisory = "measured"

    run_layer_stop = context.get("run_layer_stop", "off")
    if isinstance(run_layer_stop, bool):
        # YAML 1.1 (PyYAML) parses a bare `on` / `off` scalar as a boolean,
        # so an unquoted `run_layer_stop: on` reaches us as True. Map the
        # boolean back onto the enum rather than treating it as malformed.
        run_layer_stop = "on" if run_layer_stop else "off"
    elif isinstance(run_layer_stop, str) and run_layer_stop.strip().lower() in _RUN_LAYER_STOP_VALUES:
        run_layer_stop = run_layer_stop.strip().lower()
    else:
        run_layer_stop = "off"

    plan_authoring = context.get("plan_authoring", "workflow")
    if isinstance(plan_authoring, str) and plan_authoring.strip().lower() in _PLAN_AUTHORING_VALUES:
        plan_authoring = plan_authoring.strip().lower()
    else:
        plan_authoring = "workflow"

    # Check the raw sign first: truncation would turn -0.5 into 0, the "gate off" value.
    raw_inline_max = context.get("plan_inline_max_sessions")
    plan_inline_max_sessions = _as_int_default(raw_inline_max, 1)
    raw_is_negative = isinstance(raw_inline_max, (int, float)) and not isinstance(raw_inline_max, bool) and raw_inline_max < 0
    if raw_is_negative or plan_inline_max_sessions < 0:
        plan_inline_max_sessions = 1

    return {
        "token_saver_injection_ceiling": _as_int_default(
            context.get("token_saver_injection_ceiling"), 40000
        ),
        "token_saver_session_start_range": _as_int_subkey_dict(
            context.get("token_saver_session_start_range"),
            {"min": 0, "median": 0, "max": 0},
            ("min", "median", "max"),
        ),
        "token_saver_injected_rules_estimate": _as_int_default(
            context.get("token_saver_injected_rules_estimate"), 0
        ),
        "token_saver_orchestrator_advisory": advisory,
        "token_saver_session_checkpoint": _as_int_subkey_dict(
            context.get("token_saver_session_checkpoint"),
            {"window": 400000, "turns": 194},
            ("window", "turns"),
        ),
        "run_layer_stop": run_layer_stop,
        "plan_authoring": plan_authoring,
        "plan_inline_max_sessions": plan_inline_max_sessions,
    }


LAUNCH_EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")
LAUNCH_DEFAULTS = {"launch_model": "opus", "launch_effort": "high"}
# A model name the launch line can carry as one shell word: an alias or a model id.
LAUNCH_MODEL_RE = re.compile(r"^[A-Za-z0-9._\-\[\]]+$")


def get_launch_config(config: dict) -> dict:
    """The model and effort level of the auto-run launch line, with defaults.

    `context.launch_model` matches LAUNCH_MODEL_RE, default "opus".
    `context.launch_effort` is one of LAUNCH_EFFORT_LEVELS, default "high".
    An absent or unusable value falls back to its default; /planwise doctor
    reports an unusable one.
    """
    context = config.get("context") if isinstance(config, dict) else None
    if not isinstance(context, dict):
        context = {}
    model = context.get("launch_model")
    model = model.strip() if isinstance(model, str) else ""
    if not LAUNCH_MODEL_RE.match(model):
        model = LAUNCH_DEFAULTS["launch_model"]
    effort = context.get("launch_effort")
    effort = effort.strip().lower() if isinstance(effort, str) else ""
    if effort not in LAUNCH_EFFORT_LEVELS:
        effort = LAUNCH_DEFAULTS["launch_effort"]
    return {"launch_model": model, "launch_effort": effort}


def get_plan_chain_config(config: dict) -> dict:
    """The settings of the unattended plan chain, with defaults.

    * plan_auto_run -> `context.plan_auto_run`, default False. True turns the
      chain on.
    * skip_review   -> `context.skip_review`, default False. True skips the
      review step of the chain.
    * gate_limit    -> the `window` of `context.token_saver_session_checkpoint`,
      default 400000. It is read through get_token_saver_extension_config, so
      the chain and the run handler share one limit and one coercion.

    Only a YAML boolean counts for the two flags. A quoted word, a number or
    None reads as False, and /planwise doctor reports the key.
    """
    context = config.get("context") if isinstance(config, dict) else None
    if not isinstance(context, dict):
        context = {}
    flags = {}
    for key in ("plan_auto_run", "skip_review"):
        value = context.get(key)
        flags[key] = value if isinstance(value, bool) else False
    checkpoint = get_token_saver_extension_config(config if isinstance(config, dict) else {})[
        "token_saver_session_checkpoint"
    ]
    return {**flags, "gate_limit": checkpoint["window"]}


def get_auto_run_land(config: dict) -> str:
    """Whether a finished auto run lands its branch by itself: "on" or "off".

    `context.auto_run_land` is read like `run_layer_stop`: a YAML boolean maps to
    its enum word, and a string is matched without case or padding. An absent key
    reads "on". Any other value reads "off", so a typo never pushes.
    """
    context = config.get("context") if isinstance(config, dict) else None
    if not isinstance(context, dict) or "auto_run_land" not in context:
        return "on"
    value = context["auto_run_land"]
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, str) and value.strip().lower() in ("on", "off"):
        return value.strip().lower()
    return "off"


AUTO_RUN_QUESTIONS_VALUES = ("stop", "leave-open", "assume")


def get_auto_run_questions(config: dict) -> str:
    """What an unattended auto run does with a filed item whose questions nobody answered.

    `context.auto_run_questions` is one of AUTO_RUN_QUESTIONS_VALUES. A string is
    matched without case or padding. An absent key, a value that is not a string
    and an unknown word all read "leave-open", the behaviour the run had before the
    key existed: the item stays open and the run goes on.
    """
    context = config.get("context") if isinstance(config, dict) else None
    if not isinstance(context, dict):
        return "leave-open"
    value = context.get("auto_run_questions")
    if isinstance(value, str) and value.strip().lower() in AUTO_RUN_QUESTIONS_VALUES:
        return value.strip().lower()
    return "leave-open"


PLAN_NAME_CAP_DEFAULTS = {"folder_max": 40, "file_max": 80, "path_max": 160}


def get_plan_names_config(config: dict) -> dict:
    """Extract the `plan_names:` block, the length caps of generated plan names.

    The plan writer cuts each free-text Name part so that the names it
    generates stay inside these caps, and it refuses a plan whose generated
    path is still over the path cap. Defaults apply when the block, a key, or
    a value is absent, null, not a number, or below 1:

      * folder_max -> 40   (a sprint or session folder name, such as
                            `Session-NN-<Name>`, in characters)
      * file_max   -> 80   (a task file name, in characters)
      * path_max   -> 160  (the repo-relative path of any generated file, in
                            characters)
    """
    block = config.get("plan_names", {})
    if not isinstance(block, dict):
        block = {}
    caps = {}
    for key, default in PLAN_NAME_CAP_DEFAULTS.items():
        value = _as_int_default(block.get(key), default)
        caps[key] = value if value >= 1 else default
    return caps
