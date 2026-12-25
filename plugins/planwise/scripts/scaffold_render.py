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
CONDITIONAL marker. Callouts, fenced code and the spawn-prompt skeleton fence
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
"""

import copy
import os
import posixpath
import re
import sys
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode = True  # a direct run must not grow scripts/__pycache__
sys.path.insert(0, str(Path(__file__).resolve().parent))

from constants import OLD_BUILD_DEFAULT_PLACEHOLDER
from dispatch_preflight import paths_meet
from lint_gate_checks_layers import (
    _SPRINT_FOLDER_RE,
    _clean_path,
    _row_paths,
    cross_sprint_reads,
    row_path_words,
)
from lint_plan_strategy import plan_file_cell
from markdown_parser import PLAN_TIME_FLAG, fence_step, retried_cells, split_row_cells
from markdown_parser import data_rows as _data_rows
from markdown_parser import fenced_lines as _fenced
from markdown_parser import section_span as _section_span
from read_limits import estimate_tokens
from scaffold_depends import MASTER_FILE_RE, depends_writeback
from token_saver_derived import (
    _QUALIFIER_RE,
    _names_no_path,
    _write_set_keys,
    joined_outputs,
    keyed_write_set,
    path_figures,
    plain_path,
    role_spellings,
    root_path,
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
    is_command_corpus,
    substitute_roots,
)
from token_saver_writeback import _TOKEN_HEADERS, _fmt_k, _fmt_kib

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TEMPLATES = PLUGIN_ROOT / "templates"
TEMPLATE_FILES = {
    "master": "master-plan.md",
    "sprint": "sprint-plan.md",
    "orchestration": "orchestration.md",
    "recovery": "recovery.md",
    "task": "task-file.md",
}
KEEP_COMMENT = re.compile(r"<!--\s*(REQUIRED|OPTIONAL|CONDITIONAL)\b")
FILL = "<!-- FILL: {%s} -->"
SEPARATOR = "---"
# The run fills these names at dispatch, so a render keeps them literal. A `writeback:` name is
# written by the build write-back after the render (the Measured footer), so it stays literal too.
RUNTIME_NAME_RE = re.compile(r"plugin_root|census:\S+|run:\S+|writeback:\S+")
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

def brace_spans(text):
    """Outermost balanced brace groups as (start, end, inner); nested groups included."""
    spans, stack = [], []
    for i, ch in enumerate(text):
        if ch == "{":
            stack.append(i)
        elif ch == "}" and stack:
            a = stack.pop()
            if not stack:
                spans.append((a, i + 1, text[a + 1:i]))
    return spans


def brace_sub(text, fn):
    out, pos = [], 0
    for a, b, inner in brace_spans(text):
        out.append(text[pos:a])
        out.append(fn(inner, text[a:b]))
        pos = b
    out.append(text[pos:])
    return "".join(out)


def norm(name):
    return " ".join(name.split())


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


def strip_comments(text):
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


def strip_plain_comments(text):
    """Strip comments on plain lines only; callouts, fences and the skeleton fence pass through.

    Line classes follow `process()`, so a line this function protects is a line
    `process()` passes through. A comment opened on a plain line is stripped up
    to its close, even across a line that would otherwise be protected.
    """
    out, run, depth, skel, in_comment = [], [], (), False, False

    def flush():
        if run:
            # The added newline lets a comment-only last line drop with its own line ending.
            s = strip_comments("\n".join(run) + "\n")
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

class Rec:
    """Per template, per distinct placeholder name, the set of dispositions seen."""

    def __init__(self):
        self.data = {}

    def add(self, tmpl, name, kind):
        self.data.setdefault(tmpl, {}).setdefault(norm(name), set()).add(kind)

    def names(self, tmpl, text, kind):
        for _a, _b, inner in brace_spans(text):
            self.add(tmpl, inner, kind)

    def classes(self, tmpl):
        out = {}
        for name, kinds in self.data.get(tmpl, {}).items():
            for k in ("metadata", "derived", "fill", "inert"):
                if k in kinds:
                    out[name] = k
                    break
        return out


def M(value):
    return ("metadata", value)


def D(value):
    return ("derived", value)


# ---------------------------------------------------------------- substitution

def lookup(vals, name):
    if name in vals:
        return vals[name]
    for k, v in vals.items():
        if k.endswith("*") and name.startswith(k[:-1]):
            return v
    return None


def sub_line(line, env, extra=None):
    vals = dict(env.vals)
    if extra:
        vals.update(extra)

    def repl(inner, whole):
        name = norm(inner)
        if RUNTIME_NAME_RE.fullmatch(name):
            env.rec.add(env.tmpl, name, "inert")
            return whole
        hit = lookup(vals, name)
        if hit:
            env.rec.add(env.tmpl, name, hit[0])
            return str(hit[1])
        env.rec.add(env.tmpl, name, "fill")
        return FILL % name

    return brace_sub(line, repl)


def skel_line(line, env):
    keep = {k: env.vals[k] for k in ("Abbrev", "XX", "YY") if k in env.vals}

    def repl(inner, whole):
        name = norm(inner)
        if name in keep:
            env.rec.add(env.tmpl, name, keep[name][0])
            return str(keep[name][1])
        env.rec.add(env.tmpl, name, "inert")
        return whole

    return brace_sub(line, repl)


def session_total(session):
    return sum(t["estimate_k"] for t in session["tasks"])


def sprint_total(sprint):
    return sum(session_total(s) for s in sprint["sessions"])


def output_phrase(outs):
    q = [f"`{o}`" for o in outs]
    return q[0] if len(q) == 1 else ", ".join(q[:-1]) + ", and " + q[-1]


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


def is_outputs_path(path):
    """Whether a spec path is the session's own `Outputs` folder or a path below it, trailing qualifiers aside."""
    text = plain_path(_clean_file_cell(path))
    while m := _QUALIFIER_RE.search(text):
        text = text[:m.start()].rstrip("/")
    return f"{text}/".startswith("Outputs/")


def write_paths(sprint):
    paths = []
    for s in sprint["sessions"]:
        for t in s["tasks"]:
            for o in t["outputs"]:
                if not is_outputs_path(o) and o not in paths:
                    paths.append(o)
    return paths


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


def consume(env, lines, i, n, kind):
    env.rec.names(env.tmpl, "\n".join(lines[i:i + n]), kind)


def table_run(lines, i):
    """Number of consecutive table rows starting at line i (the template's example rows)."""
    j = i
    while j < len(lines) and lines[j].startswith("|"):
        j += 1
    return j - i


def H(pattern, fn):
    return (re.compile(pattern), fn)


FIELD_RE = re.compile(r"^(\*\*[^*]+:\*\*).*$", re.DOTALL)


def field_sub(line, value):
    """Replace everything after a `**Label:**` with `value`, across a joined multi-line span too."""
    return FIELD_RE.sub(lambda m: f"{m.group(1)} {value}", line)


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
        row = re.sub(r"^\| \d+ \|", f"| {s['number']:02d} |", lines[i], count=1)
        rows.append(sub_line(row, env, {"SprintName": M(s["name"]), "What this sprint delivers": M(s["purpose"]),
                                        "count": D(len(s["sessions"]))}))
    return (rows, n)


def m_ordering(lines, i, env):
    consume(env, lines, i, 1, "metadata")
    return ([re.sub(r"`.*`", lambda _m: f"`{env.spec['ordering']}`", lines[i])], 1)


def sized_row(header, cells):
    """One Write-Set row in `header` order. Every token header gets the `~tokens` cell, an unknown one `n/a`."""
    names = ("~tokens" if name in _TOKEN_HEADERS else name for name in header)
    return f"| {' | '.join(cells.get(name, 'n/a') for name in names)} |"


def m_writesets(lines, i, env):
    """One row per sprint, sized by the write-back's own `write_set_sums`."""
    header = table_header(lines, i)
    n = table_run(lines, i)
    consume(env, lines, i, n, "derived")
    rows = []
    for s, paths in zip(env.spec["sprints"], env.write_sets):
        count, kib, tokens = write_set_sums(paths)
        text = ", ".join(f"`{p}`" for p in write_paths(s)).replace("|", "\\|")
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
    pairs = env.spec.get("parallel_pairs") or []
    if not pairs:
        return (["| none declared | n/a - no parallel pair declared | serial order, no parallelism claimed |"], n)
    spellings = {s["number"]: names for s, names in zip(env.spec["sprints"], env.spellings)}
    rows = []
    for a, b in pairs:
        shared = sorted(path for key, path in spellings[a].items() if key in spellings[b])
        inter = ", ".join(f"`{p}`" for p in shared) or "∅"
        verdict = "✅ disjoint — parallel stands" if not shared else "❌ NOT disjoint — serialized"
        rows.append(f"| Sprint-{a:02d} ∥ Sprint-{b:02d} | {inter} | {verdict} |")
    return (rows, n)


def m_rows(key, fields):
    def fn(lines, i, env):
        items = env.spec.get(key) or []
        if not items:
            return None
        n = table_run(lines, i)
        consume(env, lines, i, n, "metadata")
        return (["| " + " | ".join(str(r[f]) for f in fields) + " |" for r in items], n)
    return fn


def m_tracking(lines, i, env):
    n = table_run(lines, i)
    consume(env, lines, i, n, "metadata")
    rows = []
    for s in env.spec["sprints"]:
        for se in s["sessions"]:
            row = re.sub(r"Sprint-\d+", f"Sprint-{s['number']:02d}", lines[i], count=1)
            row = re.sub(r"Session-\d+-", f"Session-{se['number']:02d}-", row, count=1)
            rows.append(sub_line(row, env, {"Name": M(se["name"])}))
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
]


# ---- sprint-plan handlers

def s_session_rows(lines, i, env):
    n = table_run(lines, i)
    consume(env, lines, i, n, "metadata")
    rows = []
    for k, se in enumerate(env.sprint["sessions"], 1):
        sid = session_id(env.spec, env.sprint, se)
        rows.append(f"| {k} | {sid} | {se['name']} | {se['objective']} | ~{session_total(se)}K |")
    return (rows, n)


def sprint_write_set(env):
    """(path, task id, role cell, KiB cell, ~Tokens cell) per written path and task of the sprint.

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
            items.extend((o, tid, role_for(o, t, env.sprint, se, env.project_root))
                         for o in t["outputs"] if not is_outputs_path(o))
    # The plan folder is unknown here, so the sprint folder stands in for the plan root.
    figures = writeset_figures([(o, tid) for o, tid, _role in items], env.task_texts, shares,
                               env.project_root / sprint_dir(env.sprint), env.project_root)
    return [(path, tid, role_cell(role, estimated=source not in ("cited", "measured")),
             kib or "0.0", tokens or _fmt_k(0))
            for (path, tid, role), (kib, tokens, source) in zip(items, figures)]


def s_writeset_rows(lines, i, env):
    """The Write-Set rows that `sprint_write_set` derived, or one `none` row."""
    header = table_header(lines, i)
    n = table_run(lines, i)
    consume(env, lines, i, n, "derived")
    rows = []
    for path, tid, role, kib, tokens in env.write_set:
        cells = {"path": "`{}`".format(path.replace("|", "\\|")), "task": tid, "role": role,
                 "kib": kib, "~tokens": tokens}
        rows.append(sized_row(header, cells))
    if not rows:
        rows.append(sized_row(header, {"path": "none", "kib": "0.0", "~tokens": _fmt_k(0)}))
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
    rows = [f"| {t['number']} | {t['name']}: {t['title']} | {t['agent']} | ~{t['estimate_k']}K | {dep_text(t)} |"
            for t in env.session["tasks"]]
    return (rows, n)


SPRINT_INNER = [H(r"\| 1 \| \{Task description\} \|", task_rows)]
SPRINT = [
    H(r"\*\*Estimated Tokens:\*\* ~\{XX\}K", h_derived("XX", lambda env: sprint_total(env.sprint))),
    H(r"\| 1 \| \{ABBREV\}-S\{XX\}-01 \|", s_session_rows),
    H(r"\| `\{path/or/directory\}` \| \{ABBREV\}", s_writeset_rows),
    H(r"### Session 01: \{SessionName\}", s_session_block),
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
    # The plan folder is unknown here, so the session folder stands in for the plan root.
    folder = env.project_root / session_dir(env.sprint, env.session)
    own = {task_filename(env.spec, env.sprint, env.session, t): folder for t in tasks.values()}
    rows = []
    for k, members in layers(env.session["tasks"]).items():
        first, shared = {}, set()
        paths = [(o, m) for m in members for o in tasks[m]["outputs"] if not _names_no_path(o)]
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
        wt = " / ".join(", ".join(f"`{o}`" for o in tasks[m]["outputs"]) for m in members)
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
        rows.append(f"| {' | '.join(cells)} |")
    return (rows, n)


def o_task_files(lines, i, env):
    n = table_run(lines, i)
    consume(env, lines, i, n, "metadata")
    rows = []
    for t in env.session["tasks"]:
        fn = task_filename(env.spec, env.sprint, env.session, t)
        rows.append(f"| {t['number']} | [{fn}]({fn}) | {t['agent']} |")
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


# The plan folder is known only at run time, so each derived path keeps the run-time plan root.
_PLAN_ROOT = "{run:plan_root}"


def _suite_command(config):
    """The `build_commands.test` value of a loaded config, or None when the config, the key or the value
    is missing or blank, or holds the old placeholder that the upgrade retires. `build_commands.default`
    is the build command, so the test command never falls back to it."""
    commands = config.get("build_commands") if isinstance(config, dict) else None
    value = commands.get("test") if isinstance(commands, dict) else None
    value = value.strip() if isinstance(value, str) else ""
    return value if value and value != OLD_BUILD_DEFAULT_PLACEHOLDER else None


def _renderable(command):
    """A configured command the render can place, or None. A command that holds `{` or `}` would read
    as a surviving placeholder in the rendered file, so its line keeps the FILL marker, as for no value."""
    return None if command is None or "{" in command or "}" in command else command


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
    own = [_output_name(o) for t in session["tasks"] for o in t["outputs"] if is_outputs_path(o)]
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


_COVERAGE_CMD_RE = re.compile(r"`python -B [^`]*--side (producer|receiver)[^`]*`")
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
    H(r"\| `\{path\}` \| \{Role\}", o_surface),
    H(r"\*\*Session surface:\*\*", o_surface_total),
    H(r"\| Priority \| File \| Purpose \|", o_required_context),
    H(r"\| 1 \| \{Task 1\} \| [A-Z][a-z]+ \|", task_rows),
    H(r"\*\*Total Estimated:\*\* ~\{XX\}K", h_derived("XX", lambda env: session_total(env.session))),
    H(r"\*\*Declared layers:\*\*", o_layers),
    H(r"\| L1 \| \{1, 2\}", o_intersection),
    H(r"\| 1 \| \[\{Abbrev\}-S", o_task_files),
    H(r"- \[ \] Run `python -B \"\{plugin_root\}/scripts/outputs_coverage\.py\" named --side producer", _o_coverage),
]


# ---- recovery handlers

def r_step_rows(lines, i, env):
    n = table_run(lines, i)
    consume(env, lines, i, n, "metadata")
    rows = []
    for t in env.session["tasks"]:
        row = re.sub(r"^\| \d+ \|", f"| {t['number']} |", lines[i], count=1)
        rows.append(sub_line(row, env, {"Task 1": M(t["name"]), "Agent": M(t["agent"])}))
    return (rows, n)


def passthrough(lines, i, env):
    env.rec.names(env.tmpl, lines[i], "inert")
    return ([lines[i]], 1)


RECOVERY = [
    H(r"\| 1 \| \{Task 1\} \| \{Agent\} \|", r_step_rows),
    H(r"\| Source Task \|", passthrough),
]


# ---- task-file handlers

def t_depends(lines, i, env):
    consume(env, lines, i, 1, "metadata")
    return ([field_sub(lines[i], dep_text(env.task))], 1)


def t_output(lines, i, env):
    consume(env, lines, i, 1, "derived")
    return ([field_sub(lines[i], output_phrase(env.task["outputs"]))], 1)


ROW_CLASS = {"span": "span row", "command": "command-corpus row"}


def row_forms(example_rows):
    """Per typed kind, the template example row's purpose suffix and (for commands) its size tail.

    The template marks each typed example row by its class name in the purpose cell
    ("… — span row, …", "… — command-corpus row, …"); the text after the purpose
    placeholder is kept verbatim, so a rendered row reads in the template's own form.
    """
    forms = {}
    for kind, label in ROW_CLASS.items():
        row = next((r for r in example_rows if label in r), None)
        if row is None:
            forms[kind] = ("", None)
            continue
        suffix = re.search(r"\{why needed\}([^|]*?)\s*\|\s*$", row)
        tail = re.search(r"(\s+—\s+)(\{N\}[^|]*?)\s*\|", row)
        forms[kind] = (suffix.group(1) if suffix else "", tail.groups() if tail else None)
    return forms


def resolution_forms(body):
    """Per typed kind, the template's resolution-record form, split around its description.

    The task template's Required Context comment gives one record form per typed
    row class, each under a bullet naming the class (`span row`, `command-corpus
    row`) and each dated `{YYYY-MM-DD}:`. Returns {kind: (lead, tail)} where the
    description between them is replaced by the row's own span or command.
    """
    forms, bullet = {}, ""
    for ln in body.split("\n"):
        if ln.lstrip().startswith("- "):
            bullet = ln.lower()
        m = re.search(r"([A-Z][\w-]*(?: [a-z]+)*) \{YYYY-MM-DD\}:\s*(.*)$", ln)
        if not m:
            continue
        parts = re.match(r"^(.*?)(\s+\S+\s+\{N\}.*)$", m.group(2))
        kind = next((k for k, label in ROW_CLASS.items() if label in bullet), None)
        if kind and parts and kind not in forms:
            forms[kind] = (m.group(1) + " {YYYY-MM-DD}: ", parts.group(2))
    return forms


def row_cell(row):
    if rc_kind(row) == "command":
        return f"`{row['command']}`"
    if rc_kind(row) == "span":
        return f"`{row['path']}` {row['span']}"
    return f"`{row['path']}`"


def resolution_gaps(text, task):
    """Typed rows of `task` with no resolution record line in the rendered task text."""
    records = [ln for ln in text.split("\n") if not ln.startswith("|")]
    return [r for r in task["required_context"]
            if rc_kind(r) in ROW_CLASS and not any(row_cell(r) in ln for ln in records)]


def role_key(path, sprint, session, root):
    """(comparison key, whether it is a session `Outputs/` path) of one spec path.

    The key has forward slashes, no leading `./`, no trailing slash and its root
    placeholders expanded. `Outputs` and any path below it read from the session
    folder. Any other path below `root`, on disk or not, is keyed by its path
    from `root`, so an absent file and its folder get one spelling.
    """
    text = _clean_file_cell(path)
    if is_outputs_path(path):
        return f"{session_dir(sprint, session)}/{plain_path(substitute_roots(text, root.resolve()))}", True
    return root_path(text, root), False


def role_for(path, task, sprint, session, root):
    """READ, EDIT or CREATE: what `task` does to `path`, from its `outputs` and the disk.

    A path matches an output when it, or a folder above it, is that output. A
    folder output needs no trailing slash and need not exist. The role comes from
    the path's own existence, not the folder's. A trailing qualifier, such as
    `(helpers)` or `:10`, is not part of the name. An output's trailing qualifier
    is not part of its name either.

    The plan folder is unknown here, so a session `Outputs/` file counts as absent,
    and a path that ends in its session-relative text is the same file, whichever
    of the row and the output has the longer spelling.
    """
    key, row_in_session = role_key(path, sprint, session, root)
    spellings = role_spellings(key, root)
    split = [spelling.split("/") for spelling in spellings]
    names = ["/".join(parts[:n]) for parts in split for n in range(len(parts), 0, -1)]
    own_dir = session_dir(sprint, session)
    for out in task["outputs"]:
        out_key, out_in_session = role_key(out, sprint, session, root)
        if not out_key:
            continue
        # A folder above the session folder is one that every plan may hold, so its tail proves nothing.
        if any(name == out_name or (out_in_session and name.endswith("/" + out_name))
               or (row_in_session and name.startswith(own_dir) and out_name.endswith("/" + name))
               for out_name in role_spellings(out_key, root) for name in names):
            in_session = row_in_session or out_in_session
            return "EDIT" if not in_session and os.path.exists(root / spellings[-1]) else "CREATE"
    return "READ"


def role_cell(role, estimated=False):
    return f"{role} {PLAN_TIME_FLAG}" if estimated or role == "CREATE" else role


# A bold mark: a `**` pair around a name, with no slash just inside it. Any other `**` is a glob.
_BOLD_PAIR_RE = re.compile(r"\*\*(?![/\\])([^*]+)(?<![/\\])\*\*")


def names_absent_file(path, env):
    """Whether a row's path names one file or folder that is not on disk.

    A command cell names its own output, `n/a` or `none` names nothing and a
    pattern names a set, so none of them is one absent file. A session
    `Outputs/` path is absent, as `role_for` reads it.
    """
    # The cell cleaner drops every `**`, so a glob one is kept as `*` before it runs.
    name = _clean_file_cell(_BOLD_PAIR_RE.sub(r"\1", path).replace("**", "*"))
    while m := _QUALIFIER_RE.search(name):
        name = name[:m.start()].rstrip("/")
    if _names_no_path(path) or is_command_corpus(path) or "*" in name or "?" in name:
        return False
    key = role_key(path, env.sprint, env.session, env.project_root)[0]
    return not os.path.exists(env.project_root / role_spellings(key, env.project_root)[-1])


def row_role(row, env):
    if rc_kind(row) == "command":
        return "READ"
    role = role_for(row["path"], env.task, env.sprint, env.session, env.project_root)
    return role_cell(role, estimated=role == "READ" and names_absent_file(row["path"], env))


def header_cells(lines, i):
    """The header cells of the table that holds line `i`, in the template's own spelling."""
    while i > 0 and lines[i - 1].startswith("|"):
        i -= 1
    return [c.strip() for c in split_row_cells(lines[i])]


def table_header(lines, i):
    """The lowered header cells of the table that holds line `i`."""
    return [c.lower() for c in header_cells(lines, i)]


def role_column(lines, i):
    """The index of the `Role` column of the table that holds line `i`, or None when it has none."""
    header = table_header(lines, i)
    return header.index("role") if "role" in header else None


def context_row(cells, role, role_at):
    """One Required Context row: `cells` with `role` at column `role_at`, or without it for None."""
    cells = [str(c) for c in cells]
    if role_at is not None:
        cells.insert(role_at, role)
    return f"| {' | '.join(cells)} |"


def t_context_rows(lines, i, env):
    n = table_run(lines, i)
    role_at = role_column(lines, i)
    consume(env, lines, i, n, "metadata")
    forms = row_forms(lines[i:i + n])
    rows, records = [], []
    for r in env.task["required_context"]:
        kind = rc_kind(r)
        suffix, tail = forms.get(kind, ("", None))
        record = env.res_forms.get(kind)
        if kind in ROW_CLASS and record is None:
            suffix = ""  # the suffix points to a resolution record the template gives no form for
        elif record:
            vals = {"YYYY-MM-DD": M(env.vals["today"][1])}
            if kind == "command":
                vals.update({"N": M(r["lines"]), "B": M(r["bytes"])})
            records.append(sub_line(record[0], env, vals) + row_cell(r) + sub_line(record[1], env, vals))
        cell = row_cell(r)
        if kind == "command" and tail:
            cell += tail[0] + sub_line(tail[1], env, {"N": M(r["lines"]), "B": M(r["bytes"])})
        rows.append(context_row([r["priority"], cell, f"{r['kib']:.1f}", f"~{r['tokens_k']:.1f}K",
                                 f"{r['purpose']}{suffix}"], row_role(r, env), role_at))
    own = self_row(lines[i:i + n], env, role_at)
    if own:
        rows.append(own)
    if records:
        # Plain lines, not an HTML comment: a FILL marker nested in a comment would close it early.
        rows.append("")
        rows.extend(records)
    return (rows, n)


SELF_LABEL = "self row"
SELF_ROW_RENDERS = 6  # re-renders of one task file; the figure settles in two or three


def self_row(example_rows, env, role_at):
    """The task file's own Required Context row, or "" when the template gives no self row.

    The File cell is the task file's bare name, which the write-back resolves
    against the task file's own folder. The KiB and ~Tokens figures are a seed
    from `env.self_bytes`: the size of the previous render of this file. The
    build write-back replaces them with the measured figures. The Role is READ
    unless the task's `outputs` name this file.
    """
    example = next((r for r in example_rows if SELF_LABEL in r), None)
    if example is None:
        return ""
    purpose = [c for k, c in enumerate(split_row_cells(example)) if k != role_at][-1].strip()
    prios = [int(r["priority"]) for r in env.task["required_context"]
             if str(r["priority"]).isdigit()]
    own = next((o for o in env.task["outputs"]
                if any(name.split("/")[-1] == env.self_name for name in role_spellings(
                    role_key(o, env.sprint, env.session, env.project_root)[0], env.project_root))),
               env.self_name)
    role = role_cell(role_for(own, env.task, env.sprint, env.session, env.project_root))
    size = env.self_bytes
    tokens = estimate_tokens(size, env.task["agent"].lower(), content_class_for(Path("x.md"))[1])
    env.self_k = float(_fmt_k(tokens)[1:-1])
    return context_row([max(prios, default=0) + 1, f"`{env.self_name}`", _fmt_kib(size),
                        _fmt_k(tokens), purpose], role, role_at)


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


def lint_command(config):
    """The `build_commands.lint` value of a loaded config, or None when the config, the key or the value is missing or blank."""
    commands = config.get("build_commands") if isinstance(config, dict) else None
    value = commands.get("lint") if isinstance(commands, dict) else None
    return value.strip() if isinstance(value, str) and value.strip() else None


def _t_per_type_lint(lines, i, env):
    """The `.py` row of Per-File-Type Commands, with the lint command from config `build_commands.lint`.

    With no config, no key, a blank value or a value that holds a brace, the handler declines, so the
    row renders as before: the command is an author FILL marker. The path stays a run-time name either way.
    """
    value = _renderable(lint_command(env.config))
    if value is None:
        return None
    return ([sub_line(lines[i], env, {"per_type_lint_cmd": D(value)})], 1)


def _t_size_gate(lines, i, env):
    """The measured output-size gate, with the task's markdown Outputs as its paths.

    The template gives the heading, a blank line and one row. A session `Outputs/` path is
    written from the run-time plan root, because the gate runs from the project root. A task
    that writes no markdown file gets no section: the three lines and the blank line after
    them are dropped. A template with another layout is declined, so no other line is lost.
    """
    if i + 2 >= len(lines) or "{size_gate_files}" not in lines[i + 2]:
        return None
    folder = f"{_PLAN_ROOT}/{session_dir(env.sprint, env.session)}"
    paths = []
    for output in env.task["outputs"]:
        text = plain_path(_clean_file_cell(output))
        while m := _QUALIFIER_RE.search(text):
            text = text[:m.start()].rstrip("/")
        if text.lower().endswith(".md"):
            paths.append(f"{folder}/{text}" if is_outputs_path(output) else text)
    if not paths:
        consume(env, lines, i, 3, "inert")
        return ([], 4 if i + 3 < len(lines) and not lines[i + 3].strip() else 3)
    # The shell must expand a glob, and the script does not, so a glob goes unquoted.
    files = " ".join(path if set("*?[") & set(path) else f'"{path}"' for path in paths)
    return ([lines[i], lines[i + 1], sub_line(lines[i + 2], env, {"size_gate_files": D(files)})], 3)


TASK = [
    H(r"\*\*Token Budget:\*\*", h_field("token_budget", drop_if_absent=True)),
    H(r"\*\*Runs In:\*\*", h_field("runs_in", drop_if_absent=True)),
    H(r"\*\*Cross-Sprint Refs:\*\*", t_cross_sprint_refs),
    H(r"\*\*Blind To:\*\*", h_field("blind_to", drop_if_absent=True)),
    H(r"\*\*Depends On:\*\*", t_depends),
    H(r"\*\*Output:\*\*", t_output),
    H(r"\| 1 \| \{file path\}", t_context_rows),
    H(r"\*\*Context subtotal:\*\*", t_subtotal),
    H(r"\| `\.py` \| `\{per_type_lint_cmd\}", _t_per_type_lint),
    H(r"### Measured Output-Size Gate", _t_size_gate),
]


# ---------------------------------------------------------------- documents

def sprint_dir(sprint):
    return f"Sprint-{sprint['number']:02d}-{sprint['name']}"


def session_dir(sprint, session):
    return f"{sprint_dir(sprint)}/Session-{session['number']:02d}-{session['name']}"


def session_id(spec, sprint, session):
    return f"{spec['abbrev']}-S{sprint['number']:02d}-{session['number']:02d}"


def task_id(spec, sprint, session, task):
    return f"{session_id(spec, sprint, session)}-{task['number']:02d}"


def task_filename(spec, sprint, session, task):
    return f"{task_id(spec, sprint, session, task)}-{task['agent']}-{task['name']}.md"


_SPRINT_PLAN_NAME_RE = re.compile(r"-S(\d{2})-Sprint-Plan\.md$")
_TOTAL_RE = re.compile(r"(\*\*Total: )(\{writeback:deliverables_total\}|\d+)( deliverables\*\*)")
_TOTAL_REF_RE = re.compile(r"(rather than repeating )(\{writeback:deliverables_total_ref\}|\d+)(\.)")
_WB_DELIVERABLES = "## Deliverables"
_WB_KEYS = "## Contract Keys"


_WB_NAME_RE = re.compile(r"\{writeback:[^}]+\}")
_KEY_COLUMNS = (6, (4, 5))  # the template's width and its Defining Task and Consuming Tasks columns


def _writeback_total(lines, doc, notes, findings):
    span = _section_span(lines, _WB_DELIVERABLES)
    if span is None:  # no heading is skipped; a heading the author changed is a finding
        fenced = _fenced(lines)
        findings.extend(f"NOTE: doc={doc} key=section: {line.strip()}: the heading is not the template's "
                        f"`{_WB_DELIVERABLES}`, so the write-back writes no count. Fix: rename the heading to "
                        f"`{_WB_DELIVERABLES}`."
                        for i, line in enumerate(lines) if i not in fenced and line.startswith(_WB_DELIVERABLES))
        return lines
    rows = _data_rows(lines, span)
    count = 0 if rows is None else rows[1] - rows[0]
    held, body, totals = [], [], 0

    def put(m):
        if m.group(2).isdigit() and int(m.group(2)) != count:
            held.append(m.group(2))
        return f"{m.group(1)}{count}{m.group(3)}"

    for line in lines[span[0]:span[1]]:
        totals += bool(_TOTAL_RE.search(line))
        body.append(_TOTAL_REF_RE.sub(put, _TOTAL_RE.sub(put, line)))
    if held:
        notes.append(f"NOTE: doc={doc} key=section: {_WB_DELIVERABLES}: the body states {held[0]}, and the build "
                     f"writes {count} from the Deliverables rows. Fix: delete the body, or correct its Total to the row count.")
    if not totals:
        findings.append(f"NOTE: doc={doc} key=section: {_WB_DELIVERABLES}: the section holds no Total line, so the "
                        "write-back writes no count. Fix: restore the template's Total line under the table.")
    return lines[:span[0]] + body + lines[span[1]:]


def _key_columns(header):
    """(width, (Defining Task column, Consuming Tasks column)) of a Contract Keys header row."""
    cells = split_row_cells(header)
    named = {cell: k for k, cell in enumerate(cells)}
    default = _KEY_COLUMNS[1]
    return len(cells), (named.get("Defining Task", default[0]), named.get("Consuming Tasks", default[1]))


def _names_sprint(row, abbrev, number, columns=_KEY_COLUMNS):
    """True when a task id in the Defining Task or Consuming Tasks cell of `row` carries sprint `number`."""
    width, at = columns
    cells = retried_cells(row, split_row_cells(row), width)  # a `|` inside a code span shifts the plain cells
    ids = re.compile(rf"(?<![\w-]){re.escape(abbrev)}-S(\d{{2}})-\d{{2}}-\d{{2}}(?!\d)")
    return any(int(m.group(1)) == number for k in at if k < len(cells) for m in ids.finditer(cells[k]))


def _key_names(rows):
    return ", ".join((split_row_cells(row) or [row])[0] for row in rows)


def _writeback_keys(lines, doc, number, abbrev, master, notes, findings):
    named = [([row for row in rows if _names_sprint(row, abbrev, number, columns)], head) for rows, columns, head in master]
    plain = [row for rows, _head in named for row in rows]
    head = next((head for rows, head in named if rows), [])  # the header of the table that gave the rows
    span = _section_span(lines, _WB_KEYS)
    rows = _data_rows(lines, span) if span else None
    if rows is None:
        if plain:  # the register names this sprint, and no table can take its rows
            what = "section" if span is None else "table"
            findings.append(f"NOTE: doc={doc} key=section: {_WB_KEYS}: the Sprint Plan has no Contract Keys {what}, "
                            f"and the Master Plan holds rows {_key_names(plain)} for this sprint. Fix: add the "
                            "template's Contract Keys section (and Contract Keys in the sprint's optional_sections), "
                            "or drop the rows from the Master Plan.")
        return lines
    crlf = lines[rows[0] - 1].endswith("\r")  # the separator row carries the Sprint Plan's own line ending
    authored = [row.rstrip("\r") for row in lines[rows[0]:rows[1]] if "{writeback:" not in row]
    removed = [row for row in authored if row not in plain]
    kept = {_key_names([row]) for row in plain}
    # Dropping a key the table held is a finding. A corrected row of a kept key and an empty table stay a NOTE.
    sink = findings if any(_key_names([row]) not in kept for row in removed) else notes
    if not plain:
        sink.append(f"NOTE: doc={doc} key=section: {_WB_KEYS}: the Master Plan holds no Contract Keys row for this "
                    "sprint, so the table has no rows. Fix: add the rows to the Master Plan, or drop Contract Keys "
                    "from the sprint's optional_sections.")
    elif authored and authored != plain:
        added = [row for row in plain if row not in authored]
        held = f"rows {_key_names(removed)}" if removed else "the same rows in another order"
        wrote = f"rows {_key_names(added)}" if added else "them in master order"
        sink.append(f"NOTE: doc={doc} key=section: {_WB_KEYS}: the body states {held}, and the build writes {wrote} "
                    "from the Master Plan Contract Keys rows. Fix: delete the body, or correct the Master Plan row.")
    # The rows keep the Master Plan's cells, so a table with other columns takes its header too. A plan
    # authored before the template gained a column keeps its own shape this way.
    own = lines[rows[0] - 2:rows[0]]
    if plain and head and split_row_cells(own[0]) != split_row_cells(head[0]):
        own = [line + ("\r" if crlf else "") for line in head]
    return lines[:rows[0] - 2] + own + [row + ("\r" if crlf else "") for row in plain] + lines[rows[1]:]


def _master_register(text):
    """(data rows, key columns, header and separator rows) of the first `## Contract Keys` table in `text`, without CR."""
    lines = text.split("\n")
    span = _section_span(lines, _WB_KEYS)
    rows = _data_rows(lines, span) if span else None
    if rows is None:
        return [], _KEY_COLUMNS, []
    head = [line.rstrip("\r") for line in lines[rows[0] - 2:rows[0]]] if rows[0] - 2 > span[0] else []
    return ([row.rstrip("\r") for row in lines[rows[0]:rows[1]]],
            _key_columns(head[0]) if head else _KEY_COLUMNS, head)


def _register_findings(registers):
    """Finding NOTE lines for register rows no reader can cut, and for tables whose columns differ."""
    lead = f"NOTE: doc=MASTER key=section: {_WB_KEYS}: "
    found = [f"{lead}the row {_key_names([row])} has another cell count than its header, so its task cells cannot "
             "be read. Fix: escape each `|` inside a cell as `\\|`."
             for rows, (width, _at), _head in registers for row in rows
             if len(retried_cells(row, split_row_cells(row), width)) != width]
    if len({tuple(split_row_cells(head[0])) for rows, _columns, head in registers if rows and head}) > 1:
        found.append(f"{lead}the Master Plan and its Part files hold tables with different columns, and a Sprint Plan "
                     "takes one header. Fix: give every table the same columns.")
    return found


def build_owned_lines(text):
    """The lines of a built document the build derives, without CR: Orchestration coverage
    commands, Sprint Plan Total lines and Contract Keys data rows."""
    lines = [line.rstrip("\r") for line in text.split("\n")]
    owned = [line for line in lines if _COVERAGE_CMD_RE.search(line) or _TOTAL_RE.search(line)
             or _TOTAL_REF_RE.search(line)]
    span = _section_span(lines, _WB_KEYS)
    rows = _data_rows(lines, span) if span else None
    return owned + ([] if rows is None else lines[rows[0]:rows[1]])


def sprint_writeback(files, abbrev, master=None):
    """Write the build-owned values of every Sprint Plan in `files`, and the derived Depends On entries.

    Return (new files, NOTE lines, finding NOTE lines). A finding is a `{writeback:` name that
    survives, a Deliverables section with no Total line, Contract Keys rows a table held whose key
    the write-back removed, a register row with a wrong cell count, or register tables with different columns. Pure: reads only the given text. The Deliverables Total line and its "rather than repeating"
    line take the count of the data rows of the first table under `## Deliverables`. The data rows
    of `## Contract Keys` become the Master Plan rows whose Defining Task or Consuming Tasks cell
    names a task of the sprint, verbatim and in master order, each in the Sprint Plan's own line
    ending, under the Master Plan's header when the two headers differ. `master` is the Master Plan text to read instead of the copy in `files`. The
    cross-session and cross-sprint Depends On entries are build-owned too: `depends_writeback`
    writes them into the three layers of each consumer task whose file is in `files`. A second
    pass over the result changes nothing.
    """
    if master is None:  # the Master Plan first, then its Part files
        names = sorted((r for r in files if MASTER_FILE_RE.search(r.replace("\\", "/"))), key=lambda r: ("-Part-" in r, r))
        texts = [files[r] for r in names]
    else:
        texts = [master]
    register = [_master_register(text) for text in texts]
    out, notes, findings = dict(files), [], _register_findings(register)
    for rel, text in files.items():
        m = _SPRINT_PLAN_NAME_RE.search(rel.replace("\\", "/"))
        if not m:
            continue
        doc, number = f"S{m.group(1)}", int(m.group(1))
        new = _writeback_total(text.split("\n"), doc, notes, findings)
        new = "\n".join(_writeback_keys(new, doc, number, abbrev, register, notes, findings))
        findings.extend(f"NOTE: doc={doc} key={name[1:-1]}: no template line takes this name, so it stays literal. "
                        "Fix: restore the template line that holds it, then run the write-back again."
                        for name in dict.fromkeys(_WB_NAME_RE.findall(new)))
        if new != text:
            out[rel] = new
    out, depends_notes, depends_findings = depends_writeback(out, abbrev, master)
    return out, notes + depends_notes, findings + depends_findings


def sprint_plan_path(spec, sprint):
    return f"{sprint_dir(sprint)}/{spec['abbrev']}-S{sprint['number']:02d}-Sprint-Plan.md"


def plan_paths(spec):
    """Every path the render writes, relative to the plan folder, in render order."""
    a = spec["abbrev"]
    paths = [f"{a}-Master-Plan.md"]
    for sp in spec["sprints"]:
        paths.append(sprint_plan_path(spec, sp))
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
    out = process(strip_plain_comments("\n".join(pre)).split("\n"), env, handlers)
    for sec in secs:
        raw = "\n".join(sec)
        if "<!-- OPTIONAL" in sec[0] and heading_text(sec[0]) not in include_optional:
            env.rec.names(env.tmpl, raw, "inert")
            continue
        out.extend(process(strip_plain_comments(raw).split("\n"), env, handlers))
    if footer:
        tail = process(strip_plain_comments("\n".join(footer)).split("\n"), env, handlers)
        # A dropped section takes its own lines only, so the footer's `---` would double the one above.
        if next((ln for ln in reversed(out) if ln.strip()), "").strip() == SEPARATOR:
            tail = tail[1:]
        out.extend(tail)
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(out))
    return text.rstrip("\n") + "\n"


def render_all(spec, templates_dir=DEFAULT_TEMPLATES, *, date=None, project_root=None, plan_dir=None,
               config=None):
    """Return ({relative path: text}, Rec). The spec must already pass lint_spec.

    `project_root` (default: the working directory) is where a `Role` cell looks for an output.
    `plan_dir` is the folder the sprint folders are written into, and the Cross-Sprint Refs line reads it.
    `config` is the loaded project config dict, or None. Each render environment carries it as `config`.
    """
    root = Path(project_root) if project_root else Path.cwd()
    rec, files = Rec(), {}
    bodies = {k: extract_body(Path(templates_dir) / f) for k, f in TEMPLATE_FILES.items()}
    day = date or spec["created"]
    base = {
        "PlanName": M(spec["plan_name"]), "ABBREV": M(spec["abbrev"]), "Abbrev": M(spec["abbrev"]),
        "today's date": M(day), "today": M(day), "timestamp": M(day),
        "next plan*": M(spec.get("prerequisite_for", DEFAULTS["prerequisite_for"])),
    }

    def env_for(tmpl, item, **kw):
        e = SimpleNamespace(tmpl=tmpl, rec=rec, spec=spec, item=item, vals=dict(base),
                            sprint=None, session=None, task=None, project_root=root, config=config,
                            plan_dir=str(Path(plan_dir).resolve()) if plan_dir else None)
        for k, v in kw.items():
            setattr(e, k, v)
        return e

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
    res_forms = resolution_forms(bodies["task"])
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
            recovery = render_doc(bodies["recovery"], renv, RECOVERY, opt)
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
                    return render_doc(bodies["task"], tenv, TASK, t.get("optional_sections", ()))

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
                oenv.vals.update(_session_doc_values(spec, sp, se, day, config))
                return render_doc(bodies["orchestration"], oenv, ORCH, opt)

            # The surface reads the task texts, so the Orchestration renders last and is put first.
            session_files.append((f"{sd}/{sid}-Orchestration.md", settle(render_orchestration)))
            session_files.append((f"{sd}/{sid}-Recovery.md", recovery))
            session_files.extend((f"{sd}/{name}", text) for name, text in task_texts)
            session_files.append((f"{sd}/Outputs/.gitkeep", ""))
            senv.task_texts.extend((root / sd / name, text) for name, text in task_texts)
        # The Write-Set reads every task text of the sprint, so the Sprint Plan renders last and is put first.
        senv.write_set = sprint_write_set(senv)
        plan_files.append((sprint_plan_path(spec, sp),
                           render_doc(bodies["sprint"], senv, SPRINT, sp.get("optional_sections", ()))))
        plan_files.extend(session_files)
        write_sets.append((root / sprint_dir(sp), [(p, tid, kib, tok) for p, tid, _, kib, tok in senv.write_set]))
        all_tasks.extend(senv.task_texts)
    # The Write-Sets table sums every Sprint Plan, so the Master Plan renders last and is put first.
    # One stand-in plan root, so that a spelling has one key in every sprint.
    keyed = [keyed_write_set(rows, all_tasks, write_sets[0][0], root) for _folder, rows in write_sets]
    joined = joined_outputs([key for rows in keyed for key, _ in rows], {p.name: p.parent for p, _ in all_tasks})
    keyed = [[(joined.get(key, key), row) for key, row in rows] for rows in keyed]
    menv.write_sets = [path_figures(rows) or {} for rows in keyed]
    # Per sprint, each path key with its first authored spelling.
    menv.spellings = [{key: row[0] for key, row in reversed(rows)} for rows in keyed]
    put(f"{a}-Master-Plan.md", render_doc(bodies["master"], menv, MASTER, spec.get("optional_sections", ())))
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


def rc_kind(row):
    return row.get("kind", "path") if isinstance(row, dict) else None
