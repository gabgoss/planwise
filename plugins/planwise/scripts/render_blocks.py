"""Which blocks of a template a document keeps.

This module imports nothing from `scaffold_render`, whose `render_doc` calls `kept_sections` before a handler sees a line.

A block is a section, a callout or a list item. The first comment beside its heading, its title or its box is its mark:

* `<!-- REQUIRED -->`: each document has the block.
* `<!-- REQUIRED when: <condition> -->`: the documents have it for which the condition of `plan_conditions.py` holds.
* `<!-- OPTIONAL ... -->`: `optional_sections` chooses an H2 with this mark. Any other block stays with the section around it. Two sections of version 2
  follow the rows that the build has for them: `## Deferred Authoring` stands only with a row of `deferred_rows` of `render_overview.py`, also when
  `optional_sections` names it, and `## Pre-Known Cross-Task Coordination Flags` stands also with a row of `flag_rows` of `render_handovers.py`.

Version 2 follows the first mark. A heading or a callout without one, an unknown condition, and a condition beside any other text stop the render.
Version 1 judges only what the plans of that version can lack: an H2 with the mark `OPTIONAL` anywhere follows `optional_sections`, `NEW_BLOCKS` and
`NEW_ITEMS` drop what only version 2 fills, and each other block stays. It also loses the pairs of `NEW_PAIRS`, and the comments of each pair.

A section ends at the next heading of its level or above, or where a pair ends that opened in front of it. The `---` behind an H3 belongs to the
section around it. A callout with a condition of its own stays when only the H3 above it goes, because it says itself when it holds.
`omit_sections` of a task names a block that it leaves out: `<!-- OMITTED: <name>: <reason> -->` stands in its place, also where the condition of the block does not hold.

What it cannot see: a line of a list item that is not indented.
"""

import re
import sys
from collections import namedtuple

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from markdown_parser import fence_step
from render_rows import PAIR_RE, plan_text, task_id

OMITTED = "<!-- OMITTED: "
# What version 1 drops: a block with one of these conditions, a list item with one of those, and these pairs of the task file.
NEW_BLOCKS = ("claims has any", "rules has any", "items has any", "gates has any")
NEW_ITEMS = ("spec version is 2", "mode is DIRECT")
NEW_PAIRS = ("parts", "effects")
HEADING_RE = re.compile(r"(#{2,6}) ")
ITEM_RE = re.compile(r"(\s*)(?:[-*+]|\d+[.)]) ")
CALLOUT_RE = re.compile(r"\s*\[![\w-]+\][+-]?")
QUOTE_RE = re.compile(r"\s*> ?")
COMMENT_RE = re.compile(r"<!--.*?-->")
CODE_RE = re.compile(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)")
MARK_RE = re.compile(r"<!--\s*(?:REQUIRED(?: when:\s+(?P<when>[^<>]*?[^<>\s]))?|(?P<optional>OPTIONAL)\b.*?)\s*-->")
WHEN_RE = re.compile(r"<!--\s*REQUIRED when:")
TAIL_RE = re.compile(r"\s*\(Required (?:when|for|if) .*\)$")
# `level` is that of a heading and of the quote around a callout, and 0 for a list item. The lines run from `start` to `end`, which is behind the last one.
Block = namedtuple("Block", "kind level start end line")


# ---------------------------------------------------------------- the blocks of a text

def _kinds(lines, quoted=False):
    """What each line is: `text`, `quote` or `code`. The lines of a fence are code, and the renderer ends the prompt skeleton at its first bare fence."""
    kinds, depth, skeleton = [], (), False
    for line in lines:
        if skeleton:
            kinds.append("code")
            skeleton = line.strip() != "```"
        elif not quoted and not depth and line.startswith("```markdown"):
            kinds.append("code")
            skeleton = True
        elif depth or line.startswith("```"):
            kinds.append("code")
            depth = fence_step(line, depth)
        else:
            kinds.append("quote" if line.lstrip().startswith(">") else "text")
    return kinds


def _section_end(lines, kinds, start, level):
    opened = set()
    end = len(lines)
    for k in range(start + 1, len(lines)):
        if kinds[k] != "text":
            continue
        heading, pair = HEADING_RE.match(lines[k]), re.fullmatch(r"<!-- (/?)from: (\S+) -->", lines[k].strip())
        if pair and not pair[1]:
            opened.add(pair[2])
        if (heading and len(heading[1]) <= level) or (pair and pair[1] and pair[2] not in opened):
            end = k
            break
    if level > 2:
        bare = _bare_end(lines, start, end)
        end = _bare_end(lines, start, bare - 1) if bare > start + 1 and lines[bare - 1].strip() == "---" else bare
    return end


def _bare_end(lines, start, end):
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    return end


def _item_end(lines, start, indent):
    """Behind the last line below a list item that is indented deeper than its mark."""
    end = start + 1
    for k in range(start + 1, len(lines)):
        if lines[k].strip():
            if len(lines[k]) - len(lines[k].lstrip()) <= indent:
                break
            end = k + 1
    return end


def blocks(lines, first=0, level=0):
    """Each `Block` of a text, those inside of another one too. `level` counts the quotes around the text."""
    kinds, found, k = _kinds(lines, level > 0), [], 0
    while k < len(lines):
        if kinds[k] == "quote":
            end = next((j for j in range(k, len(lines)) if kinds[j] != "quote"), len(lines))
            inner = [QUOTE_RE.sub("", line, count=1) for line in lines[k:end]]
            starts = [j for j, kind in enumerate(_kinds(inner, True)) if kind == "text" and CALLOUT_RE.match(inner[j])]
            found += [Block("callout", level + 1, first + k + j, first + k + stop, inner[j]) for j, stop in zip(starts, (*starts, len(inner))[1:], strict=True)]
            found += blocks(inner, first + k, level + 1)
            k = end
            continue
        heading, item = (HEADING_RE.match(lines[k]), ITEM_RE.match(lines[k])) if kinds[k] == "text" else (None, None)
        if heading and not level:
            found.append(Block("heading", len(heading[1]), first + k, first + _section_end(lines, kinds, k, len(heading[1])), lines[k]))
        elif item:
            found.append(Block("item", 0, first + k, first + _item_end(lines, k, len(item[1])), lines[k]))
        k += 1
    return found


def mark_of(line):
    """The match of `MARK_RE` for the first comment of a line outside of a code span, or None when it is no mark."""
    comment = COMMENT_RE.search(CODE_RE.sub(lambda span: " " * len(span[0]), line))
    return MARK_RE.fullmatch(comment[0]) if comment else None


def block_name(text):
    """The name of a heading or a callout as `omit_sections` gives it: no `#`, no type, no mark and no `(Required when ...)`."""
    text = CALLOUT_RE.sub("", QUOTE_RE.sub("", COMMENT_RE.sub("", text)).lstrip("#"), count=1)
    return " ".join(TAIL_RE.sub("", text.strip()).split())


# ---------------------------------------------------------------- the choice

def _omissions(env):
    """{name: the comment in its place} for `omit_sections` of a task of version 2."""
    from scaffold_plan import _is_text, _rows
    task, found = getattr(env, "typed_task", None), {}
    if getattr(env, "version", 1) == 1 or not task:
        return found
    place = f"{task_id(env.spec, env.sprint, env.session, env.task)}, `omit_sections`"
    for row in _rows(task, "omit_sections"):
        name, reason = row.get("name"), row.get("reason")
        if not _is_text(name) or not _is_text(reason):
            raise ValueError(f"{place}: each entry needs a `name` and a `reason`, got {row!r}")
        reason = " ".join(plan_text(reason, env.typed_plan, place, env.project_root, task=task).split())
        # An arrow would end the comment.
        found[block_name(name)] = f"{OMITTED}{block_name(name)}: {reason} -->".replace("-->", "-- >", reason.count("-->"))
    return found


def _check(found, lines, template):
    """Refuse what version 2 cannot judge, also in a block that this document drops."""
    from plan_conditions import CONDITIONS
    named = {block.start for block in found}
    for block in found:
        mark = mark_of(block.line)
        if block.kind != "item" and not mark:
            raise ValueError(f"{template}: the {block.kind} {block.line.strip()!r} has no mark, so nobody can say which plan needs it. "
                             "Put `<!-- REQUIRED when: <condition> -->`, `<!-- REQUIRED -->` or `<!-- OPTIONAL -->` behind it, in front of any other comment")
        if mark and mark["when"] and mark["when"] not in CONDITIONS:
            raise ValueError(f"{template}: the {block.kind} {block.line.strip()!r} has the unknown condition {mark['when']!r}. "
                             f"Use one of these, or add it to `CONDITIONS` of plan_conditions.py: {'; '.join(CONDITIONS)}")
    for k, kind in enumerate(_kinds(lines)):
        if kind == "text" and k not in named and WHEN_RE.search(CODE_RE.sub("", lines[k])):
            raise ValueError(f"{template}: the line {lines[k].strip()!r} has a condition, and it is no heading, callout or list item. "
                             "Move the mark to the block that depends on the condition")


def _is_wanted(name, env, chosen, version):
    """Whether a document has an optional section: by `optional_sections`, or by the rows that version 2 has for it."""
    if version == 2 and env.tmpl == "master" and name == "Deferred Authoring":
        from render_overview import deferred_rows
        return bool(deferred_rows(env))
    if version == 2 and env.tmpl == "orchestration" and name == "Pre-Known Cross-Task Coordination Flags" and name not in chosen:
        from render_handovers import flag_rows
        return bool(flag_rows(env))
    return name in chosen


def _keeps(block, env, chosen):
    """Whether a document keeps a block that nobody omits."""
    mark = mark_of(block.line)
    when, version = mark["when"] if mark else None, getattr(env, "version", 1)
    whole = block.kind == "heading" and block.level == 2
    if whole and (mark and mark["optional"] if version == 2 else "<!-- OPTIONAL" in block.line):
        return _is_wanted(" ".join(COMMENT_RE.sub("", block.line)[3:].split()), env, chosen, version)
    if version == 2:
        return not when or when in env.holds
    return when not in NEW_BLOCKS and not (block.kind == "item" and when in NEW_ITEMS)


def _old_pairs(lines, kinds, task):
    """The lines that version 1 loses: each comment of a pair, and in a task file the text of `NEW_PAIRS` with the fixed paragraph above the parts."""
    gone, inside = set(), None
    for k, line in enumerate(lines):
        pair = kinds[k] == "text" and PAIR_RE.fullmatch(line.strip())
        opened = re.match(r"<!-- from: (\S+)", line.strip()) if pair else None
        if opened and task and opened[1] in NEW_PAIRS and f"<!-- /from: {opened[1]} -->" in map(str.strip, lines[k:]):
            inside, j = opened[1], k - 1
            while inside == "parts" and j > 0 and not lines[j].strip():
                j -= 1
            above = []
            while inside == "parts" and j > 0 and kinds[j] == "text" and lines[j].strip() and not PAIR_RE.fullmatch(lines[j].strip()):
                above.append(j)
                j -= 1
            if not any(HEADING_RE.match(lines[j]) or "{" in lines[j] for j in above):
                gone.update(above)
        if pair or inside:
            gone.add(k)
        if pair and inside and line.strip() == f"<!-- /from: {inside} -->":
            inside = None
    return gone


def _can_go(block):
    """Whether `omit_sections` can name a block: a heading or a callout with a condition, also one that does not hold."""
    mark = mark_of(block.line)
    return block.kind != "item" and mark and mark["when"] and mark["when"] != "spec version is 1"


def _kept(lines, env, template, chosen, omitted):
    found, two = blocks(lines), getattr(env, "version", 1) == 2
    if two:
        _check(found, lines, template)
    gone, notes = set() if two else _old_pairs(lines, _kinds(lines), env.tmpl == "task"), {}
    for block in found:  # a heading first, so that a callout below it can stay
        if block.kind == "heading" and not _keeps(block, env, chosen):
            gone.update(range(block.start, block.end))
            if block.level == 2:
                return [], gone
    for block in found:
        if block.kind == "callout" and block.level == 1 and two and mark_of(block.line)["when"] and _keeps(block, env, chosen):
            gone.difference_update(range(block.start, block.end + (block.end < len(lines) and not lines[block.end].strip())))
    for block in found:
        name = block_name(block.line)
        if name in omitted and _can_go(block):
            notes[block.start] = ["", omitted[name], ""]
            gone.update(range(block.start, block.end))
        elif block.kind != "heading" and not _keeps(block, env, chosen):
            gone.update(range(block.start, block.end))
    # A note inside of another omitted block goes with it.
    inner = {start for start in notes for block in found if block.start in notes and block.start < start < block.end}
    out = []
    for k, line in enumerate(lines):
        out += notes[k] if k in notes and k not in inner else []
        out += [] if k in gone else [line]
    return out, gone


def kept_sections(sections, env, template, chosen=()):
    """The lines that each section of a template keeps for the document of `env`, none for a section that it drops.

    Each section is a list of lines without its plain comments. `env.holds` has the names of the conditions that hold, and `chosen` the headings that
    `optional_sections` names. The names in the braces of a dropped line count as `inert` in the record of the render.
    """
    omitted, out = _omissions(env), []
    could = dict.fromkeys(block_name(block.line) for lines in sections for block in blocks(lines) if _can_go(block)) if omitted else {}
    if left := [name for name in omitted if name not in could]:
        raise ValueError(f"{task_id(env.spec, env.sprint, env.session, env.task)}, `omit_sections`: {left[0]!r} is no conditional block of {template}. "
                         f"Name one of these: {'; '.join(could)}")
    for lines in sections:
        kept, gone = _kept(lines, env, template, chosen, omitted)
        env.rec.names(env.tmpl, "\n".join(lines[k] for k in sorted(gone)), "inert")
        out.append(kept)
    return out
