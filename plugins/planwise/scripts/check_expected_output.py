#!/usr/bin/env python3
"""Compare a task's Output files, in measured tokens, with its declared output budget.

Rule enforced: references/agent-orchestration-delegated.md §1.4
"Inter-Dispatch Diagnostics Verification", the orchestrator output-size
check. After a dispatch, measure every output file and compare their sum with
the task's declared budget. A deviation above 20 % is a signal to review
before the next dispatch.

Input: a task file and its Output files (--output takes one or more).
    The declared budget is the "(output)" figure of the task file's
    "**Context subtotal:**" field, written "~N.NK (output)" or "~N.NK output".
    The figure is read with the pattern ~([0-9.]+)K (\\(output\\)|output\\b). The field may wrap onto
    more lines. It ends at a blank line or at the next field, heading, quote,
    table row or comment. A task file's Expected Output section lists headings
    only and holds no token figure.
    The figure covers every output the task writes, so it is compared with the
    sum of every --output file.
    Each Output is measured with measure_files.measure_file, the same estimate
    measure_files.py prints. --model picks the tokenizer family (default: the
    most restrictive measured ratio, as measure_files.py uses).
    A whole file shows what a task wrote only when the task created it. So when
    "git rev-parse HEAD:<file>" finds an Output in the repository that holds it,
    or git cannot answer for that repository, nothing is compared.

Output: one line per file with its tokens and its Read-gate level (OK, WARN or
OVER, as measure_files.py reads them without --config), then one verdict line.

Exit: 0 when the deviation is at most --tolerance percent (default 20); 1
above it, printing the summed tokens, the budget and the deviation; 2 when
nothing was compared: a usage error, an unreadable file, a task file with no
"(output)" figure, an Output that HEAD already holds, or a repository git
cannot read. The file lines still print in the last two cases. A Read-gate
level never changes the exit code.

What it cannot see: a budget declared anywhere but the Context subtotal field,
and an output file the caller leaves out. A file that an earlier task created
and that is not yet committed counts as new, with all of its content. Outside a
git repository every file counts as new. Token counts are byte-ratio
estimates, not tokenizer counts.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import re
import subprocess
from pathlib import Path

from measure_files import measure_file

_SUBTOTAL_RE = re.compile(r"^\s*\*\*Context subtotal:\*\*")
# A blank line, or the next field, heading, quote, table row or comment.
_FIELD_END_RE = re.compile(r"^\s*(?:$|\*\*|#|>|\||<!--)")
_OUTPUT_FIGURE_RE = re.compile(r"~([0-9.]+)K (?:\(output\)|output\b)")
_MODELS = ("haiku", "sonnet", "opus", "fable")


def declared_budget(text: str) -> int | None:
    """Declared output tokens from the Context subtotal field, or ``None``."""
    lines = text.splitlines()
    for start, line in enumerate(lines):
        if not _SUBTOTAL_RE.match(line):
            continue
        field = [line]
        for following in lines[start + 1 :]:
            if _FIELD_END_RE.match(following):
                break
            field.append(following)
        m = _OUTPUT_FIGURE_RE.search(" ".join(part.strip() for part in field))
        if m:
            try:
                return round(float(m.group(1)) * 1000)
            except ValueError:
                return None
    return None


def in_head(path: str) -> bool | None:
    """Whether HEAD already holds ``path``.

    False also covers a file that no git repository holds. None means a
    repository is there and git could not answer for it.
    """
    file = Path(path).resolve()
    try:
        code = subprocess.run(
            ["git", "-C", str(file.parent), "rev-parse", "--verify", "--quiet", f"HEAD:./{file.name}"],
            capture_output=True,
            check=False,
        ).returncode
    except OSError:
        code = None
    if code in (0, 1):
        return code == 0
    if any((folder / ".git").exists() for folder in file.parents):
        return None
    return False


def deviation(measured: int, budget: int) -> float:
    """Signed deviation of ``measured`` from ``budget`` in percent."""
    return (measured - budget) * 100.0 / budget


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compare the summed tokens of a task's Outputs with its declared output budget (§1.4)."
    )
    parser.add_argument("--task", required=True, help="the task file")
    parser.add_argument(
        "--output",
        required=True,
        nargs="+",
        action="extend",
        help="every Output file the task wrote; their tokens are summed",
    )
    parser.add_argument("--model", choices=_MODELS, help="tokenizer family for the estimate")
    parser.add_argument("--tolerance", type=float, default=20.0, help="allowed deviation in percent")
    args = parser.parse_args(argv)
    task = Path(args.task)
    try:
        text = task.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"check_expected_output: cannot read {task}: {exc}", file=sys.stderr)
        return 2
    budget = declared_budget(text)
    if not budget:
        print(f"check_expected_output: {task}: no '~N.NK (output)' figure in the Context subtotal field", file=sys.stderr)
        return 2
    results = []
    for output in args.output:
        try:
            results.append(measure_file(output, args.model))
        except OSError as exc:
            print(f"check_expected_output: cannot measure {output}: {exc}", file=sys.stderr)
            return 2
    for result in results:
        print(f"{result['path']}: {result['tokens']} tokens, Read gates {result['level']}")
    states = [(result["path"], in_head(result["path"])) for result in results]
    edited = [path for path, held in states if held]
    unknown = [path for path, held in states if held is None]
    reasons = []
    if edited:
        reasons.append(f"HEAD already holds {', '.join(edited)}, so a whole file does not show what the task wrote")
    if unknown:
        reasons.append(f"git could not say whether HEAD holds {', '.join(unknown)}")
    if reasons:
        print(f"check_expected_output: not compared: {'; '.join(reasons)}", file=sys.stderr)
        return 2
    measured = sum(result["tokens"] for result in results)
    dev = deviation(measured, budget)
    line = (
        f"{len(results)} Output file(s): {measured} tokens against a declared {budget} "
        f"({dev:+.1f} %, tolerance {args.tolerance:g} %)"
    )
    if abs(dev) > args.tolerance:
        print(f"{line}: review before the next dispatch")
        return 1
    print(f"{line}: within tolerance")
    return 0


if __name__ == "__main__":
    sys.exit(main())
