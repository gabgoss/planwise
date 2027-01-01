"""The build spec of version 1: its format, its schema and the forms of the `repos` list. `scaffold_plan.py` lints a spec against it and offers these names again.

Spec format (JSON, UTF-8). `spec_version` of the plan names the schema, 1 or 2. A plan without it is
read as version 1, and render and lint-spec print one NOTE line for each plan of version 1. A
session may name a version of its own, which binds that session and its tasks only. Each other
number is a lint error.

Version 1. Required keys are marked *; every other key is optional and takes the default
shown. Any key not listed here is a lint error.

    plan:      plan_name*, abbrev* (2-6 of A-Z0-9, letter first), created*
               (YYYY-MM-DD), ordering* (the declared ordering string),
               sprints* (list), spec_version (1), token_saver ("inherit"), resolves ("none"),
               requirements ("none" - the path of the requirements copy, relative to
               the Master Plan's folder),
               prerequisite_for ("None - standalone project"),
               parallel_pairs ([] - each a [sprint number, sprint number] pair),
               dependencies ([] - rows {dependency, required_for, status}),
               decisions ([] - rows {id, decision, rationale}),
               optional_sections ([] - Master Plan OPTIONAL sections to keep)
    sprint:    number*, name* (PascalCase), purpose*, sessions* (list),
               optional_sections ([] - Sprint Plan OPTIONAL sections to keep)
    session:   number*, name*, objective*, mode* (DIRECT or DELEGATED),
               prerequisite*, tasks* (list), spec_version (the plan's),
               optional_sections ([] - Orchestration or Recovery OPTIONAL
               sections to keep; each name is kept in whichever of the two
               templates carries it)
    task:      number*, name*, title*, agent* (Opus, Sonnet or Haiku),
               estimate_k* (number), depends_on* (list of same-session task
               numbers, or literal strings such as "cross-session: <id>"),
               outputs* (list of paths), required_context* (list of typed rows,
               below), token_budget (absent: the field line is dropped),
               cross_sprint_refs ([] - extra Cross-Sprint Refs paths, below), blind_to
               (a one-line string; absent: dropped), runs_in (absent: dropped;
               "main session, because step {n} {cause}" for a task whose step n
               needs the main session, as lint_plan_strategy.RUNS_IN_RE reads it),
               optional_sections ([] - task-file OPTIONAL sections to keep)

    Required Context rows. The task-file template carries three row forms (a
    file row, a span row and a command-corpus row), so a row names its form in
    `kind`. Every kind also needs priority*, kib*, tokens_k* and purpose*.
      kind "path" (the default when `kind` is absent): path* - one file.
      kind "span": path* plus span* - the part of the file the task reads,
          written as the template's span form or a line range, for example
          "§2–§5 (§5 runs to EOF)" or "lines 1-80". The path is checked like a
          plain path; the span text is kept verbatim.
      kind "command": command* plus lines* and bytes* - the command whose
          OUTPUT the task reads, and that output's measured size from a dry run
          (a number or a short text such as "~9,400"). A command's output is not
          a file, so it carries no path and no path check.
    Why these names: `path` keeps the plain row's own key, so a span row is a
    path row plus one field. `span` holds the free text because a span is
    either a section range or a line range. `lines` and `bytes` are the two
    measured quantities the template's command-corpus row prints. Each typed
    row renders in the template's own row form: the purpose cell keeps the
    template row's class suffix, and the command cell keeps the template's
    size tail.
    The `Role` cell is derived, so no row key carries it. A path in the task's
    `outputs`, or below a folder in `outputs`, reads EDIT when it exists under
    the project root and CREATE when it does not. A folder needs no trailing
    slash and need not exist. Every other row, a command row included, reads
    READ. A CREATE cell carries the plan-time estimate flag, and so does a READ
    cell whose path names one file or folder that is not on disk, a session
    `Outputs/` path included. A trailing qualifier
    on an output or a row, such as `(new)` or `:10`, is not part of the name. The project
    root of these cells and of the path lint is the one the --config file names. Without
    --config, or when it cannot be read, the root is the working directory.
    The Sprint Plan's Write-Set rows derive their Role and size cells the same way, with each
    row's own task. A row sized by the task's output share also carries the plan-time flag.
    The Master Plan's Write-Sets rows and total line sum those Sprint Plan cells, each path once.

The `**Cross-Sprint Refs:**` line of a task is derived, from each row path under another
`Sprint-NN` folder of this plan, the path words of a command row included. The
`cross_sprint_refs` key adds a file that another sprint owns outside such a folder, such as a
Consolidated Context part. Each entry meets a row path and sits under no `Sprint-NN` folder.
A path whose folder before `Sprint-NN` names another plan is no sprint of this one.

An `optional_sections` entry is the heading text without `## ` and without its
marker comment, for example "Out of Scope". Every OPTIONAL section, including
the catch-all last section, is omitted unless its document's list names it.

Lint rules of both versions: a `spec_version` that is no known version; a missing required key; a key not listed above (the spec is
metadata only and declares no headings); a name that is not PascalCase; an
agent outside Opus, Sonnet and Haiku; a sprint, session or task `number` that
is not an integer (a bool is not an integer); a duplicate sprint number, a
duplicate session number within a sprint, or a duplicate task number within a
session (two rendered files would share a path); an `estimate_k`, `kib` or
`tokens_k` that is not a number; `outputs` that is not a non-empty list of
non-empty strings; a `depends_on` that is not a list of integers and strings,
or whose number is not an earlier task of the same session; a
`parallel_pairs` entry that is not a list of two different declared sprint
numbers; a `sprints`, `sessions`, `tasks`, `required_context`, `dependencies`,
`decisions` or `optional_sections` value that is not a list; a `requirements`
value that is not one non-empty line of text; an
optional_sections entry that is not an OPTIONAL heading of that document's
template; a Required Context row with an unknown kind or a missing field of its
kind (the row is quoted); and a path or span row whose path is prose, not a
path. The prose rule: the value holds two or more whitespace-separated words,
and either it has no path separator (/ or \\) and no extension, or
`token_saver_scan.unresolved_reason` classes it as not a path (prose or command
output). A one-word value is always a path, so `Makefile`, `Dockerfile`,
`src/orchard/` and `src/output_writer.py` pass. A command-corpus row belongs in
kind "command", never in a plain row's path. A task title that starts with the
task's own name and a colon is also an error, because the task tables render
the cell as name, colon, title. The rules on `estimate_k`, `outputs`, `depends_on`,
`required_context`, `dependencies` and `decisions` hold for version 1 only.
"""

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from plan_spec_base import AGENTS, _is_text, _is_texts

# The value forms of the project config's `repos` list: what an error says, and the test.
REPO_FORMS = {
    "text": ("a non-empty string", _is_text),
    "maybe text": ("a string", lambda v: isinstance(v, str)),
    "texts": ("a list of non-empty strings", _is_texts),
    "some texts": ("a non-empty list of non-empty strings", lambda v: _is_texts(v) and bool(v)),
    "rows": ("a list of objects", lambda v: isinstance(v, list)),
    "yes or no": ("true or false", lambda v: isinstance(v, bool)),
    "agent": ("Opus, Sonnet or Haiku", lambda v: v in AGENTS),
    "gate kind": ("lint, test or other", lambda v: v in ("lint", "test", "other")),
}
# Each key of a `repos` entry and of its three lists of objects: the form, and whether the object owes it.
REPO_KEYS = {
    "repos": {"path": ("text", True), "rules": ("texts", False), "gates": ("rows", False),
              "sweep": ("maybe text", False), "generated": ("rows", False), "paid": ("texts", False),
              "min_agent": ("agent", False), "public": ("yes or no", False), "forbids": ("texts", False),
              "ships": ("texts", False), "reload": ("rows", False)},
    "generated": {"from": ("some texts", True), "writes": ("some texts", True), "command": ("text", True),
                  "check": ("text", False)},
    "gates": {"kind": ("gate kind", True), "paths": ("texts", False), "command": ("text", False),
              "expect": ("texts", False), "fails_on": ("maybe text", False), "fails_with": ("maybe text", False),
              "version": ("text", False)},
    "reload": {"paths": ("some texts", True), "how": ("text", True)},
}

# Version 1: each kind of object with its required and its optional keys.
SCHEMA_1 = {
    "plan": ({"plan_name", "abbrev", "created", "ordering", "sprints"},
             {"spec_version", "token_saver", "resolves", "requirements", "prerequisite_for", "parallel_pairs",
              "dependencies", "decisions", "optional_sections"}),
    "sprint": ({"number", "name", "purpose", "sessions"}, {"optional_sections"}),
    "session": ({"number", "name", "objective", "mode", "prerequisite", "tasks"},
                {"spec_version", "optional_sections"}),
    "task": ({"number", "name", "title", "agent", "estimate_k", "depends_on",
              "outputs", "required_context"},
             {"token_budget", "cross_sprint_refs", "blind_to", "runs_in", "optional_sections"}),
    "rc:path": ({"priority", "path", "kib", "tokens_k", "purpose"}, {"kind"}),
    "rc:span": ({"kind", "priority", "path", "span", "kib", "tokens_k", "purpose"}, set()),
    "rc:command": ({"kind", "priority", "command", "lines", "bytes", "kib", "tokens_k", "purpose"}, set()),
    "dependencies": ({"dependency", "required_for", "status"}, set()),
    "decisions": ({"id", "decision", "rationale"}, set()),
}
