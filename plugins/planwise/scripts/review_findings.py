#!/usr/bin/env python3
"""Settle confirmed `/code-review` findings by a computed rule.

A caller that runs `/code-review` after a change writes one line per step of
each finding to a file, then asks this script what to do with each finding.
The rule replaces the question "which findings should be fixed?".

Usage:
    review_findings.py [--config <config.yaml>] [--round <n>] <findings file>

`--round` is the number of the `/code-review` run that produced the file, counted
from 1 for one backlog item. `--config` names a planwise config.yaml that may
carry `review_tier.max_reviews`, the most rounds one item gets.

Every line of the file takes one of three forms. `{n}` is the finding number.
A finding that needs several steps repeats its number on one line per step.

    {n}. {path} -- {edit}       one clear step: one file and one edit
    {n}. unclear -- {why}       no edit can be named yet
    {n}. refuted -- {reason}    the cited lines do not support the finding

`{path}` names one file. It holds a folder separator or ends in an extension,
so write a root file with no extension as `./{name}`. It may end in a line part
such as `:4`, `:4-9` or `:12:5`. It holds no space, comma or semicolon unless it
is in backticks, so two files on one line are refused. A glob or a folder is
refused, because it names many files. A misspelled verdict word and `n/a` are
refused too, and are never read as a step.

Blank lines and lines that start with `#` are skipped.

The rule, in this order:

    refuted   a finding with a `refuted` line
    design    a finding with any `unclear` line
    fix       every other finding, when the step lines of all of them together
              number at most ROUTE_B_MAX_STEPS in score_backlog.py
    file      every other finding, when those step lines number more

`max_reviews` is the config value, or 3. An absent `--config`, `review_tier`
block or key reads 3. A value that is not a whole number of 1 or more also reads
3 and prints a warning on stderr.

`review_again` reads `yes` when `--round` is given, the `fix` list is not empty
and the round is below `max_reviews`. It reads `no` in every other case.

Output, nine LF-only lines and then one JSON line with the same keys:

    cap: <n>
    findings: <n>
    clear_steps: <n>
    fix: <ids>|none
    file: <ids>|none
    design: <ids>|none
    refuted: <ids>|none
    max_reviews: <n>
    review_again: yes|no

Exit codes: 0 settled, also for a file with no finding; 2 a missing or
unreadable findings file or `--config` file, a line in none of the three forms,
a step whose path does not name one file, a number that is both `refuted` and
given another line, or a `--round` below 1.
"""

import argparse
import json
import re
import string
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__
import score_backlog  # the router's step cap is read at call time, never copied
from config_loader import _as_int_default, load_config

DEFAULT_MAX_REVIEWS = 3

LINE_RE = re.compile(r"^\s*(\d+)\.\s+(.+?)\s+--\s+(\S.*?)\s*$")
VERDICTS = ("unclear", "refuted")
# The line part a path may end in: `:4`, `:4-9`, `:4,9` or `:12:5`.
LINES = r"(?::\d+(?:[-,]\d+)*)*"
LINES_RE = re.compile(LINES + "$")
# One path in backticks. Only this form may hold a space or a comma.
QUOTED_RE = re.compile(r"`[^`]+`" + LINES)
# A folder separator, or an extension.
FILE_RE = re.compile(r"[/\\]|\.\w+$")
# A glob, or a path that ends in a separator, names many files.
MANY_RE = re.compile(r"[*?]|[/\\]$")
# What may wrap `n/a` and still leave it `n/a`.
WRAPPERS = string.punctuation.replace("/", "")


class FindingsError(Exception):
    """The findings file could not be read or holds a line in no known form."""


def names_one_file(subject: str) -> bool:
    """Tell whether `subject` is one file name.

    A second name on the line would count as one step against the cap, so only
    a path in backticks may hold a space, a comma or a semicolon.
    """
    path = LINES_RE.sub("", subject.replace("`", ""))
    if path.strip(WRAPPERS).lower() == "n/a" or not FILE_RE.search(path) or MANY_RE.search(path):
        return False
    return bool(QUOTED_RE.fullmatch(subject)) or not re.search(r"[\s,;]", path)


def parse(text: str) -> dict[int, list[str]]:
    """Return finding number -> the kind of each of its lines.

    A kind is `step`, `unclear` or `refuted`.
    """
    found: dict[int, list[str]] = {}
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = LINE_RE.match(line)
        if match is None:
            raise FindingsError(f"line {number} is in none of the three forms: {line.strip()}")
        finding, written = int(match.group(1)), match.group(2).strip()
        subject = written.replace("`", "").strip()
        first = subject.split()[0].lower() if subject.split() else ""
        # A path in backticks may start with a verdict word.
        quoted_path = QUOTED_RE.fullmatch(written) is not None and names_one_file(written)
        if first.rstrip(":,.") in VERDICTS and not quoted_path:
            if subject.lower() not in VERDICTS:
                raise FindingsError(
                    f"line {number} starts with `{first}` and is not `{{n}}. {first} -- {{why}}`"
                )
            kind = subject.lower()
        elif names_one_file(written):
            kind = "step"
        else:
            raise FindingsError(
                f"line {number} does not name one file: {line.strip()}. "
                "Write one path to one file, and put backticks around a path that holds "
                "a space, a comma or a semicolon."
            )
        found.setdefault(finding, []).append(kind)
    for finding, kinds in found.items():
        if "refuted" in kinds and set(kinds) != {"refuted"}:
            raise FindingsError(f"finding {finding} is marked refuted and also given another line")
    return found


def read_max_reviews(config_path: Path | None) -> int:
    """Return `review_tier.max_reviews` from the config, or the default."""
    if config_path is None:
        return DEFAULT_MAX_REVIEWS
    try:
        config = load_config(config_path=config_path)
    except Exception as exc:  # any parse or read failure is an unreadable config
        raise FindingsError(f"config could not be read: {config_path}: {exc}") from exc
    block = config.get("review_tier")
    value = block.get("max_reviews") if isinstance(block, dict) else None
    if value is None:
        return DEFAULT_MAX_REVIEWS
    # A fraction is refused here, because the int reading would cut it off.
    whole = not isinstance(value, float) or value.is_integer()
    number = _as_int_default(value, 0) if whole else 0
    if number < 1:
        print(
            "Warning: review_tier.max_reviews is not a whole number of 1 or more; "
            f"using {DEFAULT_MAX_REVIEWS}",
            file=sys.stderr,
        )
        return DEFAULT_MAX_REVIEWS
    return number


def settle(
    found: dict[int, list[str]],
    max_reviews: int = DEFAULT_MAX_REVIEWS,
    review_round: int | None = None,
) -> dict:
    """Apply the rule to the parsed findings.

    `review_round` is the number of the review that found them. Another review
    runs only when this one led to a fix and the number is below `max_reviews`.
    """
    cap = score_backlog.ROUTE_B_MAX_STEPS
    refuted = sorted(n for n, kinds in found.items() if "refuted" in kinds)
    design = sorted(n for n, kinds in found.items() if "unclear" in kinds)
    clear = sorted(n for n, kinds in found.items() if set(kinds) == {"step"})
    clear_steps = sum(len(found[n]) for n in clear)
    fits = clear_steps <= cap
    fix = clear if fits else []
    again = review_round is not None and review_round < max_reviews and bool(fix)
    return {
        "cap": cap,
        "findings": len(found),
        "clear_steps": clear_steps,
        "fix": fix,
        "file": [] if fits else clear,
        "design": design,
        "refuted": refuted,
        "max_reviews": max_reviews,
        "review_again": "yes" if again else "no",
    }


def render(result: dict) -> str:
    """Return the key lines and the JSON line, each ending in LF."""
    lines = []
    for key, value in result.items():
        if isinstance(value, list):
            value = ", ".join(str(n) for n in value) or "none"
        lines.append(f"{key}: {value}")
    lines.append(json.dumps(result))
    return "\n".join(lines) + "\n"


def review_round_number(text: str) -> int:
    """Read the value of `--round`, a whole number of 1 or more."""
    try:
        number = int(text)
    except ValueError:
        number = 0
    if number < 1:
        raise argparse.ArgumentTypeError(f"not a whole number of 1 or more: {text}")
    return number


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Settle confirmed /code-review findings as fix, file, design or refuted.",
    )
    parser.add_argument("findings", type=Path, help="the findings file")
    parser.add_argument("--config", type=Path, help="planwise config.yaml that may carry review_tier.max_reviews")
    parser.add_argument("--round", type=review_round_number, help="the number of this review of the item, from 1")
    args = parser.parse_args(argv)

    try:
        try:
            text = args.findings.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            raise FindingsError(f"could not read {args.findings}: {exc}") from exc
        result = settle(parse(text), read_max_reviews(args.config), args.round)
    except FindingsError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    sys.stdout.flush()
    sys.stdout.buffer.write(render(result).encode("utf-8"))
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
