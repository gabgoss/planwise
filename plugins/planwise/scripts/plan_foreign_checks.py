#!/usr/bin/env python3
"""The checks of `plan_checks.py` on text that belongs to another plan, person or script. Each one warns.

* foreign-id: the id of a task, a session, a lesson or a backlog item that is none of this plan, by `scan_text` of `check_identifier_leaks.py`. It
  passes when a `source`, a `resolves`, an `owed_to`, an entry of `dependencies` or a claim names it, or when a typed path of the task holds it. A
  claim counts for its own task, and for a text of the whole plan. The check also reports a command that names a folder of another sprint
  when no read and no output of the task holds this folder.
* private-name: the user folder or the user name of this machine in `new`, in `holds`, in `passes_on` or in a case, when the output lies in
  another repository than the plan. It runs `PRIVATE_FAMILIES` of the same script. The name of an account in a web address of a code host passes.
  A name that is too short to search for gives a line in `plan.notes`.
* foreign-script: a letter of another script than most letters of its file, outside code marks and quotes. Fences and callouts are read.

What it cannot see: a foreign plan that a text names by its title, a name of another person, the name of this machine's user inside a
longer word, a private name in a step text, a Greek letter that stands alone, because it is a symbol, and a file whose letters are mostly foreign.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import re
import unicodedata
from collections import Counter

from lint_verification_gates import SEVERITY_WARNING
from plan_path_checks import _own, _spelled, tasks_of
from plan_texts import TEXT_MOMENTS, sample, told, unquoted

WHOLE_ID = re.compile(r"(?<![\w-])(?:(?:LL|BB|BLI|PLG)-\d+(?:\.\d+)*|[A-Z][A-Z0-9]{1,9}(?:-META)?-S\d{2,}-\d{2,}(?:-\d{2,})?)(?![A-Za-z0-9])")
ID_FAMILIES = ("external-id", "plan-abbrev")
SPRINT_FOLDER = re.compile(r"(?:^|/)Sprint-(\d+)-[\w-]+")
ACCOUNT = re.compile(r"(?:https?://(?:www\.)?|git@|(?<![\w./-]))(?:[\w-]+\.)*(?:github|gitlab|bitbucket|codeberg|githubusercontent)\.(?:com|org|io)[:/][\w.-]+", re.IGNORECASE)
SCRIPT_NAME = re.compile(r"([A-Z]+)(?: [A-Z-]+)*? (?:LETTER|SYLLABLE|SYLLABLES|IDEOGRAPH)\b")
EAST = frozenset({"CJK", "HIRAGANA", "KATAKANA", "BOPOMOFO"})  # one text mixes them
NO_SCRIPT = frozenset({"MODIFIER", "MATHEMATICAL", "DOUBLE", "BLACK", "SCRIPT"})


# ---- foreign-id

def _texts_in(value):
    if isinstance(value, str):
        yield value
    for below in value.values() if isinstance(value, dict) else value if isinstance(value, list) else ():
        yield from _texts_in(below)


def _under(value, keys):
    """The texts below each key of `keys`, at any depth."""
    if isinstance(value, dict):
        for key, below in value.items():
            yield from _texts_in(below) if key in keys else _under(below, keys)
    elif isinstance(value, list):
        for below in value:
            yield from _under(below, keys)


def _abbreviations(name):
    """The abbreviation of a plan in the form of its ids, with and without the mark of a Meta plan."""
    return {name, name.removesuffix("-META")}


def _foreign_ids(text, own):
    """The ids of a text that belong to no plan with an abbreviation of `own`."""
    from check_identifier_leaks import EXTRA_FAMILY, FAMILIES, scan_text
    hits = scan_text(text, [row for row in FAMILIES if row[0] in ID_FAMILIES], [WHOLE_ID])
    whole = [token for _line, family, token, _last in hits if family == EXTRA_FAMILY]
    # A family stops inside an id. Its short form counts only when no whole id begins with it, and a short one can be an item of this plan.
    whole += [token for _line, family, token, _last in hits if family != EXTRA_FAMILY and not token.startswith("D-") and not any(name.startswith(token.rstrip("-")) for name in whole)]
    return [name for name in dict.fromkeys(whole) if re.split(r"(?:-META)?-(?:META-)?S\d", name)[0] not in own]


def _is_named(name, texts, plans):
    return re.split(r"(?:-META)?-(?:META-)?S\d", name)[0] in plans or re.search(rf"(?<![\w-]){re.escape(name)}(?![A-Za-z0-9])", texts) is not None


def _foreign_id(plan):
    own = _abbreviations(str(plan.spec.get("abbrev")))
    ids = {str(row.get("id")) for row in plan.spec.get("items") or () if isinstance(row, dict)}
    shared = "\n".join([*_under(plan.spec, {"source", "resolves", "owed_to", "dependencies"})])
    # A dependency or an `owed_to` that holds only an abbreviation names each id of that plan.
    plans = {text.strip() for text in _under(plan.spec, {"owed_to", "plan"}) if re.fullmatch(r"\s*[A-Z][A-Z0-9]{1,9}\s*", text)}
    claims = {task.id: "\n".join([*_texts_in(task.up["task"].get("claims")), *task.held.paths, *task.writes]) for task in tasks_of(plan).values()}
    for record in plan.texts:
        if not (WHOLE_ID.search(record.text) or re.search(r"(?:LL|BB|BLI|PLG|-S\d)", record.text)):
            continue
        task = _own(plan, record)
        named = f"{shared}\n{claims[task.id] if task else chr(10).join(claims.values())}"
        found = [name for name in _foreign_ids(record.text, own) if name not in ids and not _is_named(name, named, plans)]
        if found:
            yield told(plan, record, f"{', '.join(found)} is no id of this plan, and no `source`, `resolves`, `owed_to` or claim names it, so the reader cannot look it up. Write what it says, or type "
                       "where it comes from")
    yield from _foreign_folders(plan)


def _foreign_folders(plan):
    from plan_fields import _spread
    from scaffold_plan import is_int
    from typed_surfaces import _command_words, _meets
    tasks = {id(task.up["task"]): task for task in tasks_of(plan).values()}
    for command in plan.commands:
        task, number = tasks.get(id(command.up.get("task"))), command.up["sprint"].get("number")
        if command.kind not in ("run", "check", "claim") or not task or not is_int(number):
            continue
        found = [word for word in _command_words(_spread(command.text, command.up)) if (hit := SPRINT_FOLDER.search(word)) and int(hit[1]) != number]
        loose = [word for word in found if not any(_meets(path, _spelled(word)) for path in (*task.held.paths, *task.writes))]
        if loose:
            yield plan.finding(f"{task.id}: the command names {', '.join(f'`{word}`' for word in dict.fromkeys(loose))} of another sprint, and no read of the task holds it. Add the file to the `reads` of the step, "
                               "or correct the folder", command=command.text, field=command.field, session=command.session, **plan.place(command.session, command.text))


# ---- private-name

def _shipped(plan):
    """(session, field, text) for each typed text that goes into an output in another repository."""
    from plan_checks import short
    from plan_fields import _plain
    from scaffold_plan import _home_outputs, _is_text, _located, _outside, _rows
    for where, up, task in plan.tasks:
        outside = [out for out in _rows(task, "outputs") if _is_text(out.get("path")) and _outside(_plain(out["path"], up), up)]
        if not outside:
            continue
        rows, at = [], short(where)
        for field, out in _located(task, "outputs", at):
            if any(out is own for own in outside):
                rows += [(f"{place}.{key}", hold.get(key)) for place, hold in _located(out, "holds", field) for key in ("name",)]
        for field, change in _located(task, "changes", at):
            homes = _home_outputs(change, task, up)
            if not homes or any(home is own for home in homes for own in outside):
                rows.append((f"{field}.new", change.get("new")))
                rows += [(f"{place}.{key}", text) for place, case in _located(change, "cases", field) for key, value in case.items() for text in _texts_in(value)]
        for field, criterion in _located(task, "criteria", at):
            rows += [(f"{place}.passes_on", text) for place, check in _located(criterion, "checks", field) for text in _texts_in(check.get("passes_on"))]
        yield from ((plan.session_of(up), field, text) for field, value in rows for text in _texts_in(value))


def _private_name(plan):
    from check_identifier_leaks import (
        HOME_FAMILY,
        MACHINE_NAMES,
        PRIVATE_FAMILIES,
        scan_text,
    )
    rows = list(_shipped(plan))
    if not rows:
        return
    MACHINE_NAMES.load(plan.root)
    if MACHINE_NAMES.note and MACHINE_NAMES.note not in plan.notes:
        plan.notes.append(MACHINE_NAMES.note)
    for session, field, text in rows:
        families = {family for _line, family, _token, _last in scan_text(ACCOUNT.sub(" ", text), PRIVATE_FAMILIES)}
        if families:
            what = " and ".join(name for name, held in (("a user folder", HOME_FAMILY in families), ("the user name of this machine", bool(families - {HOME_FAMILY}))) if held)
            yield plan.finding(f"the text holds {what}, and the output lies in another repository, which can be public. Write a placeholder such as `<user>`", command=text, field=field, session=session,
                               **plan.place(session, text))


# ---- foreign-script

def _script(letter):
    found = SCRIPT_NAME.match(unicodedata.name(letter, "")) if unicodedata.category(letter)[0] == "L" and unicodedata.category(letter) != "Lm" else None
    name = found[1] if found else ""
    return "" if name in NO_SCRIPT else "CJK" if name in EAST else "LATIN" if name == "FULLWIDTH" else name


def _letters(text):
    """[(place, letter, script)] of the letters that are not ASCII. A Greek letter that stands alone is a symbol."""
    found = []
    for at, letter in enumerate(text):
        if letter.isascii() or not (script := _script(letter)):
            continue
        if script == "GREEK" and not (text[at - 1:at].isalpha() or text[at + 1:at + 2].isalpha()):
            continue
        found.append((at, letter, script))
    return found


def _foreign_script(plan):
    counts, rows = {}, []
    for record in plan.texts_with_code:
        clean = unquoted(record.text)
        found = [] if clean.isascii() else _letters(clean)
        count = counts.setdefault(record.file, Counter())
        count.update(script for _at, _letter, script in found)
        count["LATIN"] += sum(map(str.isalpha, clean)) - len(found) if clean.isascii() else sum(letter.isascii() and letter.isalpha() for letter in clean)
        if found:
            rows.append((record, found))
    for record, found in rows:
        main = max(counts[record.file].items(), key=lambda row: (row[1], row[0] == "LATIN"))[0]
        foreign = {letter: unicodedata.name(letter) for _at, letter, script in found if script != main}
        if foreign:
            first = list(foreign.items())
            shown = ", ".join(f"'{letter}' ({name})" for letter, name in first[:5]) + (f" and {len(first) - 5} more" if len(first) > 5 else "")
            yield told(plan, record, f"{shown} belongs to another script than the rest of the file, so a search for the word fails. Type the letter of this script, or put a word that is meant into code marks")


# ---- the list

def _step(text, **plan):
    return sample({"steps": [{"text": text}]}, **plan)


def _case(given):
    return sample({"outputs": [{"path": "~/orchard/docs/rows.md", "action": "edit"}], "changes": [{"kind": "repair", "cases": [{"given": given, "result": "One row."}]}]})


CHECKS = tuple({"id": name, "versions": (2,), "moments": TEXT_MOMENTS, "severity": SEVERITY_WARNING, "run": run, "bad": bad, "good": good} for name, run, bad, good in (
    ("foreign-id", _foreign_id, _step("Sort the rows as XYZ-S04-02-01 did."), _step("Sort the rows as XYZ-S04-02-01 did.", items=[{"id": "R1", "source": {"path": "plans/XYZ-S04-02-01-Rows.md"}, "owed_to": "XYZ-S04-02-01"}])),
    ("private-name", _private_name, _case("C:/Users/orla/rows.md"), _case("C:/Users/<user>/rows.md")),
    ("foreign-script", _foreign_script, _step("Sort the r\u043ews."), _step("Sort the letter `\u043e` behind the rows.")),
))
