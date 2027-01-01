"""Test the headings and the single-task scope line of the plan files of a folder. The commands `check-headings` and `check-scope-line` of `scaffold_plan.py` print the results.

* `check_headings(paths, templates_dir)`: one row for each file with its count of H2 headings and the stray ones.
* `check_scope_lines(paths)`: one row for each DELEGATED Orchestration with its count of the scope clause.
* `file_kind(name)`, `files_below(folder, pattern)`, `collect_plan_files(paths)`: the kind of a plan file by its name, and the files of a plan folder without those of a nested plan.
"""

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import re
from pathlib import Path

from parse_plans import EXEC_DIR_PREFIX, META_DIR_PREFIX
from plan_spec_base import PLAN_MASTER_RE
from scaffold_render import (
    DEFAULT_TEMPLATES,
    TASK_FILE_RE,
    TEMPLATE_FILES,
    brace_spans,
    extract_body,
    fence_step,
    norm_heading,
    read_lf,
    split_sections,
)

# check-headings grades a scaffolding Master Plan against its own template. The extra key lives in a
# heading-only map because render, plan_preflight and its test iterate TEMPLATE_FILES and must not see it.
HEADING_TEMPLATE_FILES = {**TEMPLATE_FILES, "scaffolding-master": "scaffolding-master-plan.md"}
SCAFFOLDING_MASTER_RE = re.compile(r"^\*\*Type:\*\* Execution Plan \(scaffolded from Discovery\)", re.MULTILINE)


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


def files_below(folder, pattern="*.md"):
    """The files below a folder that match `pattern`, without `Outputs/` and every plan nested in another plan's folder."""
    found = {f for one in ("*.md", pattern) for f in folder.rglob(one) if "Outputs" not in f.relative_to(folder).parts}
    return [f for f in _outside_nested_plans(sorted(found)) if f.match(pattern)]


def collect_plan_files(paths):
    """Each file path as given, and the `*.md` files of each folder.

    A folder's walk skips `Outputs/` and every plan nested in another plan's folder.
    """
    files = []
    for p in map(Path, paths):
        if p.is_dir():
            files.extend(files_below(p))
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
