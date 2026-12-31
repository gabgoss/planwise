#!/usr/bin/env python3
"""The checks of `plan_checks.py` on a path or a task in text that no field holds. Each one warns.

* text-read: a path in a step, a criterion or a note that no `reads`, `runs`, `outputs`, `takes` or `untouched` of the task holds, by lint Check 54 of
  `lint_gate_checks_layers.py`. A path that `text-write` or `pointer` reports in the same sentence is left to them.
* text-write: an order to write a file that `outputs` does not hold, by lint Check 43 of `lint_gate_checks_dispatch.py` and by the verbs `WRITES` and
  `PUTS`. In a session of the mode DELEGATED it also reports an order to write the Recovery file, the Orchestration, a plan or a Signoff.
* text-path: a path with a folder, or the target of a link, that neither the disk nor a plan file nor an output of any task holds. It uses the
  resolver of `check_paths` of `check_section_citations.py` over the authored text of all plan files.
* pointer: see, as in, same as, per and the like before a task or a file that no field of the task holds, and a document that a text cites by a
  word alone, such as `the survey says`.
* task-mention: another task beside a number or a name in code marks, when no read and no cited fact links the two tasks, in either direction.
* typed-owner: a sentence that says who writes, reads or owns a file, or that a file or a table stays unchanged, when the fields say otherwise.
  An order such as `leave x.md unchanged` and a criterion speak of their own task, and each other sentence of all tasks of the plan.

Functions for another script. `plan` is the `Plan` of a running check:

* `typed_owner_in(plan, texts)`: yields (`Text`, message) for each sentence of `texts` that differs from the fields. `texts` is a list such as
  `plan.texts`, or `texts_of(name, text)` for a design file. There the words `this task` name nobody and give no hit.
* `masked(text)`: (the sentence with a mark in place of each path, the paths). `MARK.format(k)` stands for `paths[k]`.
* `tasks_of(plan)`: {(session id, task number): `Task`}, where a `Task` has `id`, `up`, `writes` (its paths) and `held` (its `Held`).

What it cannot see: a path with a blank in it, a path that a citation gives, a write in the passive, a write by a command, an owner that a pronoun
names, a sentence of a session of version 1, a task whose number stands in words, a path that begins with a short name in capitals such as `OUT/`, and
a folder of one name.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import json
import os
import posixpath
import re
from collections import namedtuple
from itertools import zip_longest
from pathlib import Path

from lint_verification_gates import SEVERITY_WARNING
from path_words import KNOWN_ENDINGS
from plan_texts import (
    BLANK,
    TEXT_MOMENTS,
    Disk,
    sample,
    told,
    unmarked,
    unquoted,
    words,
)

Task = namedtuple("Task", "id up writes held")

MARK = "\u27e6{}\u27e7"
P = "\u27e6(?:\\d+)\u27e7"
PATHS = rf"{P}(?:(?:\s*,\s*(?:(?:and|or)\s+)?|\s+(?:and|or)\s+){P})*"
_MARK_RE = re.compile("\u27e6(\\d+)\u27e7")
ENDINGS = "|".join(sorted(KNOWN_ENDINGS - {"d", "min", "test", "spec"}, key=lambda name: (-len(name), name)))
_FILE_RE = re.compile(rf"(?:.*/)?[^/]*[^/.][^/]*\.(?:{ENDINGS})", re.IGNORECASE)
_HEADING_RE = re.compile(r"`#+ [^`\n]*`")
_SPAN_RE = re.compile(r"`([^`\n]+)`|\"([^\"\s]+)\"")
_BARE_RE = re.compile(rf"(?<![\w./\\{{}}<>$@:*~%-])(?:~[/\\]|[A-Za-z]:[/\\]|/)?(?:[\w.@+-]+[/\\])*[\w@+-][\w.@+-]*\.(?:{ENDINGS})(?![\w/\\*{{-])(?!\.\w)", re.IGNORECASE)
_LINK_RE = re.compile(r"\[[^\]\n]*\]\(\s*<?([^()\s<>]+)>?[^()\n]*\)")
_ALIAS_RE = re.compile(r"[A-Z][A-Z0-9_]*/")  # a short name for a folder, such as OUT/rows.md
_PRODUCT_RE = re.compile(r"[A-Z]\w*\.js")  # Node.js is no file
_HOST_RE = re.compile(r"(?:[\w-]+\.)+(?:com|org|net|io|dev|ai|gov|edu)(?:/|$)", re.IGNORECASE)
_OPEN_RE = re.compile(r"[{}<>$*?\[\]|%]|://|\.\.\.|\u2026")

ID = r"(?:[A-Z][A-Z0-9]*(?:-META)?-)?S\d{2,}-\d{2,}-\d{2,}(?![\w-])"
ACTOR = rf"(?:this\s+task|(?:the\s+)?tasks?\s+{ID}|{ID}|(?<!\d )task\s+\d+(?![\w-]|\.\d))"
_ID_RE = re.compile(r"(?:(?P<abbrev>[A-Z][A-Z0-9]*(?:-META)?)-)?(?P<session>S\d{2,}-\d{2,})-(?P<number>\d{2,})(?![\w-])")
_AMENDS_RE = re.compile(r"\b(?:amend|absorb|stamp)(?:s|ing)?\b", re.IGNORECASE)  # the verbs of Check 43
_READS_RE = re.compile(r"\b(?:read|consult|load|grep|glob)\b", re.IGNORECASE)  # the verbs of Check 54 in a note
_SPANNED_ID_RE = re.compile(rf"`({ID})`")

# A task-level text that orders something. The other texts of a task stand in its file.
ORDERS = frozenset({"steps.text", "steps.if_fails", "criteria.text", "outcomes.then", "checks.method"})
FILED = frozenset({"line", "item", "row", "fill"})
UNREAD = frozenset({"name", "callout", "code", "cases.given", "cases.result"})

# ---- the words of an order to write
_AT_FRONT = (r"(?:(?:^|[,;:]\s+|[.!?]\s+|\b(?:and|then|also|first|next|finally)\s+)(?:please\s+)?"
             r"|\b(?:runner|task|step|agent|you)\s+(?:(?:must|should|will|shall|may|can)\s+)?(?=[a-z]+\s))")
WRITES = ("write|create|edit|update|change|rewrite|replace|delete|remove|rename|move|fix|repair|extend|overwrite|generate|modify|correct|patch|save|amend|"
          "stamp|absorb")
PUTS = "add|append|insert|record|store|put|copy|log|note|mark|set"
_IN_PLACE = "edit|update|change|rewrite|replace|fix|repair|extend|overwrite|modify|correct|patch|delete|remove|rename"
_LEADS_OFF = r"(?:as|per|like|that|which|what|how|whether|where|who|when|if|so|then|stands?|found|defined|listed|named|used|before|after|because|than|by|until|unless|nothing|not|no|never)\b"
_WORD = rf"(?:(?!{_LEADS_OFF})[^\s,;:.]+\s+)"
_WORDS = rf"{_WORD}{{0,10}}?"
_NOUN = r"(?:(?:the|a|an|its|each|both|new|old|whole|file|files|script|document|table|list|page|module)\s+){0,4}"
_NOT_TAKEN = r"(?!\s+(?:from|with|as|beside|behind|to\s+the|in\s+the)\b)"
_WRITE_RES = tuple(re.compile(form, re.IGNORECASE) for form in (
    rf"{_AT_FRONT}(?:{WRITES}|{PUTS})\s+{_WORDS}(?:into|onto|to)\s+{_NOUN}(?P<paths>{PATHS})",
    rf"{_AT_FRONT}(?:{WRITES})\s+{_NOUN}(?P<paths>{PATHS})(?!\s+(?:from|as|beside|behind|in\s+the)\b)",
    rf"{_AT_FRONT}(?:{WRITES}|{PUTS})\s+{_WORDS}in\s+{_NOUN}(?P<paths>{PATHS})",
    rf"{_AT_FRONT}(?:{_IN_PLACE})\s+(?:(?!{_LEADS_OFF}|(?:in|into|to|from|of)\b)[^\s,;:.]+\s+){{1,5}}?of\s+{_NOUN}(?P<paths>{PATHS})"))
_PLAN_FILE = {"recovery": r"Recovery|(?i:recovery)(?=\s+(?:file|row))", "orchestration": r"Orchestration|(?i:orchestration)(?=\s+file)",
              "sprint": r"(?i:sprint\s+plan)", "master": r"(?i:master\s+plan)", "signoff": r"(?:Sprint\s+)?Signoff|(?i:signoff)(?=\s+file)"}
_PLAN_WRITE_RES = {kind: re.compile(rf"(?i:{_AT_FRONT}(?:{WRITES}|{PUTS})\s+(?:(?!(?:from|for|of)\s){_WORD}){{0,10}}?(?:(?:into|onto|to|in|of)\s+)?(?:(?:the|its|this|own|session)\s+){{0,3}})(?:{name})\b")
                   for kind, name in _PLAN_FILE.items()}
_SHOWN = {"recovery": "the Recovery file", "orchestration": "the Orchestration", "sprint": "the Sprint Plan", "master": "the Master Plan", "signoff": "the Signoff"}

# ---- the words of a pointer
_SEE = r"(?<![\w-])(?:see(?:\s+also)?|as\s+(?:described\s+|defined\s+|stated\s+|listed\s+|shown\s+)?in|(?:the\s+)?same\s+(?:\w+\s+)?as(?:\s+in)?|per|cf\.|refer\s+to|according\s+to)"
_POINT_RE = re.compile(rf"{_SEE}\s+(?:(?:the|file|document|script)\s+){{0,2}}(?:(?P<task>{ACTOR})|(?P<paths>{PATHS}))", re.IGNORECASE)
DOCUMENTS = "survey|report|audit|analysis|study|memo|spec|specification|design|proposal|inventory|assessment|findings|minutes"
_DOCUMENT_RE = re.compile(rf"(?:{_SEE}|(?<![\w-])(?:as|from|against))\s+the\s+(?P<one>{DOCUMENTS})(?=\s*(?:$|[.,;:)]|(?:says?|shows?|lists?|names?|states?|gives?|describes?|"
                          rf"recommends?|and|or|has|holds?)\b))|(?<![\w-])the\s+(?P<two>{DOCUMENTS})\s+(?:says|shows|lists|names|states|describes|recommends|found)\b(?!\s+(?:so|whether|if|that|which)\b)", re.IGNORECASE)

# ---- the words of an owner
_WRITING = "writes|creates|edits|updates|changes|rewrites|modifies|deletes|owns|extends"
_WRITTEN = "written|created|edited|updated|changed|rewritten|modified|deleted|owned|extended"
_ACTIVE_RE = re.compile(rf"(?P<only>only\s+)?(?P<actor>{ACTOR})\s+(?:(?:also|then|alone|later|first)\s+)?(?P<verb>{_WRITING}|reads|is\s+the\s+owner\s+of)\s+{_NOUN}(?P<paths>{PATHS})", re.IGNORECASE)
_PASSIVE_RE = re.compile(rf"(?P<paths>{PATHS})\s+(?:is|are|was|were|gets?)\s+(?P<only>only\s+)?(?P<verb>{_WRITTEN}|read)\s+(?P<late>only\s+)?by\s+(?P<actor>{ACTOR})", re.IGNORECASE)
_DENIED_RE = re.compile(rf"(?P<actor>{ACTOR}|no\s+(?:other\s+)?task|nobody)\s+(?P<not>never\s+|does\s+not\s+|doesn't\s+)?(?:(?:writ|creat|edit|updat|chang|rewrit|modif|delet|own)(?:e?s?|ies|y))\s+"
                        rf"{_NOUN}(?P<paths>{PATHS})", re.IGNORECASE)
_STAYS = r"(?:untouched|unchanged|unmodified|unedited|not\s+(?:edited|changed|modified|touched|written))"
_STAYS_RE = re.compile(rf"(?<!not )(?<!no longer )(?<![\w-]){_STAYS}(?=\s*(?:$|[.,;:)|]|(?:and|but|by|in|until|while|after|during|because|so|here|there|at|throughout)\b))", re.IGNORECASE)
_LINK_WORDS_RE = re.compile(r"(?:\s|\b(?:is|are|was|were|be|been|stays?|remains?|left|kept|keeps?|must|should|will|shall|has|have|to|also|still|file|table|both|all|as|byte|completely|entirely)\b)*", re.IGNORECASE)
_KEPT_RE = re.compile(rf"(?<!not )(?<![\w-])(?:untouched|unchanged)(?:\s+(?:files?|tables?|paths?))?\s*(?:[:|]\s*)?(?P<paths>{PATHS})", re.IGNORECASE)
_TABLE_RES = (re.compile(r"\btable\s+[`\"]?([\w.]+)", re.IGNORECASE), re.compile(r"([\w.]+)[`\"]?\s+table\b", re.IGNORECASE))
_NOT_THERE = words("does not exist", "do not exist", "not exist", "absent", "missing", "no longer", "is gone", "are gone", "was removed", "was deleted", "nonexistent")
_NAMED_NUMBER = re.compile(r"\b(?:steps?|tasks?|criteri(?:on|a)|checks?|layers?|sprints?|sessions?|phase|part|section|option|case|version|line|item)s?\s+\d[\d.]*|\b(?:change|deliverable|flag|finding|row|gate|note|decision|level|figure|table|chapter)s?\s+\d[\d.]*|\u00a7\s*[\d.]+\w*", re.IGNORECASE)
_VALUE_RE = re.compile(r"(?<![\w.{:-])\d[\d.,]*%?(?![\w-])")
_BETWEEN = r"(?:\s+(?!(?:if|unless|when|after|before|for|until|and|or|runs?|re-?runs?)\b)[\w'-]+){0,3}"
_NAME_RE = re.compile(rf"{BLANK}+{_BETWEEN}\s+{ACTOR}|{ACTOR}{_BETWEEN}\s+{BLANK}+", re.IGNORECASE)
_FACT_RE = re.compile(r"\{fact:\s*([^{}]*?)\s*\}")


# ---- the paths of a sentence

def _spelled(path):
    """One spelling of a path, without the part behind it."""
    from typed_surfaces import _tidy
    return _tidy(path.strip())


def _file_word(word):
    """The path that a word names, or None. A slot, a pattern, an address and an ending alone name no file."""
    if not word or re.search(r"\s", word) or word.startswith("-") or _OPEN_RE.search(word) or _HOST_RE.match(word) or _PRODUCT_RE.fullmatch(word):
        return None
    path = _spelled(word)
    return path if _FILE_RE.fullmatch(path) and not re.fullmatch(rf"(?:.*/)?(?:\.(?:{'|'.join(KNOWN_ENDINGS)}))+", path) else None


def masked(text):
    found = []

    def marked(path):
        found.append(path)
        return MARK.format(len(found) - 1)

    def span(match):
        path = _file_word(match[1] or match[2])
        return marked(path) if path else match[0]

    pieces = re.split(r"(`[^`\n]*`)", _SPAN_RE.sub(span, _SPANNED_ID_RE.sub(r"\1", _HEADING_RE.sub("the heading", text))))
    bare = [piece if k % 2 else _BARE_RE.sub(lambda match: marked(path) if (path := _file_word(match[0])) else match[0], piece) for k, piece in enumerate(pieces)]
    return unquoted("".join(bare)), found


def _named(marks, paths):
    return [paths[int(number)] for number in _MARK_RE.findall(marks)]


def _read(plan):
    """(record, sentence with marks, paths) for each authored sentence that a check of this file reads."""
    def made():
        return [(record, *masked(record.text)) for record in plan.texts if record.kind not in UNREAD and not (record.kind == "claims.statement" and record.row.get("kind") == "quote")]
    return plan._once("masked texts", made)


def _listed(names):
    return ", ".join(f"`{name}`" for name in dict.fromkeys(names))


# ---- the fields of the tasks

def tasks_of(plan):
    def made():
        import typed_surfaces
        from plan_edges import _outs
        found = {}
        for _where, up, task in plan.tasks:
            name = plan.task_id(up)
            writes = [f"{path}/" if out.path.endswith("/") else path for out in _outs(up, name) if (path := _spelled(out.path))]
            found[plan.session_of(up), task.get("number") if isinstance(task.get("number"), int) else None] = Task(name, up, writes, typed_surfaces.held_paths(
                typed_surfaces.Typed(name, up, task), plan.root))
        return found
    return plan._once("path tasks", made)


def _own(plan, record):
    return tasks_of(plan).get((record.session, record.task.get("number"))) if record.task else None


def _old_writes(plan):
    """[(task id, path)] from the Output lines of the sessions of version 1."""
    def made():
        from dispatch_preflight import write_targets
        found = []
        for name in plan.tree.names:
            at = re.search(r"-S(\d+)-(\d+)-(\d+)-[^/]*\.md$", name)
            if at and "/Outputs/" not in name and f"S{int(at[1]):02d}-{int(at[2]):02d}" in plan.old:
                found += [(posixpath.basename(name)[:at.end(3) - name.rfind("/") - 1], _spelled(path)) for path in write_targets(plan.tree.text(name)) or ()]
        return found
    return plan._once("old writes", made) if plan.old else []


def _meets(path, held):
    from typed_surfaces import _meets
    return bool(held) and _meets(held, path)


def _is_written(path, writes):
    return any(_meets(path, own) for own in writes)


def _writers(plan, path):
    """The ids of the tasks that write a file."""
    found = [task.id for task in tasks_of(plan).values() if _is_written(path, task.writes)]
    return found + [name for name, own in _old_writes(plan) if _meets(path, own)]


def _task_named(plan, record, text):
    """The `Task` that an actor such as `task S01-02-01`, `task 2` or `this task` names, or None. A task of another plan is none of this one."""
    if found := _ID_RE.search(text):
        task = tasks_of(plan).get((found["session"], int(found["number"])))
        return task if task and found["abbrev"] in (None, task.id.rsplit("-S", 1)[0]) else None
    if number := re.search(r"\d+", text):
        return tasks_of(plan).get((record.session, int(number[0])))
    return _own(plan, record)


def _is_held(plan, record, path):
    from typed_surfaces import is_held
    own = _own(plan, record)
    return own is None or is_held(own.held, path) or _is_written(path, own.writes) or any(_meets(path, _spelled(row["path"])) for row in _untouched(own))


def _untouched(own):
    from scaffold_plan import _is_text, _rows
    return [row for row in _rows(own.up["task"], "untouched") if _is_text(row.get("path"))]


# ---- the two checks of the linter

def _linted(plan):
    """({place in the texts: [path]} of Check 54, the same of Check 43). They read a small plan that holds one line for each sentence."""
    from lint_gate_checks_dispatch import _check43_step_writes_outside_output
    from lint_gate_checks_layers import (
        _check54_step_reads_path_without_required_context_row,
    )
    from lint_verification_gates import LintContext
    from plan_checks import Tree
    copies, tasks = {own.id: own for own in plan.sessions}, {}
    for k, (record, _clean, paths) in enumerate(_read(plan)):
        own = _own(plan, record) if paths and record.kind in ORDERS | FILED else None
        if own and any(not _is_written(path, own.writes) for path in paths) and not all(_is_held(plan, record, path) and not _AMENDS_RE.search(record.text) for path in paths):
            order = record.kind in ORDERS or record.field.endswith("Execution Steps")
            if not order and not _READS_RE.search(record.text) and not _AMENDS_RE.search(record.text):
                continue  # Check 54 reads a note only behind a verb of reading
            tasks.setdefault((record.session, own.id), (own, [], []))[1 if order else 2].append((k, record, paths))
    files, at = {}, {}
    # Check 54 reports a path once in a file, so two sentences of a task with one path go to two files.
    parts = [(session, own, *part) for (session, _name), (own, *kinds) in tasks.items() for part in zip_longest(*(_apart(rows) for rows in kinds), fillvalue=())]
    for number, (session, own, orders, notes) in enumerate(parts, 1):
        file = f"{session}/T{number}.md"
        lines = [f"# Task: {number}", "", f"**Task ID:** {own.id}", f"**Output:** {', '.join(f'`{path}`' for path in own.writes) or 'none'}", "", "## Execution Steps", ""]
        for heading, rows in (("", orders), ("## Notes for Agent", notes)):
            lines += [heading, ""] if heading else []
            for k, record, _paths in rows:
                lines.append(f"- {_with_marks(record.text)}")
                at[file, len(lines)] = k
        files[file] = "\n".join(lines) + "\n"
        files[f"{session}/{posixpath.basename(copies[session].copy)}"] = plan.tree.text(copies[session].copy)
    found = {54: {}, 43: {}}
    if files:
        disk = Disk(Tree(files, plan.root), plan.root)
        try:
            context = LintContext(plan_root=disk.folder, execute=False)
            for row in (*_check54_step_reads_path_without_required_context_row(context), *_check43_step_writes_outside_output(context)):
                k, path = at.get((row["file"], row["line"])), re.search(r"'([^']+)'", row["message"])
                if k is not None and path and (row["check"] == 54 or _AMENDS_RE.search(row["command"])):
                    found[row["check"]].setdefault(k, []).append(_spelled(path[1]))
        finally:
            disk.close()
    return found[54], found[43]


def _apart(rows):
    """The sentences in lists of which none holds a path twice."""
    found = []
    for row in rows:
        names = {path.casefold() for path in row[2]}
        held = next((held for held in found if not names & held[0]), None)
        if held is None:
            found.append(held := (set(), []))
        held[0].update(names)
        held[1].append(row)
    return [own for _names, own in found]


def _with_marks(text):
    """The sentence with each bare path in code marks, because Check 54 reads only those."""
    pieces = re.split(r"(`[^`\n]*`)", text)
    return "".join(piece if k % 2 else _BARE_RE.sub(lambda match: f"`{match[0]}`" if _file_word(match[0]) else match[0], piece) for k, piece in enumerate(pieces))


def _of_linter(plan):
    return plan._once("linted paths", lambda: _linted(plan))


# ---- text-read

def _text_read(plan):
    reads, others, seen = _of_linter(plan)[0], {**_written_paths(plan)}, set()
    for k, (record, _clean, _paths) in enumerate(_read(plan)):
        told_of = [*others.get(k, ()), *_pointed(plan).get(k, ())]
        task = (record.session, record.task and record.task.get("number"))
        found = [path for path in reads.get(k, ()) if (task, path) not in seen and path not in told_of and not _is_held(plan, record, path) and not _is_tool(record, path)]
        if found:
            seen.update((task, path) for path in found)  # the first sentence speaks for the task
            yield told(plan, record, f"no `reads`, `runs` or `outputs` of the task holds {_listed(found)}, so the runner may not open it and nobody priced it. Add it to the `reads` of the step "
                       "that uses it, or take it out of the sentence")


def _is_tool(record, path):
    """A script without a folder that a criterion names, that stands behind `by` or `with`, or that the plugin ships is the program of a run."""
    return "/" not in path and re.search(r"\.(?:py|sh|ps1|js|ts)$", path) is not None and (
        Path(__file__).with_name(path).is_file() or record.kind == "criteria.text" or re.search(rf"\b(?:by|with|through|using|via)\s+(?:the\s+)?(?:\w+\s+)?`?{re.escape(path)}", record.text) is not None)


# ---- text-write

def _kind_of(path):
    from scaffold_plan import file_kind
    kind = file_kind(path)
    return "signoff" if path.endswith("-Signoff.md") else kind if kind != "task" else None


def _is_denied(clean, hit):
    """The clause in front of the order says not to do it."""
    return re.search(r"\b(?:not|never|no|nobody|nothing|without|cannot|neither)\b|n't\b", re.split(r"[;:]\s|\.\s|\bbut\b", clean[:hit.start()])[-1], re.IGNORECASE) is not None


def _forbidden(own):
    """The mode of the session lets only the orchestrator write the plan files."""
    from scaffold_plan import _has
    return own.up["session"].get("mode") == "DELEGATED" and not _has(own.up["task"], "runs_in")


def _written_paths(plan):
    """{place in the texts: the paths that the sentence orders to write and that `outputs` does not hold}."""
    def made():
        linted, found = _of_linter(plan)[1], {}
        for k, (record, clean, paths) in enumerate(_read(plan)):
            own = _own(plan, record)
            if not own or not paths or record.kind not in ORDERS | FILED:
                continue
            named = [path for form in _WRITE_RES[:1] for hit in form.finditer(clean) if not _is_denied(clean, hit) for path in _named(hit["paths"], paths)]
            named = named or [path for form in _WRITE_RES[1:] for hit in form.finditer(clean) if not _is_denied(clean, hit) for path in _named(hit["paths"], paths)]
            scratch = [_spelled(row["name"]) for row in own.up["task"].get("takes") or () if isinstance(row, dict) and isinstance(row.get("name"), str)]
            missing = [path for path in dict.fromkeys([*named, *linted.get(k, ())]) if not _is_written(path, [*own.writes, *scratch]) and not (_kind_of(path) and not _forbidden(own))]
            if missing:
                found[k] = missing
        return found
    return plan._once("written paths", made)


def _text_write(plan):
    written = _written_paths(plan)
    for k, (record, clean, _paths) in enumerate(_read(plan)):
        if k in written:
            yield told(plan, record, f"the sentence orders a write to {_listed(written[k])}, and `outputs` of the task does not hold it, so the runner may not write it. Add the output, or give the "
                       "write to the task that owns the file")
            continue
        own = _own(plan, record)
        if not own or record.kind not in ORDERS | FILED or not _forbidden(own):
            continue
        kinds = [kind for kind, form in _PLAN_WRITE_RES.items() if any(not _is_denied(clean, hit) for hit in form.finditer(clean)) and kind not in map(_kind_of, own.writes)]
        if kinds:
            yield told(plan, record, f"the sentence orders the runner to write {', '.join(_SHOWN[kind] for kind in kinds)}. The session has the mode DELEGATED, in which only the orchestrator writes the "
                       "plan files. Let the runner return the text, and take the order out")


# ---- text-path

def _from_root(plan, path):
    """The place of a typed path on the disk. `~` is the home folder."""
    return plan.root / os.path.expanduser(path)


def _bases(plan, record):
    """The folders from which a path of a sentence can start, on the disk and in the tree."""
    from check_section_citations import path_bases
    from scaffold_plan import _is_text, _rows
    own, folders = _own(plan, record), [Path(__file__).resolve().parent.parent, *_above_outputs(plan)]
    folders += [_from_root(plan, repo["path"]) for repo in _rows(plan.config or {}, "repos") if _is_text(repo.get("path"))]
    if own and _is_text(own.up["task"].get("folder")):
        folders.append(_from_root(plan, own.up["task"]["folder"]))
    here = plan.tree.folder / _tree_folder(plan, record) if plan.tree.folder else plan.root
    return [*path_bases(here, plan.root), *(("folder", folder) for folder in folders)]


def _above_outputs(plan):
    """Each folder above an output, because a path in text often starts at the folder that the task works in."""
    def made():
        found = {}
        for path in (path.rstrip("/") for task in tasks_of(plan).values() for path in task.writes):
            while (path := posixpath.dirname(path)) and path not in found and path != "/":
                found[path] = _from_root(plan, path)
        return list(found.values())
    return plan._once("folders above outputs", made)


def _tree_folder(plan, record):
    folders = plan._once("folders of the files", lambda: {plan.tree.shown(name): posixpath.dirname(name) for name in plan.tree.names})
    return folders.get(record.file, "")


def _in_plan(plan, record, path):
    """A plan file or folder has this path, from the file of the sentence, a folder above it or the project root."""
    names, folder = plan._once("tree names", lambda: {part for name in plan.tree.names for part in (name, plan.tree.shown(name)) for part in _with_folders(part)}), _tree_folder(plan, record)
    while True:
        if posixpath.normpath(posixpath.join(folder, path)) in names:
            return True
        if not folder:
            return False
        folder = posixpath.dirname(folder)


def _with_folders(name):
    while name and name != "/":
        yield name
        above = posixpath.dirname(name)
        name = above if above != name else ""


def _open_paths(record):
    """(path as typed, is a link) for each path of a sentence that has a folder, and for each link to a file."""
    from check_section_citations import path_token
    for found in _LINK_RE.finditer(unmarked(record.text)):
        target = found[1].split("#")[0]
        if target and not _OPEN_RE.search(target) and not re.match(r"\w{2,}:", target) and not target.startswith("//"):
            yield target.replace("%20", " "), True
    rest = _LINK_RE.sub(" ", record.text)
    spans = [span[1] for span in re.finditer(r"`([^`\n]+)`", rest)]
    for word in (*spans, *(found[0] for found in _BARE_RE.finditer(re.sub(r"`[^`\n]*`", BLANK, rest)))):
        kind, path = path_token(word.replace("\\", "/"), False)
        if kind == "path" and not _HOST_RE.match(path) and (re.fullmatch(r".*[^/.].*/.+/", path) or _file_word(path)) and not _ALIAS_RE.match(path):
            yield path, False


def _text_path(plan):
    from check_section_citations import _resolve_on_disk
    known, written = plan._once("paths there", dict), _written_paths(plan)
    for k, (record, clean, _paths) in enumerate(_read(plan)):
        if not re.search(r"[/\\]|\]\(", record.text) or _NOT_THERE.search(clean):
            continue
        dead = []
        for path, _link in _open_paths(record):
            key = (_tree_folder(plan, record), str(record.task.get("folder")) if record.task else "", path)
            if key not in known:
                spelled = _spelled(path)
                known[key] = _in_plan(plan, record, spelled) or bool(_writers(plan, spelled)) or _is_taken(plan, spelled) or _on_disk(_resolve_on_disk, path, _bases(plan, record))
            if not known[key] and _spelled(path) not in written.get(k, ()):
                dead.append(path)
        if dead:
            yield told(plan, record, f"neither the disk nor an output of a task holds {_listed(dead)}. Correct the path, or type the file as an output of the task that writes it")


def _on_disk(resolver, path, bases):
    try:
        return resolver(path, bases)[0] is not None
    except (OSError, ValueError, RuntimeError):  # a name that the system refuses, or a home folder that nobody knows
        return False


def _is_taken(plan, path):
    """A task takes the folder as scratch, or an output becomes a folder above the path or below it."""
    from scaffold_plan import _is_text, _rows
    names = plan._once("taken names", lambda: [_spelled(row["name"]) for task in tasks_of(plan).values() for row in _rows(task.up["task"], "takes") if _is_text(row.get("name"))])
    return any(_meets(path, name) for name in names) or any(own.startswith(f"{path}/") for task in tasks_of(plan).values() for own in task.writes)


# ---- pointer

def _is_read(plan, own, other):
    """A field of the task holds an output of the other one."""
    from typed_surfaces import is_held
    return any(is_held(own.held, path) for path in other.writes)


def _cites(plan, own, other, text):
    """The task, or the sentence, cites a fact that the other task makes."""
    from scaffold_plan import _rows
    makers = plan._once("makers", lambda: {str(fact.get("id")): found.groups()[1:] for fact in _rows(plan.spec, "facts") if (found := _ID_RE.search(str(fact.get("made_by") or "")))})
    if not makers:
        return False
    cited = _FACT_RE.findall(text) + plan._once(f"cited {own.id}", lambda: _FACT_RE.findall(json.dumps(own.up["task"], ensure_ascii=False, default=str)))
    session = plan.session_of(own.up)
    named = [makers[name] for key in cited for name in (key, f"{session}.{key}") if name in makers]
    return (plan.session_of(other.up), f"{other.up['task'].get('number'):02d}") in named


def _pointer_hits(plan):
    """{place in the texts: (the tasks, the paths, the words of a document)} that a pointer names and no field holds."""
    def made():
        found = {}
        for k, (record, clean, paths) in enumerate(_read(plan)):
            own = _own(plan, record)
            if not own or record.kind.endswith(".why"):
                continue
            tasks, files, documents = [], [], []
            for hit in _POINT_RE.finditer(clean):
                if hit["task"]:
                    other = _task_named(plan, record, hit["task"])
                    if other and other is not own and not _is_read(plan, own, other) and not _cites(plan, own, other, record.text):
                        tasks.append(other.id)
                else:
                    files += [path for path in _named(hit["paths"], paths) if not _is_held(plan, record, path)]
            if not paths and not _FACT_RE.search(record.text):
                documents = [word.casefold() for hit in _DOCUMENT_RE.finditer(clean) if not (hit["two"] and record.kind == "criteria.text") and (word := hit["one"] or hit["two"]) and not _knows(own, record, word.casefold())]
            if tasks or files or documents:
                found[k] = (tasks, files, documents)
        return found
    return plan._once("pointers", made)


def _knows(own, record, word):
    """A path of the task, what it reads there, or a run of the step says which document the word names."""
    from scaffold_plan import _rows
    task = own.up["task"]
    known = [*own.held.paths, *own.writes, *(str(read.get("for")) for step in _rows(task, "steps") for read in _rows(step, "reads")), str(task.get("title")), str(task.get("name"))]
    return word[:6] in " ".join(known).casefold() or bool(record.row and _rows(record.row, "runs"))


def _pointed(plan):
    return {k: files for k, (_tasks, files, _documents) in _pointer_hits(plan).items() if files}


def _pointer(plan):
    hits = _pointer_hits(plan)
    for k, (record, _clean, _paths) in enumerate(_read(plan)):
        if k in hits:
            tasks, files, documents = hits[k]
            shown = ", ".join([*(f"task {name}" for name in dict.fromkeys(tasks)), *(f"`{path}`" for path in dict.fromkeys(files)), *(f"'the {word}'" for word in dict.fromkeys(documents))])
            yield told(plan, record, f"the sentence points to {shown}, and no `reads` of the task holds it, so the runner cannot follow it. Write the content into the sentence, or add the file to the "
                       "`reads` of the step" + (". Name the document by its path" if documents else ""))


# ---- task-mention

def _task_mention(plan):
    pointers = _pointer_hits(plan)
    for k, (record, clean, _paths) in enumerate(_read(plan)):
        own = _own(plan, record)
        if not own or record.kind.endswith(".why") or record.kind == "heading":
            continue
        named = [text for part in re.split(r"[;:()]|[.,]\s", clean) for text in re.findall(ACTOR, part, re.IGNORECASE)
                 if _NAME_RE.search(part) or _VALUE_RE.search(_MARK_RE.sub(" ", _NAMED_NUMBER.sub(" ", _ID_RE.sub(" ", part))))]
        if not named:
            continue
        others = {task.id: task for text in named if (task := _task_named(plan, record, text)) and task is not own}
        loose = [name for name, other in others.items() if name not in pointers.get(k, ((),))[0] and not _is_read(plan, own, other) and not _is_read(plan, other, own)
                 and not _cites(plan, own, other, record.text) and not _cites(plan, other, own, "")]
        if loose:
            yield told(plan, record, f"a value stands beside task {', '.join(loose)}, and no read and no cited fact links the two tasks, so the value can move without a sign. Read the output of that task, "
                       "or cite the value as a fact with `made_by`")


# ---- typed-owner

def typed_owner_in(plan, texts):
    known = {id(record): (clean, paths) for record, clean, paths in _read(plan)} if texts is plan.texts else {}
    for record in texts:
        if record.kind in UNREAD:
            continue
        clean, paths = known.get(id(record)) or masked(record.text)
        said = [*_owner_faults(plan, record, clean, paths), *_stays_faults(plan, record, clean, paths)] if paths or "table" in clean.casefold() else []
        if said:
            yield record, f"{'. '.join(dict.fromkeys(said))}. Correct the sentence, or the fields when they are wrong" + (". When this task alone leaves the file as it is, type it in `untouched`" if record.task and " unchanged, and " in " ".join(said) else "")


def _owner_faults(plan, record, clean, paths):
    from typed_surfaces import is_held
    for hit in (*_ACTIVE_RE.finditer(clean), *_PASSIVE_RE.finditer(clean)):
        task = _task_named(plan, record, hit["actor"])
        if not task:
            continue
        only = hit["only"] or hit.groupdict().get("late")
        for path in _named(hit["paths"], paths):
            if hit["verb"].casefold() in ("reads", "read"):
                if not is_held(task.held, path):
                    yield f"no field of {task.id} reads `{path}`"
            elif not _is_written(path, task.writes):
                writers = _writers(plan, path)
                yield f"`outputs` of {task.id} does not hold `{path}`" + (f", and {', '.join(dict.fromkeys(writers))} writes it" if writers else "")
            elif only and (others := [name for name in _writers(plan, path) if name != task.id]):
                yield f"{', '.join(dict.fromkeys(others))} writes `{path}` too"
    for hit in _DENIED_RE.finditer(clean):
        free = re.match(r"no\b|nobody", hit["actor"], re.IGNORECASE)
        if not free and not hit["not"]:
            continue
        task, own = None if free else _task_named(plan, record, hit["actor"]), _own(plan, record)
        for path in _named(hit["paths"], paths):
            writers = [name for name in _writers(plan, path) if not ("other" in hit["actor"].casefold() and own and name == own.id)]
            if "other" in hit["actor"].casefold() and not own:
                continue  # nobody knows which task the sentence leaves out
            if free and writers or task and task.id in writers:
                yield f"{', '.join(dict.fromkeys(writers if free else [task.id]))} writes `{path}`"


def _stays_faults(plan, record, clean, paths):
    """The files and tables that the sentence calls unchanged and that a task writes."""
    named, own, alone = [], _own(plan, record), []
    for hit in _STAYS_RE.finditer(clean):
        # The files in front of the word, when the sentence speaks of them whole and not of a part of them.
        before = re.split(r"[;:]\s|\b(?:but|while|although)\b", clean[:hit.start()])[-1]
        near = list(re.finditer(PATHS, before))
        if near and not re.search(r"\b(?:of|in|from|to|with|than|by)\s+(?:the\s+)?(?:file\s+|table\s+)?$", before[:near[-1].start()], re.IGNORECASE) and _LINK_WORDS_RE.fullmatch(before[near[-1].end():]):
            stated = re.search(r"\b(?:is|are|stays?|remains?)\b", before[near[-1].end():], re.IGNORECASE)
            (named if stated and record.kind != "criteria.text" else alone).extend(_named(near[-1][0], paths))
    for hit in _KEPT_RE.finditer(clean):
        alone += _named(hit["paths"], paths)
    for path in dict.fromkeys([*named, *alone]):
        writers = _writers(plan, path)
        if own and path not in named:
            writers = [name for name in writers if name == own.id]  # an order or a criterion speaks of its own task
        # The task typed the path in `untouched`, so the sentence speaks of this task alone.
        typed = own and own.id not in writers and any(_meets(path, _spelled(row["path"])) for row in _untouched(own))
        if writers and not typed:
            yield f"the sentence calls `{path}` unchanged, and {', '.join(dict.fromkeys(writers))} writes it"
    if (_STAYS_RE.search(clean) or re.search(r"\b(?:untouched|unchanged)\s+tables?\b", clean, re.IGNORECASE)) and "table" in clean.casefold():
        for name in dict.fromkeys(hit[1].strip(".") for form in _TABLE_RES for hit in form.finditer(record.text)):
            if writers := _tables(plan).get(name.casefold()):
                yield f"the sentence calls the table `{name}` unchanged, and {', '.join(dict.fromkeys(writers))} writes it"


def _tables(plan):
    """{name of a table in small letters: the tasks that write it}, from the sections of the outputs and the targets of the effects."""
    def made():
        from plan_database_rules import database_of
        from scaffold_plan import _is_text, _rows
        found = {}
        for task in tasks_of(plan).values():
            names = [out["section"].lstrip("# ") for out in _rows(task.up["task"], "outputs") if _is_text(out.get("section"))]
            for effect in _rows(task.up["task"], "effects"):
                if _is_text(effect.get("target")) and (base := database_of(effect["target"])):
                    names += [name for name in re.split(r"[,\s]+", str(base[1])) if name]
            for name in names:
                found.setdefault(name.strip(" `").casefold(), []).append(task.id)
        return found
    return plan._once("written tables", made)


def _typed_owner(plan):
    for record, message in typed_owner_in(plan, plan.texts):
        yield told(plan, record, message)


# ---- the list

def _step(text, **more):
    return sample({"steps": [{"text": text, **more}]}, {"outputs": [{"path": "docs/rows.md", "action": "create"}]})


CHECKS = tuple({"id": name, "versions": (2,), "moments": TEXT_MOMENTS, "severity": SEVERITY_WARNING, "run": run, "bad": bad, "good": good} for name, run, bad, good in (
    ("text-read", _text_read, _step("Compare the rows with `tools/parse.py`."), _step("Compare the rows with `tools/parse.py`.", reads=[{"path": "tools/parse.py", "for": "The rows"}])),
    ("text-write", _text_write, _step("Write the rows into `docs/list.md`."), sample({"steps": [{"text": "Write the rows into `docs/list.md`."}], "outputs": [{"path": "docs/list.md", "action": "create"}]})),
    ("text-path", _text_path, _step("Count the rows of `docs/lost.md`."), _step("Count the rows of `docs/rows.md`.")),
    ("pointer", _pointer, _step("Sort the rows as in task S01-01-02."), _step("Sort the rows as in task S01-01-02.", reads=[{"path": "docs/rows.md", "for": "The order"}])),
    ("task-mention", _task_mention, _step("Task S01-01-02 gives 14 rows."), _step("Task S01-01-02 gives 14 rows.", reads=[{"path": "docs/rows.md", "for": "The rows"}])),
    ("typed-owner", _typed_owner, _step("This task writes `docs/rows.md`."), _step("Task S01-01-02 writes `docs/rows.md`.")),
))
