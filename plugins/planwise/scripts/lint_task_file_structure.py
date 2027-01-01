#!/usr/bin/env python3
"""Check the section structure of task files against the verification rules.

A task file that produces code, tests, a schema, a migration or a notebook must
say how its output is verified. The plan reviewer checks this by reading the
file. This script makes the structural part of those reviewer checks
mechanical. It reads the files that a task writes and its
``## Verification Commands`` section, and reports what is missing.

The files that a task writes are the typed ``outputs`` of its fields copy, except
those it deletes. A task without a copy names them on its ``**Output:**`` line,
or in the list right below an empty one. The prose of ``## Expected Output``
never counts, because it may mention a file that the task only reads.

``lint_text(text, name)`` and ``lint_paths(paths)`` give a ``Finding`` for each
hit of every rule. ``run(plan_dir)`` gives the hits of ``verify-callout`` and
``per-type-commands`` over a whole plan, as findings of ``plan_checks.py``. The
check ``verify-callout`` of that script calls it.

What the script cannot see: the kind of an output folder without typed endings,
the kind of a file whose name has no ending, and an output that only
``## Expected Output`` names. ``run`` sees a task file only in the folder of a
session.

Rules, each named after the reviewer check it mechanises (the checks live in
``references/gate-exit-verdict-and-smoke-reports.md``):

``verification-section`` (Reviewer Checks 013 and 014)
    A task whose output names code, test, schema, migration or notebook files
    has a ``## Verification Commands`` heading. The section holds at least one
    ``{...-cmd}`` placeholder row or at least one concrete command line in a
    fenced block under a ``**Before`` or ``**After`` label. A template slot such as ``{cmd_after_1}`` left in the section
    is a slot nobody filled, never a command. A ``{run:...}`` stock row of the
    Per-File-Type table is neither.

``per-type-commands`` (Reviewer Checks 034, 035 and 036)
    Notebook output carries an execution command. Code output carries a lint
    command, and a format command too when the section carries an author
    placeholder. Database-write output carries a connectivity check in the
    Before block, never only in the After block. A command that starts with the
    ``build_commands.lint`` value is a lint command. The value comes from the
    ``--config`` file, or without that flag from the project config above the
    first path. ``build_commands.default`` never counts.

``verify-callout`` (Reviewer Check 015)
    A task whose output is runnable (code, a notebook or a migration) carries a
    ``> [!verify]`` callout that holds both a ``**Before`` and an ``**After``
    line.

``used-helper`` (Reviewer Check 030, ``references/verify-before-cite.md`` §9.B.7)
    A task whose Required Context or Execution Steps pair a copy, reuse or port
    verb with a ``.py`` path has a ``## USED-Helper Enumeration`` heading (or
    the template's ``###`` form). Severity WARNING.

``field-mapping`` (Reviewer Check 033, ``references/verify-before-cite.md`` §9.B.8)
    A task whose Execution Steps match ``MERGE|UPSERT|ON CONFLICT`` has a
    line-anchored ``### Field Mapping`` heading. Severity WARNING.

``schema-pin`` (``references/verify-before-cite.md`` §9.B.5)
    A task whose Execution Steps carry SQL-emitting verbs has a Schema Pin
    section and a ``Pre-SQL Schema Verification`` block in Notes for Agent.
    Severity WARNING. The message tells "neither present" (the reference's
    flag condition) from "one of the two is absent".

The three content rules report at WARNING because they match prose, and a run
over two live plan trees showed false positives for each. Reviewer Checks 030
and 033 are BLOCKER in the reference; the lint does not gate on a heuristic.

The three content rules read the section text. They run only for a task file
whose output the module classifies as code, a notebook, a schema or a
migration, and the verification exemption silences them too. ``field-mapping``
matches upper-case MERGE, UPSERT and ON CONFLICT in prose, and any case inside
a fence or inline code.
They are heuristics over prose: a hit is a finding to read, not a proof.

Four cross-repo fix-task rules (``references/verify-cross-repo-fix-discipline.md``
§7) fire only on a task that edits a file in another repository. That file is a
target: a path the ``**Output:**`` line names and a Required Context row names
too. It is cross-repo when it resolves outside the repository that holds the
task file, or inside a nested repository below it (§7.7). A Required Context
path the task only reads is no target, so the §7.6 exempt types (audit,
research, decision and triage tasks, which write an in-repo report) never fire.

``cross-repo-binding-source`` (§7.2, BLOCKER)
    A Priority 1 Required Context row names the target and carries
    ``BINDING SOURCE — full read required``. A target that a row names as a
    whole file needs no label, except in a session with a fields copy. When the task file has no
    repository root to resolve against, the rule cannot decide and reports a
    WARNING naming the path, never a BLOCKER.

``cross-repo-step1-read`` (§7.3, BLOCKER; Reviewer Check 066 (a))
    Execution Step 1 matches ``Read .* in full before any fix reasoning``. The
    same exception for a whole file holds.

``cross-repo-parser-gate`` (§7.3d, WARNING; Reviewer Check 066 (c))
    An ``**Output:**`` line that names a ``.yaml``, ``.yml``, ``.json`` or
    ``.toml`` file has a ``safe_load``, ``json.load`` or ``tomllib`` gate in
    Success Criteria. A structured file Expected Output only mentions is not a
    file the task writes.

``cross-repo-naked-line-ref`` (§7.3a, WARNING; Reviewer Check 066 (b))
    A step after Step 1 that names ``line N``, ``Step N.N`` or ``LN`` carries a
    content anchor on the same line: a quoted string, a section citation, or a
    code span that is neither a bare path nor a number. Judging the anchor is heuristic, so the
    rule reports and never gates on its own.

These four run on documentation tasks too, and the verification exemption does
not silence them.

Placeholder versus inline commands. The template's Per-File-Type table is one
way to satisfy the section rule, not the only way. A plan may omit the table
and write concrete commands inline. The script therefore never asks for the
table. It asks for a ``{...-cmd}`` placeholder OR a concrete command, and it
satisfies each per-type rule with the placeholder OR a recognised concrete
command (``ruff check`` for lint, ``ruff format`` for format, and so on). The
format row belongs to the table, so a section with concrete commands and no
placeholder owes a lint command but no separate formatter: a project that pins
one lint command carries its style rules in that linter's configuration. A
placeholder slot left unfilled is told apart from an omitted table by its
shape: ``{cmd_before_N}`` and ``{cmd_after_N}`` are slots, and a section whose
only fenced lines are slots, comments or ``<!-- NEEDS-COMMAND -->`` markers
holds no command.

Author command evidence. A per-type rule credits only what the author wrote.
That is a concrete line in a fence under a ``**Before`` or ``**After`` label,
a Per-File-Type cell the author filled, or an author placeholder:
``{lint-cmd}``, ``{format-cmd}``, ``{exec-cmd}``, ``{notebook-exec-cmd}`` or
``{per_type_lint_cmd}``. An unlabelled fence, such as a WRONG/CORRECT
exemplar, is never evidence. Nor is a stock row of ``{run:...}`` literals,
which the runner fills at run time, so a notebook task names its execution
command itself. A filled cell satisfies a rule only through the same command
patterns as a fenced line, so filler or a test command in the ``.py`` row is
no lint command. An unfilled ``{per_type_lint_cmd}`` satisfies the lint half
by the placeholder contract: the build refuses a task file that still carries
an unfilled FILL marker, so a built task never relies on it.

Exemption. The comment ``<!-- VERIFICATION: not-applicable (reason) -->`` with
a non-empty reason, outside a fenced block, exempts the file from every rule
except the four cross-repo rules.

Output is one line per finding, ``{file}:{line}: {severity}: {message}``.
Exit status: 0 when no finding, 1 on any finding, 2 on a usage error (a path
that does not exist, or no task file found under the given paths).

The section reader follows the literal fence rule of
``markdown_parser.extract_headings``: a line whose first non-space characters
are three backticks toggles a fence, and a blockquoted fence line never does
for heading purposes.
"""

import argparse
import posixpath
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__
import scaffold_render
from config_loader import find_config_upward, load_config
from cross_repo_rules import (
    _OUTPUT_FIELD_RE,
    _PATH_TOKEN_RE,
    RULE_CROSS_REPO_BINDING,  # noqa: F401 -- offered to the callers of this module
    RULE_CROSS_REPO_LINE_REF,  # noqa: F401 -- offered to the callers of this module
    RULE_CROSS_REPO_PARSER,  # noqa: F401 -- offered to the callers of this module
    RULE_CROSS_REPO_STEP_ONE,  # noqa: F401 -- offered to the callers of this module
    _cross_repo_findings,
    _resolve,  # noqa: F401 -- offered to the callers of this module
    fields_of,
)
from markdown_parser import extract_headings, split_row_cells_code_aware
from plan_copies import double_at
from plan_files import files_below

EXIT_CLEAN = 0
EXIT_FINDING = 1
EXIT_USAGE = 2

SEVERITY_BLOCKER = "BLOCKER"
SEVERITY_ERROR = "ERROR"
SEVERITY_WARNING = "WARNING"

RULE_SECTION = "verification-section"
RULE_PER_TYPE = "per-type-commands"
RULE_CALLOUT = "verify-callout"
RULE_USED_HELPER = "used-helper"
RULE_FIELD_MAPPING = "field-mapping"
RULE_SCHEMA_PIN = "schema-pin"

# {Abbrev}-S{XX}-{YY}-{##}-{Agent}-{TaskName}.md, per templates/task-file.md.
_TASK_FILE_NAME_RE = re.compile(
    r"^[A-Za-z0-9]+-S\d{2}-\d{2}-\d{2}-(?:Haiku|Sonnet|Opus)-[^/\\]+\.md$"
)
_TASK_ID_RE = re.compile(r"^\*\*Task ID:\*\*", re.MULTILINE)
_TASK_NUMBER_RE = re.compile(r"^\*\*Task ID:\*\*[ \t]*`?[^\s`]*-(\d+)\b", re.MULTILINE)
_EXEMPTION_RE = re.compile(
    r"<!--\s*VERIFICATION:\s*not-applicable\s*\(\s*([^)]*?)\s*\)\s*-->", re.IGNORECASE
)
_BLOCKQUOTE_RE = re.compile(r"^\s*>[ \t]?")
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_FENCE_RE = re.compile(r"^\s*```")

# Author placeholders of a Per-File-Type table. The hyphen names are the
# spelling of a hand-written table, and {per_type_lint_cmd} is the render's
# author marker for the lint command. A {run:...} name is a run-time literal
# the runner fills, never an author placeholder.
_CMD_PLACEHOLDER_RE = re.compile(r"\{[a-z][a-z-]*-cmd\}|\{per_type_lint_cmd\}")
_LINT_PLACEHOLDER_RE = re.compile(r"\{lint-cmd\}|\{per_type_lint_cmd\}")
_EXEC_PLACEHOLDER_RE = re.compile(r"\{(?:notebook-)?exec-cmd\}")
_FORMAT_PLACEHOLDER = "{format-cmd}"
# A Before/After slot of the template that nobody filled in.
_UNFILLED_SLOT_RE = re.compile(r"\{cmd_(?:before|after)_[A-Za-z0-9]+\}")
_NEEDS_COMMAND_RE = re.compile(r"<!--\s*NEEDS-COMMAND\s*-->")
_ONLY_PLACEHOLDER_RE = re.compile(r"^(?:\{[^{}]*\}\s*)+(?:#.*)?$")

_CODE_EXTENSIONS = frozenset(
    {
        "py", "js", "mjs", "cjs", "ts", "tsx", "jsx", "go", "rs", "java", "kt",
        "cs", "rb", "php", "sh", "bash", "ps1", "psm1", "c", "h", "cpp", "hpp",
        "cc", "swift", "scala", "lua", "pl", "r",
    }
)
_NOTEBOOK_EXTENSIONS = frozenset({"ipynb"})
_SCHEMA_EXTENSIONS = frozenset({"sql", "ddl", "prisma", "graphql", "gql", "avsc", "proto"})
_MIGRATION_WORD_RE = re.compile(r"\bmigrations?/", re.IGNORECASE)

# Concrete commands that satisfy a per-type rule in place of its placeholder.
# They are matched against author command evidence only, never the section text.
_LINT_COMMAND_RE = re.compile(
    r"\b(?:ruff\s+check|flake8|pylint|eslint|mypy|pyright|"
    r"golangci-lint|cargo\s+clippy|shellcheck|rubocop|tsc|Invoke-ScriptAnalyzer)\b",
    re.IGNORECASE,
)
# The Per-File-Type subsection heading, a run-time literal its rows may carry,
# and the dashes row under a table header.
_PER_TYPE_HEADING_RE = re.compile(r"^#{3,6}\s+Per-File-Type Commands\b", re.IGNORECASE)
_RUN_LITERAL_RE = re.compile(r"\{run:[^{}]*\}")
_TABLE_RULE_CELL_RE = re.compile(r"^:?-+:?$")
_FORMAT_COMMAND_RE = re.compile(
    r"\b(?:ruff\s+format|black|isort|prettier|gofmt|cargo\s+fmt|"
    r"dotnet\s+format|clang-format|rustfmt)\b",
    re.IGNORECASE,
)
_EXEC_COMMAND_RE = re.compile(
    r"\b(?:nbconvert[^\n]*--execute|papermill|nbclient|nbmake|nbval)\b",
    re.IGNORECASE,
)
_CONNECTIVITY_COMMAND_RE = re.compile(
    r"(?:\{connectivity-check-cmd\}|\bpg_isready\b|\bmysqladmin\s+ping\b|"
    r"\bselect\s+1\b)",
    re.IGNORECASE,
)
_SCHEMA_PIN_RE = re.compile(r"^\*\*Schema Pin\*\*")
_VERIFY_CALLOUT_RE = re.compile(r"^\s*>\s*\[!verify\]", re.IGNORECASE)
_BEFORE_LABEL_RE = re.compile(r"^\*\*Before\b", re.IGNORECASE)
_AFTER_LABEL_RE = re.compile(r"^\*\*After\b", re.IGNORECASE)
_VERIFY_TITLE_RE = re.compile(r"^\[!verify\][+-]?(.*)$", re.IGNORECASE)
_BLOCK_WORD_RE = re.compile(r"\b(before|after)\b", re.IGNORECASE)
# A trailing comment of a command line, or a whole-line comment.
_LINE_COMMENT_RE = re.compile(r"(?:^|\s)#.*$")

# Content rules: helper enumeration, field mapping, schema pin.
_HELPER_VERB_RE = re.compile(
    r"\b(?:cop(?:y|ies|ying|ied)|reus(?:e|es|ing|ed)|port(?:s|ing|ed)?)\b",
    re.IGNORECASE,
)
_PY_PATH_RE = re.compile(r"[\w./\\-]*[\w-]\.py\b")
_USED_HELPER_HEADING_RE = re.compile(r"^#{2,3}[ \t]+USED-Helper Enumeration\b")
# Upper-case in prose, any case inside a fence or inline code. Lower-case
# prose ("merge the lists") never triggers.
_MERGE_UPPER_RE = re.compile(r"\b(?:MERGE|UPSERT|ON CONFLICT)\b")
_MERGE_CODE_RE = re.compile(r"\b(?:MERGE|UPSERT|ON\s+CONFLICT)\b", re.IGNORECASE)
_FIELD_MAPPING_HEADING_RE = re.compile(r"^### Field Mapping\b")
# Upper-case SQL verbs count in prose. Lower-case prose ("update the docs") never does.
_SQL_UPPER_VERB_RE = re.compile(r"\b(?:INSERT|UPDATE|MERGE|CREATE TABLE|ALTER TABLE)\b")
# A statement shape counts in any case, inside a fence or inline code.
_SQL_STATEMENT_RE = re.compile(
    r"\b(?:INSERT\s+INTO|UPDATE\s+[\w.\"`\[\]]+\s+SET|MERGE\s+INTO|"
    r"CREATE\s+TABLE|ALTER\s+TABLE)\b",
    re.IGNORECASE,
)
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_SCHEMA_PIN_HEADING_RE = re.compile(r"^#{2,4}[ \t]+Schema Pin\b")
_STRUCTURE_SUBSECTION_RE = re.compile(
    r"^#{3,4}[ \t]+(?:Schema Pin|Field Mapping|USED-Helper Enumeration)\b"
)
_PRE_SQL_TEXT ="Pre-SQL Schema Verification"

@dataclass
class Finding:
    """One structural finding, citing the line it anchors to."""

    file: str
    line: int
    severity: str
    rule: str
    message: str

    def render(self) -> str:
        return f"{self.file}:{self.line}: {self.severity}: [{self.rule}] {self.message}"


@dataclass
class OutputKinds:
    """Which kinds of artifact a task's output names."""

    code: bool = False
    notebook: bool = False
    schema: bool = False
    migration: bool = False
    db_write: bool = False

    @property
    def needs_verification(self) -> bool:
        return self.code or self.notebook or self.schema or self.migration

    @property
    def runnable(self) -> bool:
        return self.code or self.notebook or self.migration


@dataclass
class Section:
    """One ``##`` section: its heading line and its body lines, 1-based."""

    heading_line: int
    lines: list


def _strip_blockquote(line: str) -> str:
    match = _BLOCKQUOTE_RE.match(line)
    return line[match.end():] if match else line


def _unfenced_lines(lines: list) -> list:
    """Return (number, line) pairs outside fenced code, by the literal fence rule."""
    kept = []
    in_fence = False
    for number, line in enumerate(lines, start=1):
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence:
            kept.append((number, line))
    return kept


def _sections(text: str, lines: list) -> dict:
    """Map each ``##`` heading title (lower case) to its section.

    A section runs from its heading to the next heading of level 1 or 2, so a
    ``###`` subsection stays inside it. The first section of a title wins.
    """
    headings = extract_headings(text)
    found: dict = {}
    top = [h for h in headings if h.level <= 2]
    for index, heading in enumerate(top):
        if heading.level != 2:
            continue
        end = top[index + 1].line - 1 if index + 1 < len(top) else len(lines)
        title = heading.title.split("<!--")[0].strip().lower()
        if title not in found:
            found[title] = Section(heading.line, lines[heading.line:end])
    return found


def _section_starting(sections: dict, prefix: str):
    for title, section in sections.items():
        if title.startswith(prefix):
            return section
    return None


def _kinds_of(text: str) -> OutputKinds:
    kinds = OutputKinds()
    for match in _PATH_TOKEN_RE.finditer(text):
        ext = match.group(1).lower()
        token = match.group(0)
        if ext in _CODE_EXTENSIONS:
            kinds.code = True
        elif ext in _NOTEBOOK_EXTENSIONS:
            kinds.notebook = True
        elif ext in _SCHEMA_EXTENSIONS:
            kinds.schema = True
            if ext in ("sql", "ddl"):
                kinds.db_write = True
        if _MIGRATION_WORD_RE.search(token):
            kinds.migration = True
            kinds.db_write = True
    return kinds


def _output_text(lines: list, outputs=None) -> tuple:
    """Return the text that names the files a task writes, and the Output line number.

    ``outputs`` holds the typed files of the task, or None for a task without them.
    """
    from typed_targets import _output_value
    unfenced = [(number, _HTML_COMMENT_RE.sub("", line)) for number, line in _unfenced_lines(lines)]
    for index, (number, line) in enumerate(unfenced):
        if _OUTPUT_FIELD_RE.match(line.strip()):
            values = outputs if outputs is not None else _output_value("\n".join(line for _number, line in unfenced[index:]))
            return "\n".join(values or []), number
    return "\n".join(outputs or []), 1


def _typed_outputs(data, text: str):
    """Return the files that the fields copy ``data`` says a task writes, or None when it does not tell.

    ``text`` is the task file, whose Task ID holds the number of the task. A
    folder with typed endings gives a sample file for each ending.
    """
    from plan_fields import version_of
    if not isinstance(data, dict) or version_of(data.get("plan"), data.get("session")) != 2:
        return None
    found = _TASK_NUMBER_RE.search(text)
    tasks = data["session"].get("tasks") if isinstance(data.get("session"), dict) else None
    task = next((row for row in tasks if isinstance(row, dict) and found and row.get("number") == int(found[1])),
                None) if isinstance(tasks, list) else None
    if task is None or not isinstance(task.get("outputs"), list):
        return None
    names: list = []
    for row in task["outputs"]:
        if not isinstance(row, dict) or not isinstance(row.get("path"), str) or row.get("action") == "delete":
            continue
        endings = row.get("endings")
        names += [row["path"], *(f"{row['path']}/file{end}" for end in (endings if isinstance(endings, list) else ()))]
    return names


def _fenced_command_lines(section: Section) -> list:
    """Return (line number, text, block) for each line inside a fence in ``section``.

    ``block`` is ``Before`` or ``After`` when a ``**Before`` or ``**After``
    label stands above the fence, and ``""`` otherwise. A label inside a
    callout claims every fence up to the next label or the end of that
    callout, so an After block written as several fences is one block. A
    label outside a blockquote claims the next fence only. A ``[!verify]``
    callout title that names exactly one of Before and After (``> [!verify]
    After (owner: runner).``) is a label for the fences of that callout. An
    illustrative fence in another callout or after the callout ends (a
    WRONG/CORRECT exemplar) carries no block and is not a command.
    """
    result = []
    in_fence = False
    active = ""
    quoted = False
    block = ""
    for offset, raw in enumerate(section.lines, start=1):
        number = section.heading_line + offset
        line = _strip_blockquote(raw).rstrip()
        stripped = line.strip()
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            if in_fence:
                block = active
                if not quoted:
                    active = ""
            continue
        if in_fence:
            result.append((number, stripped, block))
            continue
        in_quote = bool(_BLOCKQUOTE_RE.match(raw))
        if quoted and (not in_quote or stripped.startswith("[!")):
            active, quoted = "", False
        title_label = _verify_title_label(stripped) if in_quote else ""
        if title_label:
            active, quoted = title_label, True
        elif _BEFORE_LABEL_RE.match(stripped):
            active, quoted = "Before", in_quote
        elif _AFTER_LABEL_RE.match(stripped):
            active, quoted = "After", in_quote
    return result


def _verify_title_label(text: str) -> str:
    """``Before`` or ``After`` when a ``[!verify]`` title names exactly one of them, else ``""``."""
    match = _VERIFY_TITLE_RE.match(text)
    if not match:
        return ""
    named = {word.lower() for word in _BLOCK_WORD_RE.findall(match.group(1))}
    return named.pop().capitalize() if len(named) == 1 else ""


def _is_concrete_command(text: str) -> bool:
    if not text or text.startswith("#"):
        return False
    if _NEEDS_COMMAND_RE.search(text) or text.startswith("<!--"):
        return False
    if _UNFILLED_SLOT_RE.search(text):
        return False
    return not _ONLY_PLACEHOLDER_RE.match(text)


def _exemption(lines: list) -> bool:
    for _number, line in _unfenced_lines(lines):
        match = _EXEMPTION_RE.search(line)
        if match and match.group(1):
            return True
    return False


def _verify_callout_complete(lines: list) -> tuple:
    """Return (callout found, has Before, has After) for the first complete callout."""
    found = False
    for number, line in _unfenced_lines(lines):
        if not _VERIFY_CALLOUT_RE.match(line):
            continue
        found = True
        before = after = False
        for raw in lines[number:]:
            if not _BLOCKQUOTE_RE.match(raw):
                break
            body = _strip_blockquote(raw).strip()
            before = before or bool(_BEFORE_LABEL_RE.match(body))
            after = after or bool(_AFTER_LABEL_RE.match(body))
        if before and after:
            return True, True, True
    return found, False, False


def _section_items(section) -> list:
    """Return (line number, text, in_fence) for each non-fence line of ``section``.

    A missing section gives an empty list. HTML comments on one line are cut
    out, so template guidance in a comment is never a trigger.
    """
    if section is None:
        return []
    items = []
    in_fence = False
    skipping = False
    for offset, raw in enumerate(section.lines, start=1):
        line = _strip_blockquote(raw).rstrip()
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if not in_fence and line.startswith("#"):
            # The structure subsections are the required structure, not steps.
            skipping = bool(_STRUCTURE_SUBSECTION_RE.match(line))
        if skipping:
            continue
        items.append((section.heading_line + offset, _HTML_COMMENT_RE.sub("", line), in_fence))
    return items


def _unfenced_heading(lines: list, pattern) -> bool:
    """True when a line outside fences starts with the heading ``pattern``."""
    return any(pattern.match(line) for _n, line in _unfenced_lines(lines))


def _used_helper_findings(name: str, lines: list, sections: dict) -> list:
    """Rule ``used-helper``: a copied helper module needs an enumeration heading."""
    for key in ("required context", "execution steps"):
        for number, text, in_fence in _section_items(_section_starting(sections, key)):
            if in_fence or not _HELPER_VERB_RE.search(text) or not _PY_PATH_RE.search(text):
                continue
            if _unfenced_heading(lines, _USED_HELPER_HEADING_RE):
                return []
            return [Finding(name, number, SEVERITY_WARNING, RULE_USED_HELPER,
                            "Reviewer Check 030 (verify-before-cite.md §9.B.7): the task "
                            "copies, reuses or ports a helper module but has no "
                            "'USED-Helper Enumeration' heading")]
    return []


def _field_mapping_findings(name: str, lines: list, sections: dict) -> list:
    """Rule ``field-mapping``: MERGE or upsert steps need a ``### Field Mapping`` heading."""
    number = _sql_line(sections, _MERGE_UPPER_RE, _MERGE_CODE_RE)
    if number:
        if _unfenced_heading(lines, _FIELD_MAPPING_HEADING_RE):
            return []
        return [Finding(name, number, SEVERITY_WARNING, RULE_FIELD_MAPPING,
                        "Reviewer Check 033 (verify-before-cite.md §9.B.8): Execution "
                        "Steps match MERGE, UPSERT or ON CONFLICT but the file has no "
                        "'### Field Mapping' heading")]
    return []


def _sql_line(sections: dict, upper_re, code_re):
    """Return the line number of the first SQL trigger in Execution Steps, or 0.

    ``upper_re`` is tried on prose, case-sensitive. ``code_re`` is tried on a
    fenced line and on each inline code span.
    """
    for number, text, in_fence in _section_items(_section_starting(sections, "execution steps")):
        if in_fence:
            hit = code_re.search(text)
        else:
            spans = _INLINE_CODE_RE.findall(text)
            hit = upper_re.search(text) or any(code_re.search(span) for span in spans)
        if hit:
            return number
    return 0


def _schema_pin_findings(name: str, lines: list, sections: dict) -> list:
    """Rule ``schema-pin``: SQL verbs need a Schema Pin and a Pre-SQL verification block."""
    number = _sql_line(sections, _SQL_UPPER_VERB_RE, _SQL_STATEMENT_RE)
    if not number:
        return []
    has_pin = any(_SCHEMA_PIN_HEADING_RE.match(line) or _SCHEMA_PIN_RE.match(line)
                  for _n, line in _unfenced_lines(lines))
    notes = _section_starting(sections, "notes for agent")
    has_block = notes is not None and _PRE_SQL_TEXT in "\n".join(notes.lines)
    if has_pin and has_block:
        return []
    if not has_pin and not has_block:
        return [Finding(name, number, SEVERITY_WARNING, RULE_SCHEMA_PIN,
                        "verify-before-cite.md §9.B.5: Execution Steps emit SQL but the "
                        "file has neither a Schema Pin section nor a 'Pre-SQL Schema "
                        "Verification' block in Notes for Agent")]
    missing = "Schema Pin section" if not has_pin else "'Pre-SQL Schema Verification' block"
    return [Finding(name, number, SEVERITY_WARNING, RULE_SCHEMA_PIN,
                    "verify-before-cite.md §9.B.5: one of the two is absent (the "
                    f"{missing}); Execution Steps emit SQL")]


# Content rules, in report order. Each takes (name, lines, sections) and returns
# a list of Finding. A new rule is one function plus one entry here.
_CONTENT_RULES = (_used_helper_findings, _field_mapping_findings, _schema_pin_findings)


def _content_findings(name: str, lines: list, sections: dict) -> list:
    findings: list = []
    for rule in _CONTENT_RULES:
        findings.extend(rule(name, lines, sections))
    return findings


def lint_text(text: str, name: str, lint_command=None) -> list:
    """Return the findings for one task file's text.

    ``lint_command`` is the project's configured lint command, or None. A
    command line that starts with it, as whole words, satisfies the lint half
    of Check 035.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    sections = _sections(text, lines)
    # The cross-repo rules run before both early returns: a cross-repo fix may
    # be a documentation edit, and the exemption covers verification only.
    findings: list = _cross_repo_findings(name, lines, sections)
    if _exemption(lines):
        return findings
    kinds, found = _verification_findings(
        name, lines, sections, _typed_outputs(fields_of(name)[1], text), lint_command)
    findings.extend(found)
    if kinds.needs_verification:
        findings.extend(_content_findings(name, lines, sections))
    return findings


def _verification_findings(name: str, lines: list, sections: dict, outputs=None, lint_command=None) -> tuple:
    """Return (kinds of the output, findings) of the three rules on verification.

    ``outputs`` holds the typed files of the task, or None to read its Output line.
    """
    findings: list = []
    output_text, output_line = _output_text(lines, outputs)
    kinds = _kinds_of(output_text)
    if any(_SCHEMA_PIN_RE.match(line) for _n, line in _unfenced_lines(lines)):
        kinds.db_write = True
    if not kinds.needs_verification:
        return kinds, findings

    verification = _section_starting(sections, "verification commands")
    if verification is None:
        findings.append(
            Finding(name, output_line, SEVERITY_BLOCKER, RULE_SECTION,
                    "Reviewer Check 013: output names code, test, schema, migration "
                    "or notebook files, but the file has no '## Verification Commands' "
                    "section")
        )
    else:
        evidence = _command_evidence(verification, lint_command)
        # Only a fenced line is a command line. Prose that names a slot, as the
        # template's own instructions do, is not a slot left unfilled.
        slots = [s for _n, t, _b in _fenced_command_lines(verification)
                 for s in _UNFILLED_SLOT_RE.findall(t)]
        if slots:
            findings.append(
                Finding(name, verification.heading_line, SEVERITY_BLOCKER, RULE_SECTION,
                        "Reviewer Check 014: template slot left unfilled in Verification "
                        f"Commands ({', '.join(sorted(set(slots)))})")
            )
        if not evidence.placeholders and not evidence.labelled:
            findings.append(
                Finding(name, verification.heading_line, SEVERITY_BLOCKER, RULE_SECTION,
                        "Reviewer Check 014: Verification Commands holds no {...-cmd} "
                        "placeholder row and no concrete command")
            )
        findings.extend(_per_type_findings(name, verification, kinds, evidence, lint_command))

    if kinds.runnable:
        found, before, after = _verify_callout_complete(lines)
        if not (before and after):
            anchor = verification.heading_line if verification else output_line
            detail = ("has no '> [!verify]' callout" if not found
                      else "has a '> [!verify]' callout without both **Before and **After")
            findings.append(
                Finding(name, anchor, SEVERITY_BLOCKER, RULE_CALLOUT,
                        f"Reviewer Check 015: task with a runnable output {detail}")
            )
    return kinds, findings


@dataclass
class CommandEvidence:
    """What the author wrote as commands in one Verification Commands section.

    ``labelled`` holds the concrete lines of fences under a ``**Before`` or
    ``**After`` label, each with its ``#`` comment removed. ``commands`` adds
    the author-filled cells of the Per-File-Type table. ``placeholders`` holds
    the author placeholders of every table row in the section and of the
    labelled fence lines. Prose, comments, an unlabelled fence and a
    ``{run:...}`` stock row are never evidence.
    """

    labelled: list
    commands: list
    placeholders: list


def _per_type_cells(section: Section) -> list:
    """Return the command cells of the Per-File-Type table, as written.

    The header row and the dashes row under it are not command cells. The
    table ends at its first non-table line, so a later table under the same
    heading is never read as command cells.
    """
    cells_found = []
    in_table = False
    header_seen = False
    for _number, line in _unfenced_lines(section.lines):
        text = _strip_blockquote(line).strip()
        if text.startswith("#"):
            in_table = bool(_PER_TYPE_HEADING_RE.match(text))
            header_seen = False
            continue
        if not text.startswith("|"):
            if header_seen:
                in_table = False
            continue
        if not in_table:
            continue
        cells = split_row_cells_code_aware(text)
        if not header_seen:
            header_seen = True
            continue
        if all(_TABLE_RULE_CELL_RE.match(c.strip()) for c in cells if c.strip()):
            continue
        cells_found.extend(cells[1:])
    return cells_found


def _filled_table_cells(section: Section, lint_command=None) -> list:
    """Return the author-filled command cells of the Per-File-Type table.

    A cell counts once its ``{run:...}`` literals and comments are removed and
    it passes ``_is_concrete_command``. A cell that keeps a brace, such as a
    ``{path}`` variable, counts only when it names a lint, format or notebook
    execution command, or holds the configured lint command.
    """
    cells_found = []
    for cell in _per_type_cells(section):
        command = _HTML_COMMENT_RE.sub("", _RUN_LITERAL_RE.sub("", cell.replace("`", " ")))
        command = " ".join(command.split())
        if not _is_concrete_command(command):
            continue
        if ("{" not in command and "}" not in command
                or _EXEC_COMMAND_RE.search(command)
                or _FORMAT_COMMAND_RE.search(command)
                or _is_lint_command(command, lint_command)):
            cells_found.append(command)
    return cells_found


def _table_row_placeholders(section: Section) -> list:
    """Return the author placeholders of every table row in ``section``, outside fences.

    A row keeps its FILL comment: the render writes the unfilled lint marker
    there. Prose and fenced lines are never read here.
    """
    return [p for _n, line in _unfenced_lines(section.lines)
            if _strip_blockquote(line).strip().startswith("|")
            for p in _CMD_PLACEHOLDER_RE.findall(line)]


def _command_evidence(section: Section, lint_command=None) -> CommandEvidence:
    # A labelled line's '#' comment is no command: strip it before every test.
    fenced = [(_LINE_COMMENT_RE.sub("", t).strip(), b)
              for _n, t, b in _fenced_command_lines(section) if b]
    labelled = [t for t, _b in fenced if _is_concrete_command(t)]
    placeholders = _table_row_placeholders(section)
    placeholders += [p for t, _b in fenced for p in _CMD_PLACEHOLDER_RE.findall(t)]
    cells = _filled_table_cells(section, lint_command)
    return CommandEvidence(labelled, labelled + cells, placeholders)


def _is_lint_command(command: str, lint_command) -> bool:
    """True for a known linter, or for the configured lint command as a whole-token prefix.

    The configured command matches at the start of the command line or after
    a shell separator (``&&``, ``||``, ``;``, ``|``) or a subshell's ``(``, and
    must end at a space, a shell operator, a ``)`` or the line end, so
    ``make lint`` does not match ``make lint-docs``.
    """
    if _LINT_COMMAND_RE.search(command):
        return True
    configured = " ".join((lint_command or "").split())
    if not configured:
        return False
    pattern = r"(?:^|(?:&&|\|\|?|;|\()\s*)" + re.escape(configured) + r"(?:[\s;|&<>)]|$)"
    return bool(re.search(pattern, " ".join(command.split())))


def _per_type_findings(name: str, section: Section, kinds: OutputKinds,
                       evidence: CommandEvidence, lint_command=None) -> list:
    findings: list = []
    anchor = section.heading_line
    body = "\n".join(section.lines)
    placeholders = " ".join(evidence.placeholders)
    has_exec = (bool(_EXEC_PLACEHOLDER_RE.search(placeholders))
                or any(_EXEC_COMMAND_RE.search(c) for c in evidence.commands))
    if kinds.notebook and not has_exec:
        findings.append(
            Finding(name, anchor, SEVERITY_ERROR, RULE_PER_TYPE,
                    "Reviewer Check 034: notebook output but no {exec-cmd} or notebook "
                    "execution command in Verification Commands")
        )
    if kinds.code:
        missing = []
        has_lint = (bool(_LINT_PLACEHOLDER_RE.search(placeholders))
                    or any(_is_lint_command(c, lint_command) for c in evidence.commands))
        if not has_lint:
            missing.append("lint ({lint-cmd})")
        # The format half is a row of the placeholder table. A section that
        # carries an author placeholder owes {format-cmd} or a formatter. A
        # section of concrete commands and {run:...} stock rows owes a lint
        # command, and that command carries the project's style rules.
        has_format = (_FORMAT_PLACEHOLDER in evidence.placeholders
                      or any(_FORMAT_COMMAND_RE.search(c) for c in evidence.commands))
        if evidence.placeholders and not has_format:
            missing.append("format ({format-cmd})")
        if missing:
            # `build_commands.default` stays out of the lint half: only the project
            # knows whether its build fails on warnings. So the message names the key.
            remedy = ("" if has_lint else
                      ". A build that is the project's lint, such as one that fails on "
                      "warnings, counts once build_commands.lint names it and a command "
                      "here starts with that value. build_commands.default never counts.")
            findings.append(
                Finding(name, anchor, SEVERITY_ERROR, RULE_PER_TYPE,
                        "Reviewer Check 035: code output but Verification Commands has "
                        f"no {' or '.join(missing)} command{remedy}")
            )
    if kinds.db_write and not _connectivity_in_before(section):
        where = ("is in the After block only" if _CONNECTIVITY_COMMAND_RE.search(body)
                 else "is absent")
        findings.append(
            Finding(name, anchor, SEVERITY_WARNING, RULE_PER_TYPE,
                    "Reviewer Check 036: database-write output, but the connectivity "
                    f"check {where}; it belongs in the Before block")
        )
    return findings


def _connectivity_in_before(section: Section) -> bool:
    """True when a fenced line under a ``**Before`` label names a connectivity check."""
    for _n, text, block in _fenced_command_lines(section):
        if block == "Before" and _CONNECTIVITY_COMMAND_RE.search(_LINE_COMMENT_RE.sub("", text)):
            return True
    return False


def _is_task_file(path: Path) -> bool:
    if not _TASK_FILE_NAME_RE.match(path.name):
        return False
    try:
        head = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return bool(_TASK_ID_RE.search(head))


def collect_task_files(paths: list) -> tuple:
    """Return (task files, missing paths) for the given files or directories.

    A directory is walked recursively, and only files named and shaped like a
    task file are kept. A second plan below it, such as a saved one in
    ``Outputs/``, is left out. A file named directly is kept when it carries a
    ``**Task ID:**`` line, whatever its name.
    """
    files: list = []
    missing: list = []
    for raw in paths:
        path = Path(raw)
        if not path.exists():
            missing.append(raw)
            continue
        if path.is_file():
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                missing.append(raw)
                continue
            if _TASK_ID_RE.search(text):
                files.append(path)
            continue
        files.extend(p for p in files_below(path, outputs=True) if _is_task_file(p))
    return files, missing


def lint_paths(paths: list, lint_command=None) -> tuple:
    """Return (findings, files checked, usage error or None)."""
    files, missing = collect_task_files(paths)
    if missing:
        return [], files, f"path not found: {', '.join(missing)}"
    if not files:
        return [], files, "no task file found under the given paths"
    findings: list = []
    for path in files:
        text = path.read_text(encoding="utf-8", errors="replace")
        findings.extend(lint_text(text, path.as_posix(), lint_command))
    return findings, files, None


def run(plan_dir, *, project_root=None) -> list:
    """Return the callout findings of a plan: a missing callout, block or command per file type.

    ``plan_dir`` is a folder, or a mapping from the path of a plan file to its
    text. Each finding is a warning with the eight keys of
    ``plan_checks.finding``, and ``check`` names the rule. The project above
    ``project_root``, or above the folder without it, gives the lint command. A
    file that cannot be read gives a finding that says so. A folder that does
    not exist raises ``PlanError``.
    """
    import plan_checks as pc
    in_memory = isinstance(plan_dir, Mapping)
    start = project_root or (None if in_memory else plan_dir)
    root = Path(project_root).absolute() if project_root else Path.cwd() if in_memory else pc._root_of(plan_dir)
    tree = pc.Tree(plan_dir, root)
    lint_command = discovered_lint_command([start]) if start else None
    sessions: dict = {}
    for name in tree.names:
        found = pc.SESSION_FILE_RE.fullmatch(name)
        if found and "/" not in found[4]:
            sessions.setdefault((found[1], pc._id((int(found[2]), int(found[3])))), []).append(name)
    findings: list = []
    for (_folder, session), names in sessions.items():
        def report(rule, message, name, line=1, session=session):
            findings.append(pc.finding(check=rule, severity=SEVERITY_WARNING, message=message,
                                       file=tree.shown(name), line=line, session=session))
        try:
            data = next((pc._read_copy(tree, name) for name in names if pc.COPY_RE.fullmatch(posixpath.basename(name))), None)
        except pc.PlanError:
            data = None  # the Output line still names the files
        for name in names:
            if not _TASK_FILE_NAME_RE.match(posixpath.basename(name)):
                continue
            try:
                text = tree.text(name)
            except pc.PlanError as exc:
                report(RULE_CALLOUT, str(exc), name)
                continue
            text = text.replace("\r", "\n")
            lines = text.split("\n")
            if not _TASK_ID_RE.search(text) or _exemption(lines):
                continue
            _kinds, found = _verification_findings(
                name, lines, _sections(text, lines), _typed_outputs(data, text), lint_command)
            for hit in found:
                if hit.rule in (RULE_CALLOUT, RULE_PER_TYPE):
                    report(hit.rule, hit.message, name, hit.line)
    return findings


def configured_lint_command(config_path) -> str | None:
    """The ``build_commands.lint`` value of the config at ``config_path``, or None.

    A config that cannot be read prints one NOTE and the run continues without
    it, so only the fixed linter list satisfies the lint half.
    """
    try:
        config = load_config(config_path=Path(config_path))
    except Exception as exc:  # noqa: BLE001 - any unreadable config falls back the same way
        print(f"NOTE: config {config_path} not read ({exc}); "
              "only the fixed linter list satisfies the lint half", file=sys.stderr)
        return None
    return scaffold_render.lint_command(config)


def discovered_lint_command(paths: list) -> str | None:
    """The ``build_commands.lint`` of the project config found above the first path, or None.

    The search walks upward from the first given task file or directory, as
    ``find_config_upward`` does. No config found, or one that cannot be read,
    gives None with no message, so only the fixed linter list satisfies the
    lint half.
    """
    try:
        start = Path(paths[0]).resolve()
        if start.is_file():
            start = start.parent
        found = find_config_upward(start)
        if found is None:
            return None
        return scaffold_render.lint_command(load_config(config_path=found))
    except Exception:  # noqa: BLE001 - discovery is best effort and never fails the run
        return None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Check task-file section structure against the verification rules."
    )
    parser.add_argument("paths", nargs="+", help="task files or plan directories")
    parser.add_argument(
        "--config", default=None,
        help=("planwise config.yaml; its build_commands.lint also satisfies the lint half. "
              "Without it, the project config above the first path is used when found"),
    )
    args = parser.parse_args(argv)
    if said := double_at(*args.paths):
        print(f"usage error: {said}", file=sys.stderr)
        return EXIT_USAGE
    lint_command = (configured_lint_command(args.config) if args.config
                    else discovered_lint_command(args.paths))
    findings, files, error = lint_paths(args.paths, lint_command)
    if error:
        print(f"usage error: {error}", file=sys.stderr)
        return EXIT_USAGE
    for finding in findings:
        print(finding.render())
    print(f"checked {len(files)} task file(s); {len(findings)} finding(s)", file=sys.stderr)
    return EXIT_FINDING if findings else EXIT_CLEAN


if __name__ == "__main__":
    sys.exit(main())
