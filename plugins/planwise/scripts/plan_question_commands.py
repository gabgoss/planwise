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
    all_tasks,
    checks_of,
    criteria_of,
    is_text,
    rows_of,
    steps_of,
    text_of,
    texts_of,
)

QUIET_OPTIONS = {"-q", "-v", "-x"}
# The words that stand for the whole tree, so at the end of a gate each of them is a lint target.
WHOLE_TREE = {".", "./", "./..."}
# One path as a plain word. A word with another sign may set a value, name a page, or turn into an option.
_PATH = re.compile(rf"(?!-|//|[^:]*:[^:\\/])(?:[A-Za-z]:)?(?:\.\.?|[\w ./\\*?\[\](),+~-]*[/\\][\w ./\\*?\[\](),+~-]*|[\w *?\[\](),+~.-]+\.(?:{FILE_ENDINGS}))(?:::[^$`]*)?")
# The signs that may stand around a command in a sentence, each with the one that closes it.
_MARKS = {"`": "`", "'": "'", '"': '"', "(": ")", "\u201c": "\u201d", "\u2018": "\u2019"}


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
    """The words of one simple command. `more` says that a redirect writes a file or hands over a typed text, and `takes` that one reads a file."""

    words: tuple[str, ...]
    more: bool
    takes: bool


def flat(text: str) -> str:
    return " ".join(text.split())


def _lines(text: str, exact: bool) -> str:
    """A command in one spelling. Its line breaks stay, because a new line begins a new command. With `exact` its blanks stay too."""
    if exact:
        return text.replace("\r\n", "\n").strip()
    return "\n".join(line for part in text.splitlines() if (line := flat(part)))


def _has_input(text: str) -> bool:
    """True for a command with a here-document or a here-string, in which each blank counts."""
    return "<<" in text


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
            found.setdefault((_lines(text, _has_input(text)), shell), Command(text, about, set(), shell)).steps.update(steps)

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


# --- What is known of a command ---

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
        more = any("<<" in sign or ">" in sign and not _is_no_file(sign, target) for sign, target in part.redirects)
        # A part without a program sets a variable, or stands around other commands, such as `for` and `done`.
        if more or part.bare:
            found.append(Stage(words, more, any(sign.endswith("<") for sign, _target in part.redirects)))
    return found


def only_reads(stage: Stage) -> bool:
    """True for a command that the gate linter runs, because it only reads."""
    from lint_verification_gates import _NATIVE_TOOLS, _argv_refusal

    return bool(stage.words) and not stage.more and (stage.words[0] in _NATIVE_TOOLS or _argv_refusal(stage.words) is None)


def _is_folder(subject: Subject, word: str) -> bool:
    """True for the bare name of a folder that stands on the disk or that an output of the plan creates."""
    if not re.fullmatch(r"\w[\w.-]*", word):
        return False
    made = [path for task, _new in all_tasks(subject.spec)
            for path in (*texts_of(task.row, "outputs"), *(text_of(out, "path") for out in rows_of(task.row, "outputs") if out.get("action") != "delete"))]
    return any(path.replace("\\", "/").removeprefix("./").startswith(f"{word}/") for path in made) or subject.is_folder(word)


def _is_gate(subject: Subject, stage: Stage, gate: Stage) -> bool:
    """True when a command is this gate of the config, over the same paths or over other ones.

    The words of the gate stand in front in their order. Behind them only a quiet option or a path may stand. A bare word may be a
    target or a subcommand with the name of a folder. So it counts as a folder only where the gate ends in a word for the whole
    tree, which shows that paths stand there. Paths may then also take the place of that word.
    """
    if stage.more or stage.takes:
        return False
    if stage.words == gate.words:
        return True
    tree = len(gate.words) > 1 and gate.words[-1] in WHOLE_TREE
    front = gate.words[:-1] if tree else gate.words
    behind = [word for word in stage.words[len(front):] if word not in QUIET_OPTIONS]
    return (stage.words[:len(front)] == front and (bool(behind) or not tree)
            and all(word in WHOLE_TREE or _PATH.fullmatch(word) or tree and _is_folder(subject, word) for word in behind))


def _is_made(text: str, maker: str) -> bool:
    """True when the `made_by` of an output is this command, or holds it as a phrase that does not go on behind it."""
    exact = _has_input(text)
    text, maker = _lines(text, exact), _lines(maker, exact)
    for found in re.finditer(re.escape(text), maker):
        before, behind = maker[:found.start()], maker[found.end():]
        mark = _MARKS.get(before[-1:])
        if mark and behind.startswith(mark):
            if not re.search(r"[\w$./\\=-]$", before[:-1]) and re.match(r"[.,;:!?)]*(?:\s(?!\s*[<>|&])|\Z)", behind[1:]):
                return True
        elif (not before or before[-1] == "\n" or before[-1] == " " and (" " in text or before.endswith(": "))) and re.match(
                r"[,;]+(?:\s|\Z)|[.:!?]?\Z" + ("" if exact else r"|\n"), behind):
            return True
    return False


def is_unknown(subject: Subject, command: Command, makers: list[str], config: Callable[[], tuple[list[str], list[str]]]) -> bool:
    """True when nothing says what a command does: it does more than read, no output names it, and the config does not know it."""
    if any(_is_made(command.text, maker) for maker in makers):
        return False
    parts = stages(command.text, command.powershell)
    left = None if parts is None else [stage for stage in parts if not only_reads(stage)]
    if left == []:
        return False
    gates, generated = config()
    exact = _has_input(command.text)
    if _lines(command.text, exact) in [_lines(known, exact) for known in (*gates, *generated)]:
        return False
    # A gate of several commands is known by its whole text only.
    single = [found[0] for gate in gates if (found := stages(gate, command.powershell)) and len(found) == 1 and found[0].words and not found[0].more and not found[0].takes]
    return left is None or not all(any(_is_gate(subject, stage, gate) for gate in single) for stage in left)
