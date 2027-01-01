#!/usr/bin/env python
"""Count the three scaffold deviation classes in a plan folder, reading the plan templates at run time.

The templates stay the single source of every heading and every required line.
This script imports their parsing from `scaffold_plan.py` and carries no heading
text of its own. The harmonizer runs it after a scaffold, and a proof run grades
a scaffold with it.

Command (run with `python -B`):

    check PATH [--templates DIR] [--bodies-dir DIR]
        PATH is one plan folder, normally `Exec-{Abbrev}/`. The script walks PATH
        for *.md, skips `Outputs/`, and takes each file's kind from its name as
        `scaffold_plan.py check-headings` does. --templates defaults to this
        plugin's own templates/ folder. --bodies-dir names the folder of the bodies
        files. It adds the plan notes to the files of version 2.

Output lines, one per deviation, then one total line that is always last:

    CLASS_A <file> missing "<template heading>"
    CLASS_B <file> missing "<template line prefix, checklist item or skeleton line>"
    CLASS_C <PATH parent> missing Scaffold-{Abbrev}/
    OWED <file> missing "<heading, callout or list item>" (<field>)
    deviations: A=<n> B=<n> C=<n>

<file> is the path relative to PATH with forward slashes.

Classes:
    A  A graded `##` heading of the file kind's template is absent. Orchestration,
       sprint, task and Recovery files are graded. A Master Plan is never graded here,
       because a scaffolded one is written from a different template. Orchestration,
       sprint and task files are graded on the headings marked REQUIRED. A Recovery
       file is graded on every template `##` heading with no OPTIONAL marker.
       An Orchestration whose `**Mode:**` line reads DELEGATED is also graded on each `##`
       heading marked `REQUIRED for DELEGATED mode`. Any other conditional marker is not graded.
    B  A required template line is absent: `**Total Estimated:**` and `**Mode:**`
       in an Orchestration, `**Total Sessions:**` in a Master Plan, and each
       `- [ ] **{Label}**` item of the Orchestration template's
       `## Post-Session Checklist` section. A checklist item counts as present
       with its box empty or checked (`- [x]`), and only its bold label is
       compared, so a reworded label is reported as missing.
       In a DELEGATED Orchestration, each `##` line inside the fence of the template's
       `## Spawn-Prompt Skeleton` section is required inside that fence of the file. A
       trailing `(...)` note is ignored. With the section absent, Class A reports it.
    C  PATH is an `Exec-{Abbrev}` folder and its parent holds no `Scaffold-{Abbrev}/`.
       For any other folder name Class C is not graded and the total prints C=0.

Version 1, a session folder without a fields copy: the classes above and nothing else.

Version 2, a session folder with a fields copy, and each file of a sprint or a plan whose copies
say version 2. `spec_from_copies` of `plan_fields.py` joins the copies, `conditions` says what
holds for a file, and `kept_sections` of `render_blocks.py` says which blocks the file then keeps:
    OWED  A heading, a callout or a list item of the template whose first mark is
          `<!-- REQUIRED when: <condition> -->`, whose condition holds, and which the file lacks.
          An `<!-- OMITTED: <name>: <reason> -->` comment counts as the block. A block inside of
          a missing one is not named, and an `OPTIONAL` block is never owed. (<field>) is the
          field that the condition reads. No total counts these lines.
    A, B  A heading or a checklist item whose condition does not hold is not required, and a Recovery
          heading with a condition is graded as OWED only. One that holds and also carries
          a mark of version 1 gives a line of its class and an OWED line. Both name one element, and
          the check `required-element` of `plan_checks.py` reports it once.
    Sprint Plan  The template shows the heading of one sample session. Each session with a copy owes its own one.
    Files  Also the Execution Input, the Sprint Signoff, the summary of a session and, with
          --bodies-dir, the plan notes, when they exist. A Master Plan whose `**Type:**` line
          reads `Execution Plan (scaffolded from Discovery)` is compared with
          `scaffolding-master-plan.md`, and any other with `master-plan.md`. A file and its
          `-Part-<N>-` files are one text.

`scan(root, tpl, owed=None, bodies_dir=None)` returns the pairs (class, line) of A and B. A list as
`owed` receives one finding of `plan_checks.finding` for each OWED element.

What it cannot see in version 2: a condition that only a session without a copy meets, a rule that
only a body text names while no `bodies_dir` is given, a sprint with no copy at all, whether a block
still says what its template says, and which one of two blocks with one name is missing.

Headings and required lines count only outside a fence, except the skeleton lines. Fence
tracking resyncs as `scaffold_plan.py check-headings` does, so one unbalanced fence cannot
hide later headings.

Exit codes: 0 clean, 1 one or more deviations, 2 PATH missing or not a folder, a
template unreadable (`ERROR: template unreadable`), a plan file unreadable or not
UTF-8 (`ERROR: cannot read plan file <path>`), or a fields copy that nobody can
read or judge (`ERROR: cannot read the fields copies`). An OWED line counts as a deviation.
"""

import argparse
import re
import sys
from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode = True  # a direct run must not grow scripts/__pycache__
sys.path.insert(0, str(Path(__file__).resolve().parent))

import scaffold_plan as sp
import scaffold_render as sr

DEFAULT_TEMPLATES = sp.DEFAULT_TEMPLATES
# Kinds graded for Class A. The master kind is absent on purpose: file_kind maps every
# -Master-Plan.md to templates/master-plan.md, but a scaffolded Master Plan is written
# from templates/scaffolding-master-plan.md, whose headings differ.
CLASS_A_KINDS = ("orchestration", "sprint", "task", "recovery")
REQUIRED_MARKER = re.compile(r"<!--\s*REQUIRED\s*-->\s*$")
# templates/recovery.md marks no H2 REQUIRED. Every Recovery H2 that carries no
# OPTIONAL marker is required, so a Recovery file cut before its last required
# heading loses a graded one. A cut after that heading is not detected.
UNMARKED_KINDS = ("recovery",)
OPTIONAL_MARKER = re.compile(r"<!--\s*OPTIONAL\b")
# The Orchestration H2s marked `REQUIRED for DELEGATED mode` are graded only in an
# Orchestration whose `**Mode:**` line reads DELEGATED. They sit in the same dict
# as the bare-marker lists, under this key.
DELEGATED_MARKER = re.compile(r"<!--\s*REQUIRED for DELEGATED mode\s*-->\s*$")
DELEGATED_KEY = "orchestration-delegated"
# The `##` lines inside this section's ```markdown fence are body text of the spawn
# prompt, so no heading check sees them. Class B grades them in a DELEGATED Orchestration.
SKELETON_SECTION = "## Spawn-Prompt Skeleton"
FENCE_RUN_RE = re.compile(r"^(`{3,})(.*)$")
TRAILING_NOTE_RE = re.compile(r"\s*\(.*\)$")
# Class B lines: (file kind, field label). The prefix is read from the template line
# that carries the label at run time:
#   orchestration -> templates/orchestration.md `**Total Estimated:** ~{XX}K tokens`
#   orchestration -> templates/orchestration.md `**Mode:** {DIRECT | DELEGATED}`
#   master        -> templates/master-plan.md and templates/scaffolding-master-plan.md `**Total Sessions:**`
# Class B also grades the checklist items of one template section, per CLASS_B_CHECKLISTS:
#   orchestration -> templates/orchestration.md `## Post-Session Checklist`, every `- [ ] **{Label}**` line
# The labels are read from that section only, because the template carries other
# `- [ ] **...**` lines in other sections.
CLASS_B_LINES = (
    ("orchestration", "Total Estimated"),
    ("orchestration", "Mode"),
    ("master", "Total Sessions"),
)
CLASS_B_CHECKLISTS = (
    ("orchestration", "Post-Session Checklist"),
)
CHECKLIST_ITEM_RE = re.compile(r"^- \[ \] \*\*(.+?)\*\*")
EXEC_RE = re.compile(r"^Exec-(.+)$")
# The kinds that no render writes. Only the marks of version 2 grade them, and those of a Signoff.
OWED_TEMPLATES = {"scaffolding-master": "scaffolding-master-plan.md", "ei": "execution-input.md", "notes": "plan-notes.md",
                  "summary": "summary-template.md"}
SCAFFOLDED_RE = re.compile(r"\*\*Type:\*\* Execution Plan \(scaffolded from Discovery\)")
SPRINT_FILES = (("sprint", re.compile(r".+-Sprint-Plan\.md")), ("signoff", re.compile(r".+-Sprint-Signoff\.md")),
                ("ei", re.compile(r".+-Execution-Input(?:-Part-\d+-.+)?\.md")))
PART_RE = re.compile(r"-Part-\d+-.+\.md$")
OMITTED_RE = re.compile(r"<!--\s*OMITTED:\s*(.+?)\s*-->")
BOX_RE = re.compile(r"^[\s>]*(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s*)?")
SESSION_ID_RE = re.compile(r"\bS\d{2,}-\d{2,}\b")
SAMPLE_SESSION_RE = re.compile(r"Session \d+: .*\(\{ABBREV\}-S\{XX\}-\d+\)")
CONDITION_RE = re.compile(r"(.+?) (?:is|has) ")
# What a broken copy makes of a function that expects a value of another type.
BROKEN = (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, ArithmeticError, RecursionError, StopIteration)
# What the copies of one plan half say: the folder that holds its sprints, the joined spec, and the values that `conditions` takes.
Half = namedtuple("Half", "folder spec root config bodies")


def template_body(templates_dir, kind):
    return sp.extract_body(Path(templates_dir) / sp.TEMPLATE_FILES[kind])


def _marked_headings(templates_dir, kind, marker):
    """The (heading text, pattern) of each H2 of the kind's template that carries `marker`."""
    _pre, secs = sp.split_sections(template_body(templates_dir, kind))
    return [(sp.norm_heading(s[0]), sp.heading_pattern(sp.norm_heading(s[0])))
            for s in secs if marker.search(s[0].rstrip("\r"))]


def required_headings(templates_dir):
    """Per graded kind: list of (heading text, pattern) for each required H2.

    A required H2 is one marked REQUIRED, or, for a kind in UNMARKED_KINDS, one
    with no OPTIONAL marker. The extra key DELEGATED_KEY holds the Orchestration
    H2s marked `REQUIRED for DELEGATED mode`, which `scan` grades only in a
    DELEGATED Orchestration.
    """
    out = {kind: _marked_headings(templates_dir, kind, REQUIRED_MARKER)
           for kind in CLASS_A_KINDS if kind not in UNMARKED_KINDS}
    for kind in UNMARKED_KINDS:
        _pre, secs = sp.split_sections(template_body(templates_dir, kind))
        out[kind] = [(sp.norm_heading(s[0]), sp.heading_pattern(sp.norm_heading(s[0])))
                     for s in secs if not OPTIONAL_MARKER.search(s[0])]
    out[DELEGATED_KEY] = _marked_headings(templates_dir, "orchestration", DELEGATED_MARKER)
    return out


def checklist_labels(templates_dir, kind, section):
    """The `- [ ] **{Label}**` labels of one `## {section}` section of the kind's template."""
    _pre, secs = sp.split_sections(template_body(templates_dir, kind))
    sec = next((s for s in secs if sp.norm_heading(s[0]) == f"## {section}"), None)
    if sec is None:
        raise ValueError(f"template for kind {kind} has no ## {section} section")
    labels = [m.group(1) for ln in sec[1:] if (m := CHECKLIST_ITEM_RE.match(ln.rstrip("\r")))]
    if not labels:
        raise ValueError(f"template for kind {kind} has no - [ ] **...** item under ## {section}")
    return labels


def line_prefixes(templates_dir):
    """Per kind: (reported line, pattern) for each required line Class B grades.

    The `**Label:**` prefixes come from the template lines named in CLASS_B_LINES. The
    checklist items come from the template sections named in CLASS_B_CHECKLISTS, and
    their pattern accepts an empty or a checked box.
    """
    out = {}
    for kind, label in CLASS_B_LINES:
        pat = re.compile(r"^(\*\*" + re.escape(label) + r":\*\*)")
        prefix = next((m.group(1) for ln in template_body(templates_dir, kind).split("\n")
                       if (m := pat.match(ln))), None)
        if prefix is None:
            raise ValueError(f"template for kind {kind} has no line starting **{label}:**")
        out.setdefault(kind, []).append((prefix, re.compile(re.escape(prefix))))
    for kind, section in CLASS_B_CHECKLISTS:
        for label in checklist_labels(templates_dir, kind, section):
            out.setdefault(kind, []).append(
                (f"- [ ] **{label}**", re.compile(r"- \[[ xX]\] \*\*" + re.escape(label) + r"\*\*")))
    return out


def skeleton_h2_lines(section):
    """The `## ` lines inside the first ```markdown fence of one section.

    `section` is the list of lines that starts at the SKELETON_SECTION heading. In the
    fence, a run at least as long as the opening one nests with an info string and
    closes without one. A shorter run is plain text, so a four-backtick skeleton may
    hold any ``` block.
    """
    found, run, depth, wanted = [], 0, 0, False
    for ln in section[1:]:
        m = FENCE_RUN_RE.match(ln)
        if depth:
            if m and len(m.group(1)) >= run:
                depth += 1 if m.group(2).strip() else -1
                if wanted and not depth:
                    break
            elif wanted and ln.startswith("## "):
                found.append(sp.norm_heading(ln))
        elif m:
            run, depth, wanted = len(m.group(1)), 1, m.group(2).strip() == "markdown"
        elif ln.startswith("## "):
            break
    return found


def holds_skeleton_line(held, line):
    """Whether `held` carries the template's skeleton line, with or without a task note.

    The trailing parenthetical is a note on both sides: `## Operational Ceiling Notice
    (tasks 01 and 02)` matches `## Operational Ceiling Notice`.
    """
    stem = TRAILING_NOTE_RE.sub("", line)
    return any(x == stem or (x.startswith(f"{stem} (") and x.endswith(")")) for x in held)


def skeleton_lines(templates_dir):
    """The skeleton `## ` lines of the Orchestration template."""
    body = template_body(templates_dir, "orchestration").split("\n")
    start = next((k for k, ln in enumerate(body) if sp.norm_heading(ln) == SKELETON_SECTION), len(body))
    lines = skeleton_h2_lines(body[start:])
    if not lines:
        raise ValueError(f"template for kind orchestration has no ## line in its {SKELETON_SECTION} fence")
    return lines


class PlanReadError(Exception):
    """A plan file could not be read or decoded."""


def outside_fence(text, patterns):
    """Return (H2 headings, other lines), both outside any fence.

    The headings are a dict from each heading to the index of its first line. Fence tracking resyncs the way `scaffold_plan.check_text` does. An H2 met inside
    a fence counts, and resets the depth, when it matches a template heading and the
    fence never closes later. One unbalanced fence then cannot hide every later heading.
    """
    heads, plain, depth = {}, [], ()
    lines = text.split("\n")
    for k, ln in enumerate(lines):
        if ln.startswith("## "):
            h = sp.norm_heading(ln)
            if depth and (not sp._matches(h, patterns) or sp._fence_closes_later(lines, k, depth)):
                continue
            depth = ()
            heads.setdefault(h, k)
            continue
        after = sp.fence_step(ln, depth)
        if not depth and not after:
            plain.append(ln)
        depth = after
    return heads, plain


def class_a(heads, required):
    return [h for h, pat in required
            if not any(pat == x if isinstance(pat, str) else pat.match(x) for x in heads)]


def class_b(plain, checks):
    """The reported line of each check whose pattern matches no plain line at its start."""
    return [shown for shown, pat in checks if not any(pat.match(ln) for ln in plain)]


def load_templates(templates_dir):
    required = required_headings(templates_dir)
    prefixes = line_prefixes(templates_dir)
    patterns = {kind: pats for kind, (pats, _catch) in sp.template_heading_sets(templates_dir).items()}
    return required, prefixes, patterns, skeleton_lines(templates_dir), Path(templates_dir)


# ---------------------------------------------------------------- the fields copies

def _half(folder, bodies_dir):
    """The `Half` of a plan folder, or None without a fields copy."""
    from config_loader import find_config_upward
    from lint_gate_checks_verify import _lint_project_root
    from parse_plans import EXEC_DIR_PREFIX, META_DIR_PREFIX
    from plan_fields import spec_from_copies
    spec = spec_from_copies(folder)
    if spec is None:
        return None
    whole = folder.parent if folder.name.startswith((EXEC_DIR_PREFIX, META_DIR_PREFIX)) else folder
    # The rules look for the plan by its name below the plans folder, whatever the config says.
    spec["plan_name"], config = whole.name, {**(sp.load_render_config(find_config_upward(folder)) or {}), "_plans_dir": whole.parent}
    bodies = {}
    if bodies_dir and Path(bodies_dir).is_dir():
        from plan_build import load_bodies
        bodies = load_bodies(bodies_dir, spec["abbrev"])[0]
    return Half(folder, spec, _lint_project_root(folder), config, bodies)


def _halves(root, bodies_dir):
    """The `Half` of each plan folder with fields copies: PATH, or its `Exec-` and `Meta-` folders."""
    from parse_plans import EXEC_DIR_PREFIX, META_DIR_PREFIX
    from plan_copies import DoubleFolder
    below = [] if any(root.glob("Sprint-*")) else [p for p in sorted(root.iterdir()) if p.is_dir() and p.name.startswith((EXEC_DIR_PREFIX, META_DIR_PREFIX))]
    try:
        return [half for folder in below or [root] if (half := _half(folder, bodies_dir))]
    except BROKEN as exc:
        if isinstance(exc, DoubleFolder):
            raise PlanReadError(str(exc)) from exc
        raise PlanReadError(f"cannot read the fields copies: {type(exc).__name__}: {exc}") from exc


def _numbered(rows, name, pattern):
    """The object of `rows` whose number a folder name gives, or None."""
    match = pattern.match(name)
    return next((row for row in rows if match and row.get("number") == int(match[1])), None)


def _place(path, halves):
    """(kind, `Half`, sprint, session, task) of a file that the marks of version 2 grade, or None."""
    from plan_fields import copies_of, version_of
    half = next((half for half in halves if path.is_relative_to(half.folder)), None)
    if half is None:
        return None
    kind, folder, two = sp.file_kind(path.name), path.parent, version_of(half.spec) == 2
    if folder == half.folder:
        return ("master", half, None, None, None) if two and path.name == f"{half.spec['abbrev']}-Master-Plan.md" else None
    if folder.parent == half.folder:
        sprint = _numbered(half.spec["sprints"], folder.name, sp.SPRINT_FOLDER_RE)
        kind = next((kind for kind, name in SPRINT_FILES if name.fullmatch(path.name)), None)
        return (kind, half, sprint, None, None) if two and sprint and kind else None
    if folder.parent.parent != half.folder or kind not in ("orchestration", "recovery", "task") or not copies_of(folder):
        return None
    sprint = _numbered(half.spec["sprints"], folder.parent.name, sp.SPRINT_FOLDER_RE)
    session = _numbered(sprint["sessions"], folder.name, sp.SESSION_FOLDER_RE) if sprint else None
    task = _numbered(session["tasks"], path.name, sp.NUMBERED_TASK_RE) if session and kind == "task" else None
    return (kind, half, sprint, session, task) if session and (task or kind != "task") else None


def _more_files(halves, bodies_dir):
    """(path, place) of each file outside of the walk: the summary of a typed session, and the plan notes."""
    from plan_fields import copies_of, version_of
    found = []
    for half in halves:
        for copies in filter(None, map(copies_of, half.folder.glob("Sprint-*/Session-*"))):
            folder = copies[0].parent
            sprint = _numbered(half.spec["sprints"], folder.parent.name, sp.SPRINT_FOLDER_RE)
            session = _numbered(sprint["sessions"], folder.name, sp.SESSION_FOLDER_RE) if sprint else None
            if session:
                found.append((folder / "Outputs" / copies[0].name.replace("-Fields.json", "-Summary.md"), ("summary", half, sprint, session, None)))
        if bodies_dir and version_of(half.spec) == 2:
            found.append((Path(bodies_dir) / f"{half.spec['abbrev']}-PlanNotes.md", ("notes", half, None, None, None)))
    return [(path, place) for path, place in found if path.is_file()]


def _holds(place):
    """The names of the conditions that hold for a file. A session with a copy is of version 2."""
    from plan_fields import conditions
    _kind, half, sprint, session, task = place
    texts = ()
    if task:
        body = half.bodies.get("S{:02d}-{:02d}-{:02d}".format(*(row["number"] for row in (sprint, session, task))), {})
        texts = [text for key in ("fills", "sections") for text in body.get(key, {}).values()]
    held = conditions(session, task, spec=half.spec, sprint=sprint, root=half.root, config=half.config, texts=texts)
    return held - {"spec version is 1"} | {"spec version is 2"}


# ---------------------------------------------------------------- the marks of version 2

def _name(kind, line):
    """What a block is compared by, without its marks: the text of a heading or a callout, and the bold label or the first sentence of a list item."""
    from render_blocks import COMMENT_RE, block_name
    if kind != "item":
        return block_name(line)
    text = " ".join(COMMENT_RE.sub("", BOX_RE.sub("", line, count=1)).split())
    label = re.match(r"\*\*(.+?)\*\*", text)
    return label[1] if label else re.split(r"(?<=[.!?])\s", text)[0]


def _name_pattern(name):
    """A slot stands for any text. The heading of a sample sprint, session or section stands for that of any one, with or without its tasks. One with the id
    of a session, as `_each_session` writes it, stands for this session."""
    if re.match(r"(?:Sprint-|Session |Section )\d", name) and not SESSION_ID_RE.search(name):
        name = re.sub(r"\d+", "{number}", re.sub(r" \(Tasks \{.*\}\)$", "", name))
    pattern = sp.heading_pattern(name)
    return re.escape(name) if isinstance(pattern, str) else pattern.pattern.removesuffix(r"\Z")


def _owed_body(tpl_dir, kind):
    """The text of a template without plain comments. What follows the fence of a template of `OWED_TEMPLATES` tells its author how to use it."""
    if kind not in OWED_TEMPLATES:
        return sr.strip_plain_comments(sp.extract_body(tpl_dir / sp.TEMPLATE_FILES[kind]), True)
    lines, depth = sp.extract_body(tpl_dir / OWED_TEMPLATES[kind]).split("\n"), ()
    for k, line in enumerate(lines):
        if not depth and line.strip() == "```":
            lines = lines[:k]
            break
        depth = sp.fence_step(line, depth)
    return sr.strip_plain_comments("\n".join(lines), True)


def _blocks_of(tpl_dir, kind, holds):
    """(the blocks that a file of this kind keeps, the names of those with a condition). Each block is
    (kind, level, name, its condition or None, the indexes of the blocks around it)."""
    from render_blocks import blocks, kept_sections, mark_of
    name = OWED_TEMPLATES.get(kind) or sp.TEMPLATE_FILES[kind]
    pre, secs = sp.split_sections(_owed_body(tpl_dir, kind))
    sections = [part for part in (pre, *secs) if part]
    env = SimpleNamespace(tmpl="deviations", version=2, holds=holds, typed_task=None, rec=SimpleNamespace(names=lambda *_names: None))
    whole = [block for lines in sections for block in blocks(lines)]
    marked = {(block.kind, _name(block.kind, block.line)) for block in whole if (mark := mark_of(block.line)) and mark["when"]}
    chosen = [sr.heading_text(block.line) for block in whole if block.kind == "heading" and block.level == 2]
    kept = []
    for lines in kept_sections(sections, env, name, chosen):
        found, first = blocks(lines), len(kept)
        for block in found:
            mark = mark_of(block.line)
            around = [first + k for k, other in enumerate(found) if other.start < block.start < other.end]
            kept.append((block.kind, block.level, _name(block.kind, block.line), mark["when"] if mark else None, around))
    return kept, marked


def _each_session(kept, place):
    """The blocks of a Sprint Plan with one heading for each session of the sprint in place of the sample one."""
    _kind, half, sprint, _session, _task = place
    out = list(kept)
    for k, (kind, level, name, when, around) in enumerate(kept):
        if kind != "heading" or not SAMPLE_SESSION_RE.fullmatch(name):
            continue
        rows = [(kind, level, re.sub(r"\d+(?=:)", f"{session['number']:02d}", re.sub(r"\(.*\)$", f"({sr.session_id(half.spec, sprint, session)})", name), count=1), when, around)
                for session in sprint["sessions"]]
        out[k:k + 1] = rows[:1] or out[k:k + 1]  # the index of each other block stays
        out += rows[1:]
    return out


def _present(text, wanted):
    """(the (kind, level, name) of each heading, callout and list item outside of a fence, the texts of the `OMITTED` comments).

    A heading that `wanted` matches ends a fence that never closes, as in `outside_fence`.
    """
    from render_blocks import CALLOUT_RE, HEADING_RE, ITEM_RE, QUOTE_RE
    lines, depth, inner = text.split("\n"), (), ()
    found, omitted = [], []
    for k, line in enumerate(lines):
        heading = HEADING_RE.match(line)
        if heading and depth and any(re.fullmatch(p, _name("heading", line)) for p in wanted) and not sp._fence_closes_later(lines, k, depth):
            depth = ()
        after = sp.fence_step(line, depth)
        is_code, depth = bool(depth or after), after
        if is_code:
            continue
        omitted += OMITTED_RE.findall(line)
        quoted = line.lstrip().startswith(">")
        own = QUOTE_RE.sub("", line) if quoted else line
        was, inner = inner, sp.fence_step(own, inner) if quoted else ()
        if was or inner:
            continue
        if heading:
            found.append(("heading", len(heading[1]), _name("heading", line)))
        elif quoted and CALLOUT_RE.match(own):
            found.append(("callout", 0, _name("callout", line)))
        elif ITEM_RE.match(own):
            found.append(("item", 0, _name("item", line)))
    return found, omitted


def owed_blocks(text, kept):
    """(shown text, field) of each block with a condition that `text` lacks. `kept` comes from `_blocks_of`."""
    patterns = [_name_pattern(name) for _kind, _level, name, _when, _around in kept]
    found, omitted = _present(text, [p for p, block in zip(patterns, kept, strict=True) if block[0] == "heading"])
    absent, missing, said = set(), [], set()
    for k, (kind, level, name, when, around) in enumerate(kept):
        if any(kind == other and (kind != "heading" or level == own) and re.fullmatch(patterns[k], given) for other, own, given in found):
            continue
        absent.add(k)
        if any(re.match(patterns[k] + r":\s*\S", note, re.IGNORECASE) for note in omitted) or absent & set(around) or not when or (kind, name) in said:
            continue
        said.add((kind, name))
        shown = f"{'#' * level} {name}" if kind == "heading" else name
        field = CONDITION_RE.match(when)[1].replace(" ", "_")
        missing.append((shown, field, when))
    return missing


def _whole_text(path, rel):
    """The text of a file with its Part files, or of all Part files of an input without a whole file."""
    match, texts = PART_RE.search(path.name), []
    stem = path.name[:match.start()] if match else path.stem
    for part in [*([] if match else [path]), *sorted(p for p in path.parent.glob("*-Part-*.md") if p.name.startswith(f"{stem}-Part-"))]:
        try:
            texts.append(sp.read_lf(part))
        except (OSError, UnicodeDecodeError) as exc:
            raise PlanReadError(f"cannot read plan file {rel.removesuffix(path.name)}{part.name}: {exc}") from exc
    return "\n\n".join(texts)


def _is_later_part(path, places):
    """Whether the grade of another file reads this Part: the whole file, or the first Part when no whole file stands there."""
    match = PART_RE.search(path.name)
    stem = path.name[:match.start()] if match else None
    return bool(match) and any(other != path and other.parent == path.parent and (
        other.name == f"{stem}.md" or (other.name.startswith(f"{stem}-Part-") and other < path)) for other in places)


def _grade_owed(path, rel, place, kept, owed):
    """Append a finding to `owed` for each block that a file owes and lacks."""
    from plan_checks import finding
    kind, half, sprint, session, _task = place
    for shown, field, when in owed_blocks(_whole_text(path, rel), kept):
        more = ", or name it in `omit_sections` with the reason" if kind == "task" else ""
        owed.append(finding(check="required-element", severity="ERROR", file=rel, line=1, command=shown, field=field,
                            session=sr.session_id(half.spec, sprint, session) if session else "",
                            message=f'{rel} lacks "{shown}", which the template requires when: {when}. Put the block back{more}'))


def _is_scaffolded(text):
    """Whether a Master Plan says that it came from the scaffolding template."""
    return any(SCAFFOLDED_RE.fullmatch(line.rstrip()) for line in outside_fence(text, ())[1])


def _typed_files(root, files, tpl_dir, bodies_dir, with_more):
    """({path: its place}, {path: the result of `_blocks_of`}) of each file of version 2. `with_more` adds the files outside of the walk."""
    halves = _halves(root, bodies_dir)
    try:
        places = {f: place for f in files if (place := _place(f, halves))} if halves else {}
        places.update(_more_files(halves, bodies_dir) if halves and with_more else [])
        kept = {}
        for f, place in places.items():
            kind = "scaffolding-master" if place[0] == "master" and _is_scaffolded(sp.read_lf(f)) else place[0]
            kept[f] = _blocks_of(tpl_dir, kind, _holds(place))
            if kind == "sprint":
                kept[f] = _each_session(kept[f][0], place), kept[f][1]
    except BROKEN as exc:
        raise PlanReadError(f"cannot read the fields copies: {type(exc).__name__}: {exc}") from exc
    return places, kept


def _not_required(kind, kept, marked):
    """The lines of the classes A and B that a file of version 2 does not need: the blocks that its fields drop, and in a
    kind of `UNMARKED_KINDS` each block with a condition."""
    gone = marked if kind in UNMARKED_KINDS else marked - {(block[0], block[2]) for block in kept}
    return {f"## {name}" if own == "heading" else f"- [ ] **{name}**" for own, name in gone}


def scan(root, tpl, owed=None, bodies_dir=None):
    """The (class, line) pairs of A and B below `root`. `owed` receives the missing blocks of version 2, as the module docstring says."""
    required, prefixes, patterns, skeleton, tpl_dir = tpl
    findings, root = [], Path(root)
    files = sp.collect_plan_files([root])
    places, typed = _typed_files(root, files, tpl_dir, bodies_dir, owed is not None)
    for f in files:
        kind = sp.file_kind(str(f))
        if kind is None:
            continue
        rel = f.relative_to(root).as_posix()
        try:
            text = sp.read_lf(f)
        except (OSError, UnicodeDecodeError) as exc:
            raise PlanReadError(f"cannot read plan file {rel}: {exc}") from exc
        gone = _not_required(kind, *typed[f]) if f in typed else set()
        heads, plain = outside_fence(text, patterns[kind])
        if kind in CLASS_A_KINDS:
            findings += [("A", f'CLASS_A {rel} missing "{h}"') for h in class_a(heads, required[kind]) if h not in gone]
        if kind == "orchestration" and sp.DELEGATED_MODE_RE.search("\n".join(plain)):
            findings += [("A", f'CLASS_A {rel} missing "{h}"') for h in class_a(heads, required[DELEGATED_KEY]) if h not in gone]
            if SKELETON_SECTION in heads:
                held = skeleton_h2_lines(text.split("\n")[heads[SKELETON_SECTION]:])
                findings += [("B", f'CLASS_B {rel} missing "{ln}"')
                             for ln in skeleton if not holds_skeleton_line(held, ln)]
        findings += [("B", f'CLASS_B {rel} missing "{p}"') for p in class_b(plain, prefixes.get(kind, [])) if p not in gone]
    for f, place in places.items() if owed is not None else ():
        if not _is_later_part(f, places):
            _grade_owed(f, f.relative_to(root).as_posix() if f.is_relative_to(root) else f.name, place, typed[f][0], owed)
    return findings


def class_c(root):
    m = EXEC_RE.match(root.name)
    if not m:
        return []
    abbrev = m.group(1)
    if (root.parent / f"Scaffold-{abbrev}").is_dir():
        return []
    return [("C", f"CLASS_C {root.parent.as_posix()} missing Scaffold-{abbrev}/")]


def cmd_check(args):
    root = Path(args.path).resolve()
    if not root.is_dir():
        print(f"ERROR: not a folder: {args.path}")
        return 2
    if args.bodies_dir and not Path(args.bodies_dir).is_dir():
        print(f"ERROR: not a folder: {args.bodies_dir}")
        return 2
    try:
        tpl = load_templates(args.templates)
    except (OSError, UnicodeDecodeError, StopIteration, ValueError, KeyError) as exc:
        print(f"ERROR: template unreadable: {exc}")
        return 2
    owed = []
    try:
        findings = scan(root, tpl, owed, args.bodies_dir)
    except PlanReadError as exc:
        print(f"ERROR: {exc}")
        return 2
    findings += class_c(root)
    for _cls, line in findings:
        print(line)
    for row in owed:
        print(f'OWED {row["file"]} missing "{row["command"]}" ({row["field"]})')
    counts = {c: sum(1 for k, _ in findings if k == c) for c in "ABC"}
    print(f"deviations: A={counts['A']} B={counts['B']} C={counts['C']}")
    return 1 if findings or owed else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Count scaffold deviation classes A, B and C in a plan folder.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="grade one plan folder")
    c.add_argument("path", metavar="PATH")
    c.add_argument("--templates", default=str(DEFAULT_TEMPLATES))
    c.add_argument("--bodies-dir", default=None, help="the folder of the bodies files, which also holds the plan notes")
    args = ap.parse_args(argv)
    return cmd_check(args)


if __name__ == "__main__":
    sys.exit(main())
