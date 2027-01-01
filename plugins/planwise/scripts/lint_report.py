#!/usr/bin/env python3
"""The report of the gate linter: its coverage line, its exit codes, and its parts when it goes to files.

`lint_verification_gates.py` finds the findings and offers the names of this script again. The functions:

* `gate_counts(context)` returns `(total, checked)`, and `placeholder_gates(context)` the list of the gates with an
  authoring slot.
* `none_ran(context)` returns whether a run with execution on decided nothing: gates stand in the plan and none ran, or
  the plan holds no gate at all. `coverage_line(context)` returns the first line of the report.
* `head_lines(context, findings)` returns the lines above the findings: coverage, dispatch subjects, findings by check,
  and the checks that `left_out_checks.py` leaves out.
* `finding_text(finding)` and `placeholder_text(command)` return the two lines of one entry, with no line end behind it.
* `is_report(path)` returns whether this script wrote the file, by the mark in its first lines.
* `clear_report(out)` removes the older index `out` and its parts. It returns an empty text, or why `out` cannot be the
  index, and then it removes nothing.
* `write_report(out, findings, context)` writes the index and its parts, and returns the list of the parts.
* `report(findings, context, out)` prints or writes the whole report and returns the exit code.

The first line of stdout is always a `Coverage:` line. It starts with `Coverage: NOT CHECKED` when execution was on and
the executor ran no gate. A plan whose gates all hold an authoring slot is the exception: the line counts them at its end,
and an entry `[NOT RUN]` behind the findings names each one. The second line counts what Checks 42-47 read, and ends with
`-- nothing examined` when they read no task or orchestration file. The third is `Findings by check:` or `No findings.`
A fourth, `Left out: <n> checks for <m> sessions with typed fields.`, stands only when the plan has such a session.

A caller tells these outcomes apart by the exit code, without a look at the text:

* 0: no finding at all.
* 1: findings, and none at ERROR. WARNING and UNCERTAIN advise only.
* 2: a finding at ERROR, so the caller should halt. A plan root or a report file that cannot be used gives 2 too, with
  an `Error:` line on stderr and nothing on stdout.
* 3: the linter crashed, or it could not write the report. The report is incomplete, and the reason is on stderr.
* 4: `none_ran` holds, and no finding is at ERROR. The scan decided nothing about the gates.

With `--out FILE` stdout holds the head lines only. `FILE` is the index: the head lines, one row per check, and one row
per part. The parts stand beside it as `{name}-Part-1.md` and so on, each below the warning limits of `read_limits.py`.
The older files of the same index go before the plan is read, so no gate and no check counts the last report.

What this script cannot see: an entry that alone passes the limit is not cut, so its part passes the limit, and the index
says so. The index itself has no limit, and grows by one row for each part. A file whose mark a person removed is no
report any more: the linter reads it as a file of the plan, and refuses to write over it.
"""

import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import quote

from left_out_checks import left_out_line
from lint_gate_checks_dispatch import subject_line
from read_limits import (
    READ_BYTE_WARN,
    READ_LINE_CAP,
    READ_TOKEN_WARN,
    estimate_tokens,
    numeric_table_bytes,
)

SEVERITY_ERROR = "ERROR"
SEVERITY_WARNING = "WARNING"
SEVERITY_UNCERTAIN = "UNCERTAIN"

EXIT_NO_FINDINGS = 0
EXIT_ADVISORY_ONLY = 1
EXIT_ERROR_PRESENT = 2
EXIT_INTERNAL_ERROR = 3
EXIT_NOT_CHECKED = 4


def _use_utf8_stdio() -> None:
    """Make stdout and stderr encode any character a plan file can hold.

    Findings echo command text lifted verbatim from plan files. A Windows
    console encodes with cp1252, and one character outside it raised
    UnicodeEncodeError part-way through the report. Streams without a
    ``reconfigure`` method (a test double, for instance) are left alone.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8")


_SEVERITY_ORDER = {SEVERITY_ERROR: 0, SEVERITY_WARNING: 1, SEVERITY_UNCERTAIN: 2}

# The third line of each file of a report. The name of its index follows as a JSON text.
_MARK = "<!-- gate-lint-report, index: "
_MARK_RE = re.compile(re.escape(_MARK) + r'("[^\r\n]*") -->')
_HEAD_BYTES = 4096


def gate_counts(context) -> tuple:
    """Return ``(total, checked)`` for the gates of a lint run.

    ``total`` counts gates that are not placeholders. ``checked`` counts the
    ones the executor ran. The coverage line and the exit code both read this
    one count, so the line and the code cannot disagree.
    """
    gates = [c for c in context.commands if c.is_gate and not c.is_placeholder]
    checked = sum(1 for c in gates if c.result and c.result["executed"])
    return len(gates), checked


def none_ran(context) -> bool:
    """Say whether execution was on and decided nothing: the executor ran none of
    the gates, or the plan holds no gate at all. A plan that holds placeholder
    gates only is neither, because the coverage line names those."""
    if not context.execute:
        return False
    total, checked = gate_counts(context)
    return not checked if total else not placeholder_gates(context)


def placeholder_gates(context) -> list:
    """The gates that are never run because their command holds an authoring slot."""
    return [c for c in context.commands if c.is_gate and c.is_placeholder]


def coverage_line(context) -> str:
    """Say how many gates the executor actually ran, in one line.

    A report made only of refusals carries no findings about the gates, yet it
    reads as a quiet scan. This line states the denominator so the two cannot
    be confused: ``checked`` counts gates that ran, ``refused`` counts gates
    the allowlist turned away. The line starts with ``NOT CHECKED`` exactly when
    ``none_ran`` holds.

    A gate whose command holds an authoring slot is never run and is in no
    count above, so the line ends with the number of those gates. Such a gate
    never makes the line start with ``NOT CHECKED``.
    """
    total, checked = gate_counts(context)
    skipped = len(placeholder_gates(context))
    tail = f"; {skipped} placeholder gates not run." if skipped else "."
    if not context.execute:
        return f"Coverage: execution disabled; {total} gates not run{tail}"
    refused = total - checked
    if none_ran(context):
        if not total:
            return "Coverage: NOT CHECKED -- the plan holds no gate"
        return (
            f"Coverage: NOT CHECKED -- 0 of {total} gates ran; {refused} refused. "
            f"Derive the verification gates by hand{tail}"
        )
    return f"Coverage: checked {checked} of {total} gates; {refused} refused{tail}"


def _check_key(check) -> tuple:
    """Sort numbered checks first, then checks with a text name, then refusals."""
    if check is None:
        return (2, 0, "")
    return (1, 0, check) if isinstance(check, str) else (0, check, "")


def _severity_key(severity: str) -> tuple:
    return (_SEVERITY_ORDER.get(severity, len(_SEVERITY_ORDER)), severity)


def _label(check) -> str:
    return "Refusal" if check is None else f"Check {check}"


def _counts(findings) -> list:
    """Return ``((check, severity), count)`` for each pair, by check with refusals last, then by severity."""
    counts: dict = {}
    for finding in findings:
        key = (finding["check"], finding["severity"])
        counts[key] = counts.get(key, 0) + 1
    return sorted(counts.items(), key=lambda item: (_check_key(item[0][0]), _severity_key(item[0][1])))


def _findings_by_check(findings) -> str:
    """The ``Findings by check:`` line: one ``Check N SEVERITY count`` entry for
    each (check, severity) pair, ordered by check number with refusals last."""
    entries = [f"{_label(check)} {severity} {count}" for (check, severity), count in _counts(findings)]
    return "Findings by check: " + ", ".join(entries)


def head_lines(context, findings) -> list:
    """The lines that stand above the findings, on stdout and in the index."""
    lines = [
        coverage_line(context),
        subject_line(context),
        _findings_by_check(findings) if findings else "No findings.",
        left_out_line(context),
    ]
    return [line for line in lines if line]


def finding_text(finding) -> str:
    """The entry of one finding: where it stands and why, then its command."""
    head = f"[{finding['severity']}] {_label(finding['check'])}: {finding['file']}:{finding['line']}"
    return f"{head} -- {finding['message']}\n    {finding['command']}"


def placeholder_text(command) -> str:
    """The entry of a gate that the coverage line counts as a placeholder, so a
    reader can check it by hand. It is no finding and moves no exit code."""
    return f"[NOT RUN] Placeholder gate: {command.file}:{command.line}\n    {command.command}"


def _print_findings(findings) -> None:
    for finding in findings:
        print(finding_text(finding))


def _print_placeholder_gates(context) -> None:
    for command in placeholder_gates(context):
        print(placeholder_text(command))


# --- The report in files ---


def _index_of(path):
    """The name of the index that the mark of a report file holds, or None for each other file."""
    try:
        with open(path, "rb") as handle:
            lines = handle.read(_HEAD_BYTES).decode("utf-8", "replace").split("\n")
    except OSError:
        return None
    found = _MARK_RE.fullmatch(lines[2].rstrip("\r")) if len(lines) > 2 else None
    try:
        return json.loads(found[1]) if found else None
    except ValueError:
        return None


def is_report(path) -> bool:
    """Say whether ``path`` is an index or a part that this script wrote."""
    return _index_of(path) is not None


def _stem(index: Path) -> str:
    """The name that the parts start with: the name of the index without ``.md``. Another ending stays in it."""
    return index.stem if index.suffix.lower() == ".md" else index.name


def _older_files(index: Path) -> list:
    """The index and each numbered part beside it that stand on the disk."""
    flags = re.IGNORECASE if os.path.normcase("A") == "a" else 0
    part = re.compile(re.escape(_stem(index)) + r"-Part-[0-9]+\.md", flags)
    parts = sorted(path for path in index.parent.iterdir() if part.fullmatch(path.name))
    return ([index] if os.path.lexists(index) else []) + parts


def clear_report(out) -> str:
    """Remove the older files of the index ``out``, or say why ``out`` cannot be one."""
    text, index = str(out), Path(out)
    if not index.name or index.is_dir() or text.endswith(tuple(filter(None, (os.sep, os.altsep)))):
        return f"--out needs the name of a file, and {text!r} is a folder. Add a file name to it."
    try:
        folder = next(path for path in index.absolute().parents if os.path.lexists(path))
        if not folder.is_dir():
            return f"--out cannot write below {folder}, because it is a file. Name another folder."
        older = _older_files(index) if index.parent.is_dir() else []
        for path in older:
            if path == index and path.is_file() and not path.stat().st_size:
                continue
            owner = _index_of(path)
            if owner is None or os.path.normcase(owner) != os.path.normcase(index.name):
                return f"--out would write over {path}, which is no report of {index.name}. Name another file."
        for path in older:
            path.unlink()
    except OSError as error:
        return f"--out cannot use {text}: {error}. Name another file, or free this one."
    return ""


def _fits(text: str) -> bool:
    """Say whether a file of this text stays below each limit at which a read tool or `measure_files.py` warns."""
    data = _encoded(text)
    table = numeric_table_bytes(data)
    tokens = estimate_tokens(table, content="table-md") + estimate_tokens(len(data) - table)
    return tokens < READ_TOKEN_WARN and len(data) < READ_BYTE_WARN and data.count(b"\n") + 1 < READ_LINE_CAP


def _encoded(text: str) -> bytes:
    """UTF-8 bytes. A lone surrogate, which a broken file name can hold, becomes its escape."""
    return text.encode("utf-8", "backslashreplace")


def _page(title: str, index: Path, body: str) -> str:
    name = json.dumps(index.name, ensure_ascii=False)
    return f"# {title}\n\n{_MARK}{name} -->\n\n{body}\n"


def _part_text(number: int, index: Path, texts: list) -> str:
    """The text of one part: its entries as stdout prints them, in a fence that no entry can close."""
    body = "\n".join(texts)
    fence = "`" * max(3, 1 + max(map(len, re.findall("`+", body)), default=0))
    return _page(f"Gate Lint Report, Part {number}", index, f"{fence}text\n{body}\n{fence}")


def _split(entries: list, index: Path) -> list:
    """Cut ``(label, text)`` entries into runs whose parts each stay below the limits. An entry is never cut."""
    parts: list = []
    for entry in entries:
        if parts and _fits(_part_text(len(parts), index, [text for _name, text in (*parts[-1], entry)])):
            parts[-1].append(entry)
        else:
            parts.append([entry])
    return parts


def _index_text(index: Path, heads: list, findings: list, rows: list) -> str:
    blocks = ["\n\n".join(heads)]
    if findings:
        by_check: dict = {}
        for (check, severity), count in _counts(findings):
            by_check.setdefault(check, []).append((severity, count))
        table = ["| Check | Findings | By severity |", "|-------|---------:|-------------|"]
        for check, pairs in by_check.items():
            each = ", ".join(f"{severity} {count}" for severity, count in pairs)
            table.append(f"| {_label(check)} | {sum(count for _severity, count in pairs)} | {each} |")
        blocks.append("## Findings by Check\n\n" + "\n".join(table))
    if rows:
        table = ["| Part | Entries | Checks |", "|------|--------:|--------|", *rows]
        blocks.append("## Parts\n\n" + "\n".join(table))
    return _page("Gate Lint Report", index, "\n\n".join(blocks))


def write_report(out, findings, context) -> list:
    """Write the index ``out`` and its parts, and return the paths of the parts.

    The findings stand by severity, then by check, then in the order of the run,
    with the placeholder gates behind them. Call ``clear_report`` first. The
    index is written last, so an index on the disk names parts that all exist.
    """
    index = Path(out)
    ordered = sorted(findings, key=lambda f: (_severity_key(f["severity"]), _check_key(f["check"])))
    entries = [(_label(finding["check"]), finding_text(finding)) for finding in ordered]
    entries += [("placeholder gates", placeholder_text(command)) for command in placeholder_gates(context)]
    index.parent.mkdir(parents=True, exist_ok=True)
    paths, rows = [], []
    for number, part in enumerate(_split(entries, index), 1):
        path = index.with_name(f"{_stem(index)}-Part-{number}.md")
        text = _part_text(number, index, [entry for _name, entry in part])
        path.write_bytes(_encoded(text))
        paths.append(path)
        checks = ", ".join(dict.fromkeys(label for label, _text in part))
        note = "" if _fits(text) else " (one entry above the read limit: read this part in pages)"
        rows.append(f"| [Part {number}]({quote(_encoded(path.name))}) | {len(part)} | {checks}{note} |")
    index.write_bytes(_encoded(_index_text(index, head_lines(context, findings), findings, rows)))
    return paths


def report(findings, context, out=None) -> int:
    """Print the report, or write it to ``out`` and print its head lines, and return the exit code."""
    for line in head_lines(context, findings):
        print(line)
    if out is None:
        _print_findings(findings)
        _print_placeholder_gates(context)
    else:
        try:
            write_report(out, findings, context)
        except OSError as error:
            print(f"Error: cannot write the report to {out}: {error}", file=sys.stderr)
            return EXIT_INTERNAL_ERROR
    if any(finding["severity"] == SEVERITY_ERROR for finding in findings):
        return EXIT_ERROR_PRESENT
    if none_ran(context):
        return EXIT_NOT_CHECKED
    return EXIT_ADVISORY_ONLY if findings else EXIT_NO_FINDINGS
