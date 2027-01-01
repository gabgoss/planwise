#!/usr/bin/env python3
"""The checks and questions that a project adds to those of the plugin, from the block `plan_checks` of its config, and the vague words of a design.

An entry holds `id`, `kind`, `bad`, `good`, and `command` for a check or `words` for a question. The example stands in `config.yaml.template`.

* A check: `command` holds `{file}` once, as a word of its own. Each run puts the text of one plan file into a temporary file, puts its path in place of
  `{file}` and starts the command from the project root through `execute_command`, which allows only programs that read. Each line of the text that the
  command prints is one warning. A `grep` gets the option `-n`, so the place of its hit is right.
* A question: it is owed once per plan of version 2 at the moment `spec`, and `plan.answers` holds its answer, about `plan`. An empty text, a text such as
  `TBD` and the words of the question itself leave it open.

Functions:

* `load_project_checks(config)`: `ProjectChecks(checks, questions, errors)`. `checks` holds entries in the form of `CHECKS`, `questions` holds `Question`s,
  and `errors` holds (field, message) with the field `plan_checks[<n>]`. It runs each check on `bad`, which it must report, and on `good`, which it must
  pass. A wrong entry gives one error and does not run, and so does an id that the plugin or an entry above it has.
* `project_questions(config)`: the questions alone. It starts no program.
* `of_project(plan)`: (the checks, the findings about wrong entries) for a run of `plan_checks.py`.
* `vague_notes(files)`: a `NOTE:` line for each sentence of a design file with a word that has no limit.

A check reads the Master Plan, the Sprint Plans, the Orchestrations and the task files of version 2 whole, with the lines of a template and of the build.

What it cannot see: a text that stands only in a fields copy, a Recovery file or an output, whether a command means what its id says, the line of a hit
for a program that prints no line of the text, and a config of which another entry above the block cannot be read.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import contextlib
import io
import posixpath
import re
import shlex
import tempfile
from collections import namedtuple
from pathlib import Path

from lint_verification_gates import SEVERITY_ERROR, SEVERITY_WARNING
from plan_texts import TEXT_MOMENTS, sample

ProjectChecks = namedtuple("ProjectChecks", "checks questions errors")
# `line` counts from 1, and `text` is the line of the text. A hit on the whole file has the line 1 and no text.
Found = namedtuple("Found", "line text")

BLOCK = "plan_checks"
KINDS = {"check": "command", "question": "words"}
ABOUT = "plan"
_ID_RE = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
_PLACE_RE = re.compile(r"(?P<quote>[\"']?)\{file\}(?P=quote)")
_HEADING_RE = re.compile(r"#{1,6}\s")
QUOTING = "Write the command in single quotes in the config, and its pattern in double quotes"


class CommandError(RuntimeError):
    """The command of a check cannot run, or it ended with an error."""


# ---- the form of an entry

def _wrong(entry):
    """What is wrong with the form of an entry, or None."""
    if not isinstance(entry, dict):
        return "an entry is an object with `id`, `kind`, `bad`, `good`, and `command` or `words`"
    kind = entry.get("kind")
    if not isinstance(kind, str) or kind not in KINDS:
        return f"`kind` must be check or question, and not {kind!r}"
    own = KINDS[kind]
    allowed = ("id", "kind", own, "bad", "good")
    if unknown := [str(key) for key in entry if key not in allowed]:
        return f"a {kind} has no key {', '.join(f'`{key}`' for key in unknown)}. Its keys are {', '.join(allowed)}"
    for key in allowed:
        empty = kind == "question" and key == "bad"  # no answer is the plainest answer that leaves a question open
        if not isinstance(entry.get(key), str) or not (empty or entry[key].strip()):
            return f"`{key}` must be a text{'' if empty else ' that is not empty'}. Put a number, a date or a yes in quotes"
    if not _ID_RE.fullmatch(entry["id"]):
        return f"`id` must hold small letters, digits and hyphens, as in open-word, and not {entry['id']!r}"
    return _wrong_command(entry["command"]) if kind == "check" else None


def _wrong_command(command):
    from lint_verification_gates import resolve_argv
    if any(ord(sign) < 32 and sign not in "\t\n" for sign in command):
        return f"`command` holds a control character, because YAML reads `\\b` between double quotes as one. {QUOTING}"
    if command.count("{file}") != 1:
        return f"`command` must hold {{file}} once, for the file with the text, and it reads: {command.strip()}. A ` #` outside quotes ends a value. {QUOTING}"
    argv, refusal = resolve_argv(_PLACE_RE.sub("FILE", command).strip())
    if refusal is None and "FILE" not in argv:
        return "`command` must hold {file} as a word of its own, as in grep -w TBD {file}"
    return f"`command` cannot run: {refusal}" if refusal else None


def _entries(config):
    """(the entries with a right form as (field, entry), the errors)."""
    held = config.get(BLOCK) if isinstance(config, dict) else None
    if held is None or held == []:
        return [], []
    if not isinstance(held, list):
        return [], [(BLOCK, f"`{BLOCK}` must be a list of entries, each with `- id:`")]
    # The two lists stand in modules that import this one, so they are read when a project has entries.
    import plan_checks
    import plan_questions
    known = {check["id"] for check in plan_checks.CHECKS} | {question.id for question in plan_questions.QUESTIONS}
    right, errors, taken = [], [], set()
    for n, entry in enumerate(held):
        field, wrong = f"{BLOCK}[{n}]", _wrong(entry)
        if not wrong and entry["id"] in known | taken:
            wrong = f"the id `{entry['id']}` is taken already by {'an entry above' if entry['id'] in taken else 'the plugin'}. Give this entry another one"
        if wrong:
            errors.append((field, wrong))
        else:
            taken.add(entry["id"])
            right.append((field, entry))
    return right, errors


# ---- a check

def _hits(command, text, root):
    """Each line of the text that the command prints, once and in its order. Raises CommandError."""
    from lint_verification_gates import execute_command
    from typed_gates import ExtractedCommand
    with tempfile.TemporaryDirectory(prefix="planwise-check-", ignore_cleanup_errors=True) as folder:
        path = Path(folder) / "text.md"
        path.write_text(text, encoding="utf-8", newline="\n")
        name = path.as_posix()
        numbered = re.sub(r"\Agrep(?=\s)", "grep -n", command.strip())
        ran = execute_command(ExtractedCommand(file=name, path=path, line=0, block=BLOCK, command=_PLACE_RE.sub(lambda _place: shlex.quote(name), numbered)), plan_root=root)
    if not ran["executed"]:
        raise CommandError(f"the command cannot run: {ran['reason']}")
    said = " ".join(ran["stderr"].split())
    if ran["returncode"] not in (0, 1) or (said and not ran["stdout"]):
        raise CommandError(f"the command ended with exit {ran['returncode']}: {said or 'it says nothing'}")
    lines = text.split("\n")
    return list(dict.fromkeys(found for line in ran["stdout"].split("\n") if line and (found := _placed(line, name, lines, numbered != command.strip()))))


def _placed(printed, name, lines, numbered):
    """The `Found` of one printed line, or None for a line that `grep` prints beside a hit."""
    if printed == name:
        return Found(1, "")
    rest = printed[len(name) + 1:] if printed.startswith((f"{name}:", f"{name}-")) else printed
    if numbered:
        if rest == "--" or re.match(r"\d+-", rest):
            return None
        spot = re.match(r"(\d+):(.*)", rest, re.DOTALL)
        if spot and 0 < int(spot[1]) <= len(lines) and spot[2] in lines[int(spot[1]) - 1]:
            return Found(int(spot[1]), lines[int(spot[1]) - 1].strip())
    return Found(1, printed.replace(name, "the file"))


def _check(entry):
    command, example = entry["command"], " ".join(entry["good"].split())

    def reported(plan):
        for file, session, doc in _plan_files(plan):
            text = plan.tree.text(file)
            for line, held in _hits(command, text, plan.root):
                yield plan.finding(f"the check `{entry['id']}` of the project reports {'this line' if held else 'this file'}. Write it as in this text, which the check passes: {example}",
                                   file=plan.tree.shown(file), line=line, command=held, session=session, field=" ".join(filter(None, (doc, _heading(text, line)))))

    def plan_with(text):
        return sample({}, docs={"ABC-S01-01-01-Sonnet-One.md": text})

    return {"id": entry["id"], "versions": (2,), "moments": TEXT_MOMENTS, "severity": SEVERITY_WARNING, "run": reported, "bad": plan_with(entry["bad"]), "good": plan_with(entry["good"])}


def _failed(entry, root):
    """What the two samples of a check show, or None when it reports `bad` and passes `good`."""
    try:
        if not _hits(entry["command"], entry["bad"], root):
            return f"the check reports nothing on `bad`, which reads: {entry['bad']}. Correct the command or the text"
        hits = _hits(entry["command"], entry["good"], root)
    except CommandError as exc:
        return str(exc)
    return f"the check reports `good`, at: {hits[0].text or 'the file'}. Correct the command or the text" if hits else None


def _plan_files(plan):
    """(name, session id, doc id) of each plan file of version 2 that a person or the build writes before the run."""
    from plan_build import doc_id
    from plan_fields import version_of
    from scaffold_plan import file_kind
    folders = {session.folder: session.id for session in plan.sessions}
    whole = bool(plan.sessions) and version_of(plan.sessions[0].whole["plan"]) == 2
    sprints = {posixpath.dirname(folder) for folder in folders} if whole else set()
    for name in plan.tree.names:
        kind, folder = file_kind(name), posixpath.dirname(name)
        held = (kind in ("task", "orchestration") and folder in folders) or (whole and kind == "master" and not folder) or (kind == "sprint" and folder in sprints)
        if held and plan.reports(folders.get(folder, "")):
            yield name, folders.get(folder, ""), doc_id(posixpath.basename(name).replace("-META-", "-", 1))


def _heading(text, line):
    """The heading above a line. A `#` in a fence opens no section."""
    from plan_texts import code_of
    from render_blocks import block_name
    lines = text.split("\n")
    fenced = code_of(lines)
    return next((block_name(lines[k]) for k in range(line - 1, -1, -1) if k not in fenced and _HEADING_RE.match(lines[k])), "")


# ---- a question

def _question(entry):
    from plan_question_types import Question, Subject, hit_of, is_new, lacking
    from plan_question_types import sample as plan_of
    words = " ".join(entry["words"].split())

    def said(text):
        return re.findall(r"\w+", text.casefold())

    def lacks(answer):
        return ["the answer"] if said(answer) == said(words) else []

    def condition(subject):
        return [hit_of(subject.spec, entry["id"], ABOUT, {"asked by": "the config of the project"}, lacks)] if is_new(subject.spec) else []

    def answered(text):
        return plan_of(answers=[{"ask": entry["id"], "about": ABOUT, "answer": text}])

    question = Question(entry["id"], "spec", "planner", condition, words, "`plan.answers`", answered(entry["bad"]), Subject(), lacking)

    def is_open(text):
        return bool(question.check(condition(answered(text))[0]))

    if not is_open(entry["bad"]):
        return None, "`bad` must be an answer that leaves the question open: an empty text, TBD or the words of the question"
    if is_open(entry["good"]):
        return None, "`good` must be an answer that settles the question. An empty text, TBD and the words of the question leave it open"
    return question, None


# ---- the block

def _asked(right):
    questions, errors = [], []
    for field, entry in right:
        if entry["kind"] == "question":
            question, wrong = _question(entry)
            if wrong:
                errors.append((field, wrong))
            else:
                questions.append(question)
    return questions, errors


def project_questions(config):
    return tuple(_asked(_entries(config)[0])[0])


def load_project_checks(config):
    right, errors = _entries(config)
    questions, wrong = _asked(right)
    checks, errors = [], errors + wrong
    for field, entry in right:
        if entry["kind"] == "check":
            if failed := _failed(entry, _root(config)):
                errors.append((field, failed))
            else:
                checks.append(_check(entry))
    return ProjectChecks(tuple(checks), tuple(questions), tuple(sorted(errors, key=lambda row: int(row[0][len(BLOCK) + 1:-1] or 0))))


def _root(config):
    from scaffold_plan import config_project_root
    return config_project_root(config)


def of_project(plan):
    if plan.at not in TEXT_MOMENTS or not plan.sessions:
        return (), []
    from plan_checks import finding
    if plan.config is None:
        if unread := _unread(plan.root):
            plan.notes.append(unread)
        return (), []
    held = load_project_checks(plan.config)
    return held.checks, [finding(check="project-checks", severity=SEVERITY_ERROR, message=message, field=field, **_config_place(plan, field)) for field, message in held.errors]


def _unread(root):
    """A note about a config that stands in the project and that nobody can read."""
    import config_loader
    path = config_loader.find_config_upward(Path(root), stop_at=Path(root))
    if path is None:
        return None
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            config_loader.load_config(config_path=path)
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        return f"the config {path.as_posix()} cannot be read, so the checks of the project did not run: {' '.join(str(exc).split())}"
    return None


def _config_place(plan, field):
    """`file` and `line` of an entry in the config."""
    path = Path(plan.config["_planwise_root"]) / "config.yaml"
    lines = path.read_text(encoding="utf-8", errors="replace").split("\n")
    top = next((k for k, line in enumerate(lines) if re.match(rf"[\"']?{BLOCK}[\"']?\s*:", line)), 0)
    items = []
    for k, line in enumerate(lines[top + 1:], top + 2):
        if re.match(r"[^\s#-]", line):
            break
        if (mark := re.match(r"( *)-(?:\s|$)", line)) and (not items or len(mark[1]) == items[0][1]):
            items.append((k, len(mark[1])))
    number = re.search(r"\d+", field)
    line = items[int(number[0])][0] if number and int(number[0]) < len(items) else top + 1
    return {"file": path.relative_to(plan.root).as_posix() if path.is_relative_to(plan.root) else path.as_posix(), "line": line}


# ---- the vague words of a design

def vague_notes(files):
    from plan_wording_checks import vague_lines
    notes = []
    for name in dict.fromkeys(Path(file).as_posix() for file in files):
        for record, found in vague_lines(name, Path(name).read_text(encoding="utf-8-sig")):
            listed = ", ".join(f"'{word}'" for word in dict.fromkeys(found))
            notes.append(f"NOTE: vague-bound | {name}:{record.line} | {record.text} | {listed} has no limit. Give the number, the name or the condition that ends it")
    return notes
