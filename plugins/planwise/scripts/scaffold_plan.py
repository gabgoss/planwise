#!/usr/bin/env python
"""Render a plan skeleton from the plan templates and one metadata-only JSON spec.

The templates stay the single source of every heading and every line of body
text. This script reads them at run time, substitutes metadata, derives the
tables a spec can compute, and turns every remaining prose placeholder into a
FILL marker (`<!-- FILL: {name} -->`) for the model to write. A run-time
placeholder (`{plugin_root}`, `{census:<name>}`) stays literal, because the run
fills it. It never carries template text of its own, and the spec never names a
heading.

Commands (run with `python -B`):

    render --spec SPEC.json --out PLAN_DIR [--templates DIR] [--date YYYY-MM-DD] [--config FILE]
        Lint the spec, cut every over-cap Name part (see "Name caps" below), then
        write the plan tree into PLAN_DIR:
          {ABBREV}-Master-Plan.md
          Sprint-{NN}-{Name}/{ABBREV}-S{NN}-Sprint-Plan.md
          Sprint-{NN}-{Name}/Session-{NN}-{Name}/{ABBREV}-S{NN}-{NN}-Orchestration.md
          Sprint-{NN}-{Name}/Session-{NN}-{Name}/{ABBREV}-S{NN}-{NN}-Recovery.md
          Sprint-{NN}-{Name}/Session-{NN}-{Name}/{ABBREV}-S{NN}-{NN}-{NN}-{Agent}-{Name}.md
          Sprint-{NN}-{Name}/Session-{NN}-{Name}/Outputs/.gitkeep
        --templates defaults to this plugin's own templates/ folder.
        --date sets every date placeholder; it defaults to the spec's `created`.
        Exit 0 rendered, 1 rendered but a placeholder survived outside a FILL
        marker, 2 refused (spec lint errors, unreadable spec, non-empty PLAN_DIR,
        a generated path over the path cap, or a render failure on a lint-clean
        spec, reported in one line).

    lint-spec --spec SPEC.json [--templates DIR] [--config FILE]
        Validate the spec. Each error quotes the offending row or key. A Name part
        that render would cut prints a NOTE line and does not change the exit code.
        Exit 0 clean, 1 errors found, 2 unreadable spec.

Name caps. The config's `plan_names` block sets three caps, in characters, and --config
names the config (without it the shipped defaults apply). `folder_max` (default 40) bounds
a sprint or session folder name, `Sprint-NN-<Name>` or `Session-NN-<Name>`. `file_max`
(default 80) bounds a task file name, `<ABBR>-SNN-NN-NN-<Agent>-<Name>.md`. Render cuts a
Name part that would pass its cap on a PascalCase word boundary, and prints one NOTE line
per cut. A cut Name also prints a NOTE for each spec value that still holds the old
folder or file text, because the spec's own paths are not rewritten. `path_max` (default
160) bounds the path of any generated file from the working
directory. Render refuses the whole plan and prints one PATH-CAP line per path over it,
with the measured length. An --out folder outside the working directory is measured inside the
plan folder only. The Consolidated Context part names a plan author writes by hand are not
generated here and stay uncapped.

    check-headings PATH... [--templates DIR]
        Heading conformance. PATH is a plan file or a folder (walked for *.md,
        skipping Outputs/ and nested plans). The file kind comes from the name, except that a
        Master Plan whose `**Type:**` line reads `Execution Plan (scaffolded
        from Discovery)` is graded as `scaffolding-master` against
        templates/scaffolding-master-plan.md. Every H2 outside
        the kind's template H2 set is `stray`, and so is every H2 after the
        template's last H2 (the catch-all section, where plan-specific sections
        go as H3s). An H2 inside an open fence is fence content when the
        fence closes later in the file. A fence that never closes is stuck, and
        a template H2 inside it resets the fence depth to 0 and counts as a
        heading. Prints one line per file and a `stray_h2=<n>` total.
        Exit 0 no stray H2, 1 stray H2 found, 2 a PATH does not exist.

    check-scope-line PATH...
        Single-task scope line. PATH is a plan file or a folder (walked for *.md,
        skipping Outputs/ and nested plans). For each Orchestration file whose Mode line is
        DELEGATED, count the `Execute ONLY` clause of the spawn prompt. The
        clause must appear exactly once. A DIRECT Orchestration and any other
        file are skipped. Prints one line per file and a `scope_line_misses=<n>`
        total. Exit 0 every count is 1, 1 a count is 0 or above 1, 2 a PATH does
        not exist.

Spec format (JSON, UTF-8). Required keys are marked *; every other key is
optional and takes the default shown. Any key not listed here is a lint error.

    plan:      plan_name*, abbrev* (2-6 of A-Z0-9, letter first), created*
               (YYYY-MM-DD), ordering* (the declared ordering string),
               sprints* (list), token_saver ("inherit"), resolves ("none"),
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
               prerequisite*, tasks* (list),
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

Lint rules: a missing required key; a key not listed above (the spec is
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
the cell as name, colon, title.

Rendering rules: the render engine lives in `scaffold_render.py`, and that module's
docstring states them. This module re-exports every name the engine defines, so
`scaffold_plan.<name>` keeps resolving for each of them.
"""

import argparse
import contextlib
import copy
import io
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # a direct run must not grow scripts/__pycache__
sys.path.insert(0, str(Path(__file__).resolve().parent))

from lint_plan_strategy import RUNS_IN_CAUSES, RUNS_IN_RE
from markdown_parser import split_row_cells
from parse_plans import EXEC_DIR_PREFIX, META_DIR_PREFIX
from read_limits import estimate_tokens
from scaffold_render import (
    DATE_RE,
    DEFAULT_TEMPLATES,
    DEFAULTS,
    DERIVED_FILL_NAMES,
    FIELD_RE,
    FILL,
    KEEP_COMMENT,
    MASTER,
    ORCH,
    PLUGIN_ROOT,
    RECOVERY,
    ROW_CLASS,
    RUNTIME_NAME_RE,
    SELF_LABEL,
    SELF_ROW_RENDERS,
    SEPARATOR,
    SPRINT,
    SPRINT_INNER,
    TASK,
    TASK_FILE_RE,
    TEMPLATE_FILES,
    D,
    H,
    M,
    Rec,
    brace_spans,
    brace_sub,
    build_owned_lines,
    comment_open_after,
    consume,
    context_row,
    cross_sprint_ref_problems,
    dep_text,
    derived_cross_sprint_refs,
    extract_body,
    fence_step,
    field_sub,
    footer_separator,
    h_derived,
    h_field,
    header_cells,
    heading_text,
    int_deps,
    is_int,
    is_number,
    is_outputs_path,
    layers,
    lint_command,
    lookup,
    m_intersection,
    m_ordering,
    m_rows,
    m_sprint_criteria,
    m_sprint_rows,
    m_tracking,
    m_writeset_total,
    m_writesets,
    names_absent_file,
    norm,
    norm_heading,
    o_intersection,
    o_layers,
    o_required_context,
    o_surface,
    o_surface_total,
    o_task_files,
    optional_headings,
    output_phrase,
    passthrough,
    plan_paths,
    process,
    r_step_rows,
    rc_kind,
    read_lf,
    render_all,
    render_doc,
    resolution_forms,
    resolution_gaps,
    role_cell,
    role_column,
    role_for,
    role_key,
    row_cell,
    row_forms,
    row_role,
    s_session_block,
    s_session_rows,
    s_writeset_rows,
    self_row,
    session_dir,
    session_id,
    session_total,
    sized_row,
    skel_line,
    split_sections,
    sprint_dir,
    sprint_plan_path,
    sprint_total,
    sprint_write_set,
    sprint_writeback,
    strip_comments,
    strip_plain_comments,
    sub_line,
    t_context_rows,
    t_cross_sprint_refs,
    t_depends,
    t_output,
    t_subtotal,
    table_header,
    table_run,
    task_filename,
    task_id,
    task_rows,
    write_paths,
    write_tree,
)
from token_saver_scan import (
    config_project_root,
    content_class_for,
    unresolved_reason,
)
from token_saver_writeback import _fmt_k, _fmt_kib

# The render engine lives in scaffold_render.py. Callers and tests read every engine name and five
# imported helpers from this module, so this list re-exports each of them.
__all__ = [
    "DATE_RE",
    "DEFAULTS",
    "DEFAULT_TEMPLATES",
    "DERIVED_FILL_NAMES",
    "FIELD_RE",
    "FILL",
    "KEEP_COMMENT",
    "MASTER",
    "ORCH",
    "PLUGIN_ROOT",
    "RECOVERY",
    "ROW_CLASS",
    "RUNTIME_NAME_RE",
    "SELF_LABEL",
    "SELF_ROW_RENDERS",
    "SEPARATOR",
    "SPRINT",
    "SPRINT_INNER",
    "TASK",
    "TASK_FILE_RE",
    "TEMPLATE_FILES",
    "D",
    "H",
    "M",
    "Rec",
    "_fmt_k",
    "_fmt_kib",
    "brace_spans",
    "brace_sub",
    "build_owned_lines",
    "comment_open_after",
    "consume",
    "content_class_for",
    "context_row",
    "cross_sprint_ref_problems",
    "dep_text",
    "derived_cross_sprint_refs",
    "estimate_tokens",
    "extract_body",
    "fence_step",
    "field_sub",
    "footer_separator",
    "h_derived",
    "h_field",
    "header_cells",
    "heading_text",
    "int_deps",
    "is_int",
    "is_number",
    "is_outputs_path",
    "layers",
    "lint_command",
    "lookup",
    "m_intersection",
    "m_ordering",
    "m_rows",
    "m_sprint_criteria",
    "m_sprint_rows",
    "m_tracking",
    "m_writeset_total",
    "m_writesets",
    "names_absent_file",
    "norm",
    "norm_heading",
    "o_intersection",
    "o_layers",
    "o_required_context",
    "o_surface",
    "o_surface_total",
    "o_task_files",
    "optional_headings",
    "output_phrase",
    "passthrough",
    "plan_paths",
    "process",
    "r_step_rows",
    "rc_kind",
    "read_lf",
    "render_all",
    "render_doc",
    "resolution_forms",
    "resolution_gaps",
    "role_cell",
    "role_column",
    "role_for",
    "role_key",
    "row_cell",
    "row_forms",
    "row_role",
    "s_session_block",
    "s_session_rows",
    "s_writeset_rows",
    "self_row",
    "session_dir",
    "session_id",
    "session_total",
    "sized_row",
    "skel_line",
    "split_row_cells",
    "split_sections",
    "sprint_dir",
    "sprint_plan_path",
    "sprint_total",
    "sprint_write_set",
    "sprint_writeback",
    "strip_comments",
    "strip_plain_comments",
    "sub_line",
    "t_context_rows",
    "t_cross_sprint_refs",
    "t_depends",
    "t_output",
    "t_subtotal",
    "table_header",
    "table_run",
    "task_filename",
    "task_id",
    "task_rows",
    "write_paths",
    "write_tree",
]

# check-headings grades a scaffolding Master Plan against its own template. The extra key lives in a
# heading-only map because render, plan_preflight and its test iterate TEMPLATE_FILES and must not see it.
HEADING_TEMPLATE_FILES = {**TEMPLATE_FILES, "scaffolding-master": "scaffolding-master-plan.md"}
SCAFFOLDING_MASTER_RE = re.compile(r"^\*\*Type:\*\* Execution Plan \(scaffolded from Discovery\)", re.MULTILINE)
AGENTS = ("Opus", "Sonnet", "Haiku")
MODES = ("DIRECT", "DELEGATED")
NAME_RE = re.compile(r"^[A-Z][A-Za-z0-9]*$")
ABBREV_RE = re.compile(r"^[A-Z][A-Z0-9]{1,5}$")
# The names that make a folder a plan folder. `file_kind` matches any `-Master-Plan.md` ending.
PLAN_MASTER_RE = re.compile(r"^(?:Meta-)?[A-Z][A-Z0-9]{1,5}(?:-META)?-Master-Plan\.md$")

SCHEMA = {
    "plan": ({"plan_name", "abbrev", "created", "ordering", "sprints"},
             {"token_saver", "resolves", "requirements", "prerequisite_for", "parallel_pairs",
              "dependencies", "decisions", "optional_sections"}),
    "sprint": ({"number", "name", "purpose", "sessions"}, {"optional_sections"}),
    "session": ({"number", "name", "objective", "mode", "prerequisite", "tasks"},
                {"optional_sections"}),
    "task": ({"number", "name", "title", "agent", "estimate_k", "depends_on",
              "outputs", "required_context"},
             {"token_budget", "cross_sprint_refs", "blind_to", "runs_in", "optional_sections"}),
    "rc:path": ({"priority", "path", "kib", "tokens_k", "purpose"}, {"kind"}),
    "rc:span": ({"kind", "priority", "path", "span", "kib", "tokens_k", "purpose"}, set()),
    "rc:command": ({"kind", "priority", "command", "lines", "bytes", "kib", "tokens_k", "purpose"}, set()),
    "dependencies": ({"dependency", "required_for", "status"}, set()),
    "decisions": ({"id", "decision", "rationale"}, set()),
}


def unmasked_braces(text):
    """Brace names that survive outside FILL markers, callouts, fences and the skeleton fence."""
    hits, depth, skel = [], (), False
    for ln in text.split("\n"):
        if skel:
            skel = ln.strip() != "```"
            continue
        if not depth and ln.startswith("```markdown"):
            skel = True
            continue
        if ln.startswith("## "):
            depth = ()
        if depth or ln.startswith(("```", "| Source Task |")) or ln.lstrip().startswith(">"):
            depth = fence_step(ln, depth)
            continue
        cleaned = re.sub(r"<!-- FILL: \{.+?\} -->", "", ln)
        # Layer-member sets such as {1, 2} are the rendered notation of the dispatch layers, not placeholders.
        hits.extend(inner for _a, _b, inner in brace_spans(cleaned)
                    if not re.fullmatch(r"\d+(, \d+)*", inner) and not RUNTIME_NAME_RE.fullmatch(norm(inner)))
    return hits


# ---------------------------------------------------------------- spec lint

def _keys(obj, kind, where, errors):
    if not isinstance(obj, dict):
        errors.append(f"{where}: expected an object, got {json.dumps(obj, ensure_ascii=False)}")
        return False
    required, optional = SCHEMA[kind]
    for k in sorted(required - obj.keys()):
        errors.append(f"{where}: missing required key '{k}'")
    for k in sorted(obj.keys() - required - optional):
        errors.append(f"{where}: unknown key '{k}' (the spec is metadata only and declares no headings)")
    return not (required - obj.keys())


def _name(obj, key, where, errors):
    if not NAME_RE.match(str(obj.get(key, ""))):
        errors.append(f"{where}: '{key}' must be PascalCase letters and digits, got {json.dumps(obj.get(key))}")


def _list_of(obj, key, where, errors, what, item_ok=None, nonempty=False):
    """Check that obj[key] (default []) is a list whose items pass item_ok; quote the value when not."""
    value = obj.get(key, [])
    if (not isinstance(value, list) or (nonempty and not value)
            or (item_ok is not None and not all(item_ok(v) for v in value))):
        errors.append(f"{where}: '{key}' must be {what}, got {json.dumps(value, ensure_ascii=False)}")
        return False
    return True


def _number(obj, label, where, errors, taken):
    """An integer `number`, unique among its siblings (a duplicate gives two files one path)."""
    n = obj["number"]
    if not is_int(n):
        errors.append(f"{where}: 'number' must be an integer, got {json.dumps(n, ensure_ascii=False)}")
        return
    if n in taken:
        errors.append(f"{where}: duplicate {label} number {n}; each {label} needs its own number, "
                      "or two rendered files share one path")
    taken.add(n)


def _pairs(spec, numbers, errors):
    if not _list_of(spec, "parallel_pairs", "plan", errors, "a list of [sprint number, sprint number] pairs"):
        return
    for pair in spec.get("parallel_pairs", []):
        # Element types first: set() over an unhashable element would raise, not report.
        ok = (isinstance(pair, list) and len(pair) == 2 and all(is_int(n) for n in pair)
              and pair[0] != pair[1] and set(pair) <= numbers)
        if not ok:
            errors.append(f"plan.parallel_pairs: {json.dumps(pair, ensure_ascii=False)} is not a pair of "
                          "two different declared sprint numbers")


def _optional(obj, kinds, opt, where, errors):
    if not _list_of(obj, "optional_sections", where, errors, "a list of section names",
                    item_ok=lambda v: isinstance(v, str)):
        return
    allowed = set().union(*(opt[k] for k in kinds))
    for name in obj.get("optional_sections", []):
        if name not in allowed:
            errors.append(f"{where}: optional_sections entry {json.dumps(name)} is not an OPTIONAL "
                          f"section of {' or '.join(TEMPLATE_FILES[k] for k in kinds)}")


def lint_spec(spec, templates_dir=DEFAULT_TEMPLATES, project_root=None):
    """Return a list of error strings; an empty list means the spec renders."""
    errors = []
    root = Path(project_root) if project_root else Path.cwd()
    opt = optional_headings(templates_dir)
    if not _keys(spec, "plan", "plan", errors):
        return errors
    if not ABBREV_RE.match(str(spec["abbrev"])):
        errors.append(f"plan: 'abbrev' must be 2-6 of A-Z and 0-9, letter first, got {json.dumps(spec['abbrev'])}")
    if not DATE_RE.match(str(spec["created"])):
        errors.append(f"plan: 'created' must be YYYY-MM-DD, got {json.dumps(spec['created'])}")
    req = spec.get("requirements", DEFAULTS["requirements"])
    if not (isinstance(req, str) and req.strip() and len(req.splitlines()) == 1):
        errors.append("plan: 'requirements' must be one line of text, the path of the requirements copy "
                      f"or \"none\", got {json.dumps(req, ensure_ascii=False)}")
    _optional(spec, ("master",), opt, "plan", errors)
    for key in ("dependencies", "decisions"):
        if _list_of(spec, key, "plan", errors, "a list of rows"):
            for k, row in enumerate(spec.get(key, [])):
                _keys(row, key, f"plan.{key}[{k}]", errors)
    if not _list_of(spec, "sprints", "plan", errors, "a list of sprints"):
        return errors
    numbers = {s["number"] for s in spec["sprints"] if isinstance(s, dict) and is_int(s.get("number"))}
    _pairs(spec, numbers, errors)
    sprint_numbers = set()
    for si, sp in enumerate(spec["sprints"]):
        sw = f"sprint[{si}]"
        if not _keys(sp, "sprint", sw, errors):
            continue
        _number(sp, "sprint", sw, errors, sprint_numbers)
        _name(sp, "name", sw, errors)
        _optional(sp, ("sprint",), opt, sw, errors)
        if not _list_of(sp, "sessions", sw, errors, "a list of sessions"):
            continue
        session_numbers = set()
        for ei, se in enumerate(sp["sessions"]):
            ew = f"{sw}.session[{ei}]"
            if not _keys(se, "session", ew, errors):
                continue
            _number(se, "session", ew, errors, session_numbers)
            _name(se, "name", ew, errors)
            _optional(se, ("orchestration", "recovery"), opt, ew, errors)
            if se["mode"] not in MODES:
                errors.append(f"{ew}: 'mode' must be DIRECT or DELEGATED, got {json.dumps(se['mode'])}")
            if _list_of(se, "tasks", ew, errors, "a list of tasks"):
                _lint_tasks(se["tasks"], ew, opt, root, errors)
    return errors


def _lint_tasks(tasks, ew, opt, root, errors):
    seen, task_numbers = set(), set()
    for ti, t in enumerate(tasks):
        tw = f"{ew}.task[{ti}]"
        ok = _keys(t, "task", tw, errors)
        if isinstance(t, dict) and is_int(t.get("number")) and not ok:
            seen.add(t["number"])
        if not ok:
            continue
        _number(t, "task", tw, errors, task_numbers)
        _name(t, "name", tw, errors)
        if str(t["title"]).lstrip().startswith(f"{t['name']}:"):
            errors.append(
                f"{tw}: 'title' repeats the task name {json.dumps(t['name'] + ':')}; "
                f"the task tables render '{{name}}: {{title}}', so drop the prefix from the title, "
                f"got {json.dumps(t['title'], ensure_ascii=False)}"
            )
        _optional(t, ("task",), opt, tw, errors)
        runs_in = t.get("runs_in")
        if runs_in is not None and not (isinstance(runs_in, str) and RUNS_IN_RE.match(runs_in)):
            errors.append(
                f"{tw}: 'runs_in' must read \"main session, because step {{n}} {{cause}}\" with a cause of "
                f"{', '.join(RUNS_IN_CAUSES)}, got {json.dumps(runs_in, ensure_ascii=False)}"
            )
        for key, sample in (("blind_to", "01, census:{name}"), ("token_budget", "~40K (exception: none)")):
            value = t.get(key)
            if value is not None and not (isinstance(value, str) and value.strip() and value.splitlines() == [value]):
                errors.append(
                    f"{tw}: '{key}' must be a one-line string such as \"{sample}\", "
                    f"got {json.dumps(value, ensure_ascii=False)}"
                )
        if t["agent"] not in AGENTS:
            errors.append(f"{tw}: 'agent' must be Opus, Sonnet or Haiku, got {json.dumps(t['agent'])}")
        if not is_number(t["estimate_k"]):
            errors.append(f"{tw}: 'estimate_k' must be a number, got {json.dumps(t['estimate_k'])}")
        _list_of(t, "outputs", tw, errors, "a non-empty list of non-empty path strings",
                 item_ok=lambda v: isinstance(v, str) and bool(v.strip()), nonempty=True)
        if _list_of(t, "depends_on", tw, errors, "a list of task numbers (integers) and literal strings",
                    item_ok=lambda v: is_int(v) or isinstance(v, str)):
            for d in int_deps(t):
                if d not in seen:
                    errors.append(f"{tw}: depends_on {d} is not an earlier task of this session")
        if is_int(t["number"]):
            seen.add(t["number"])
        if _list_of(t, "required_context", tw, errors, "a list of Required Context rows"):
            found = len(errors)
            for ri, row in enumerate(t["required_context"]):
                _lint_rc_row(row, f"{tw}.required_context[{ri}]", root, errors)
            if len(errors) == found:
                _lint_cross_sprint_refs(t, tw, errors)


def _lint_cross_sprint_refs(task, where, errors):
    """The extra Cross-Sprint Refs paths of a task whose rows linted clean."""
    if "cross_sprint_refs" not in task:
        return
    if not _list_of(task, "cross_sprint_refs", where, errors, "a list of Required Context paths",
                    item_ok=lambda v: isinstance(v, str) and bool(v.strip()) and "`" not in v):
        return
    reasons = {
        "sprint folder": "which sits under a Sprint-NN folder: the build derives this plan's, and another "
                         "plan's sprint is no sprint of this one; delete the entry",
        "unread": "which no required_context row names; list a file the task reads, and keep a producer's "
                  "Task ID in depends_on",
    }
    for entry, reason in cross_sprint_ref_problems(task):
        errors.append(f"{where}: cross_sprint_refs names {json.dumps(entry, ensure_ascii=False)}, {reasons[reason]}")


def _lint_rc_row(row, where, root, errors):
    quoted = json.dumps(row, ensure_ascii=False)
    kind = rc_kind(row)
    if f"rc:{kind}" not in SCHEMA:
        errors.append(f"{where}: Required Context row kind must be path, span or command: {quoted}")
        return
    required, optional = SCHEMA[f"rc:{kind}"]
    missing, unknown = sorted(required - row.keys()), sorted(row.keys() - required - optional)
    if missing or unknown:
        detail = "; ".join(filter(None, [missing and f"missing {', '.join(missing)}",
                                         unknown and f"unknown {', '.join(unknown)}"]))
        errors.append(f"{where}: Required Context {kind} row is malformed ({detail}): {quoted}")
        return
    for key in ("kib", "tokens_k"):
        if not is_number(row[key]):
            errors.append(f"{where}: Required Context '{key}' must be a number, got "
                          f"{json.dumps(row[key], ensure_ascii=False)}: {quoted}")
    if kind in ("path", "span"):
        if not isinstance(row["path"], str) or not row["path"].strip():
            errors.append(f"{where}: Required Context 'path' must be a non-empty string: {quoted}")
            return
        reason = prose_reason(row["path"], root)
        if reason:
            errors.append(f"{where}: Required Context path is prose, not a path ({reason}); a command's "
                          f"output belongs in a kind \"command\" row: {quoted}")


def prose_reason(path, root):
    """Why a path cell is prose, or None when it reads as a path (the prose rule in the module docstring).

    Only a value of two or more whitespace-separated words can be prose. Such a
    value is prose when it has no path separator and no extension, or when
    `unresolved_reason` classes it as not a path. A one-word value is always a
    path: `Makefile`, `src/orchard/` and `src/output_writer.py` all pass.
    """
    if len(path.split()) < 2:
        return None
    if not re.search(r"[/\\]", path) and not Path(path).suffix:
        return "words with no path separator and no extension"
    reason = unresolved_reason(path, root)
    return reason if reason.startswith("not a path") else None


# ---------------------------------------------------------------- name caps

# A PascalCase word: an acronym run, a capital with its lower-case tail, or a digit run.
NAME_WORD_RE = re.compile(r"[A-Z]+(?![a-z])[0-9]*|[A-Z][a-z0-9]*|[0-9]+")
DEFAULT_NAME_CAPS = {"folder_max": 40, "file_max": 80, "path_max": 160}


def fit_name(name, room):
    """`name` cut to at most `room` characters, on a PascalCase word boundary when a whole word fits."""
    if len(name) <= room:
        return name
    words = NAME_WORD_RE.findall(name)
    if "".join(words) != name:
        words = []
    kept = ""
    for word in words:
        if len(kept) + len(word) > room:
            break
        kept += word
    return kept or name[:max(room, 0)]


def load_name_caps(config_path):
    """(caps, error): the `plan_names` caps of a config file, or the defaults when no path is given.

    An unreadable config returns the defaults and a one-line reason, so the caller can say so.
    """
    if not config_path:
        return dict(DEFAULT_NAME_CAPS), None
    import config_loader
    try:
        # A config the YAML parser rejects raises its own error type, and load_config exits the
        # process on some bad shapes. The caps are optional, so every failure reads as "defaults",
        # and the build's own gates report the broken config.
        config = config_loader.load_config(config_path=Path(config_path))
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        # A ValueError's text says what to do, such as which command installs PyYAML.
        detail = f": {exc}" if isinstance(exc, ValueError) else ""
        return dict(DEFAULT_NAME_CAPS), f"cannot read plan_names from {config_path} ({type(exc).__name__}{detail}); the default caps apply"
    return config_loader.get_plan_names_config(config), None


def load_render_config(config_path):
    """The project config dict the render receives, or None when there is no path or it cannot be read.

    `load_name_caps` reads the same file and reports why it cannot be read, so this read prints nothing.
    """
    if not config_path:
        return None
    import config_loader
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            return config_loader.load_config(config_path=Path(config_path))
    except (Exception, SystemExit):  # noqa: BLE001
        return None


def config_root(config_path):
    """The project root a config file names, or None when there is no path or it cannot be read.

    `load_name_caps` reads the same file and reports why it cannot be read, so this read prints nothing.
    """
    if not config_path:
        return None
    import config_loader
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            return config_project_root(config_loader.load_config(config_path=Path(config_path)))
    except (Exception, SystemExit):  # noqa: BLE001
        return None


def _spec_strings(value, skip="name"):
    """Every string of a spec, leaving out the values of `skip` keys (the Name parts themselves)."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            if key != skip:
                yield from _spec_strings(item, skip)
    elif isinstance(value, list):
        for item in value:
            yield from _spec_strings(item, skip)


def cap_spec_names(spec, caps):
    """(copy of the spec with every over-cap Name part cut, NOTE lines, error lines).

    The spec must already pass `lint_spec`. A sprint or session Name keeps
    `Sprint-NN-<Name>` or `Session-NN-<Name>` inside `folder_max`. A task Name keeps
    `<ABBR>-SNN-NN-NN-<Agent>-<Name>.md` inside `file_max`. Each cut is on a PascalCase word
    boundary. A cut leaves a spec string that still names the old text, so each such string is
    reported. A cap with no room for even one character is an error, and nothing is cut then.
    """
    out = copy.deepcopy(spec)
    strings = list(_spec_strings(spec))
    notes, errors = [], []

    def cut(obj, where, head, tail, limit, label):
        room = limit - len(head) - len(tail)
        if room < 1:
            errors.append(f"{where}: {label}_max {limit} leaves no room for a Name after '{head}'")
            return
        old = obj["name"]
        new = fit_name(old, room)
        if new == old:
            return
        notes.append(f"{where}: name {old} cut to {new} ({len(new)} of {room} characters; {label}_max {limit})")
        stale = sum(1 for s in strings if f"{head}{old}{tail}" in s)
        if stale:
            notes.append(f"{where}: {stale} spec value(s) still name {head}{old}{tail}; change them to {head}{new}{tail}")
        obj["name"] = new

    for sprint in out["sprints"]:
        cut(sprint, f"sprint {sprint['number']:02d}", f"Sprint-{sprint['number']:02d}-", "",
            caps["folder_max"], "folder")
        for session in sprint["sessions"]:
            where = f"sprint {sprint['number']:02d} session {session['number']:02d}"
            cut(session, where, f"Session-{session['number']:02d}-", "", caps["folder_max"], "folder")
            for task in session["tasks"]:
                head = f"{task_id(out, sprint, session, task)}-{task['agent']}-"
                cut(task, f"{where} task {task['number']:02d}", head, ".md", caps["file_max"], "file")
    return out, notes, errors


def repo_prefix(out_dir, root=None):
    """(the plan folder's path from the project root with forward slashes, whether it could be measured).

    The root is the working directory unless given. An output folder outside it cannot be measured,
    and the prefix is then empty, so only the path inside the plan folder is counted.
    """
    base = Path(root).resolve() if root else Path.cwd().resolve()
    try:
        rel = Path(out_dir).resolve().relative_to(base).as_posix()
    except ValueError:
        return "", False
    return ("" if rel == "." else rel), True


def over_cap_paths(paths, prefix, cap):
    """[(path from the project root, its length)] for each path longer than `cap` characters."""
    base = prefix.strip("/")
    full = [f"{base}/{p}" if base else p for p in paths]
    return [(p, len(p)) for p in full if len(p) > cap]


def path_cap_lines(paths, out_dir, caps):
    """PATH-CAP lines for every path over `path_max` once joined to the plan folder, and the summary line."""
    prefix, measured = repo_prefix(out_dir)
    hits = over_cap_paths(paths, prefix, caps["path_max"])
    lines = [f"PATH-CAP: {p} is {n} characters, over the {caps['path_max']} cap" for p, n in hits]
    if lines:
        where = "from the project root" if measured else "inside the plan folder only, because --out is outside the project root"
        lines.append(f"REFUSED: {len(hits)} generated path(s) are over the path cap, measured {where}. "
                     "Fix: shorten a sprint, session or task Name in the spec, or pass a shorter --out folder.")
    return lines


# ---------------------------------------------------------------- heading conformance

def file_kind(name):
    n = name.replace("\\", "/").rsplit("/", 1)[-1]
    for suffix, kind in (("-Master-Plan.md", "master"), ("-Sprint-Plan.md", "sprint"),
                         ("-Orchestration.md", "orchestration"), ("-Recovery.md", "recovery")):
        if n.endswith(suffix):
            return kind
    return "task" if TASK_FILE_RE.search(n) else None


def heading_pattern(heading):
    """Exact text, or a regex when the template heading carries a placeholder (an instance heading)."""
    spans = brace_spans(heading)
    if not spans:
        return heading
    parts, pos = [], 0
    for a, b, _inner in spans:
        parts.append(re.escape(heading[pos:a]) + ".+?")
        pos = b
    parts.append(re.escape(heading[pos:]))
    return re.compile("".join(parts) + r"\Z")


def template_heading_sets(templates_dir=DEFAULT_TEMPLATES):
    """Per kind: (ordered template H2 patterns, catch-all heading = the template's last H2)."""
    out = {}
    for kind, fname in HEADING_TEMPLATE_FILES.items():
        _pre, secs = split_sections(extract_body(Path(templates_dir) / fname))
        heads = [norm_heading(s[0]) for s in secs]
        out[kind] = ([heading_pattern(h) for h in heads], heads[-1])
    return out


def _matches(heading, patterns):
    return any(p == heading if isinstance(p, str) else p.match(heading) for p in patterns)


def _fence_closes_later(lines, k, depth):
    """Whether the fence open at line k returns to an empty stack on some later line."""
    for ln in lines[k + 1:]:
        depth = fence_step(ln, depth)
        if not depth:
            return True
    return False


def check_text(text, patterns, catch_all):
    """Return (H2 count, stray H2 list). Fence-aware; a template H2 inside a stuck fence resyncs it.

    A fence is stuck when it never closes later in the file. A template H2 inside
    a fence that does close is fence content (a pasted example), so it leaves the
    depth alone and the fence's own closing line still closes it.
    """
    count, strays, depth, after = 0, [], (), False
    lines = text.replace("\r\n", "\n").split("\n")
    for k, ln in enumerate(lines):
        if ln.startswith("## "):
            h = norm_heading(ln)
            if depth and (not _matches(h, patterns) or _fence_closes_later(lines, k, depth)):
                continue
            depth = ()
            count += 1
            if after or not _matches(h, patterns):
                strays.append(h)
            if h == catch_all:
                after = True
            continue
        depth = fence_step(ln, depth)
    return count, strays


def collect_plan_files(paths):
    """Each file path as given, and the `*.md` files of each folder.

    A folder's walk skips `Outputs/` and every plan nested in another plan's folder.
    """
    files = []
    for p in map(Path, paths):
        if p.is_dir():
            files.extend(_outside_nested_plans(
                [f for f in sorted(p.rglob("*.md")) if "Outputs" not in f.relative_to(p).parts]))
        else:
            files.append(p)
    return files


def _outside_nested_plans(files):
    """`files` without the trees of nested plans.

    A folder that holds an `{Abbrev}-Master-Plan.md` or an `{Abbrev}-META-Master-Plan.md`
    is a plan folder. A plan folder below another one is nested, as a fixture tree is.
    A plan's own `Exec-` or `Meta-` child is a half of it, not a nested plan. A folder
    with no Master Plan nests nothing. A file that only ends like a Master Plan does not
    count, so it cannot hide the session that holds it.
    """
    plans = {f.parent for f in files if PLAN_MASTER_RE.match(f.name)}
    nested = {folder for folder in plans
              if not plans.isdisjoint(folder.parents)
              and not (folder.parent in plans and folder.name.startswith((EXEC_DIR_PREFIX, META_DIR_PREFIX)))}
    return [f for f in files if nested.isdisjoint(f.parents)]


def check_headings(paths, templates_dir=DEFAULT_TEMPLATES):
    """Per file: {path, kind, h2, stray}; kind None means the name is not a plan file (skipped)."""
    sets = template_heading_sets(templates_dir)
    results = []
    for f in collect_plan_files(paths):
        kind = file_kind(str(f))
        if kind is None:
            results.append({"path": str(f), "kind": None, "h2": 0, "stray": []})
            continue
        text = read_lf(f)
        if kind == "master" and SCAFFOLDING_MASTER_RE.search(text):
            kind = "scaffolding-master"
        count, strays = check_text(text, *sets[kind])
        results.append({"path": str(f), "kind": kind, "h2": count, "stray": strays})
    return results


SCOPE_CLAUSE = "Execute ONLY"
DELEGATED_MODE_RE = re.compile(r"^\*\*Mode:\*\* DELEGATED\b", re.MULTILINE)


def check_scope_lines(paths):
    """Per DELEGATED Orchestration file: {path, count}; the clause must occur exactly once."""
    results = []
    for f in collect_plan_files(paths):
        if file_kind(str(f)) != "orchestration":
            continue
        text = read_lf(f)
        if DELEGATED_MODE_RE.search(text):
            results.append({"path": str(f), "count": text.count(SCOPE_CLAUSE)})
    return results


# ---------------------------------------------------------------- CLI

def load_spec(path):
    try:
        return json.loads(Path(path).read_bytes().decode("utf-8")), None
    # ValueError covers UnicodeDecodeError, JSONDecodeError and the integer digit limit;
    # RecursionError covers nesting deeper than the interpreter's recursion limit.
    except (OSError, ValueError, RecursionError) as exc:
        return None, f"cannot read spec {path}: {exc}"


# Every error class a malformed spec value can raise inside render_all (LookupError covers KeyError
# and IndexError, ArithmeticError covers a zero division).
SPEC_VALUE_ERRORS = (ArithmeticError, AssertionError, AttributeError, LookupError, StopIteration,
                     TypeError, ValueError)


def cmd_render(args):
    spec, err = load_spec(args.spec)
    if err:
        print(f"REFUSED: {err}. Fix: pass a readable UTF-8 JSON spec.")
        return 2
    root = config_root(args.config)
    errors = lint_spec(spec, args.templates, root)
    if errors:
        for e in errors:
            print(f"LINT: {e}")
        print(f"REFUSED: {len(errors)} spec lint error(s). Fix: correct the spec, then re-run "
              f"`scaffold_plan.py lint-spec --spec {args.spec}` until it prints `lint=clean`.")
        return 2
    out = Path(args.out)
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        print(f"REFUSED: {out} exists and is not an empty folder. Fix: pass a new or empty --out folder; "
              "the renderer never overwrites plan files.")
        return 2
    caps, cap_note = load_name_caps(args.config)
    spec, notes, cap_errors = cap_spec_names(spec, caps)
    for line in filter(None, [cap_note, *notes]):
        print(f"NOTE: {line}")
    if cap_errors:
        for e in cap_errors:
            print(f"LINT: {e}")
        print(f"REFUSED: {len(cap_errors)} name cap error(s). Fix: raise the cap in the config's plan_names block.")
        return 2
    try:
        files, _rec = render_all(spec, args.templates, date=args.date, project_root=root, plan_dir=out,
                                 config=load_render_config(args.config))
    except SPEC_VALUE_ERRORS as exc:  # defence in depth: lint_spec should reject any spec that fails here
        reason = " ".join(f"{type(exc).__name__}: {exc}".split())
        print(f"REFUSED: the render failed on a lint-clean spec ({reason}). Fix: correct the spec; "
              "lint-spec did not catch this case.")
        return 2
    over = path_cap_lines(list(files), out, caps)
    if over:
        print("\n".join(over))
        return 2
    write_tree(files, out)
    fills = sum(t.count("<!-- FILL: ") for t in files.values())
    leaked = {rel: unmasked_braces(t) for rel, t in files.items() if rel.endswith(".md")}
    leaked = {rel: names for rel, names in leaked.items() if names}
    print(f"rendered {len(files)} files to {out}; fill_markers={fills}; surviving_placeholders="
          f"{sum(len(v) for v in leaked.values())}")
    for rel, names in leaked.items():
        print(f"SURVIVING: {rel}: {', '.join(names)}")
    return 1 if leaked else 0


def cmd_lint(args):
    spec, err = load_spec(args.spec)
    if err:
        print(f"ERROR: {err}")
        return 2
    errors = lint_spec(spec, args.templates, config_root(args.config))
    for e in errors:
        print(f"LINT: {e}")
    if not errors:
        caps, cap_note = load_name_caps(args.config)
        _capped, notes, cap_errors = cap_spec_names(spec, caps)
        for line in filter(None, [cap_note, *notes]):
            print(f"NOTE: {line}")
        errors = cap_errors
        for e in errors:
            print(f"LINT: {e}")
    print("lint=clean" if not errors else f"lint_errors={len(errors)}")
    return 1 if errors else 0


def cmd_check(args):
    missing = [p for p in args.paths if not Path(p).exists()]
    if missing:
        print(f"ERROR: no such path: {', '.join(missing)}")
        return 2
    results = check_headings(args.paths, args.templates)
    total = 0
    for r in results:
        if r["kind"] is None:
            print(f"{r['path']}: skip (not a plan file name)")
            continue
        total += len(r["stray"])
        tail = "; ".join(r["stray"])
        print(f"{r['path']}: kind={r['kind']} h2={r['h2']} stray={len(r['stray'])}" + (f" [{tail}]" if tail else ""))
    print(f"stray_h2={total} files={sum(1 for r in results if r['kind'])}")
    return 1 if total else 0


def cmd_scope_line(args):
    missing = [p for p in args.paths if not Path(p).exists()]
    if missing:
        print(f"ERROR: no such path: {', '.join(missing)}")
        return 2
    results = check_scope_lines(args.paths)
    misses = 0
    for r in results:
        ok = r["count"] == 1
        misses += 0 if ok else 1
        print(f"{r['path']}: kind=orchestration scope_line={r['count']}" + ("" if ok else " MISS"))
    print(f"scope_line_misses={misses} files={len(results)}")
    return 1 if misses else 0


def cmd_writeback(args):
    """Apply `sprint_writeback` to a plan folder on disk, the path a hand-filled scaffold takes."""
    root = Path(args.dir)
    found = [p for p in root.rglob("*.md") if "Outputs" not in p.relative_to(root).parts] if root.is_dir() else []
    found = _outside_nested_plans(found)
    masters = [p for p in found if p.parent == root and PLAN_MASTER_RE.match(p.name)]
    if len(masters) != 1:
        print(f"REFUSED: {args.dir} holds {len(masters)} Master Plan files at its top level. "
              "Fix: pass the plan folder that holds exactly one.")
        return 2
    halves = {p.parent for p in found if PLAN_MASTER_RE.match(p.name)}  # the root and its own Exec- or Meta- half
    changed, notes, findings, sprints = {}, [], [], 0
    for half in sorted(halves):  # each Sprint Plan reads the register of the plan half that holds it
        held = [p for p in found if next((f for f in (p.parent, *p.parents) if f in halves), None) == half]
        own = sorted(p for p in held if p.name.endswith("-Sprint-Plan.md"))
        # The task files and Orchestrations take the derived Depends On entries.
        sessions = sorted(p for p in held if p.name.endswith("-Orchestration.md") or TASK_FILE_RE.search(p.name))
        master = min(p for p in found if p.parent == half and PLAN_MASTER_RE.match(p.name))
        register = sorted((p for p in found if p.parent == half and "-Master-Plan" in p.name),
                          key=lambda p, m=master: (p != m, p.name))
        files = {p.relative_to(root).as_posix(): p.read_bytes().decode("utf-8")
                 for p in [*register, *own, *sessions]}
        new, half_notes, half_findings = sprint_writeback(files, re.sub(r"^Meta-|(?:-META)?-Master-Plan\.md$", "", master.name))
        changed.update({rel: text for rel, text in new.items() if text != files[rel]})
        notes, findings, sprints = notes + half_notes, findings + half_findings, sprints + len(own)
    for line in notes + findings:
        print(line)
    if findings:  # write nothing, so the repair still has the rows the tables held
        print(f"writeback changed=0 sprint_plans={sprints} findings={len(findings)}: no file written. "
              "Fix: repair each finding, then run this command again.")
        return 1
    for rel, text in changed.items():
        (root / rel).write_text(text, encoding="utf-8", newline="")
    print(f"writeback changed={len(changed)} sprint_plans={sprints} findings=0")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Render, lint and check plan skeletons from the plan templates.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("render", help="render the plan tree from a spec")
    r.add_argument("--spec", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--templates", default=str(DEFAULT_TEMPLATES))
    r.add_argument("--date", help="YYYY-MM-DD for every date placeholder (default: the spec's created)")
    r.add_argument("--config", help="the project config: its plan_names block sets the name caps and its project is the root "
                   "(default: the shipped caps and the working directory)")
    s = sub.add_parser("lint-spec", help="validate a spec")
    s.add_argument("--spec", required=True)
    s.add_argument("--templates", default=str(DEFAULT_TEMPLATES))
    s.add_argument("--config", help="the project config: its plan_names block sets the name caps and its project is the root "
                   "(default: the shipped caps and the working directory)")
    c = sub.add_parser("check-headings", help="report H2 headings outside the template set")
    c.add_argument("paths", nargs="+", metavar="PATH")
    c.add_argument("--templates", default=str(DEFAULT_TEMPLATES))
    k = sub.add_parser("check-scope-line", help="report DELEGATED Orchestrations without exactly one Execute ONLY clause")
    k.add_argument("paths", nargs="+", metavar="PATH")
    w = sub.add_parser("writeback", help="write the Sprint Plan Deliverables totals and Contract Keys rows, and the "
                   "cross-session and cross-sprint Depends On entries, of a filled plan")
    w.add_argument("--dir", required=True, help="the plan folder that holds the Master Plan")
    args = ap.parse_args(argv)
    if args.cmd == "writeback":
        return cmd_writeback(args)
    if args.cmd == "render":
        if args.date and not DATE_RE.match(args.date):
            print(f"REFUSED: --date {args.date} is not YYYY-MM-DD. Fix: pass a date such as 2026-01-31.")
            return 2
        return cmd_render(args)
    if args.cmd == "lint-spec":
        return cmd_lint(args)
    if args.cmd == "check-scope-line":
        return cmd_scope_line(args)
    return cmd_check(args)


if __name__ == "__main__":
    sys.exit(main())
