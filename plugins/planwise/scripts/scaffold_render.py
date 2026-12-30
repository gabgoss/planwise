"""Render engine of the plan skeleton: the template readers, the line handlers and the tree writer.

This module turns the plan templates and one metadata-only JSON spec into the text of every
plan file. It reads the templates, substitutes metadata, derives the tables a spec can compute,
and turns every remaining prose placeholder into a FILL marker. `render_all` returns the files
as a path-to-text map, and `write_tree` writes that map into a plan folder.

The module is a library. `scaffold_plan.py` holds the command line and the spec lint, and it
re-exports every name defined here, so a caller that reads `scaffold_plan.<name>` keeps
working. This module imports nothing from `scaffold_plan`.

Rendering rules: the body is the text between a template's first ```markdown
line and its last fence line, so reference text after the closing fence (the
recovery template's status-value tables) is never rendered. HTML comments on
plain lines are stripped, except a trailing single-line REQUIRED, OPTIONAL or
CONDITIONAL marker and the pairs of version 2. `render_blocks.py` then drops each block whose mark
says that the document does not need it. A block without a mark stops the render of version 2. Callouts, fenced code and the spawn-prompt skeleton fence
pass through unchanged, comments included (the skeleton keeps only its Abbrev,
XX and YY substitutions). A comment that opens on a plain line is stripped up
to its close, even across a line that looks like a callout or a fence.
A template line whose braces open past its end is joined with the next lines
until they balance, and a field handler then rewrites the whole joined span.
Fence state is a stack of open backtick-run lengths: a fence line with an info
string opens a level, a bare fence line closes one (or opens one on an empty
stack), and a run shorter than the innermost open run is content. Every H2
section starts on an empty stack, so an odd fence count cannot spread past its
own section.

The typed fields: `render_all(..., fields=<merged spec>)` gives each environment `typed_plan`,
`typed_sprint`, `typed_session` and `typed_task`, the typed objects beside the plain `spec`,
`sprint`, `session` and `task`, matched by number. They are None without the argument. `version`
is 1 or 2, by `version_of` for the session, and for the Master Plan and a Sprint Plan by the plan. `holds` has the names of the conditions
of `plan_conditions.py` that hold for a document of version 2.
A handler reads the typed objects only when `version` is 2, and it returns None when a field is
missing, so the author marker stays. The task lists of `spec` hold typed outputs then, so a
handler reads outputs with `output_entries` of `render_rows.py`.

A document of version 2 keeps the comments `<!-- from: <name> -->` and `<!-- /from: <name> -->`
of its template. A handler for a whole pair matches the first one, takes the lines with
`read_pair` of `render_rows.py` and prints both comments again. A pair inside a callout or a
fence reaches no handler. `render_rows.py` holds what the handlers of every script share.

The handlers stand in one script per subject, and each script gives a list of its own for a document: `render_reads.py` (the
reading list), `render_rules.py` (pasted rules), `render_checks.py` (verification commands), `render_parts.py` (outputs and
deliverables), `render_steps.py`, `render_criteria.py`, `render_acceptance.py`, `render_closing.py` (the files that a close
changes), `render_totals.py`, `render_links.py` (links, dates and change logs), `render_signoff.py` (the Sprint Signoff),
`render_claims.py`, `render_window.py`, `render_shared.py`, `render_readers.py` and `render_tables.py`. `render_blocks.py` says
which template blocks a document keeps. `render_prompt.py` fills the spawn prompt, and `render_writeback.py` writes the lines of
a Sprint Plan that the build itself owns. This module joins the lists and holds `render_all`.
"""

import copy
import os
import posixpath
import re
import sys
import time
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode = True  # a direct run must not grow scripts/__pycache__
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dispatch_preflight import paths_meet
from lint_gate_checks_layers import (
    _SPRINT_FOLDER_RE,
    _clean_path,
    _row_paths,
    cross_sprint_reads,
    row_path_words,
)
from lint_plan_strategy import plan_file_cell
from markdown_parser import fence_step, split_row_cells
from read_limits import estimate_tokens
from render_acceptance import (
    ORCH_ACCEPTANCE,
)
from render_blocks import (
    OMITTED,
    kept_sections,
)
from render_checks import (
    _PLAN_ROOT,
    TASK_CHECKS,
    _renderable,
    _suite_command,
    _t_per_type_lint,
    _t_size_gate,
    lint_command,
)
from render_claims import (
    ORCH_CLAIMS,
    SPRINT_CLAIMS,
    TASK_CLAIMS,
)
from render_closing import (
    closing_rows,
)
from render_criteria import (
    MASTER_CRITERIA,
    ORCH_CRITERIA,
    SPRINT_CRITERIA,
    TASK_CRITERIA,
)
from render_links import (
    BUILD_DAY,
    MASTER_LINKS,
    ORCH_LINKS,
    RECOVERY_LINKS,
    SPRINT_LINKS,
    TASK_LINKS,
    finished,
)
from render_parts import (
    SPRINT_PARTS,
    TASK_PARTS,
)
from render_prompt import (
    r_prompt_values,
    skel_line,
)
from render_readers import (
    ORCH_READERS,
)
from render_reads import (
    ROW_CLASS,
    SELF_LABEL,
    SELF_ROW_RENDERS,
    TASK_READS,
    names_absent_file,
    rc_kind,
    resolution_forms,
    resolution_gaps,
    row_cell,
    row_forms,
    row_role,
    self_row,
    t_context_rows,
)
from render_rows import (
    FIELD_RE,
    FILL,
    PAIR_RE,
    RUNTIME_NAME_RE,
    D,
    H,
    M,
    Rec,
    brace_spans,
    brace_sub,
    consume,
    context_row,
    field_sub,
    header_cells,
    is_outputs_path,
    lookup,
    norm,
    output_entries,
    output_growth,
    output_phrase,
    output_text,
    plan_text,
    role_cell,
    role_column,
    role_for,
    role_key,
    session_dir,
    session_id,
    sized_row,
    sprint_dir,
    sub_line,
    table_header,
    table_row,
    table_run,
    task_filename,
    task_id,
    template_row,
    typed_objects,
    with_outputs,
    write_paths,
)
from render_rules import (
    TASK_RULES,
)
from render_shared import (
    SPRINT_SHARED,
)
from render_signoff import (
    SIGNOFF,
    linked,
)
from render_steps import (
    TASK_STEPS,
)
from render_tables import (
    m_costs,
    m_input_lines,
    m_items,
    m_shared_names,
    o_close_status,
    o_gates,
    o_overhead,
    t_effects,
    t_turns,
)
from render_totals import (
    MASTER_TOTALS,
    ORCH_TOTALS,
    SPRINT_TOTALS,
)
from render_window import (
    ORCH_WINDOW,
    TASK_WINDOW,
)
from render_writeback import (
    _COVERAGE_CMD_RE,
    build_owned_lines,
    sprint_writeback,
)
from token_saver_derived import (
    _QUALIFIER_RE,
    _names_no_path,
    _write_set_keys,
    joined_outputs,
    keyed_write_set,
    path_figures,
    plain_path,
    surface_entries,
    surface_row,
    surface_total,
    write_set_sums,
    write_set_total,
    writeset_figures,
)
from token_saver_scan import (
    _clean_file_cell,
    content_class_for,
)
from token_saver_writeback import _fmt_k, _fmt_kib

# Names that this module offers its callers and does not use itself.
__all__ = [
    "FIELD_RE", "FILL", "ROW_CLASS", "RUNTIME_NAME_RE", "SELF_LABEL", "brace_spans", "brace_sub",
    "build_owned_lines", "context_row", "lookup", "names_absent_file", "rc_kind", "resolution_gaps", "role_column",
    "role_key", "row_forms", "row_role", "self_row", "sprint_writeback",
]

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TEMPLATES = PLUGIN_ROOT / "templates"
TEMPLATE_FILES = {
    "master": "master-plan.md",
    "sprint": "sprint-plan.md",
    "orchestration": "orchestration.md",
    "recovery": "recovery.md",
    "task": "task-file.md",
    "signoff": "sprint-signoff.md",
}
KEEP_COMMENT = re.compile(r"<!--\s*(REQUIRED|OPTIONAL|CONDITIONAL)\b")
SEPARATOR = "---"
DERIVED_FILL_NAMES = {
    # Per template kind, the old marker names a derived, run-time or write-back name replaced, plus the
    # config-derived names a config can fill. An older bodies file may still fill one. A name that still
    # has a marker in the doc binds as before. Otherwise lint and build ignore the fill with one NOTE line.
    "task": frozenset({
        "YYYY-MM-DD", "command", "model", "ratio", "N", "location", "reason", "lint-cmd", "path",
        "notebook-exec-cmd", "driver-cli", "ext", "cmd", "per_type_lint_cmd"}),
    "orchestration": frozenset({
        "YYYY-MM-DD", "date", "task file", "Sprint Plan", "plan folder", "scaffold date", "surface matrix",
        "consolidated output", "plan root", "output files", "lint-cmd", "the layer's output files", "output file",
        "file of one id per line", "test-cmd", "field regex", "agent-*.jsonl transcript",
        "this session's Outputs folder", "downstream consumer task files", "Outputs no later session consumes",
        "upstream session's Outputs folder", "this session's task files", "layer_lint_cmd", "layer_test_cmd"}),
    "recovery": frozenset({
        "n", "Agent", "k", "gate id", "YYYY-MM-DD",
        ("the user's answer, verbatim, or \"pending\". For a gate with several questions: "
         "\"see the question rows below\""),
        "the question, as asked", "the person who answered, never the agent, or `n/a` for a `no answer` row",
        "the reason the user gave, or \"none given\""}),
    "sprint": frozenset({
        "N", "KeyName", "function, column or table prefix", "exact name", "XX_other", "YY", "ZZ"}),
    "master": frozenset({"function, column or table prefix"})}  # the Kind cell before it listed every name kind
TASK_FILE_RE = re.compile(r"-S\d{2}-\d{2}-\d{2}-[A-Za-z]+-[^/\\]+\.md$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

DEFAULTS = {
    "token_saver": "inherit",
    "resolves": "none",
    "requirements": "none",
    "prerequisite_for": "None - standalone project",
    "parallel_pairs": [],
    "dependencies": [],
    "decisions": [],
}


# ---------------------------------------------------------------- text helpers


def norm_heading(line):
    """A heading line without its trailing marker comment and trailing whitespace."""
    return re.sub(r"\s*<!--.*?-->\s*$", "", line.rstrip("\r")).rstrip()


def read_lf(path):
    return Path(path).read_bytes().decode("utf-8").replace("\r\n", "\n")


def extract_body(path):
    """Template text between the first ```markdown line and the last fence line."""
    lines = read_lf(path).split("\n")
    start = next(i for i, ln in enumerate(lines) if ln.startswith("```markdown"))
    end = max(i for i, ln in enumerate(lines) if ln.startswith("```"))
    return "\n".join(lines[start + 1:end])


def strip_comments(text, pairs=False):
    """`text` without its comments, except a trailing mark, and with `pairs` each `from` comment on a line of its own."""
    s = text
    for m in reversed(list(re.finditer(r"<!--.*?-->", s, re.DOTALL))):
        c, a, b = m.group(0), m.start(), m.end()
        ls = s.rfind("\n", 0, a) + 1
        le = s.find("\n", b)
        le = len(s) if le < 0 else le
        before, after = s[ls:a], s[b:le]
        if "\n" not in c and KEEP_COMMENT.match(c) and before.strip():
            continue
        if not before.strip() and not after.strip():
            if pairs and PAIR_RE.fullmatch(c):
                continue
            s = s[:ls] + s[le + 1:]
        else:
            s = s[:a].rstrip(" \t") + s[b:]
    return s


def comment_open_after(line, inside):
    """Whether an HTML comment is still open at the end of `line`, given its state at the start."""
    pos = 0
    while True:
        k = line.find("-->" if inside else "<!--", pos)
        if k < 0:
            return inside
        inside, pos = not inside, k + (3 if inside else 4)


def strip_plain_comments(text, pairs=False):
    """Strip comments on plain lines only; callouts, fences and the skeleton fence pass through.

    Line classes follow `process()`, so a line this function protects is a line
    `process()` passes through. A comment opened on a plain line is stripped up
    to its close, even across a line that would otherwise be protected.
    """
    out, run, depth, skel, in_comment = [], [], (), False, False

    def flush():
        if run:
            # The added newline lets a comment-only last line drop with its own line ending.
            s = strip_comments("\n".join(run) + "\n", pairs)
            if s:
                out.extend(s[:-1].split("\n") if s.endswith("\n") else s.split("\n"))
            run.clear()

    for ln in text.split("\n"):
        if not in_comment and (skel or (not depth and ln.startswith("```markdown")) or depth
                               or ln.startswith("```") or ln.lstrip().startswith(">")):
            flush()
            out.append(ln)
            if skel:
                skel = ln.strip() != "```"
            elif not depth and ln.startswith("```markdown"):
                skel = True
            else:
                depth = fence_step(ln, depth)
            continue
        run.append(ln)
        in_comment = comment_open_after(ln, in_comment)
    flush()
    return "\n".join(out)


def split_sections(body):
    """Split at `## ` lines outside the spawn-prompt skeleton fence."""
    pre, secs, cur, skel = [], [], None, False
    for ln in body.split("\n"):
        if skel:
            if ln.strip() == "```":
                skel = False
        elif ln.startswith("```markdown"):
            skel = True
        elif ln.startswith("## "):
            cur = [ln]
            secs.append(cur)
            continue
        (cur if cur is not None else pre).append(ln)
    return pre, secs


def heading_text(line):
    """`## Out of Scope <!-- OPTIONAL -->` -> `Out of Scope`."""
    return norm(norm_heading(line)[3:])


def optional_headings(templates_dir):
    out = {}
    for kind, fname in TEMPLATE_FILES.items():
        _pre, secs = split_sections(extract_body(Path(templates_dir) / fname))
        out[kind] = {heading_text(s[0]) for s in secs if "<!-- OPTIONAL" in s[0]}
    return out


# ---------------------------------------------------------------- recorder


# ---------------------------------------------------------------- substitution


def session_total(session):
    return sum(t["estimate_k"] for t in session["tasks"])


def sprint_total(sprint):
    return sum(session_total(s) for s in sprint["sessions"])


def is_int(value):
    """A JSON integer. A bool is not one, although Python counts it as an int."""
    return isinstance(value, int) and not isinstance(value, bool)


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def int_deps(task):
    return [d for d in task["depends_on"] if is_int(d)]


def layers(tasks):
    lv = {}
    for t in tasks:
        lv[t["number"]] = 1 + max([lv[d] for d in int_deps(t)] or [0])
    out = {}
    for n, k in sorted(lv.items()):
        out.setdefault(k, []).append(n)
    return out


def dep_text(task, sep=", "):
    parts = [f"{d:02d}" if isinstance(d, int) else str(d) for d in task["depends_on"]]
    return sep.join(parts) or "-"


# ---------------------------------------------------------------- engine

def process(lines, env, handlers):
    out, i, depth, skel = [], 0, (), False
    while i < len(lines):
        line = lines[i]
        if skel:
            out.append(skel_line(line, env))
            skel = line.strip() != "```"
            i += 1
            continue
        if not depth and line.startswith("```markdown"):
            skel = True
            out.append(line)
            i += 1
            continue
        if line.startswith(OMITTED):  # the reason of the author can hold a brace
            out.append(line)
            i += 1
            continue
        if depth or line.startswith("```") or line.lstrip().startswith(">"):
            env.rec.names(env.tmpl, line, "inert")
            out.append(line)
            depth = fence_step(line, depth)
            i += 1
            continue
        start = i
        if line.count("{") > line.count("}"):
            for j in range(1, 4):
                if i + j < len(lines):
                    cand = "\n".join(lines[i:i + j + 1])
                    if cand.count("{") == cand.count("}"):
                        line, i = cand, i + j
                        break
        # A handler sees the joined span as one line at `start`; its consumed count then
        # advances from the span's last fragment, because view[start + k] is lines[i + k].
        view = lines if start == i else lines[:start] + [line] + lines[i + 1:]
        for rx, fn in handlers:
            if rx.match(line):
                res = fn(view, start, env)
                if res is not None:
                    new, consumed = res
                    out.extend(new)
                    i += consumed
                    break
        else:
            out.extend(sub_line(line, env).split("\n"))
            i += 1
    return out


def h_field(key, drop_if_absent=False):
    """Replace the value after a `**Label:**` field with a spec value."""
    def fn(lines, i, env):
        value = env.item.get(key, DEFAULTS.get(key))
        if value is None:
            if drop_if_absent:
                env.rec.names(env.tmpl, lines[i], "inert")
                return ([], 1)
            return None
        env.rec.names(env.tmpl, lines[i], "metadata")
        return ([field_sub(lines[i], value)], 1)
    return fn


def h_derived(name, total_fn):
    def fn(lines, i, env):
        return ([sub_line(lines[i], env, {name: D(total_fn(env))})], 1)
    return fn


# ---- master handlers

def m_sprint_rows(lines, i, env):
    n = table_run(lines, i)
    consume(env, lines, i, n, "metadata")
    rows = []
    for s in env.spec["sprints"]:
        vals = {"SprintName": M(s["name"]), "What this sprint delivers": M(s["purpose"]), "count": D(len(s["sessions"]))}
        rows.append(template_row("Sprints", lines, i, lambda k, cell, s=s, vals=vals: (
            sub_line(cell, env, vals) if k else f"{s['number']:02d}")))
    return (rows, n)


def m_ordering(lines, i, env):
    consume(env, lines, i, 1, "metadata")
    return ([re.sub(r"`.*`", lambda _m: f"`{env.spec['ordering']}`", lines[i])], 1)


def m_writesets(lines, i, env):
    """One row per sprint, sized by the write-back's own `write_set_sums`."""
    header = table_header(lines, i)
    n = table_run(lines, i)
    consume(env, lines, i, n, "derived")
    rows = []
    for s, paths in zip(env.spec["sprints"], env.write_sets):
        count, kib, tokens = write_set_sums(paths)
        text = ", ".join(write_paths(s, text=True))
        cells = {"sprint": f"Sprint-{s['number']:02d}", "write-set": text or "none",
                 "count": count, "kib": kib, "~tokens": tokens}
        rows.append(sized_row(header, cells))
    return (rows, n)


def m_writeset_total(lines, i, env):
    consume(env, lines, i, 1, "derived")
    return ([write_set_total(env.write_sets)], 1)


def m_intersection(lines, i, env):
    """One row per parallel pair: the files both sprints write, as the pair's first sprint spells them."""
    n = table_run(lines, i)
    consume(env, lines, i, n, "derived")
    pairs, header = env.spec.get("parallel_pairs") or [], header_cells(lines, i)
    if not pairs:
        cells = ("none declared", "n/a - no parallel pair declared", "serial order, no parallelism claimed")
        return ([table_row("Declared pairs", header, cells)], n)
    spellings = {s["number"]: names for s, names in zip(env.spec["sprints"], env.spellings)}
    rows = []
    for a, b in pairs:
        shared = sorted(path for key, path in spellings[a].items() if key in spellings[b])
        inter = ", ".join(f"`{p}`" for p in shared) or "∅"
        verdict = "✅ disjoint — parallel stands" if not shared else "❌ NOT disjoint — serialized"
        rows.append(table_row("Declared pairs", header, (f"Sprint-{a:02d} ∥ Sprint-{b:02d}", inter, verdict)))
    return (rows, n)


def m_rows(key, fields):
    """One row per object of the spec list `key`. The column `Covered By`, which no list of version 1 holds, reads `-`."""
    def fn(lines, i, env):
        items = env.spec.get(key) or []
        if not items:
            return None
        n = table_run(lines, i)
        consume(env, lines, i, n, "metadata")
        header = header_cells(lines, i)
        rest = ["-" for name in header[len(fields):] if name == "Covered By"]
        return ([table_row(key.capitalize(), header, [*(r[f] for f in fields), *rest]) for r in items], n)
    return fn


def m_tracking(lines, i, env):
    n = table_run(lines, i)
    consume(env, lines, i, n, "metadata")
    rows = []
    for s in env.spec["sprints"]:
        for se in s["sessions"]:
            cells = {0: f"Sprint-{s['number']:02d}", 1: f"Session-{se['number']:02d}-{se['name']}"}
            rows.append(template_row("Progress", lines, i, lambda k, cell, cells=cells: cells.get(k) or sub_line(cell, env)))
    return (rows, n)


def m_sprint_criteria(lines, i, env):
    j = i
    while j < len(lines) and lines[j].strip():
        j += 1
    block = lines[i:j]
    out = []
    for s in env.spec["sprints"]:
        for k, ln in enumerate(block):
            if k == 0:
                env.rec.names(env.tmpl, ln, "metadata")
                out.append(re.sub(r"Sprint-\d+", f"Sprint-{s['number']:02d}", ln, count=1))
            else:
                out.append(sub_line(ln, env))
    return (out, j - i)


MASTER = [
    *MASTER_CRITERIA,
    *MASTER_LINKS,
    *MASTER_TOTALS,
    H(r"\*\*Token Saver:\*\*", h_field("token_saver")),
    H(r"\*\*Resolves:\*\*", h_field("resolves")),
    H(r"\*\*Requirements:\*\*", h_field("requirements")),
    H(r"\| \d+ \| \{SprintName\}", m_sprint_rows),
    H(r"\*\*Declared ordering:\*\*", m_ordering),
    H(r"\| Sprint-\d+ \| `\{path/or/directory\}`", m_writesets),
    H(r"\*\*Write-set total:\*\*", m_writeset_total),
    H(r"\| Sprint-\d+ ∥ Sprint-\d+ \|", m_intersection),
    H(r"\| \{Document or prior plan\}", m_rows("dependencies", ("dependency", "required_for", "status"))),
    H(r"\| D1 \| \{what was decided", m_rows("decisions", ("id", "decision", "rationale"))),
    H(r"\| Sprint-\d+ \| Session-\d+-\{Name\}", m_tracking),
    H(r"### Sprint-\d+ Complete When:", m_sprint_criteria),
    H(r"<!-- from: decisions -->", m_items),
    H(r"<!-- from: items -->", m_items),
    H(r"<!-- from: facts -->", m_shared_names),
    H(r"<!-- from: input_lines -->", m_input_lines),
    H(r"<!-- from: part_lines -->", m_input_lines),
    H(r"<!-- from: effects -->", m_costs),
]


# ---- sprint-plan handlers

def s_session_rows(lines, i, env):
    n = table_run(lines, i)
    consume(env, lines, i, n, "metadata")
    rows, header = [], header_cells(lines, i)
    for k, se in enumerate(env.sprint["sessions"], 1):
        cells = (k, session_id(env.spec, env.sprint, se), se["name"], se["objective"], f"~{session_total(se)}K")
        rows.append(table_row("Sessions", header, cells))
    return (rows, n)


def sprint_write_set(env):
    """(entry of `output_entries`, task id, role cell, KiB cell, ~Tokens cell) per written path and task of the sprint.

    The sizes come from the write-back's own `writeset_figures`. The spec carries no output addend, so a task's output share is its estimate
    minus its Required Context tokens, with a floor of 0. A row whose figure is
    no file size and no Required Context figure carries the plan-time flag.
    """
    items, shares = [], {}
    for se in env.sprint["sessions"]:
        for t in se["tasks"]:
            tid = task_id(env.spec, env.sprint, se, t)
            estimate, *reads = (Decimal(str(k)) for k in (t["estimate_k"], *(
                r["tokens_k"] for r in t["required_context"])))
            finite = all(k.is_finite() for k in (estimate, *reads))  # JSON admits Infinity and NaN
            shares[tid] = max(estimate - sum(reads), Decimal(0)) * 1000 if finite else None
            items.extend((o, tid, role_for(o["path"], t, env.sprint, se, env.project_root))
                         for o in output_entries(t) if not is_outputs_path(o["path"]))
    # The plan folder is unknown here, so the sprint folder stands in for the plan root.
    figures = writeset_figures([(o["path"], tid) for o, tid, _role in items], env.task_texts, shares,
                               env.project_root / sprint_dir(env.sprint), env.project_root)
    return [(entry, tid, role_cell(role, estimated=source not in ("cited", "measured")),
             kib or "0.0", tokens or _fmt_k(0))
            for (entry, tid, role), (kib, tokens, source) in zip(items, figures)]


def s_writeset_rows(lines, i, env):
    """The Write-Set rows that `sprint_write_set` derived, or one `none` row."""
    header = table_header(lines, i)
    n = table_run(lines, i)
    consume(env, lines, i, n, "derived")
    rows = []
    for entry, tid, role, kib, tokens in env.write_set:
        cells = {"path": output_text(entry), "task": tid, "role": role, "action": entry.get("action") or "-",
                 "section": entry.get("section") or "-", "growth": output_growth(entry) or "-", "kib": kib, "~tokens": tokens}
        rows.append(sized_row(header, cells))
    rows.extend(closing_rows(env, header))
    if not rows:
        rows.append(sized_row(header, {"path": "none", "action": "-", "section": "-", "growth": "-", "kib": "0.0",
                                       "~tokens": _fmt_k(0)}))
    return (rows, n)


def s_session_block(lines, i, env):
    j = i
    while j < len(lines) and lines[j].strip() != "---":
        j += 1
    block = lines[i:j]
    out = []
    for k, se in enumerate(env.sprint["sessions"]):
        env2 = copy.copy(env)
        env2.session = se
        env2.typed_session = typed_objects(env.typed_plan, env.sprint, se)[2]
        env2.vals = dict(env.vals)
        env2.vals.update({"SessionName": M(se["name"]), "What this session accomplishes": M(se["objective"])})
        yy = f"{se['number']:02d}"
        text = [ln.replace("Session 01", "Session " + yy).replace("-01)", f"-{yy})") for ln in block]
        out.extend(process(text, env2, SPRINT_INNER))
        if k < len(env.sprint["sessions"]) - 1:
            out.extend(["", "---", ""])
    return (out, j - i)


def task_rows(lines, i, env):
    """The session's task table (sprint plan and orchestration): number, name and title, agent, estimate, dependencies."""
    n = table_run(lines, i)
    consume(env, lines, i, n, "metadata")
    header = header_cells(lines, i)
    rows = [table_row("Tasks", header, (t["number"], f"{t['name']}: {t['title']}", t["agent"], f"~{t['estimate_k']}K", dep_text(t)))
            for t in env.session["tasks"]]
    return (rows, n)


SPRINT_INNER = [H(r"\| 1 \| \{Task description\} \|", task_rows)]
SPRINT = [
    *SPRINT_PARTS,
    *SPRINT_CRITERIA,
    *SPRINT_LINKS,
    *SPRINT_TOTALS,
    *SPRINT_CLAIMS,
    *SPRINT_SHARED,
    H(r"\*\*Estimated Tokens:\*\* ~\{XX\}K", h_derived("XX", lambda env: sprint_total(env.sprint))),
    H(r"\| 1 \| \{ABBREV\}-S\{XX\}-01 \|", s_session_rows),
    H(r"\| `\{path/or/directory\}` \| \{ABBREV\}", s_writeset_rows),
    H(r"### Session 01: \{SessionName\}", s_session_block),
    H(r"<!-- from: facts -->", m_shared_names),
]


# ---- orchestration handlers

def o_layers(lines, i, env):
    env.rec.names(env.tmpl, lines[i], "derived")
    lv = layers(env.session["tasks"])
    txt = " · ".join(f"L{k} = {{" + ", ".join(str(n) for n in v) + "}" for k, v in lv.items())
    return ([field_sub(lines[i], txt)], 1)


def o_intersection(lines, i, env):
    """One row per layer: the files two members write, as the first of them spells each."""
    n = table_run(lines, i)
    consume(env, lines, i, n, "derived")
    tasks = {t["number"]: t for t in env.session["tasks"]}
    writes = {number: output_entries(t) for number, t in tasks.items()}
    # The plan folder is unknown here, so the session folder stands in for the plan root.
    folder = env.project_root / session_dir(env.sprint, env.session)
    own = {task_filename(env.spec, env.sprint, env.session, t): folder for t in tasks.values()}
    rows = []
    for k, members in layers(env.session["tasks"]).items():
        first, shared = {}, set()
        paths = [(o["path"], m) for m in members for o in writes[m] if not _names_no_path(o["path"])]
        # `Outputs/` reads from the parent of the task file, whose name does not matter.
        keys = [key for key, _ids in _write_set_keys([(o, "m") for o, _ in paths], {"m": (folder / "m", None)},
                                                     own, folder, env.project_root)]
        joined = joined_outputs(keys, own)
        for m in members:
            mine = {}
            for key, (out, by) in zip(keys, paths):
                if by == m:
                    mine.setdefault(joined.get(key, key), out)
            shared |= {first[key] for key in mine if key in first}
            first = {**mine, **first}
        wt = " / ".join(", ".join(output_text(o) for o in writes[m]) for m in members)
        verdict = ("✅ single member" if len(members) == 1 else
                   "✅ disjoint — parallel stands" if not shared else "❌ NOT disjoint — serialized")
        mem = ", ".join(str(m) for m in members)
        inter = ", ".join(f"`{s}`" for s in sorted(shared)) or "∅"
        derived = {"layer": f"L{k}", "members": f"{{{mem}}}", "member write-targets": wt,
                   "intersection": inter, "verdict": verdict}
        # A layer-mate read needs two members. A DIRECT session has neither a layer-mate nor a shared namespace.
        if env.session["mode"] == "DIRECT":
            derived.update({"reads from a layer-mate's output": "n/a", "allocates from": "n/a"})
        elif len(members) == 1:
            derived["reads from a layer-mate's output"] = "n/a"
        # One cell per header column. A column this function cannot derive becomes a FILL marker named by its header.
        cells = [derived[h.lower()] if h.lower() in derived else sub_line("{" + h + "}", env)
                 for h in header_cells(lines, i)]
        rows.append(table_row("Layers", header_cells(lines, i), cells))
    return (rows, n)


def o_task_files(lines, i, env):
    n = table_run(lines, i)
    consume(env, lines, i, n, "metadata")
    rows = []
    for t in env.session["tasks"]:
        fn = task_filename(env.spec, env.sprint, env.session, t)
        rows.append(table_row("Task Files", header_cells(lines, i), (t["number"], f"[{fn}]({fn})", t["agent"])))
    return (rows, n)


def o_required_context(lines, i, env):
    """Fill the Required Context table. A DELEGATED session keeps only the rows the linter accepts.

    The renderer calls lint_plan_strategy's own plan_file_cell, so the two share one boundary
    predicate and cannot drift. A DIRECT session keeps every row.
    """
    n = table_run(lines, i)
    rows = [sub_line(row, env) for row in lines[i:i + n]]
    if env.session["mode"] != "DELEGATED":
        return (rows, n)
    names = {task_filename(env.spec, env.sprint, env.session, t) for t in env.session["tasks"]}
    kept = rows[:2]
    for row in rows[2:]:
        cells = split_row_cells(row)
        if len(cells) > 1 and plan_file_cell(cells[1], names)[0]:
            kept.append(row)
    return (kept, n)


def o_surface(lines, i, env):
    """The session surface rows, derived by the write-back's own `surface_entries`."""
    n = table_run(lines, i)
    consume(env, lines, i, n, "derived")
    return ([surface_row(e) for e in env.surface], n)


def o_surface_total(lines, i, env):
    consume(env, lines, i, 1, "derived")
    return ([surface_total(env.surface)], 1)


def _context_path(session_folder, path):
    """One Required Context path with `/` separators and no trailing qualifier. A `./` or `../` path
    is relative to the reading task's own session folder, so it resolves against that folder."""
    text = plain_path(_clean_file_cell(path)).replace("\\", "/")
    while m := _QUALIFIER_RE.search(text):
        text = text[:m.start()].rstrip("/")
    if text.startswith(("./", "../")):
        text = posixpath.normpath(f"{session_folder}/{text}")
    return text


def _plan_relative(spec, path):
    """`path` from this plan's folder, or None when it leads into another plan or outside the sprints.

    A path is this plan's when it starts at one of the spec's sprint folders (a plan-relative path, or a
    `./` or `../` path that `_context_path` already resolved), starts at the run-time plan root, or names
    this plan's own folder or its `Exec-` root right before the sprint folder. Another plan may hold
    sprint and session folders of the same names, so any other prefix is that plan's, never this one's.
    """
    sprints = {sprint_dir(s) for s in spec["sprints"]}
    parts = [p for p in path.split("/") if p]
    if parts and parts[0] == _PLAN_ROOT:
        parts = parts[1:]
    if parts and parts[0] in sprints:
        return "/".join(parts)
    anchors = {spec["plan_name"], f"Exec-{spec['abbrev']}"}
    for k in range(1, len(parts)):
        if parts[k] in sprints and parts[k - 1] in anchors:
            return "/".join(parts[k:])
    return None


def _context_paths(spec, sprint, session):
    """Every Required Context path of the session's tasks that leads into this plan, from the plan folder."""
    folder = session_dir(sprint, session)
    paths = (_plan_relative(spec, _context_path(folder, r["path"]))
             for t in session["tasks"] for r in t.get("required_context", ())
             if isinstance(r.get("path"), str))
    return [p for p in paths if p is not None]


def _output_name(path):
    """A session `Outputs/` path as a name inside that folder, trailing qualifiers aside; empty for the folder itself."""
    text = plain_path(_clean_file_cell(path)).replace("\\", "/")
    while m := _QUALIFIER_RE.search(text):
        text = text[:m.start()].rstrip("/")
    text = text.removeprefix("./")
    name = text[len("Outputs/"):].strip("/") if text.startswith("Outputs/") else ""
    # Only a direct child of the folder is a listed Output, as `outputs_coverage.py` lists them.
    return "" if "/" in name else name


def _segment_in(path, target):
    """Whether `target` sits in `path` as whole path segments, never as part of a longer name."""
    return f"/{target.strip('/')}/" in f"/{path.strip('/')}/"


def _names_folder(path, folder):
    return _segment_in(path, folder)


def _session_doc_values(spec, sprint, session, day, config):
    """The derived names of the Orchestration: census dates, the Sprint Plan path, the session's
    Outputs folder and task files, the later task files that read that folder, the Outputs no later
    session reads, and the earlier Outputs folders this session reads. A config-derived name is
    absent when the config has no value for it, so the line keeps its FILL marker."""
    order = [(sp, se) for sp in spec["sprints"] for se in sp["sessions"]]
    here = next(k for k, (sp, se) in enumerate(order) if se is session)
    sd = session_dir(sprint, session)
    outputs = f"{sd}/Outputs"

    def task_paths(sp, se, tasks):
        return [f"{_PLAN_ROOT}/{session_dir(sp, se)}/{task_filename(spec, sp, se, t)}" for t in tasks]

    later = [(sp, se, [t for t in se["tasks"]
                       if any(_names_folder(p, outputs) for p in _context_paths(spec, sp, {**se, "tasks": [t]}))])
             for sp, se in order[here + 1:]]
    readers = [p for sp, se, tasks in later for p in task_paths(sp, se, tasks)]
    later_paths = [p for sp, se in order[here + 1:] for p in _context_paths(spec, sp, se)]
    own = [_output_name(o["path"]) for t in session["tasks"] for o in output_entries(t) if is_outputs_path(o["path"])]
    # A later path that cites the folder itself reads every file in it, so none of them is terminal.
    folder_read = any(_segment_in(p, outputs) and f"/{p.strip('/')}".endswith(f"/{outputs}") for p in later_paths)
    unread = [o for o in own if o and not folder_read
              and not any(_segment_in(p, f"{outputs}/{o}") for p in later_paths)]
    mine = _context_paths(spec, sprint, session)
    upstream = [f"{_PLAN_ROOT}/{session_dir(sp, se)}/Outputs" for sp, se in order[:here]
                if any(_names_folder(p, f"{session_dir(sp, se)}/Outputs") for p in mine)]
    outputs_dir = f"{_PLAN_ROOT}/{outputs}"
    # An empty set stays empty: the coverage handler skips that run in prose, never a `none` slot.
    readers_text = " ".join(dict.fromkeys(readers))
    vals = {
        "census_ref_date": D(day), "census_split_date": D(day), "census_crlf_date": D(day),
        "census_scaffold_date": D(day), "census_sprint_plan": D(f"{_PLAN_ROOT}/{sprint_plan_path(spec, sprint)}"),
        "session_outputs_dir": D(outputs_dir), "session_outputs_dir_count": D(outputs_dir),
        "downstream_task_files": D(readers_text), "downstream_task_files_count": D(readers_text),
        "terminal_outputs": D(" ".join(dict.fromkeys(unread))),
        "upstream_outputs_dir": D(" ".join(dict.fromkeys(upstream))),
        "session_task_files": D(" ".join(task_paths(sprint, session, session["tasks"]))),
    }
    for name, value in (("layer_lint_cmd", _renderable(lint_command(config))),
                        ("layer_test_cmd", _renderable(_suite_command(config)))):
        if value is not None:
            vals[name] = D(value)
    return vals


_COVERAGE_COUNT_RE = re.compile(r"`count` with `[^`]*` exits 1 when a count claim differs from the file count")


def _o_coverage(lines, i, env):
    """The outputs_coverage item. `named` takes one `--outputs` folder, so each upstream Outputs folder
    gets its own receiver run. A run with nothing to check is skipped in prose, and an empty `--terminal`
    is dropped, because an empty or `none` name slot exits 2."""
    line = lines[i]
    cmd = {m.group(1): m.group(0) for m in _COVERAGE_CMD_RE.finditer(line)}
    if "producer" not in cmd or "receiver" not in cmd:
        return None  # a custom template splits the two runs, so the default substitution renders the line
    sub_line(line, env)  # records every name on the line, as the default path does

    def names(key):
        hit = env.vals.get(key)
        return hit[1].split() if hit else []

    readers, terminal, upstream = names("downstream_task_files"), names("terminal_outputs"), names("upstream_outputs_dir")
    runs, skips = [], []
    if readers:
        producer = cmd["producer"] if terminal else cmd["producer"].replace(" --terminal {terminal_outputs}", "")
        runs.append(sub_line(producer, env))
    else:
        skips.append("Skip the producer run and record it as not applicable in Recovery, "
                     "because no later task file reads this session's Outputs.")
    runs += [sub_line(cmd["receiver"], env, {"upstream_outputs_dir": D(folder)}) for folder in upstream]
    if not upstream:
        skips.append("Skip the receiver run, because this session reads no earlier Outputs folder.")
    lead = line[:line.index(cmd["producer"])].removesuffix("Run ")
    rest = sub_line(line[line.index(cmd["receiver"]) + len(cmd["receiver"]):], env)
    if not readers:
        rest = _COVERAGE_COUNT_RE.sub("Skip `count` as well, because it reads the same task files", rest)
    tail = f"Run {' and '.join(runs)}{rest}" if runs else f"When a run applies{rest}"
    return ([lead + " ".join(skips + [tail])], 1)


ORCH = [
    *ORCH_ACCEPTANCE,
    *ORCH_CRITERIA,
    *ORCH_LINKS,
    *ORCH_TOTALS,
    *ORCH_CLAIMS,
    *ORCH_READERS,
    *ORCH_WINDOW,
    H(r"\| `\{path\}` \| \{Role\}", o_surface),
    H(r"\*\*Session surface:\*\*", o_surface_total),
    H(r"\| Priority \| File \| Purpose \|", o_required_context),
    H(r"\| 1 \| \{Task 1\} \| [A-Z][a-z]+ \|", task_rows),
    H(r"\*\*Total Estimated:\*\* ~\{XX\}K", h_derived("XX", lambda env: session_total(env.session))),
    H(r"\*\*Declared layers:\*\*", o_layers),
    H(r"\| L1 \| \{1, 2\}", o_intersection),
    H(r"\| 1 \| \[\{Abbrev\}-S", o_task_files),
    H(r"- \[ \] Run `python -B \"\{plugin_root\}/scripts/outputs_coverage\.py\" named --side producer", _o_coverage),
    H(r"\*\*Subagent overhead:\*\*", o_overhead),
    H(r"<!-- from: close_status -->", o_close_status),
    H(r"<!-- from: gates -->", o_gates),
]


# ---- recovery handlers

def r_step_rows(lines, i, env):
    n = table_run(lines, i)
    consume(env, lines, i, n, "metadata")
    rows = []
    for t in env.session["tasks"]:
        vals = {"Task 1": M(t["name"]), "Agent": M(t["agent"])}
        rows.append(template_row("Steps", lines, i, lambda k, cell, t=t, vals=vals: sub_line(cell, env, vals) if k else t["number"]))
    return (rows, n)


def passthrough(lines, i, env):
    env.rec.names(env.tmpl, lines[i], "inert")
    return ([lines[i]], 1)


RECOVERY = [
    *RECOVERY_LINKS,
    H(r"\| 1 \| \{Task 1\} \| \{Agent\} \|", r_step_rows),
    H(r"\| Source Task \|", passthrough),
    H(r"<!-- from: gates -->", o_gates),
    H(r"\*A comparison of a task that names no base commit", r_prompt_values),
]


# ---- task-file handlers

def t_depends(lines, i, env):
    consume(env, lines, i, 1, "metadata")
    return ([field_sub(lines[i], dep_text(env.task))], 1)


def t_output(lines, i, env):
    consume(env, lines, i, 1, "derived")
    return ([field_sub(lines[i], output_phrase(env.task["outputs"]))], 1)


def _rc_cells(task):
    """Each Required Context row of `task` as the cells Check 58 reads paths from: the File cell and the purpose."""
    return [[row_cell(r), str(r["purpose"])] for r in task["required_context"]]


def derived_cross_sprint_refs(task, sprint, session, *, plan_dir=None):
    """The paths of `task`'s Required Context rows under another sprint's folder of this plan, in row order.

    `plan_dir` is the folder that holds the sprint folders. Without it, a path that names a folder
    before its `Sprint-NN` one counts as this plan's, unless it is a `./` or `../` path that leaves it.
    """
    task_dir = os.path.join(plan_dir or ".", session_dir(sprint, session))
    reads = cross_sprint_reads(
        f"{sprint['number']:02d}", _rc_cells(task), own_tree=plan_dir, task_dir=task_dir)
    return [path for _row, path, _sprint in reads]


def cross_sprint_ref_problems(task):
    """`(entry, reason)` for each `cross_sprint_refs` entry the build refuses: "sprint folder" for one
    under a `Sprint-NN` folder, "unread" for one that no Required Context row names."""
    cells = _rc_cells(task)
    # Whole paths too: an entry can hold a space, which the word split would break.
    read = [word for row in cells for path in _row_paths(row) for word in (path, *path.split())]
    read += [path for row in cells for path in row_path_words(row)]
    problems = []
    for entry in task.get("cross_sprint_refs", ()):
        name = _clean_path(entry)
        if _SPRINT_FOLDER_RE.search(name):
            problems.append((entry, "sprint folder"))
        elif not any(paths_meet(name, path) for path in read):
            problems.append((entry, "unread"))
    return problems


def t_cross_sprint_refs(lines, i, env):
    """The Cross-Sprint Refs line: the derived paths, then the spec's extra ones. With neither, the line is dropped."""
    paths = derived_cross_sprint_refs(env.task, env.sprint, env.session, plan_dir=env.plan_dir)
    paths = dict.fromkeys([*paths, *env.task.get("cross_sprint_refs", ())])
    if not paths:
        env.rec.names(env.tmpl, lines[i], "inert")
        return ([], 1)
    env.rec.names(env.tmpl, lines[i], "derived")
    return ([field_sub(lines[i], ", ".join(f"`{path}`" for path in paths))], 1)


def t_subtotal(lines, i, env):
    reads = round(sum(r["tokens_k"] for r in env.task["required_context"]) + env.self_k, 1)
    return ([sub_line(lines[i], env, {"R": D(reads), "T": D(env.task["estimate_k"])})], 1)


_BUDGET_WORDS = {"1M": "1M (cost)", "paged read": "paged-read (read)"}  # as the model rule and the read gate look for them


def _t_token_budget(lines, i, env):
    """The Token Budget line. For version 2 the `over_limit` entry `task` gives its choice and its reason."""
    if env.version == 1:
        return h_field("token_budget", drop_if_absent=True)(lines, i, env)
    row = next((row for row in env.typed_task.get("over_limit") or () if row.get("what") == "task"), None)
    env.rec.names(env.tmpl, lines[i], "derived" if row else "inert")
    if row is None:
        return ([], 1)
    place = f"{task_id(env.spec, env.sprint, env.session, env.task)}, `over_limit`"
    choice, why = (" ".join(plan_text(str(row.get(key)), env.typed_plan, place, env.project_root, task=env.typed_task).split())
                   for key in ("choice", "why"))
    return ([field_sub(lines[i], f"~{env.task['estimate_k']}K (exception: {_BUDGET_WORDS.get(choice, choice)}, because: {why})")], 1)


TASK = [
    *TASK_READS,
    *TASK_RULES,
    *TASK_CHECKS,
    *TASK_PARTS,
    *TASK_STEPS,
    *TASK_CRITERIA,
    *TASK_LINKS,
    *TASK_CLAIMS,
    *TASK_WINDOW,
    H(r"\*\*Token Budget:\*\*", _t_token_budget),
    H(r"\*\*Runs In:\*\*", h_field("runs_in", drop_if_absent=True)),
    H(r"\*\*Cross-Sprint Refs:\*\*", t_cross_sprint_refs),
    H(r"\*\*Blind To:\*\*", h_field("blind_to", drop_if_absent=True)),
    H(r"\*\*Depends On:\*\*", t_depends),
    H(r"\*\*Output:\*\*", t_output),
    H(r"\| 1 \| \{file path\}", t_context_rows),
    H(r"\*\*Context subtotal:\*\*", t_subtotal),
    H(r"\| `\.py` \| `\{per_type_lint_cmd\}", _t_per_type_lint),
    H(r"### Measured Output-Size Gate", _t_size_gate),
    H(r"<!-- from: stops -->", t_turns),
    H(r"<!-- from: effects -->", t_effects),
]


# Each kind of `TEMPLATE_FILES` with its handler lists. The first one renders the document, and the others a part of it.
KIND_HANDLERS = {"master": (MASTER,), "sprint": (SPRINT, SPRINT_INNER), "orchestration": (ORCH,), "recovery": (RECOVERY,),
                 "task": (TASK,),
                 # A line that names nothing from the plan is for the close to fill, so it stays as the template writes it.
                 "signoff": ([*SIGNOFF, H(r"(?![^\r\n]*\{(?:Abbrev|XX|Sprint Name)\})", passthrough)],)}


# ---------------------------------------------------------------- documents


def sprint_plan_path(spec, sprint):
    return f"{sprint_dir(sprint)}/{spec['abbrev']}-S{sprint['number']:02d}-Sprint-Plan.md"


def signoff_path(spec, sprint):
    return f"{sprint_dir(sprint)}/{spec['abbrev']}-S{sprint['number']:02d}-Sprint-Signoff.md"


def plan_paths(spec):
    """Every path the render writes, relative to the plan folder, in render order.

    A sprint with two or more sessions has a Signoff in a plan of version 2. `to_core` drops that number, so give the merged spec.
    """
    from plan_fields import version_of
    a = spec["abbrev"]
    paths = [f"{a}-Master-Plan.md"]
    for sp in spec["sprints"]:
        paths.append(sprint_plan_path(spec, sp))
        if version_of(spec) == 2 and len(sp["sessions"]) > 1:
            paths.append(signoff_path(spec, sp))
        for se in sp["sessions"]:
            sd, sid = session_dir(sp, se), session_id(spec, sp, se)
            paths.append(f"{sd}/{sid}-Orchestration.md")
            paths.append(f"{sd}/{sid}-Recovery.md")
            paths.extend(f"{sd}/{task_filename(spec, sp, se, t)}" for t in se["tasks"])
            paths.append(f"{sd}/Outputs/.gitkeep")
    return paths


def footer_separator(lines, start, end):
    """The index of the last `---` outside a fence in lines[start:end] that has text after it, else `end`.

    That `---` opens the file footer (`**Next Step:**`, `*Last Updated:*`) of a span that
    runs to end of file. The footer belongs to the file, not to the section above it.
    """
    last_text = max((j for j in range(start, end) if lines[j].strip()), default=-1)
    depth, found = (), end
    for j in range(start, end):
        if not depth and lines[j].strip() == SEPARATOR and j < last_text:
            found = j
        depth = fence_step(lines[j], depth)
    return found


def render_doc(body, env, handlers, include_optional=()):
    pre, secs = split_sections(body)
    footer = []
    if secs:
        # The file footer sits inside the last section. It renders even when that section is dropped.
        cut = footer_separator(secs[-1], 1, len(secs[-1]))
        secs[-1], footer = secs[-1][:cut], secs[-1][cut:]
    parts = [strip_plain_comments("\n".join(part), True).split("\n") if part else [] for part in (pre, *secs, footer)]
    # The blocks go before a handler sees a line, so a dropped block calls none.
    *parts, footer = kept_sections(parts, env, TEMPLATE_FILES.get(env.tmpl, env.tmpl), include_optional)
    out = [line for part in parts for line in process(part, env, handlers)]
    if footer:
        tail = process(footer, env, handlers)
        # A dropped section takes its own lines only, so the footer's `---` would double the one above.
        if next((ln for ln in reversed(out) if ln.strip()), "").strip() == SEPARATOR:
            tail = tail[1:]
        out.extend(tail)
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(out))
    return text.rstrip("\n") + "\n"


def _today():
    return time.strftime("%Y-%m-%d")


def render_all(spec, templates_dir=DEFAULT_TEMPLATES, *, date=None, project_root=None, plan_dir=None,
               fields=None, bodies=None, changes=None, config=None):
    """Return ({relative path: text}, Rec). The spec must already pass lint_spec.

    `project_root` (default: the working directory) is where a `Role` cell looks for an output.
    `plan_dir` is the folder the sprint folders are written into, and the Cross-Sprint Refs line reads it.
    `config` is the loaded project config dict, or None. Each render environment carries it as `config`.
    `fields` is the merged spec behind `derive` of `plan_fields.py`, and `spec` is what `to_core` made of it. The module
    docstring says what a handler gets from it. A row that would break its table raises a ValueError.
    `bodies` maps the id of a document, such as `S01-02-03`, to its body texts as `parse_bodies` of `plan_build.py` returns them.
    `changes` holds the entries that `changed` of `plan_fields.py` returns. Each environment carries both.
    `date` is the day of the build. Without it a plan of version 2 takes today, and one of version 1 the date of its creation. In a plan of version 2 the
    line `Created` and the row `CREATED` take `created` of the spec.
    """
    root = Path(project_root) if project_root else Path.cwd()
    spec = with_outputs(spec, fields, root)
    rec, files, held = Rec(), {}, {}
    templates = {k: extract_body(Path(templates_dir) / f) for k, f in TEMPLATE_FILES.items()}
    two = False
    if fields is not None:
        from plan_fields import version_of
        two = version_of(fields) == 2
    if two:
        spec = {**spec, "spec_version": 2}  # `plan_paths` reads it, also for the links of each document
    day = date or (_today() if two else spec["created"])
    base = {
        "PlanName": M(spec["plan_name"]), "ABBREV": M(spec["abbrev"]), "Abbrev": M(spec["abbrev"]),
        "today's date": M(day), "today": M(day), "timestamp": M(day),
        "next plan*": M(spec.get("prerequisite_for", DEFAULTS["prerequisite_for"])),
    }

    def env_for(tmpl, item, **kw):
        e = SimpleNamespace(tmpl=tmpl, rec=rec, spec=spec, item=item, vals=dict(base),
                            sprint=None, session=None, task=None, project_root=root, config=config,
                            bodies=bodies or {}, changes=changes, day=day,
                            plan_dir=str(Path(plan_dir).resolve()) if plan_dir else None)
        for k, v in kw.items():
            setattr(e, k, v)
        e.typed_plan, e.typed_sprint, e.typed_session, e.typed_task = typed_objects(fields, e.sprint, e.session, e.task)
        e.version = 1
        if fields is not None and (e.session is None or e.typed_session is not None):
            e.version = version_of(fields, e.typed_session)
        if e.version == 2:
            # `finished` writes the date, because only the whole text of a file shows which one it keeps.
            e.vals.update({name: M(BUILD_DAY) for name in ("today's date", "today", "timestamp")})
            # A document renders more than once, and its conditions stay the same.
            name = tuple(obj["number"] if obj else None for obj in (e.sprint, e.session, e.task))
            if name not in held:
                from plan_fields import conditions
                texts = e.bodies.get("S{:02d}-{:02d}-{:02d}".format(*name), {}) if e.task else {}
                texts = [text for key in ("fills", "sections") for text in texts.get(key, {}).values()]
                held[name] = conditions(e.typed_session, e.typed_task, spec=fields, sprint=e.typed_sprint, root=root, config=config, texts=texts)
            e.holds = held[name]
        return e

    def document(kind, env, chosen):
        text = render_doc(templates[kind], env, KIND_HANDLERS[kind][0], chosen)
        return linked(text, env) if kind == "signoff" else finished(text, env)

    def put(rel, text):
        # lint_spec rejects duplicate numbers; this guard keeps a missed case from dropping a file silently.
        if rel in files:
            raise AssertionError(f"render would overwrite {rel}, a path it already produced")
        files[rel] = text

    def settle(render):
        # The document cites its own size, which that row changes. Re-render from
        # the last size until the figure matches, as the write-back does.
        text = render(0)
        for _ in range(SELF_ROW_RENDERS):
            again = render(len(text.encode("utf-8")))
            if again == text:
                break
            text = again
        return text

    a = spec["abbrev"]
    res_forms = resolution_forms(templates["task"])
    menv = env_for("master", spec)
    menv.vals["sum of all sessions"] = D(sum(len(s["sessions"]) for s in spec["sprints"]))
    plan_files, write_sets, all_tasks = [], [], []
    for sp in spec["sprints"]:
        xx = f"{sp['number']:02d}"
        senv = env_for("sprint", sp, sprint=sp)
        senv.vals.update({"XX": M(xx), "Sprint Name": M(sp["name"]), "SprintName": M(sp["name"])})
        session_files, senv.task_texts = [], []
        for se in sp["sessions"]:
            sd, sid = session_dir(sp, se), session_id(spec, sp, se)
            common = {"XX": M(xx), "YY": M(f"{se['number']:02d}"), "SprintName": M(sp["name"]),
                      "Session Name": M(se["name"]), "SessionName": M(se["name"])}
            opt = se.get("optional_sections", ())
            renv = env_for("recovery", se, sprint=sp, session=se)
            renv.vals.update(common)
            if two:  # the one row with this name says when somebody made the plan
                renv.vals["today"] = M(spec["created"])
            recovery = document("recovery", renv, opt)
            task_texts = []
            for t in se["tasks"]:
                name = task_filename(spec, sp, se, t)

                def render_task(size, t=t, name=name, sp=sp, se=se, common=common):
                    tenv = env_for("task", t, sprint=sp, session=se, task=t, res_forms=res_forms,
                                   self_name=name, self_bytes=size, self_k=0.0)
                    tenv.vals.update(common)
                    tenv.vals.update({"##": M(f"{t['number']:02d}"), "Agent": M(t["agent"]),
                                      "TaskName": M(t["name"]), "Haiku|Sonnet|Opus": M(t["agent"]),
                                      "X": M(t["estimate_k"])})
                    return document("task", tenv, t.get("optional_sections", ()))

                task_texts.append((name, settle(render_task)))

            def render_orchestration(size, sp=sp, se=se, sd=sd, sid=sid, common=common, opt=opt,
                                     recovery=recovery, task_texts=task_texts):
                models = {t["agent"].lower() for t in se["tasks"]} or {""}
                doc_class = content_class_for(Path("x.md"))[1]

                def plan_file(kind, num_bytes):
                    tokens = max(estimate_tokens(num_bytes, m, doc_class) for m in models)
                    return f"{sid}-{kind}.md", _fmt_kib(num_bytes), _fmt_k(tokens)

                # The plan folder is unknown here, so the session folder stands in for the plan root.
                folder = root / sd
                entries = surface_entries(
                    [(folder / name, text) for name, text in task_texts],
                    [plan_file("Orchestration", size),
                     plan_file("Recovery", len(recovery.encode("utf-8")))], folder, root)
                oenv = env_for("orchestration", se, sprint=sp, session=se, surface=entries)
                oenv.vals.update(common)
                oenv.vals.update({"DIRECT | DELEGATED": M(se["mode"]), "previous session*": M(se["prerequisite"]),
                                  "2-3 sentences describing what this session*": M(se["objective"])})
                oenv.vals.update(_session_doc_values(spec, sp, se, oenv.vals["today"][1], config))
                return document("orchestration", oenv, opt)

            # The surface reads the task texts, so the Orchestration renders last and is put first.
            session_files.append((f"{sd}/{sid}-Orchestration.md", settle(render_orchestration)))
            session_files.append((f"{sd}/{sid}-Recovery.md", recovery))
            session_files.extend((f"{sd}/{name}", text) for name, text in task_texts)
            session_files.append((f"{sd}/Outputs/.gitkeep", ""))
            senv.task_texts.extend((root / sd / name, text) for name, text in task_texts)
        # The Write-Set reads every task text of the sprint, so the Sprint Plan renders last and is put first.
        senv.write_set = sprint_write_set(senv)
        plan_files.append((sprint_plan_path(spec, sp),
                           document("sprint", senv, sp.get("optional_sections", ()))))
        if two and len(sp["sessions"]) > 1:
            genv = env_for("signoff", sp, sprint=sp)
            genv.vals.update({"XX": M(xx), "Sprint Name": M(sp["name"])})
            plan_files.append((signoff_path(spec, sp), document("signoff", genv, ())))
        plan_files.extend(session_files)
        write_sets.append((root / sprint_dir(sp), [(o["path"], tid, kib, tok) for o, tid, _, kib, tok in senv.write_set]))
        all_tasks.extend(senv.task_texts)
    # The Write-Sets table sums every Sprint Plan, so the Master Plan renders last and is put first.
    # One stand-in plan root, so that a spelling has one key in every sprint.
    keyed = [keyed_write_set(rows, all_tasks, write_sets[0][0], root) for _folder, rows in write_sets]
    joined = joined_outputs([key for rows in keyed for key, _ in rows], {p.name: p.parent for p, _ in all_tasks})
    keyed = [[(joined.get(key, key), row) for key, row in rows] for rows in keyed]
    menv.write_sets = [path_figures(rows) or {} for rows in keyed]
    # Per sprint, each path key with its first authored spelling.
    menv.spellings = [{key: row[0] for key, row in reversed(rows)} for rows in keyed]
    put(f"{a}-Master-Plan.md", document("master", menv, spec.get("optional_sections", ())))
    for rel, text in plan_files:
        put(rel, text)
    return files, rec


def write_tree(files, out_dir):
    out = Path(out_dir)
    if out.exists() and any(out.iterdir()):
        raise FileExistsError(str(out))
    for rel, text in files.items():
        p = out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text.encode("utf-8"))


