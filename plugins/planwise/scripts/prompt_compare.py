"""A filled spawn prompt against its skeleton, or against the prompt that `spawn_prompt.py` writes, for the commands `prompt` and `blind` of `dispatch_preflight.py`.

`check_prompt(args, template, handler, reference)` is the command `prompt`: it prints its report and returns the exit code 0, 1 or 2.

* **Without a fields copy of version 2, or without `--task`:** the open placeholders and the numbered constraints. The docstring of `dispatch_preflight.py` describes this check.
* **With `--task` and a copy:** `compare(prompt, task_file, skeleton)` returns `(clauses, added, findings)`. It writes the prompt of the task again and compares the lines.
  An Orchestration that lacks a numbered constraint of the template gets it from there, behind its own ones, so its prompt needs this constraint too.

The comparison takes the ids of `--with` from the line `Dispatched with:` of the prompt and the number of `--dispatch` from its line `Dispatch:`. The Recovery file stands in the
folder of the task, and the config above the task gives the project root. A path of the prompt that names the same place in another spelling counts as this place.

| Line of the report | Meaning |
|---|---|
| `clauses: <n>` | the clauses of the expected prompt. A clause is a heading, a list item, a line with a label or a paragraph, with the lines that continue it |
| `added lines=<n>` | the lines behind the last clause. They are allowed, and a blank line does not count |
| `MISSING <clause>` | no line of the clause stands in its place |
| `CHANGED <clause>: <what>` | one of its lines differs or is gone, or a line stands between it and the next clause |
| `PLACEHOLDER <slot>` | a slot is still open, also in the added lines |
| `EMPTY <slot>: <reason>` | the fields and the Recovery file give no value today, so the script would refuse to write this prompt |

Blank lines, blanks at the end of a line and the kind of line end do not count. A prompt whose `Task file:` names another file gets one finding and no comparison.

The path of a program: two shells of one machine can print two paths for one program, or one of them finds none. So the comparison looks up no program. In a line `Programs:` it takes
each path that ends in the name of the program. The path of a program that the command names with its folder has to be equal.

`script_lines(task_file, root, recovery, prompt_lines, findings=())` returns the lines that the script writes for a blind task in the slots `environment`, `approval`, `first_dispatch` and `long_runs`, its lines with
the write list, the base commit or the census, and its `Dispatch:` lines. Here the path of a program has to be the one that this shell finds. The set is empty when the script cannot open the task.
An approval repeats the words of the user, so a line of it that quotes one of the `findings` of an earlier task is left out.

What it cannot see: whether the added lines contradict a clause, and which side is out of date. A Recovery file or a source file that changed behind the print of the prompt changes the
expected text, such as a first Dispatch ID, which takes the first-spawn lines out of it.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections import Counter
from difflib import SequenceMatcher
from itertools import count
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

_FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)")
_SPACE_RE = re.compile(r"\s+")
# The skeleton the ``prompt`` check reads, and the shapes it reads there.
_ORCHESTRATION_TEMPLATE = Path(__file__).resolve().parent.parent / "templates" / "orchestration.md"
# The dispatch addenda: the blocks the run handler adds on top of a filled skeleton,
# and the environment block of the dispatch reference. Their placeholders count too.
_RUN_HANDLER = Path(__file__).resolve().parent.parent / "handlers" / "run.md"
_ENVIRONMENT_REFERENCE = (
    Path(__file__).resolve().parent.parent
    / "references"
    / "agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md"
)
_ADDENDA_OPENER_RE = re.compile(r"addenda go on top of the filled skeleton")
_ENVIRONMENT_HEADING = "## ENVIRONMENT DISCIPLINE"
# A one-line addendum written in a code span, such as ``Recovery file: {path}``.
_LABEL_SPAN_RE = re.compile(r"`([A-Z][A-Za-z ]*: \{[^`{}]+\})`")
# A shell variable in a pasted command, such as ``${name}``, is never a placeholder.
_SHELL_VARIABLE_RE = re.compile(r"\$\{[^{}]*\}")
_SKELETON_HEADING_RE = re.compile(r"^##\s+Spawn-Prompt Skeleton\b")
_TOP_HEADING_RE = re.compile(r"^#{1,2}\s")
# A code span that opens and closes on one line: the way to write a token literally.
_CODE_RUN_RE = re.compile(r"(?<!`)(`+)(?!`)[\s\S]*?(?<!`)\1(?!`)")
# A line that ends the paragraph before it, so no code span reaches past it.
_BLOCK_BREAK_RE = re.compile(r"^\s*(?:$|```|~~~|#|[-*+]\s|\d+\.\s)")
_TASK_FILE_RE = re.compile(r"^Task file:[ \t]*(\S[^\r\n]*?)[ \t]*$", re.MULTILINE)
_NUMBERED_ITEM_RE = re.compile(r"^(\d+)\.\s+(.*)")

_SLOT_RE = re.compile(r"\{prompt:[^{}]*\}")
# A line that opens a clause. Each other line continues the clause above it, unless a blank line stands between them.
_CLAUSE_RE = re.compile(r"(?:\d+\.|-|#{1,6})\s|\*\*|[A-Z][\w ]{0,40}:(?:\s|$)")
_LABEL_RE = re.compile(r"([A-Z][\w ]{0,40}:) +\S")
_CONSTRAINT_RE = re.compile(r"\d+\. |[A-Z][\w ]{0,40}:")
# The place of a program path in the expected prompt, with the name of the program between two marks.
_ANY_PATH_RE = re.compile("\x00([^\x00]*)\x00")


def skeleton_fence(text: str) -> list[str] | None:
    """Lines of the first fenced block under ``## Spawn-Prompt Skeleton``; ``None`` when there is none.

    No fence state is kept before the heading, because the template holds the whole
    Orchestration, this heading too, inside its own wrapping fence. A run at least as
    long as the opening one nests with an info string and closes without one.
    """
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if _SKELETON_HEADING_RE.match(line)), None)
    if start is None:
        return None
    run, depth, body = "", 0, []
    for line in lines[start + 1:]:
        m = _FENCE_OPEN_RE.match(line)
        if not depth:
            if m:
                run, depth = m.group(1), 1
            elif _TOP_HEADING_RE.match(line):
                return None
            continue
        if m and m.group(1)[0] == run[0] and len(m.group(1)) >= len(run):
            depth += 1 if m.group(2).strip() else -1
            if not depth:
                return body
        body.append(line)
    return None


def brace_tokens(text: str) -> list[str]:
    """Every balanced ``{...}`` of ``text``, nested ones too, whitespace collapsed, once each in order."""
    opened: list[int] = []
    spans: list[tuple[int, int]] = []
    for i, char in enumerate(text):
        if char == "{":
            opened.append(i)
        elif char == "}" and opened:
            spans.append((opened.pop(), i + 1))
    return list(dict.fromkeys(_SPACE_RE.sub(" ", text[a:b]) for a, b in sorted(spans)))


def drop_inline_code(lines: list[str]) -> str:
    """``lines`` joined, with each one-line code span replaced by a space.

    Backticks pair across a paragraph, as markdown pairs them, so a wrapped span
    cannot shift the pairing and hide the text after it. A wrapped span stays.
    """
    blocks: list[list[str]] = [[]]
    for line in lines:
        if _BLOCK_BREAK_RE.match(line):
            blocks.append([])
        blocks[-1].append(line)
    return "\n".join(
        _CODE_RUN_RE.sub(lambda m: m.group(0) if "\n" in m.group(0) else " ", "\n".join(block))
        for block in blocks
        if block
    )


def split_pinned(lines: list[str]) -> tuple[str, list[str]]:
    """The ``Pinned blocks:`` line, and the lines outside the block text that line opens.

    The block text runs to the line before ``Scratch prefix:``. A block can quote that line,
    so the one whose next text is the HARD CONSTRAINTS heading wins, the last such first.
    With no ``Scratch prefix:`` line after it, nothing is cut.
    """
    start = next((i for i, line in enumerate(lines) if line.startswith("Pinned blocks:")), None)
    if start is None:
        return "", lines
    ends = [i for i in range(start + 1, len(lines)) if lines[i].startswith("Scratch prefix:")]
    heads = [
        i for i in ends
        if next((line for line in lines[i + 1:] if line.strip()), "").startswith("## HARD CONSTRAINTS")
    ]
    if not ends:
        return "", lines
    end = heads[-1] if heads else ends[0]
    return lines[start], lines[:start] + lines[end:]


def canonical_items(fence: list[str]) -> list[tuple[str, str]]:
    """``(number, text)`` per numbered HARD CONSTRAINT, cut at its first ``{`` or ``. ``."""
    items: list[list[str]] = []
    current: list[str] | None = None
    inside = False
    for line in fence:
        if line.startswith("## "):
            inside, current = line.startswith("## HARD CONSTRAINTS"), None
            continue
        if not inside:
            continue
        m = _NUMBERED_ITEM_RE.match(line)
        if m:
            current = [m.group(1), m.group(2)]
            items.append(current)
        elif current and line[:1].isspace() and line.strip():
            current.append(line)
        else:
            current = None
    cut = []
    for number, *parts in items:
        text = _SPACE_RE.sub(" ", " ".join(parts)).split("{", 1)[0].split(". ", 1)[0].strip()
        if text:
            cut.append((number, text))
    return cut


def fenced_blocks(lines: list[str]) -> tuple[list[str], list[list[str]]]:
    """The lines outside every code fence, and the lines inside each fence."""
    outside: list[str] = []
    blocks: list[list[str]] = []
    run = ""
    for line in lines:
        m = _FENCE_OPEN_RE.match(line)
        if not run:
            if m:
                run = m.group(1)
                blocks.append([])
            else:
                outside.append(line)
        elif m and m.group(1)[0] == run[0] and len(m.group(1)) >= len(run) and not m.group(2).strip():
            run = ""
        else:
            blocks[-1].append(line)
    return outside, blocks


def addendum_tokens(handler: str, reference: str) -> list[str]:
    """The placeholders a dispatch adds beside its skeleton, once each.

    From the run handler: the fences and the labelled code spans that follow its
    addenda opener, up to the next bold paragraph. From the reference: each fence
    that opens with the environment heading.
    """
    lines = handler.splitlines()
    start = next((i for i, line in enumerate(lines) if _ADDENDA_OPENER_RE.search(line)), None)
    region: list[str] = []
    inside = False
    for line in lines[start + 1:] if start is not None else []:
        if _FENCE_OPEN_RE.match(line):
            inside = not inside
        elif not inside and line.startswith("**"):
            break
        region.append(line)
    outside, blocks = fenced_blocks(region)
    blocks += [
        block for block in fenced_blocks(reference.splitlines())[1]
        if _ENVIRONMENT_HEADING in block[:1]
    ]
    texts = [drop_inline_code(block) for block in blocks]
    texts += _LABEL_SPAN_RE.findall("\n".join(outside))
    return list(dict.fromkeys(token for text in texts for token in brace_tokens(text)))


def prompt_skeleton(prompt: str, explicit: Path | None) -> tuple[Path, list[str] | None]:
    """The file the skeleton is read from and its fence lines, as ``prompt`` resolves them."""
    if explicit is not None:
        return explicit, skeleton_fence(explicit.read_text(encoding="utf-8-sig"))
    m = _TASK_FILE_RE.search(prompt)
    task = m.group(1).strip("`") if m else ""
    if task and "{" not in task:  # an unfilled path names no folder
        if not Path(task).is_file():
            raise ValueError(f"the Task file: path names no file, so its skeleton cannot be found: {task}")
        found = sorted(Path(task).parent.glob("*-Orchestration.md"))
        if len(found) > 1:
            names = ", ".join(path.name for path in found)
            raise ValueError(f"more than one Orchestration beside the task file, pass --skeleton: {names}")
        if found and (fence := skeleton_fence(found[0].read_text(encoding="utf-8-sig"))) is not None:
            return found[0], fence
    return _ORCHESTRATION_TEMPLATE, skeleton_fence(_ORCHESTRATION_TEMPLATE.read_text(encoding="utf-8-sig"))

# ---------------------------------------------------------------- the prompt of the script

def _header(lines: list[str], label: str) -> str | None:
    """The value of the first header line with this label. The header ends at the pinned blocks or at the first heading."""
    for line in lines:
        if line.startswith(("Pinned blocks:", "## ")):
            return None
        if line.startswith(label):
            return line[len(label):].strip()
    return None


def _is_same(first, second) -> bool:
    try:
        return os.path.samefile(first, second)
    except (OSError, ValueError):
        return False


def _spelled(shown: str | None, path: Path) -> Path:
    """The path as the prompt spells it when both name one place, else the path."""
    return Path(shown) if shown and os.path.isabs(shown) and _is_same(shown, path) else path


def _root_of(task: Path) -> Path:
    """The project root of a task file: the folder of the config above it, else the nearest git root."""
    from config_loader import find_config_upward
    config = find_config_upward(task.parent)
    found = config.resolve().parent.parent if config else next((folder for folder in task.parents if (folder / ".git").exists()), None)
    if found is None:
        raise ValueError(f"{task}: no config.yaml and no git root stands above this task file, so nothing names the project root")
    return next((folder for folder in task.parents if _is_same(folder, found)), found)


def _any_path(name, _folder, _shell):
    """The mark that stands in place of the path that a shell would find."""
    return f"\x00{name}\x00"


def _call_of(task, root, recovery, with_ids="none", dispatch=None, ask=None):
    """(the call, the skeleton) that `spawn_prompt.py` makes from its options."""
    from spawn_prompt import _call
    return _call(SimpleNamespace(task=task, project_root=root, recovery=recovery, with_ids=with_ids, dispatch=dispatch, dry_run=False, lists=False, ask=ask))


def _options(lines, job):
    """(the ids of `--with`, the number of `--dispatch` or None, the findings) of a prompt."""
    from spawn_prompt import WrongOption, _dispatch, _with_ids
    from spawn_slots import EmptySlot
    ids, number, findings = [], None, []
    shown, k = _header(lines, "Dispatched with:"), _header(lines, "Dispatch:")
    parts = [] if shown is None or shown.lower() == "none" else shown.split(",")
    for part in parts:
        try:
            ids += _with_ids(part, job)
        except (WrongOption, EmptySlot) as exc:
            findings.append(f"CHANGED Dispatched with: {str(exc).removeprefix('--with: ')}")
    if k is not None:
        try:
            number = _dispatch(int(k) if re.fullmatch(r"-?[0-9]{1,9}", k) else 0, job)
        except WrongOption as exc:
            findings.append(f"CHANGED Dispatch: {str(exc).removeprefix('--dispatch: ').rpartition(', got ')[0]}, and the prompt says `{_short(k)}`")
    return ", ".join(dict.fromkeys(ids)) or "none", number, list(dict.fromkeys(findings))


def compare(prompt: str, task_file: Path, skeleton: list[str] | None = None, addenda: list[str] = (), template: list[str] | None = None) -> tuple[int, int, list[str]]:
    """(the number of clauses, the number of added lines, the findings) of a prompt against the fields of its task.

    `NoCopy` of `spawn_lists.py` says that the session has no copy of version 2. `OSError` and `ValueError` name an unreadable file.
    """
    from dispatch_preflight import _orchestration
    from spawn_lists import open_task
    from spawn_prompt import WrongOption, prompt_text
    lines = prompt.lstrip("\ufeff").splitlines()
    task = Path(os.path.abspath(task_file))
    if not task.is_file():
        raise ValueError(f"{task}: this task file does not exist")
    shown = _header(lines, "Task file:")
    root = _spelled(_header(lines, "Project root:"), _root_of(task))
    job = open_task(_spelled(shown, task), root)  # raises NoCopy before anything reads the Recovery file
    if shown and not _is_same(shown, task) and Path(shown).is_file():
        return 0, 0, [f"CHANGED Task file: the prompt is for `{Path(shown).name}`, not for `{task.name}`, so nothing else was compared"]
    session = job.task_id.rpartition("-")[0]
    if _orchestration(job.folder, session) is None:
        raise ValueError(f"{job.folder / f'{session}-Orchestration.md'}: no Orchestration of this session stands here")
    recovery = _recovery_of(job, session)
    ids, number, findings = _options(lines, job)
    places = (job.file, root, _spelled(_header(lines, "Recovery file:"), recovery))
    try:
        call, own = _call_of(*places, ids, number, _any_path)
    except WrongOption as exc:  # a blind task runs alone
        findings.append(f"CHANGED Dispatched with: {str(exc).removeprefix('--with: ')}")
        call, own = _call_of(*places, "none", number, _any_path)
    wanted = _with_constraints(skeleton or own, template or [])
    text, empty = prompt_text(call, wanted)
    findings += [f"EMPTY {name}: {reason}" for name, reason in empty]
    clauses, added, changed = compare_lines(text.splitlines(), lines)
    tokens = dict.fromkeys([*brace_tokens(drop_inline_code(wanted)), *addenda])
    told = tuple({finding.partition(":")[0] + ":" for finding in findings if finding.startswith("CHANGED ")})
    findings += [finding for finding in changed if not (told and finding.startswith(told))]
    # The added lines are free text, so only a placeholder of the skeleton or of the dispatch addenda counts there.
    findings += [line for token in _open_placeholders(added, tokens) if (line := f"PLACEHOLDER {token}") not in findings]
    return clauses, len(added), findings


def _with_constraints(skeleton: list[str], template: list[str]) -> list[str]:
    """The skeleton with each numbered constraint of the template that it lacks, behind its last constraint."""
    flat = _SPACE_RE.sub(" ", "\n".join(skeleton))
    lost = {number for number, text in canonical_items(template) if text not in flat}
    if not lost:
        return skeleton
    heading, added, inside, is_lost = "", [], False, False
    for line in template:
        if line.startswith("## "):
            inside = line.startswith("## HARD CONSTRAINTS")
            heading = line if inside else heading
        number = _NUMBERED_ITEM_RE.match(line)
        is_lost = inside and (number[1] in lost if number else is_lost and line[:1].isspace() and bool(line.strip()))
        added += [line] if is_lost else []
    start = next((k for k, line in enumerate(skeleton) if line.startswith("## HARD CONSTRAINTS")), None)
    if start is None:
        # The script prints nothing from the resume clause on.
        at = next((k for k, line in enumerate(skeleton) if line.startswith(("## SCOPE BOUNDARY", "Resume clause"))), len(skeleton))
        return [*skeleton[:at], heading, *added, "", *skeleton[at:]]
    end = next((k for k in range(start + 1, len(skeleton)) if skeleton[k].startswith("## ")), len(skeleton))
    end = max((k + 1 for k in range(start, end) if _NUMBERED_ITEM_RE.match(skeleton[k]) or (k > start and skeleton[k][:1].isspace() and skeleton[k].strip())), default=start + 1)
    return [*skeleton[:end], *added, *skeleton[end:]]


def _recovery_of(job, session: str) -> Path:
    """The Recovery file of the session in the folder of its task."""
    own = job.folder / f"{session}-Recovery.md"
    found = [own] if own.is_file() else sorted(job.folder.glob("*-Recovery.md"))
    if len(found) != 1:
        raise ValueError(f"{own}: {'more than one' if found else 'no'} Recovery file of this session stands here")
    return found[0]


def script_lines(task_file: Path, root: Path, recovery: Path | None, prompt_lines: list[str], findings=()) -> set[str]:
    """The lines of the script for a blind task that no other source of the blind check holds. The module docstring names them."""
    from blind_values import quotes
    from spawn_prompt import WrongOption, _dispatch, prompt_text
    from typed_targets import _BROKEN
    if recovery is None:
        return set()
    task, found = Path(os.path.abspath(task_file)), set()
    home = next((folder for folder in task.parents if _is_same(folder, root)), root)
    try:
        call, skeleton = _call_of(_spelled(_header(prompt_lines, "Task file:"), task), _spelled(_header(prompt_lines, "Project root:"), home), recovery)
    except (OSError, ValueError, *_BROKEN):
        return found
    if call.job.typed.get("runs_in"):
        return found  # no runner gets this text
    for line in ["{prompt:environment}", "{prompt:approval}", "{prompt:first_dispatch}", "{prompt:long_runs}", *(line for line in skeleton if re.search(r"\{prompt:(?:write_list|base|census)\}", line))]:
        try:  # a slot without a value takes its line out of the text
            shown = {text.strip() for text in prompt_text(call, [line])[0].splitlines() if text.strip()}
            found |= {text for text in shown if not quotes(text, findings)} if line == "{prompt:approval}" else shown
        except (OSError, ValueError, *_BROKEN):
            continue  # the script writes no such line today, so a line of the prompt stays a finding
    for number in count(1):
        try:
            found.add(f"Dispatch:         {_dispatch(number, call.job)}")
        except (WrongOption, *_BROKEN):
            return found


# ---------------------------------------------------------------- the clauses

def _clauses(lines: list[str]) -> list[tuple[int, str]]:
    """(the number of the clause, the line) of each line that is not blank."""
    found, number, is_open = [], -1, False
    for line in lines:
        if not line.strip():
            is_open = False
            continue
        if not is_open or _CLAUSE_RE.match(line):
            number += 1
        is_open = True
        found.append((number, line.rstrip()))
    return found


def _short(text: str, start: int = 0) -> str:
    """At most 120 characters of a line from a place on, with the program marks as words."""
    text = _ANY_PATH_RE.sub(lambda match: f"<path>/{match[1]}", text)
    start = 0 if len(text) <= 120 else max(0, start - 30)
    return f"{'...' if start else ''}{text[start:start + 120]}{'...' if len(text) > start + 120 else ''}"


def _is_like(expected: str, line: str) -> bool:
    """A line that replaces another one: both open with one number or label, or they share half of their words."""
    label = _CONSTRAINT_RE.match(expected)
    if label:
        return line.startswith(label[0])
    first, second = set(expected.split()), set(line.split())
    return 2 * len(first & second) >= max(len(first), len(second))


def _with_marks(expected: list[str], lines: list[str]) -> list[str]:
    """The lines of the prompt. One that equals an expected line except for the path of a program becomes that line."""
    forms = [(re.compile("".join(re.escape(part) if k % 2 == 0 else rf"[^`\r\n]*[\\/](?i:{re.escape(part)}(?:\.\w+)?)" for k, part in enumerate(_ANY_PATH_RE.split(line)))), line)
             for line in dict.fromkeys(expected) if "\x00" in line]
    return [next((line for form, line in forms if form.fullmatch(shown)), shown) for shown in lines] if forms else lines


def _differences(expected: list[tuple[int, str]], lines: list[tuple[int, str]]) -> tuple[list[str], list[int]]:
    """(the findings, the indexes of the lines without an equal one) of a part of the prompt against the whole expected one."""
    wanted, given = [line for _clause, line in expected], [line for _number, line in lines]
    names, told, alone = {}, {}, []
    for clause, line in expected:
        label = _LABEL_RE.match(line)
        names.setdefault(clause, label[1] if label else _short(line)[:80])
    size = Counter(clause for clause, _line in expected)
    lost: dict[int, list[str]] = {}
    for kind, i1, i2, j1, j2 in SequenceMatcher(None, wanted, given, autojunk=False).get_opcodes():
        if kind == "equal":
            continue
        rest, used = list(range(j1, j2)), set()
        alone += rest
        for i in range(i1, i2):
            clause = expected[i][0]
            like = next((j for j in rest if _is_like(wanted[i], given[j])), None)
            if like is None:
                lost.setdefault(clause, []).append(wanted[i])
                continue
            rest = [j for j in rest if j > like]
            used.add(like)
            alike = len(os.path.commonprefix([wanted[i], given[like]]))
            told.setdefault(clause, f"line {lines[like][0]} says `{_short(given[like], alike)}` and not `{_short(wanted[i], alike)}`")
        if expected and (foreign := next((j for j in range(j1, j2) if j not in used), None)) is not None:
            told.setdefault(expected[max(i1 - 1, 0)][0], f"line {lines[foreign][0]}, `{_short(given[foreign])}`, stands {'behind' if i1 else 'in front of'} it and belongs to no clause")
    findings = []
    for clause, name in names.items():
        gone = lost.get(clause, [])
        if len(gone) == size[clause]:
            findings.append(f"MISSING {name}")
            if clause in told:
                findings.append(f"CHANGED {name}: {told[clause]}")
        elif clause in told or gone:
            findings.append(f"CHANGED {name}: {told.get(clause) or f'its line `{_short(gone[0])}` is gone'}")
    return findings, alone


def compare_lines(expected: list[str], prompt: list[str]) -> tuple[int, list[str], list[str]]:
    """(the number of clauses, the added lines, the findings) of the lines of a prompt against the expected ones."""
    clauses = _clauses(expected)
    given = [(number, line.rstrip()) for number, line in enumerate(prompt, 1) if line.strip()]
    given = list(zip([number for number, _line in given], _with_marks([line for _clause, line in clauses], [line for _number, line in given]), strict=True))
    total = clauses[-1][0] + 1 if clauses else 0
    last = [line for clause, line in clauses if clause == total - 1]
    shown = [line for _number, line in given]
    # The compared part ends with the last clause. When that clause stands more than once, the end with the fewest findings counts.
    ends = [k for k in range(len(last), len(shown) + 1) if last and shown[k - len(last):k] == last] or [len(shown)]
    findings, alone, end = min(((*_differences(clauses, given[:end]), end) for end in ends), key=lambda result: len(result[0]))
    open_slots = [slot for k in alone for slot in _SLOT_RE.findall(shown[k])]
    return total, shown[end:], [*findings, *(f"PLACEHOLDER {slot}" for slot in dict.fromkeys(open_slots))]


# ---------------------------------------------------------------- the command

def _open_placeholders(lines: list[str], tokens) -> list[str]:
    """Each placeholder that still stands in the lines, outside a code span."""
    scanned = _SPACE_RE.sub(" ", _SHELL_VARIABLE_RE.sub(" ", drop_inline_code(lines)))
    return [token for token in tokens if token in scanned]



def _check_task(prompt: str, args: argparse.Namespace, orchestration: Path, handler: Path, reference: Path) -> int | None:
    """The report of the comparison with the fields, or None for a session without a copy of version 2."""
    from spawn_lists import NoCopy
    from typed_targets import _BROKEN
    skeleton = None
    if args.skeleton is not None and (skeleton := skeleton_fence(args.skeleton.read_text(encoding="utf-8-sig"))) is None:
        raise ValueError(f"no Spawn-Prompt Skeleton fence in {args.skeleton.as_posix()}")
    addenda = addendum_tokens(handler.read_text(encoding="utf-8-sig"), reference.read_text(encoding="utf-8-sig"))
    try:
        clauses, added, findings = compare(prompt, args.task, skeleton, addenda, skeleton_fence(orchestration.read_text(encoding="utf-8-sig")))
    except NoCopy:
        return None
    except _BROKEN as exc:
        raise ValueError(f"{args.task}: a field of this task has a value of a wrong type: {type(exc).__name__}: {exc}. Build the plan again") from exc
    print(f"task: {args.task.as_posix()}")
    print(f"clauses: {clauses}")
    print(f"added lines={added}")
    for finding in findings:
        print(finding)
    return 1 if findings else 0


def check_prompt(args: argparse.Namespace, orchestration: Path, handler: Path, reference: Path) -> int:
    """The command `prompt`. The three files are the template of the Orchestration, the run handler and the dispatch reference."""
    try:
        if args.prompt == "-":
            prompt = sys.stdin.buffer.read().decode("utf-8-sig")
        else:
            prompt = Path(args.prompt).read_text(encoding="utf-8-sig")
        if args.task is not None and (code := _check_task(prompt, args, orchestration, handler, reference)) is not None:
            return code
        source, fence = prompt_skeleton(prompt, args.skeleton)
        template = skeleton_fence(orchestration.read_text(encoding="utf-8-sig"))
        added = addendum_tokens(handler.read_text(encoding="utf-8-sig"),
                                reference.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        print(f"error: {exc}")
        return 2
    if fence is None:
        print(f"error: no Spawn-Prompt Skeleton fence in {source.as_posix()}")
        return 2
    items = canonical_items(template or [])
    if not items:
        print(f"error: no numbered HARD CONSTRAINTS in {orchestration.as_posix()}")
        return 2
    if not added:
        print(f"error: no dispatch addenda in {handler.as_posix()}")
        return 2
    tokens = brace_tokens(drop_inline_code(fence))
    pinned_line, rest = split_pinned(prompt.splitlines())
    scanned = _SPACE_RE.sub(" ", _SHELL_VARIABLE_RE.sub(" ", drop_inline_code(rest)))
    opening = _SPACE_RE.sub(" ", _SHELL_VARIABLE_RE.sub(" ", drop_inline_code([pinned_line])))
    pinned_tokens = set(brace_tokens(drop_inline_code([split_pinned(fence)[0]])))
    survivors = [t for t in tokens if t in scanned or (t in pinned_tokens and t in opening)]
    # The template's numbered items may stand over an older skeleton's.
    slots = [t for t in brace_tokens(drop_inline_code(template or [])) if t.startswith("{prompt:")]
    survivors += [t for t in [*added, *slots] if t not in tokens and t in scanned]
    flat = _SPACE_RE.sub(" ", "\n".join(rest))
    missing = [(number, text) for number, text in items if text not in flat]
    print(f"skeleton: {source.as_posix()}")
    print(f"skeleton placeholders: {len(tokens)}")
    print(f"addendum placeholders: {len(added)}")
    print(f"canonical constraints: {len(items)}")
    for token in survivors:
        print(f"PLACEHOLDER {token}")
    for number, text in missing:
        print(f"MISSING {number}. {text}")
    return 1 if survivors or missing else 0
