#!/usr/bin/env python3
"""Find the template slots of a plan of version 2 that nothing filled.

A slot is a name in braces that a template holds, such as `{owner name}`. It reaches a plan file in one of two forms: as an author
marker, `<!-- FILL: {owner name} -->`, or with its bare braces on a line that the render passes through.

Functions:

* `open_slots(skeleton, files, templates_dir, spec=None)`: `{path: [slot name, ...]}`, in the order of the file and each name once.
  A file without an open slot has no entry. `skeleton` is what the render gave, and `files` is the same tree with the bodies and
  the write-backs in it. With `spec`, the merged spec, only a file that version 2 renders counts. Without it each file counts.
* `slot_errors(slots)`: one line for each open slot, which names the file and the slot.
* `of_version_2(rel, spec)`: whether version 2 renders the file at this path. The version of its session decides, and for a file
  above the sessions the version of the plan.

A name counts when the template of that file holds it, the skeleton holds it in its place, and it still stands there in the filled
file. The place is the text beside the slot on its line. So a brace of a body text or of a typed value, such as an `awk` program, is
no slot. These names stay legal:

* a name of `RUNTIME_NAME_RE`, which the run or the write-back fills
* a bare name in a callout or a fence, which shows a form or belongs to the spawn prompt
* a bare name in the Sprint Signoff. The close fills it, and no bodies file can. An author marker there is an open slot, because
  nobody can fill it

What this script cannot see: a marker whose name the template lacks, a bare slot over more than one line, and a slot of the Sprint
Signoff that the render should have filled and passed through. A write-back that changes the words beside an open slot hides it.
"""

import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True

SIGNOFF_END = "-Sprint-Signoff.md"
SESSION_FILE_RE = re.compile(r"-(S\d{2,}-\d{2,})-[^/\\]*$")
MARKER_RE = re.compile(r"<!-- FILL: \{(.*?)\} -->")
FIGURE_RE = re.compile(r"\d[\d.,]*")
TAG_RE = re.compile(r"\d+\x00")


def _kind(rel):
    from scaffold_plan import file_kind
    return "signoff" if rel.endswith(SIGNOFF_END) else file_kind(rel)


def of_version_2(rel, spec):
    """Whether version 2 renders this file, by the version of its session or of the plan."""
    from plan_fields import _sessions, version_of
    form = SESSION_FILE_RE.search(rel)
    return version_of(spec, next((session for _at, name, session in _sessions(spec) if form and name == form[1]), None)) == 2


def _bare_slots(text):
    """(name, line) for each name in braces that `unmasked_braces` reports, so both read one rule for callouts and fences."""
    from scaffold_plan import norm, unmasked_braces
    lines = text.split("\n")
    # The number of its line stands in each brace, because `unmasked_braces` returns the names alone.
    tagged = "\n".join(line.replace("{", f"{{{k}\0") for k, line in enumerate(lines))
    for hit in unmasked_braces(tagged):
        name = TAG_RE.sub("", hit)
        if unmasked_braces(f"{{{name}}}"):
            yield norm(name), _bare_line(lines[int(hit.split("\0", 1)[0])])


def _bare_line(line):
    """A line without the mark `REQUIRED`, `OPTIONAL` or `CONDITIONAL` at its end, which the render can take away."""
    from scaffold_render import KEEP_COMMENT
    return re.sub(rf"\s*{KEEP_COMMENT.pattern}.*?-->\s*$", "", line).rstrip()


def _cut(line, name, spans):
    """For each place of a slot on its line: (the fixed texts of the line, the number of the one that holds the slot).

    `spans` lists what can hold another text in the filled file, as (start, end, name or None).
    """
    from scaffold_plan import norm
    for own in spans:
        if own[2] is None or norm(own[2]) != name:
            continue
        parts, start, at = [], 0, 0
        for a, b, _inner in spans:
            if (a, b) == own[:2]:
                at = len(parts)
                continue
            parts.append(line[start:a])
            start = b
        yield [*parts, line[start:]], at


def _fits(parts, line):
    """Whether a line consists of these texts, in this order, with anything between two of them."""
    if len(parts) == 1:
        return line == parts[0]
    first, *middle, last = parts
    if not line.startswith(first):
        return False
    at = len(first)
    for part in middle:
        found = line.find(part, at)
        if found < 0:
            return False
        at = found + len(part)
    return line.endswith(last) and len(line) - len(last) >= at


def _beside(parts, at):
    """The one text that holds the slot, open on each side where the line goes on. A body text of more lines can stand there."""
    return [*[""][:at], parts[at], *[""][:len(parts) - 1 - at]]


def _marker_spans(line):
    """The author markers of a line, and its figures, which a write-back can change."""
    marks = [(m.start(), m.end(), m[1]) for m in MARKER_RE.finditer(line)]
    figures = [(m.start(), m.end(), None) for m in FIGURE_RE.finditer(line) if not any(a <= m.start() < b for a, b, _name in marks)]
    return sorted(marks + figures, key=lambda span: span[:2])


def _open_markers(skeleton, filled, names):
    from scaffold_plan import norm
    lines = [line.rstrip() for line in filled.split("\n") if "<!-- FILL: {" in line]
    for line in (row.rstrip() for row in skeleton.split("\n")):
        for name in dict.fromkeys(norm(m[1]) for m in MARKER_RE.finditer(line)):
            if name in names and any(_fits(_beside(parts, at), row) for parts, at in _cut(line, name, _marker_spans(line)) for row in lines):
                yield name


def _open_bare(skeleton, filled, body):
    from scaffold_render import brace_spans
    held, still = {}, {}
    for name, line in _bare_slots(body):
        held.setdefault(name, []).extend(_cut(line, name, brace_spans(line)))
    for name, line in _bare_slots(filled):
        still.setdefault(name, []).append(line)
    for name, line in _bare_slots(skeleton):
        if any(_fits(parts, line) and any(_fits(_beside(parts, at), row) for row in still.get(name, ())) for parts, at in held.get(name, ())):
            yield name


def open_slots(skeleton, files, templates_dir, spec=None):
    """{path: [slot name, ...]} for each file with a slot of its template that no field, body or run time name filled."""
    from scaffold_plan import RUNTIME_NAME_RE, norm
    from scaffold_render import (
        TEMPLATE_FILES,
        brace_spans,
        extract_body,
        strip_plain_comments,
    )
    bodies, found = {}, {}
    for rel, text in skeleton.items():
        kind = _kind(rel)
        if kind is None or rel not in files or (spec is not None and not of_version_2(rel, spec)):
            continue
        if kind not in bodies:
            body = strip_plain_comments(extract_body(Path(templates_dir) / TEMPLATE_FILES[kind]))
            bodies[kind] = body, {norm(inner) for _a, _b, inner in brace_spans(body)}
        body, names = bodies[kind]
        slots = [*_open_markers(text, files[rel], names), *(() if kind == "signoff" else _open_bare(text, files[rel], body))]
        if slots := [name for name in dict.fromkeys(slots) if not RUNTIME_NAME_RE.fullmatch(name)]:
            found[rel] = slots
    return found


def slot_errors(slots):
    """One line for each open slot."""
    return [f"{rel}: no field, no body and no run time name fills the slot {{{name}}}" for rel, names in slots.items() for name in names]
