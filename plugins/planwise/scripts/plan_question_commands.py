"""How the questions read a typed command. `plan_questions_tasks.py` holds the questions that use it.

`scaffold_plan._scan` reads the text of a command, so a question and a rule of the lint see the same quotes, line breaks,
pipes and redirects. Each simple command of a text is one `Stage`, also one inside a substitution. `scaffold_plan` imports
the question files, so each function here imports it on its own.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Callable
from dataclasses import dataclass

sys.dont_write_bytecode = True

from plan_question_types import (
    FILE_ENDINGS,
    Subject,
    TaskAt,
    checks_of,
    criteria_of,
    is_text,
    rows_of,
    steps_of,
    text_of,
    texts_of,
)

QUIET_OPTIONS = {"-q", "-v", "-x"}
# Programs whose plain words name targets, so none of them is a path.
TARGET_RUNNERS = {"make", "gmake", "ninja", "just", "task", "rake"}
_PYTHON = re.compile(r"python[\d.]*|py")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_PATH = re.compile(rf"\.\.?|(?!\w+://).*[/\\].*|[\w*?.-]+\.(?:{FILE_ENDINGS})(?:::.*)?", re.DOTALL)


@dataclass(frozen=True)
class Command:
    """One typed command: where it first stands, and the numbers of the steps that run it."""

    text: str
    about: str
    steps: set[str]
    powershell: bool

    @property
    def flat(self) -> str:
        return flat(self.text)


@dataclass(frozen=True)
class Stage:
    """The words of one simple command, and whether a redirect sends its output to a file."""

    words: tuple[str, ...]
    writes: bool


def flat(text: str) -> str:
    return " ".join(text.split())


def _lines(text: str) -> str:
    """A command in one spelling. Its line breaks stay, because a new line begins a new command."""
    return "\n".join(line for part in text.splitlines() if (line := flat(part)))


# --- The commands of a task ---

def command_of(task: TaskAt, check: dict) -> str:
    """The command of a check, typed or taken from the claim that its `expect` cites."""
    from scaffold_plan import _claimed_command

    return text_of(check, "command") or _claimed_command(check, {"task": task.row}) or ""


def has_command(task: TaskAt, step: dict) -> bool:
    return (any(is_text(run.get("command")) for run in rows_of(step, "runs")) or "lint" in texts_of(step, "checks")
            or any(command_of(task, check) for check in checks_of(task, step)))


def commands_of(task: TaskAt) -> list[Command]:
    """Each command of a task once."""
    from scaffold_plan import _is_powershell

    found: dict[tuple[str, bool], Command] = {}

    def add(row, about, steps):
        if text := text_of(row, "command"):
            shell = _is_powershell(row, task.row)
            found.setdefault((_lines(text), shell), Command(text, about, set(), shell)).steps.update(steps)

    for n, at, step in steps_of(task):
        for k, run in enumerate(rows_of(step, "runs")):
            add(run, f"{at}.runs[{k}]", {str(n)})
    claimed: dict[str, set[str]] = {}
    for at, criterion in criteria_of(task):
        for k, check in enumerate(rows_of(criterion, "checks")):
            steps = {str(n) for n, _at, step in steps_of(task) if any(own is check for own in checks_of(task, step))}
            add(check, f"{at}.checks[{k}]", steps)
            if not is_text(check.get("command")):
                claimed.setdefault(command_of(task, check), set()).update(steps)
    for k, claim in enumerate(rows_of(task.row, "claims")):
        add(claim, f"{task.at}.claims[{k}]", claimed.get(text_of(claim, "command"), set()))
    return list(found.values())


def config_commands(config: dict) -> tuple[list[str], list[str]]:
    """(the gates of the config, the commands of its generated files, whose outputs the config names)."""
    build = config.get("build_commands") if isinstance(config.get("build_commands"), dict) else {}
    repos = rows_of(config, "repos")
    gates = [text_of(build, "lint"), text_of(build, "test"), *texts_of(build, "verify"), *(text_of(gate, "command") for repo in repos for gate in rows_of(repo, "gates"))]
    return [gate for gate in gates if gate], [text_of(row, "command") for repo in repos for row in rows_of(repo, "generated")]


# --- The parts of a command ---

def stages(text: str, powershell: bool = False) -> list[Stage] | None:
    """The simple commands of a text, or None when a quote or another sign stays open."""
    from scaffold_plan import SHELL_KEYWORDS, _is_no_file, _scan

    scan = _scan(text, powershell)
    if scan.left_open:
        return None
    found = []
    for part in scan.parts:
        words = tuple(part.words)
        while words and words[0] in SHELL_KEYWORDS:
            words = words[1:]
        writes = any(">" in sign and not _is_no_file(sign, target) for sign, target in part.redirects)
        # A part without a program sets a variable, or stands around other commands, such as `for` and `done`.
        if writes or part.bare:
            found.append(Stage(words, writes))
    return found


def only_reads(stage: Stage) -> bool:
    """True for a command that the gate linter runs, because it only reads."""
    from lint_verification_gates import _NATIVE_TOOLS, _argv_refusal

    return not stage.writes and (stage.words[0] in _NATIVE_TOOLS or _argv_refusal(stage.words) is None)


def _head(subject: Subject, words: tuple[str, ...]) -> tuple[list[str], set[str]]:
    """(the words that say what a command does, its options): the program, its script, and each plain word that is no path."""
    from scaffold_plan import SYNTAX_ONLY

    def is_path(word):
        return bool(_PATH.fullmatch(word) or _NUMBER.fullmatch(word)) or subject.is_folder(word) or subject.text(word) is not None

    def runs_a_script(word):
        return word in SYNTAX_ONLY or bool(_PYTHON.fullmatch(word))

    head, size = [words[0]], 1
    if _PYTHON.fullmatch(words[0]):
        while size < len(words) and words[size].startswith("-") and words[size] != "-m":
            size += 1
        end = size + (2 if words[size:size + 1] == ("-m",) else 1)
        head, size = ["python", *words[size:end]], end
    for word in words[size:]:
        if not word.startswith("-") and (words[0] in TARGET_RUNNERS or runs_a_script(head[-1]) or not is_path(word)):
            head.append(word)
    return head, {word for word in words[size:] if word.startswith("-")}


def _is_gate(subject: Subject, stage: Stage, gates: list[Stage]) -> bool:
    """True for a gate of the config, also over other paths. Another option can make it write, so only a quiet one may differ."""
    if stage.writes:
        return False
    head, options = _head(subject, stage.words)
    for gate in gates:
        named, own = _head(subject, gate.words)
        if stage.words == gate.words or head == named and options <= own | QUIET_OPTIONS and {word for word in own if word.startswith("--")} <= options:
            return True
    return False


def _is_made(subject: Subject, stage: Stage, maker: str) -> bool:
    """True when the `made_by` of an output holds this command, or the same one with fewer or more words."""
    said = " ".join(stage.words)
    if (len(stage.words) > 1 or _PATH.fullmatch(said)) and f" {said} " in f" {flat(maker)} ":
        return True
    return any(set(own.words) <= set(stage.words) or set(stage.words) <= set(own.words) for own in stages(maker) or []
               if own.words and stage.words and _head(subject, own.words)[0] == _head(subject, stage.words)[0])


def is_unknown(subject: Subject, command: Command, makers: list[str], config: Callable[[], tuple[list[str], list[str]]]) -> bool:
    """True when nothing says what a command does: it does more than read, no output names it, and the config does not know it."""
    parts = stages(command.text, command.powershell)
    if parts is None:
        return not any(command.flat == flat(maker) for maker in makers)
    left = [stage for stage in parts if not (stage.words and only_reads(stage)) and not any(_is_made(subject, stage, maker) for maker in makers)]
    if not left:
        return False
    gates, generated = config()
    known = [stage for gate in gates for stage in stages(gate) or [] if stage.words]
    return _lines(command.text) not in map(_lines, (*gates, *generated)) and not all(stage.words and _is_gate(subject, stage, known) for stage in left)
