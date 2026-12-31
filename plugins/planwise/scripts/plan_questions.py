#!/usr/bin/env python
"""Hold every question to the author of a plan in one list, and print the open ones.

`QUESTIONS` has one entry per question: its id, the moment at which it is asked, who
answers, the condition under which it is owed, its words, where the answer goes, and two
samples. The condition returns one `Hit` per thing that owes the question. Without a hit
nothing is printed. `owed` returns the questions of one moment, and `missing_answers`
returns the open questions of a list of design files. The questions about the spec stand in
`plan_questions_spec.py`, those about its tasks in `plan_questions_tasks.py`, those about what it leaves out in
`plan_questions_omissions.py`, the reader of a typed command in `plan_question_commands.py`, and the shared classes in
`plan_question_types.py`.

Command (run with `python -B` from the project root):

    --design FILE
        Read the design file FILE and print one line per missing answer:
          ASK: <id> | <file>#<part> (<what owes it>) | <words> | missing: <lines> | answer: <place>
        A design file with no `## Design Parts` is checked together with its answers
        file. Give --design once for each of the two.
        A wrong form of the file prints one `ERROR:` line per fault. The command of a
        `check-errors`, `already-there` or `what-is-lost` answer runs when it only reads,
        and a `NOTE:` line shows its output beside the typed number. A file that the
        search of `already-there` prints and the answer does not name is a missing line.
        A sentence with a word that has no limit, such as `several`, gives a `NOTE:` line
        and changes no exit code.
        Exit 0 no answer is missing, 1 an answer is missing or the form is wrong,
        2 a design file or the config cannot be read, or the arguments are wrong.

    --form KIND
        Print an example part of the kind KIND, with each question that such a part owes
        and an example answer. `templates/design-document.md` shows the same blocks.
        Exit 0 the block is printed, 2 the arguments are wrong.

The form of a design file:

    ## Design Parts
    ### <name of the part>
    **Kind:** <one or more words of KINDS, with commas between them>
    <what the part does>
    #### <question id>
    <answer>

    ## Design Questions
    ### <question id>
    <answer>

An answer is made of `<label>: <text>` lines and tables. An `ASK:` line names each label,
row and column that is missing. The answers file of a design with no parts has the same
form, and its first line reads `Design: <path of that design>`. A path in an answer
starts at the project root.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Callable
from pathlib import Path

sys.dont_write_bytecode = True

from plan_question_types import (
    HEADING,
    KIND_EXAMPLES,
    KINDS,
    MOMENTS,
    PRODUCT_NAME,
    REASON,
    Ask,
    Design,
    DesignError,
    Hit,
    Part,
    Question,
    Subject,
    blank,
    design_files,
    empty_cells,
    labelled,
    lacking_lines,
    names_nobody,
    one_word,
    parse_design,
    plain,
    project_config,
    read_lines,
    read_table,
)
from plan_questions_omissions import OMISSION_QUESTIONS
from plan_questions_spec import SPEC_QUESTIONS
from plan_questions_tasks import TASK_QUESTIONS

# The extra rows of a `cases` table, by what the part does. No script can see which group
# applies, so each one needs its rows or a reason.
CASE_GROUPS = {
    "pattern": ("file at the root", "file in a deep folder"),
    "reader of text": ("fenced block", "last section", "trailing comment", "stale reference"),
    "limit": ("just below", "at the limit", "just above"),
    "derived path": ("real path",),
}


def read_design(path) -> Design:
    """Read one design file. Raises DesignError on a wrong form and OSError on no file."""
    design, errors = parse_design(Path(path).read_text(encoding="utf-8-sig"), Path(path).as_posix())
    known = {question.id for question in QUESTIONS if question.moment == "design"}
    for answers in (*(part.answers for part in design.parts), design.answers):
        errors += [f"{design.path}: the heading `{name}` names no question about a design" for name in answers if name not in known]
    if errors:
        raise DesignError(errors)
    return design


def _read_designs(files) -> tuple[Design, ...]:
    """Read all files, and require the answers file of each design that has no parts."""
    designs, errors = [], []
    for path in files:
        try:
            designs.append(read_design(path))
        except DesignError as error:
            errors += error.errors
    covered = set()
    for design in designs:
        if design.has_parts and design.answers_for:
            covered |= {Path(design.answers_for).resolve(), (Path(design.path).parent / design.answers_for).resolve()}
    errors += [f"{design.path}: no `## Design Parts` stands here. Add the file with the answers about this design, "
               f"whose first line reads `Design: {design.path}`"
               for design in designs if not design.has_parts and Path(design.path).resolve() not in covered]
    if errors:
        raise DesignError(errors)
    return tuple(designs)


# --- What the text of a part says ---

_FILE_NAME = r"[\w*./\\-]*\.(?:py|js|ts|sh|ps1|md|txt|json|jsonl|yaml|yml|toml|ini|cfg|csv|tsv|xml|html|css|sql|db|log|lock)\b"
_CALLS = re.compile(
    rf"https?://\S+|`(?:git|gh|grep|python3?|pip|node|npm|npx|docker|curl|bash|sh|pwsh|claude|pytest)\b[^`]*`"
    rf"|{_FILE_NAME}|`[^`\s]*[/\\][^`\s]*`"
    r"|\b(?:commands?|subprocess|programs?|files?|folders?|director(?:y|ies)|databases?|services?|servers?|endpoints?|webhooks?|APIs?)\b",
    re.IGNORECASE)
_ACTS = re.compile(
    r"(?<!\bnever )(?<!\bnot )(?<!\bthe )(?<!\ba )(?<!\bno )"
    r"\b(?:writ(?:es?|ing)|overwrit(?:es?|ing)|creat(?:es?|ing)|delet(?:es?|ing)|remov(?:es?|ing)|renam(?:es?|ing)|mov(?:es?|ing)"
    r"|sav(?:es?|ing)|append(?:s|ing)?|copy|copies|copying|start(?:s|ing)?|launch(?:es|ing)?|spawn(?:s|ing)?|run(?:s|ning)?|kill(?:s|ing)?)\b"
    r"(?!\s+(?:no|nothing)\b)",
    re.IGNORECASE)


_REPLACES = re.compile(
    r"(?<!\bnever )(?<!\bnot )(?<!\bno )\b(?:replac(?:es?|ed|ing)|supersed(?:es?|ed|ing)|takes? the place of)\b(?!\s+(?:no|nothing)\b)",
    re.IGNORECASE)

# A text tells somebody what to do when one of these actors stands beside a word that instructs.
# It misses an actor with another name, and an instruction that names no actor ("Read the file first").
_ACTOR = r"(?:(?:(?:sub-?)?agent|runner|reviewer|planner|author|orchestrator|user|person|operator|developer|maintainer)s?|people)"
_INSTRUCTS = re.compile(
    rf"\b{_ACTOR}(?:\s*,[^,.]*,)?\s+(?:(?:then|first|also)\s+)?"
    r"(?:must|should|shall|never|always|may\s+(?:not|only)|ha(?:s|ve)\s+to|needs?\s+to)\b"
    rf"|\b(?:must|should|shall)\b(?:[^.\n]|\.(?=\S)|\n(?!\s*\n))*?\bby\s+(?:an?|the|each|every)\s+{_ACTOR}\b"
    rf"|\b(?:tell|ask|instruct|order|remind)s?\s+(?:an?|the|each|every)\s+{_ACTOR}\s+to\b",
    re.IGNORECASE)


def _named_calls(part: Part) -> list[str]:
    return [call for call in _CALLS.findall(f"{part.name}\n{part.text}") if not PRODUCT_NAME.fullmatch(call)]


def _names_record(cell: str) -> bool:
    return any(not PRODUCT_NAME.fullmatch(name) for name in re.findall(rf"`[^`]+`|{_FILE_NAME}", cell, re.IGNORECASE))


def _named_acts(part: Part) -> list[str]:
    return _ACTS.findall(f"{part.name}\n{part.text}")


def _replacements(part: Part) -> list[str]:
    return _REPLACES.findall(f"{part.name}\n{part.text}")


def _instructions(part: Part) -> list[str]:
    return [" ".join(match[0].split()) for match in _INSTRUCTS.finditer(f"{part.name}\n{part.text}")]


def _per_part(qid: str, kinds: tuple[str, ...], says: Callable[[Part], list[str]] | None, any_kind: bool):
    """The condition of a question about each part of these kinds.

    With `says` the text of the part must say something too. With `any_kind` one of the two is enough.
    """
    def condition(subject: Subject) -> list[Hit]:
        hits = []
        for design in subject.designs:
            for part in design.parts:
                of_kind = bool(set(kinds) & set(part.kinds))
                found = says(part) if says else []
                if (of_kind or found) if any_kind else (of_kind and (found or not says)):
                    hits.append(Hit(f"{design.path}#{part.name}", {"found": ", ".join(dict.fromkeys(found or part.kinds))},
                                    part.answers.get(qid, ""), part.kinds, designs=subject.designs))
        return hits
    return condition


def _per_design(qid: str, kinds: tuple[str, ...], needs_rules: bool):
    """The condition of a question that stands once per design with a part of these kinds."""
    def condition(subject: Subject) -> list[Hit]:
        if needs_rules and not subject.rules:
            return []
        return [Hit(design.path, {"found": ", ".join(subject.rules if needs_rules else [part.name for part in parts])}, design.answers.get(qid, ""))
                for design in subject.designs
                if (parts := [part for part in design.parts if set(kinds) & set(part.kinds)])]
    return condition


def _project_rules(config: dict | None) -> tuple[str, ...]:
    """Where the project in the working folder keeps its rules. Raises OSError on a config that cannot be read."""
    config = project_config(config)
    found = [name for name in ("CLAUDE.md", ".claude/CLAUDE.md") if os.path.isfile(name)]
    if files := sum(path.is_file() for path in Path(".claude/rules").rglob("*")):
        found.append(f"{files} files in .claude/rules/")
    for repo in config.get("repos") or []:
        rules = repo.get("rules") or []
        found += [rules] if isinstance(rules, str) else rules
    return tuple(dict.fromkeys(found))


def _sample(kind: str, text: str, rules: tuple[str, ...] = ()) -> Subject:
    """An invented design with one part, as the reader returns it, in a project with these rules."""
    return Subject(designs=(parse_design(f"## Design Parts\n\n### sample\n\nKind: {kind}\n\n{text}\n", "sample.md")[0],), rules=rules)


# --- What an answer must hold ---


def _from_problem(cell: str) -> str | None:
    """What is wrong with the origin of an input: it is a real file, or says why it is made up."""
    if cell.lower().startswith("made up"):
        return None if re.match(rf"made up{REASON}", cell, re.IGNORECASE) else "`made up` gives no reason. Write `made up because ...`"
    code = re.search(r"`([^`]+)`", cell)
    for name in (code[1] if code else cell, cell.split()[0].strip("`,;")):
        if os.path.isfile(re.sub(r"(?::\d+(?:-\d+)?|#.*)$", "", name)):
            return None
    return f"no file `{plain(cell)}` exists. Name a real file, or write `made up because ...`"


def _check_cases(hit: Hit) -> list[str]:
    rows, problems = read_table(hit.answer, ("Input", "From", "Result"))
    by_label = {plain(row["Input"].split(":")[0]).lower(): row for row in rows}
    labels = ["accepted", "rejected"]
    if {"code", "format"} & set(hit.kinds):
        labels += ["absent", "empty", "double", "wrongly shaped", "left-over"]
    problems += [f"row `{label}`" for label in labels if label not in by_label]
    for group, members in CASE_GROUPS.items():
        lacking = [member for member in members if member not in by_label]
        waived = any(not fenced and re.match(rf"\s*(?:[-*+]\s+)?(?:\*\*)?{group}(?:\*\*)?\s*:(?:\*\*)?\s*does not apply{REASON}", line, re.IGNORECASE)
                     for line, fenced in read_lines(hit.answer))
        if lacking and not waived:
            problems.append(f"{group}: rows {', '.join(f'`{member}`' for member in lacking)}, or `{group}: does not apply, because ...`")
    problems += empty_cells(rows)
    for row in rows:
        if not blank(row["From"]) and (problem := _from_problem(row["From"])):
            problems.append(f"in the row `{row['Input']}`: {problem}")
        if re.match(rf"cannot happen(?!{REASON})", row["Result"], re.IGNORECASE):
            problems.append(f"in the row `{row['Input']}`: `cannot happen` gives no reason")
    for member in CASE_GROUPS["limit"]:
        result = by_label.get(member, {}).get("Result", "before: after:")
        if not re.search(r"\bbefore:.*\bafter:", result, re.IGNORECASE):
            problems.append(f"in the row `{member}`: the result before and after the change, as `before: ...; after: ...`")
    if by_label.get("real path", {}).get("From", "").lower().startswith("made up"):
        problems.append("in the row `real path`: a file that exists")
    return problems


def _check_walk_order(hit: Hit) -> list[str]:
    labels = ("after a stop", "after a second try", "after a split", "who acts", "when")
    rows, problems = read_table(hit.answer, ("Branch", "Input", "Skips", "Recorded in"))
    return problems + empty_cells(rows) + lacking_lines(labelled(hit.answer, labels), labels)


def _check_call_fails(hit: Hit) -> list[str]:
    labels = ("error", "empty answer", "no effect", "reads like success")
    return lacking_lines(labelled(hit.answer, labels), labels)


def _check_value_path(hit: Hit) -> list[str]:
    labels = ("counts twice", "changed by")
    rows, problems = read_table(hit.answer, ("Value", "Comes from", "Written by", "Read by", "Exact form", "Joined by"))
    problems += empty_cells(rows)
    problems += [f"a name in the cell {column} of the row `{row['Value']}`"
                 for row in rows for column in ("Written by", "Read by") if not blank(row[column]) and names_nobody(row[column])]
    return problems + lacking_lines(labelled(hit.answer, labels), labels)


CHECK_ERRORS_LABELS = ("rejects", "command", "hits", "right", "measured by", "passes", "never reads", "found by")


def _check_check_errors(hit: Hit) -> list[str]:
    fields = labelled(hit.answer, CHECK_ERRORS_LABELS)
    problems = lacking_lines(fields, ("rejects", "passes", "never reads", "found by"))
    if names_nobody(fields.get("measured by", "")):
        counted = lacking_lines(fields, ("command",))
        counted += [f"line `{label}:` with a number" for label in ("hits", "right") if not re.match(r"\W*\d", fields.get(label, ""))]
        if counted:
            problems.append(f"{', '.join(counted)}, or a line `measured by:` with the first task that measures it")
    return problems


def _check_runs_where(hit: Hit) -> list[str]:
    labels = ("folder", "systems", "encoding", "tools", "offered", "shown by", "differs")
    return lacking_lines(labelled(hit.answer, labels), labels)


def _check_outside_target(hit: Hit) -> list[str]:
    labels = ("test", "refuses", "returns")
    fields = labelled(hit.answer, labels)
    return [f"line `{label}:`" for label in labels if names_nobody(fields.get(label, ""))]


def _check_off_switch(hit: Hit) -> list[str]:
    labels = ("touches", "turned off by", "blocks correct work", "released by")
    return lacking_lines(labelled(hit.answer, labels), labels)


def _check_separates(hit: Hit) -> list[str]:
    labels = ("version", "differs", "other cause", "needed in", "measured in", "carries over")
    rows, problems = read_table(hit.answer, ("Outcome", "Shows", "Record"))
    problems += empty_cells(rows)
    if len(rows) == 1:
        problems.append("two outcomes, because one alone separates nothing")
    shown = [plain(row["Shows"]).lower() for row in rows if not blank(row["Shows"])]
    problems += [f"two outcomes show the same: `{text}`" for text in dict.fromkeys(shown) if shown.count(text) > 1]
    problems += [f"in the row `{row['Outcome']}`: a Record that names the file or the command of a program, not the report of a person"
                 for row in rows if not blank(row["Record"]) and not _names_record(row["Record"])]
    fields = labelled(hit.answer, labels)
    problems += lacking_lines(fields, labels)
    needed, measured = (plain(fields.get(label, "")).lower() for label in ("needed in", "measured in"))
    if needed != measured and not blank(fields.get("carries over", "")) and names_nobody(fields["carries over"]):
        problems.append("line `carries over:` with what shows it, because the run measures another place than the user needs")
    return problems


# The label of the command in an answer, and all labels of that answer.
COMMANDS = {
    "check-errors": ("command", CHECK_ERRORS_LABELS),
    "already-there": ("search", ("search", "hits")),
    "what-is-lost": ("command", ("command",)),
}


def _run(command: str, path: str) -> dict:
    """Run a command that only reads. Another one is refused with a reason."""
    from lint_verification_gates import ExtractedCommand, execute_command

    return execute_command(ExtractedCommand(file=path, path=Path(path), line=0, block="design answer", command=command.strip().strip("`").strip()))


def _printed_files(ran: dict) -> list[str]:
    """The files that a search printed, from the project root. A count of 0 is no hit."""
    files = []
    for line in (ran.get("stdout") or "").splitlines():
        numbered = re.match(r"(.+?):\d", line)
        for name in (line, numbered[1] if numbered and not line.endswith(f"{numbered[1]}:0") else ""):
            if name and os.path.isfile(name):
                try:
                    files.append(Path(os.path.relpath(name)).as_posix())
                except ValueError:  # The file stands on another drive.
                    files.append(Path(name).as_posix())
    return list(dict.fromkeys(files))


def _is_named(file: str, cells: list[str]) -> bool:
    """True when a cell names the file by its path, the end of its path or a folder above it."""
    for word in re.split(r"[\s`,;]+", " ".join(cells).replace("\\", "/")):
        name = word.removeprefix("./")
        if name and (f"/{file}".endswith(f"/{name}") or name.endswith(f"/{file}") or ("/" in name and file.startswith(f"{name.rstrip('/')}/"))):
            return True
    return False


def _check_already_there(hit: Hit) -> list[str]:
    fields = labelled(hit.answer, COMMANDS["already-there"][1])
    problems = lacking_lines(fields, ("search",))
    rows = []
    if one_word(fields.get("hits", "")) != "none":
        rows, lacking = read_table(hit.answer, ("Hit", "Decision"))
        problems += [f"{problem}, or the line `hits: none`" for problem in lacking] + empty_cells(rows)
    problems += [f"in the row `{row['Hit']}`: `extend`, `replace`, or `both stay because ...; equal: ...` with what keeps the two equal"
                 for row in rows if not blank(row["Decision"])
                 and not re.match(rf"(?:extend|replace)\b|both stay{REASON}.*\bequal:\s*\w", plain(row["Decision"]), re.IGNORECASE)]
    if not blank(fields.get("search", "")):
        unnamed = [file for file in _printed_files(_run(fields["search"], hit.about.partition("#")[0]))
                   if not any(design.stands_for(file) for design in hit.designs) and not _is_named(file, [row["Hit"] for row in rows])]
        if unnamed:
            more = f" and {len(unnamed) - 5} more" if len(unnamed) > 5 else ""
            problems.append(f"a row for each hit that the search prints: {', '.join(f'`{file}`' for file in unnamed[:5])}{more}")
    return problems


def _check_what_is_lost(hit: Hit) -> list[str]:
    rows, problems = read_table(hit.answer, ("Member", "Mark"))
    problems += empty_cells(rows) + lacking_lines(labelled(hit.answer, ("command",)), ("command",))
    return problems + [f"in the row `{row['Member']}`: a mark that starts with `kept`, `moved` or `dropped`" for row in rows
                       if not blank(row["Mark"]) and not re.match(r"(?:kept|moved|dropped)\b", plain(row["Mark"]), re.IGNORECASE)]


def _heading_problem(path: str, heading: str) -> str | None:
    if not os.path.isfile(path):
        return f"no file `{path}` exists"
    if heading.lower() == "whole file":
        return None
    lines = read_lines(Path(path).read_text(encoding="utf-8-sig", errors="replace"))
    titles = {plain(match[2]).lower() for line, fenced in lines if not fenced and (match := HEADING.match(line))}
    return None if heading.lower() in titles else f"`{path}` has no heading `{heading}`. Name one, or write `whole file`"


def _check_binding_rules(hit: Hit) -> list[str]:
    if re.match(r"\W*none\b", hit.answer, re.IGNORECASE):
        return [] if re.match(rf"\W*none{REASON}", hit.answer, re.IGNORECASE) else ["the reason, as `none because ...`"]
    rows, problems = read_table(hit.answer, ("Path", "Heading", "Limits"))
    problems += empty_cells(rows)
    problems += [problem for row in rows if not blank(row["Path"]) and not blank(row["Heading"])
                 if (problem := _heading_problem(plain(row["Path"]), plain(plain(row["Heading"]).lstrip("#"))))]
    return problems + lacking_lines(labelled(hit.answer, ("wins",)), ("wins",))


def _check_open_choice(hit: Hit) -> list[str]:
    if one_word(hit.answer) == "none":
        return []
    rows, problems = read_table(hit.answer, ("Choice", "Decided by", "Default", "When", "Written in"))
    problems = [f"{problem}, or the word `none`" for problem in problems] + empty_cells(rows)
    return problems + [f"a name in the cell Decided by of the row `{row['Choice']}`"
                       for row in rows if not blank(row["Decided by"]) and names_nobody(row["Decided by"])]


def _command_notes(designs: tuple[Design, ...]) -> list[str]:
    """Run the command of each answer that holds one, and show its output beside the typed number."""
    notes = []
    for design in designs:
        for part in design.parts:
            for qid, (label, labels) in COMMANDS.items():
                fields = labelled(part.answers.get(qid, ""), labels)
                command = fields.get(label, "").strip().strip("`").strip()
                if blank(command):
                    continue
                ran = _run(command, design.path)
                printed = (ran.get("stdout") or "").splitlines()
                if not ran["executed"]:
                    result = f"not run: {ran['reason']}"
                elif not printed:
                    result = f"printed: nothing, exit {ran['returncode']} {(ran.get('stderr') or '').strip()}".rstrip()
                elif len(printed) == 1:
                    result = f"printed: {printed[0]}"
                else:
                    result = f"printed: {len(printed)} lines, the first is {printed[0]}"
                typed = f"typed hits: {fields['hits']} | " if fields.get("hits") else ""
                notes.append(f"NOTE: {qid} | {design.path}#{part.name} | `{command}` | {typed}{result}")
    return notes


# --- The example answers ---

_GROUP_ROWS = "\n".join(f"- {group}: {', '.join(f'`{member}`' for member in members)}" for group, members in CASE_GROUPS.items())

_CASES_EXAMPLE = f"""<!-- The rows of each group:
{_GROUP_ROWS}
The result of a `limit` row reads `before: ...; after: ...`. The `real path` row names a real file. -->

| Input | From | Result |
|---|---|---|
| accepted: a row with a customer and an amount | `data/invoices.csv` | the row counts |
| rejected: a row with the amount `ten` | made up because no row holds a word | refused with its line number |
| absent | made up because the file always exists here | refused, and the message names the file |
| empty | made up because the file always has rows | no row and no error |
| double | made up because no invoice stands twice | the second row is refused |
| wrongly shaped | made up because no row lacks a column | refused with its line number |
| left-over | made up because no run ever stopped halfway | cannot happen because each run writes a new file |

- pattern: does not apply, because one file is named
- reader of text: does not apply, because the file holds no prose
- limit: does not apply, because no number bounds the input
- derived path: does not apply, because no path is computed
"""

_WALK_ORDER_EXAMPLE = """| Branch | Input | Skips | Recorded in |
|---|---|---|---|
| paid | an open invoice and its payment | the reminder | the column `state` |
| closed | a paid invoice after 30 days | none | the column `state` |

- after a stop: the state stays, and the next run goes on from it
- after a second try: the same state
- after a split: the second task reads the column `state`
- who acts: the bookkeeper
- when: each Friday
"""

_CALL_FAILS_EXAMPLE = """- error: the run stops with exit 2 and names the call
- empty answer: the run writes no total and prints a warning
- no effect: the run reads its output again and stops when it is missing
- reads like success: the empty answer, so the warning names it
"""

_VALUE_PATH_EXAMPLE = """| Value | Comes from | Written by | Read by | Exact form | Joined by |
|---|---|---|---|---|---|
| total | the amounts of `data/invoices.csv` | the export | the yearly report | a whole number of cents | the customer |

- counts twice: when a customer has two spellings
- changed by: the correction of an invoice after the export
"""

_CHECK_ERRORS_EXAMPLE = """- rejects: a cash sale, which has no customer
- command: `Grep pattern=';;' path='data/invoices.csv' output_mode='count'`
- hits: 0
- right: 0
- passes: an invoice with the wrong customer
- never reads: the invoices on paper
- found by: the yearly audit
"""

_RUNS_WHERE_EXAMPLE = """- folder: the project root
- systems: Windows and Linux
- encoding: UTF-8
- tools: Python 3.12
- offered: at once
- shown by: `python --version`
- differs: none
"""

_OUTSIDE_TARGET_EXAMPLE = """- test: `test_an_output_outside_the_out_folder_is_refused`
- refuses: `data/invoices.csv`
- returns: exit 2, and the file stays as it is
"""

_OFF_SWITCH_EXAMPLE = """- touches: the folder `out/`
- turned off by: the setting `nightly: off`
- blocks correct work: when a person runs the export at midnight
- released by: the end of the nightly run
"""

_SEPARATES_EXAMPLE = """| Outcome | Shows | Record |
|---|---|---|
| the index is faster by 10 percent or more | the index pays for itself | `out/times.json` |
| any other time | the index is not worth its space | `out/times.json` |

- version: the export of this week
- differs: the index
- other cause: a warm cache, so each arm starts cold
- needed in: the nightly run
- measured in: a run by hand
- carries over: `out/export.log` shows the same time at night
"""

_ALREADY_THERE_EXAMPLE = """- search: `Grep pattern='invoices.csv' path='tools'`

| Hit | Decision |
|---|---|
| `tools/print_invoice.py` | both stay because it prints one invoice; equal: both call `read_rows` |
"""

_WHAT_IS_LOST_EXAMPLE = """- command: `Grep pattern='^' path='data/monthly.csv' output_mode='content'`

| Member | Mark |
|---|---|
| the total per customer | moved to `out/totals.csv` |
| the total per month | kept in the yearly report |
| the note column | dropped because nobody fills it |
"""

_BINDING_RULES_EXAMPLE = """| Path | Heading | Limits |
|---|---|---|
| `CLAUDE.md` | Amounts | each total is a whole number of cents |

- wins: the rule about amounts, before the form of the old sheet
"""

_OPEN_CHOICE_EXAMPLE = """| Choice | Decided by | Default | When | Written in |
|---|---|---|---|---|
| the currency of a foreign invoice | the owner | euro | before the first task | `docs/choices.md` |
"""


# --- The questions ---

def _about_part(qid: str, kinds: tuple[str, ...], words: str, check: Callable[[Hit], list[str]], example: str, owes: Subject, owes_not: Subject,
                says: Callable[[Part], list[str]] | None = None, when: str = "", any_kind: bool = False, goes_to: str = "below the part") -> Question:
    return Question(qid, "design", "planner", _per_part(qid, kinds, says, any_kind), words, goes_to, owes, owes_not, check,
                    kinds=kinds, when=when, any_kind=any_kind, example=example)


def _about_design(qid: str, kinds: tuple[str, ...], words: str, check: Callable[[Hit], list[str]], example: str, owes: Subject, owes_not: Subject,
                  needs_rules: bool = False, goes_to: str = "`## Design Questions`") -> Question:
    return Question(qid, "design", "planner", _per_design(qid, kinds, needs_rules), words, goes_to, owes, owes_not, check,
                    kinds=kinds, when="the project has rules" if needs_rules else "", per_design=True, example=example)


QUESTIONS: tuple[Question, ...] = (
    _about_part(
        "cases", ("code", "format", "check", "rule"),
        "Give a table Input, From, Result with one accepted and one rejected input. For code and for a format, add an absent, "
        "an empty, a double, a wrongly shaped and a left-over input. For a pattern, a reader of text, a limit or a derived path, "
        "add the inputs that the script lists, or write that the group does not apply, and why. From names a real file, or reads "
        "`made up because ...`. Result may read `cannot happen because ...`.",
        _check_cases, _CASES_EXAMPLE,
        owes=_sample("code", "It adds up the hours of a week."),
        owes_not=_sample("experiment", "It measures the time of one import."),
        goes_to="below the part, then `changes[].cases`"),
    _about_part(
        "walk-order", ("order",),
        "For each branch or state, give one input that reaches it while the rows above it stand. What happens after a stop, a "
        "second try and a split over two tasks? Who acts, and when? Which later steps does each branch skip, and where is it "
        "recorded?",
        _check_walk_order, _WALK_ORDER_EXAMPLE,
        owes=_sample("order", "An invoice is open, then paid, then closed."),
        owes_not=_sample("format", "An invoice holds a number and a date."),
        says=_instructions, when="the text tells a person or an agent what to do", any_kind=True),
    _about_part(
        "call-fails", ("code", "automatic action"),
        "For each call to a tool, a file or a service: what happens on an error, an empty answer and no effect at all? Which of "
        "them reads like success?",
        _check_call_fails, _CALL_FAILS_EXAMPLE,
        owes=_sample("code", "It asks the payment service for the balance."),
        owes_not=_sample("code", "It adds up the hours of a week."),
        says=_named_calls, when="the text names a command, a file or a service"),
    _about_part(
        "value-path", ("format",),
        "Give a table Value, Comes from, Written by, Read by, Exact form, Joined by. When can one thing count twice? Which later "
        "step changes the thing that the value describes?",
        _check_value_path, _VALUE_PATH_EXAMPLE,
        owes=_sample("format", "An invoice holds a number and a date."),
        owes_not=_sample("code", "It adds up the hours of a week.")),
    _about_part(
        "check-errors", ("check", "rule"),
        "Which correct real input would it reject? Give the command over the existing files, the number of hits and how many are "
        "right, or the first task that measures it. Which real defect would it pass, which files or routes does it never read, "
        "and what finds that defect instead?",
        _check_check_errors, _CHECK_ERRORS_EXAMPLE,
        owes=_sample("check", "Each invoice has a date."),
        owes_not=_sample("code", "It adds up the hours of a week.")),
    _about_design(
        "runs-where", ("code", "check", "automatic action"),
        "From which folder, on which systems, with which encoding and which tools do these parts run? How does the host offer a "
        "new tool or command? Name the command that showed it, and each part that differs.",
        _check_runs_where, _RUNS_WHERE_EXAMPLE,
        owes=_sample("check", "Each invoice has a date."),
        owes_not=_sample("rule", "A clerk signs each invoice.")),
    _about_part(
        "outside-target", ("code", "automatic action"),
        "Which test in the code refuses a target outside its folder? Give one real path that it must refuse, and what it returns.",
        _check_outside_target, _OUTSIDE_TARGET_EXAMPLE,
        owes=_sample("code", "It deletes the invoices of last year."),
        owes_not=_sample("code", "It adds up the hours of a week."),
        says=_named_acts, when="the text says that the part writes, deletes or starts something"),
    _about_part(
        "off-switch", ("automatic action",),
        "What may it touch? How does a person turn it off? In which case does it block correct work, and what then releases it?",
        _check_off_switch, _OFF_SWITCH_EXAMPLE,
        owes=_sample("automatic action", "It reminds the clerk each morning."),
        owes_not=_sample("code", "It adds up the hours of a week.")),
    _about_part(
        "separates", ("experiment",),
        "What does each outcome show that no other outcome shows? Which version runs? Which one thing differs between the arms? "
        "What else could cause the same result? Where does the user need the result, where does the run measure it, and which "
        "record of a program proves it?",
        _check_separates, _SEPARATES_EXAMPLE,
        owes=_sample("experiment", "It measures the time of one import."),
        owes_not=_sample("check", "Each invoice has a date.")),
    _about_part(
        "already-there", tuple(kind for kind in KINDS if kind not in ("experiment", "removal")),
        "Give the search that looked for the same job in the project, and its hits. For each hit: extend it, replace it, or say "
        "why both stay and what keeps them equal.",
        _check_already_there, _ALREADY_THERE_EXAMPLE,
        owes=_sample("code", "It adds up the hours of a week."),
        owes_not=_sample("removal", "The old sheet goes.")),
    _about_part(
        "what-is-lost", ("removal",),
        "List each file, field and behavior of the old form, by a command. Mark each one as kept, moved or dropped on purpose.",
        _check_what_is_lost, _WHAT_IS_LOST_EXAMPLE,
        owes=_sample("code", "It replaces the old sheet."),
        owes_not=_sample("code", "It adds up the hours of a week."),
        says=_replacements, when="the text says that the part replaces something", any_kind=True,
        goes_to="below the part, then `changes[].keeps`"),
    _about_design(
        "binding-rules", KINDS,
        "Which project rules and locked decisions limit this design? Give each path and heading. Where two rules, gates or parts "
        "apply to one subject, which one wins?",
        _check_binding_rules, _BINDING_RULES_EXAMPLE,
        owes=_sample("rule", "A clerk signs each invoice.", rules=("CLAUDE.md",)),
        owes_not=_sample("rule", "A clerk signs each invoice."),
        needs_rules=True, goes_to="`## Design Questions`, then an item of the kind `rule` or `decision`"),
    _about_design(
        "open-choice", KINDS,
        "Which choice is still open? Name who decides, the default, the time and where the answer is written, or write `none`.",
        _check_open_choice, _OPEN_CHOICE_EXAMPLE,
        owes=_sample("rule", "A clerk signs each invoice."),
        owes_not=Subject(designs=(Design("given.md", (), {}, False, None),)),
        goes_to="`## Design Questions`, then an item of the kind `question`"),
    *SPEC_QUESTIONS,
    *TASK_QUESTIONS,
    *OMISSION_QUESTIONS,
)


# --- The form of a design ---

def _shown(question: Question, level: int) -> str:
    when = f" Asked when {question.when}." if question.when and not question.any_kind else ""
    return f"{'#' * level} {question.id}\n\n<!-- {question.words}{when} -->\n\n{question.example}"


def form(kind: str) -> str:
    """An example part of one kind, with its questions and an example answer to each."""
    name, text = KIND_EXAMPLES[kind]
    about = [question for question in QUESTIONS if question.moment == "design" and not question.per_design]
    others = [f"<!-- `{question.id}` stands here too when {question.when}. -->\n" for question in about
              if question.any_kind and kind not in question.kinds]
    return "\n".join([f"### {name}\n\n**Kind:** {kind}\n\n{text}\n", *others,
                      *(_shown(question, 4) for question in about if kind in question.kinds)])


def form_of_design() -> str:
    """The section with the questions about the whole design, each with an example answer."""
    return "\n".join(["## Design Questions\n", *(_shown(question, 3) for question in QUESTIONS
                                                 if question.moment == "design" and question.per_design)])


def _fill(words: str, evidence: dict[str, str]) -> str:
    return re.sub(r"\{([^{}]+)\}", lambda slot: str(evidence.get(slot[1], slot[0])), words)


def owed(spec: dict, moment: str, runs: list | None = None, answered: bool = False, config: dict | None = None,
         looked: set[str] | None = None) -> list[Ask]:
    """The questions of one moment whose condition holds.

    `spec["design"]` lists the design files, from the project root. `runs` is a list of run
    records and `config` the loaded config, for the conditions that read them. Without
    `config` the config of the project is read. No condition depends on `runs`: a missing
    record prints `not run yet`. A question that an answer settles is left out, unless
    `answered` is true. `looked` receives the id of each question of the spec or of its tasks whose
    condition looked at the project, because without the project nobody can say whether it is owed. Raises DesignError on a wrong form, and OSError on a
    design file or a config that cannot be read. The questions of the block `plan_checks` of a given `config` follow those of the plugin.
    """
    if moment not in MOMENTS:
        raise ValueError(f"the moment `{moment}` is none of: {', '.join(MOMENTS)}")
    designs = _read_designs(design_files(spec)) if moment == "design" else ()
    rules = _project_rules(config) if any(design.parts for design in designs) else ()
    subject = Subject(spec, designs, runs, config, rules)
    asks = []
    from plan_project_checks import project_questions

    for question in (*QUESTIONS, *(project_questions(config) if moment == "spec" else ())):
        if question.moment != moment:
            continue
        subject.looked.clear()
        asks += [Ask(question.id, hit.who or question.who, hit.about, ", ".join(hit.evidence.values()), _fill(question.words, hit.evidence),
                     question.goes_to, tuple(question.check(hit))) for hit in question.condition(subject)]
        if looked is not None and subject.looked:
            looked.add(question.id)
    return [ask for ask in asks if answered or ask.missing]


def missing_answers(files, config: dict | None = None) -> list[Ask]:
    """The open questions of these design files. `config` is that of `owed`. Raises DesignError on a wrong form."""
    return owed({"design": list(files)}, "design", config=config)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print the open questions to the author of a plan.")
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--design", action="append", metavar="FILE",
                        help="a design file, or the answers file of one. Repeat it for each file")
    choice.add_argument("--form", choices=KINDS, metavar="KIND",
                        help=f"print an example part of one kind with its questions: {', '.join(KINDS)}")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    if args.form:
        print(form(args.form), end="")
        return 0
    try:
        asks = missing_answers(args.design)
        from plan_project_checks import vague_notes

        notes = [*_command_notes(_read_designs(args.design)), *vague_notes(args.design)]
    except DesignError as error:
        for line in error.errors:
            print(f"ERROR: {line}")
        return 1
    except (OSError, UnicodeDecodeError) as error:
        print(f"plan_questions.py: cannot read a file: {error}", file=sys.stderr)
        return 2
    for line in (*(ask.line() for ask in asks), *notes):
        print(line)
    return 1 if asks else 0


if __name__ == "__main__":
    sys.exit(main())
