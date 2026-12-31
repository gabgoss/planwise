#!/usr/bin/env python3
"""Measure files against the Read-tool gates: bytes, KiB, lines, and tokens.

Gives handlers and agents a zero-context way to know a file's size and
estimated token cost BEFORE reading it, and ready-to-paste rows for task-file
Required Context tables and generated-artifact frontmatter.

Tokens are estimated as bytes / bytes-per-token (`read_limits.BYTES_PER_TOKEN`,
empirically measured per model family and content class); there is no offline
Claude tokenizer, so the estimate is deliberately gate-conservative — with no
`--model` it uses the overall most-restrictive measured ratio.

Each file is classified against the three Read-tool gates, in priority order
(tokens first, then bytes, then lines — whichever comes first):

  OK    below every warn threshold — readable in one Read call with margin.
  WARN  at/over the token warn (22,000) or byte warn (245,760 = 240 KiB).
  OVER  at/over the token page-cap (25,000), the byte refusal cap
        (262,144 = 256 KiB), or the defensive 2,000-line first-page window.

With `--config`, the project's `context.verified_cli_version` is read. When
it is at or above `read_limits.ALLOW_LARGE_MIN_CLI`, a token page-cap or
byte-cap crossing is WARN, not OVER, and an `advice:` line names the three
read routes (`allow_large`, `offset`/`limit` pages, Grep). The line window
stays OVER. Without `--config` the gate text and levels are the hard-gate
ones above, and the advice line names pages and Grep only. The levels and
the advice come from `read_limits`, so this report and the doctor probes
share one copy of the logic.

The binding split targets for generated artifacts are the WARN thresholds:
a generated runner-read artifact must land OK on every gate.

Usage:
  python measure_files.py FILE [FILE ...] [--model MODEL] [--content CLASS]
                          [--config PATH] [--json] [--md]
  python measure_files.py --max-tokens N | --max-bytes N | --max-lines N
                          [--before FILE] [--names FILE] FILE [FILE ...]

  --model    haiku | sonnet | opus | fable — use that family's
             gate-conservative bytes-per-token ratio (omit for the overall
             most-restrictive default).
  --content  dense-md | prose | code | notebook | json | table-md — refine the
             ratio within the model family (without --model, the class's most
             restrictive family cell, i.e. the Claude 5 tokenizer, is used).
             Omitted: each file's class is auto-detected from its extension
             (`.ipynb` → notebook, `.json`/`.jsonl`/`.ndjson` → json, both
             denser than the text fallback). Any other file is line-sniffed:
             markdown table rows that are mostly digits price at the table-md
             ratio and every other byte at the family's dense-md fallback, so
             a file of dense numeric tables no longer reads as OK past the
             Read cap. An explicit --content overrides detection and sniffing.
  --config   a planwise config.yaml whose context.verified_cli_version
             gates the advisory levels (omit for the hard-gate levels).
             A path that names no file prints an error and exits 2.
  --json     additionally write the result to a JSON temp file and print
             `JSON: {path}` as the last line.
  --md       emit a ready-to-paste markdown table instead of the plain report.

  --max-tokens, --max-bytes, --max-lines
             a ceiling, one or more of them. The script then prints one line
             per file instead of the report, and a size equal to the ceiling
             is OK:
               OK|OVER bytes=<n> lines=<n> tokens=<n> max-<unit>=<n> <path>
             `+N` allows N more than the size in --before, `-N` asks for N
             less, and the line shows it as `max-<unit>=<before>+N`.
  --before   the saved report that this script printed without --md and
             without a ceiling, from before the work. Line ends, a byte order
             mark and UTF-16 make no difference. A file that the report does
             not name is an error. A ceiling `+N` in tokens needs a report
             with the same --model and --content.
  --names    a file with one path per line, for an output that is a folder.
             FILE may then be absent. A path in both is measured once.

Exit codes: 0 on success (whatever the levels), 1 if any named file is
missing/unreadable, or is a folder under a ceiling, 2 on a usage error, on an
unreadable --before or --names, or when --before does not name a file, 3 when
a file is over its ceiling. When several hold, 2 wins over 1, and 1 over 3.
Stdlib-only.
"""

import argparse
import json
import os
import re
import sys
import tempfile
from itertools import pairwise

# Fix Windows cp1252 stdout encoding
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")

from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from read_limits import (
    READ_BYTE_WARN,
    READ_FILE_BYTE_CAP,
    READ_LINE_CAP,
    READ_PAGE_CAP_TOKENS,
    READ_TOKEN_WARN,
    _count_lines,
    _read_level,
    allow_large_lifts,
    bytes_per_token,
    content_class_for_path,
    estimate_file_tokens,
    fired_read_gates,
    read_routes_advice,
    read_verified_cli_version,
)

# `_read_level` names its levels Green|Warn|Critical; this report says OK|WARN|OVER.
_LEVEL_NAMES = {"Green": "OK", "Warn": "WARN", "Critical": "OVER"}

_MODELS = ("haiku", "sonnet", "opus", "fable")
_CONTENT_CLASSES = ("dense-md", "prose", "code", "notebook", "json", "table-md")
_UNITS = ("tokens", "bytes", "lines")
_REPORT_SIZES_RE = re.compile(r"  (bytes|lines|tokens):\s+~?([\d,]+)(?: [^\r\n]*)?")
_REPORT_HEAD_RE = re.compile(r"Read-gate measurement [^\r\n]*\((model=[^\r\n]*)\)")


class LimitError(Exception):
    """A list of paths or a report from before the work cannot be used."""


def measure_file(
    path: str,
    model: str | None = None,
    content: str | None = None,
    *,
    cli_version: str = "",
) -> dict:
    """Measure one existing file: bytes, KiB, lines, estimated tokens, level.

    Returns {path, bytes, kib, lines, tokens, ratio, content, level, gates,
    advice} where level is OK|WARN|OVER and gates lists every fired gate in
    priority order (tokens, then bytes, then lines). `content` is the class
    the estimate used: the explicit argument, else the class the extension
    identifies (`content_class_for_path`), else None for the text fallback.
    `cli_version` at or above `ALLOW_LARGE_MIN_CLI` turns a token page-cap
    or byte-cap crossing into WARN when `allow_large` lifts every fired cap;
    the default keeps OVER. `advice` is `read_routes_advice` for the fired
    hard caps, or "" when none fires.
    """
    num_bytes = os.path.getsize(path)
    lines = _count_lines(path)
    sniffed = content is None and content_class_for_path(path) is None
    tokens, content = estimate_file_tokens(path, model, content)
    if sniffed and content == "table-md":
        # The sniff priced the table rows apart from the rest, so no single
        # class ratio describes the file. Report the effective bytes per token.
        ratio = round(num_bytes / tokens, 2)
    else:
        ratio = bytes_per_token(model, content)
    fired = fired_read_gates(num_bytes, tokens, lines)
    lifted = allow_large_lifts(cli_version, fired)

    gates = []
    if tokens >= READ_PAGE_CAP_TOKENS:
        if lifted:
            gates.append(f"over one {READ_PAGE_CAP_TOKENS:,}-token page")
        else:
            gates.append(f"token cap (>= {READ_PAGE_CAP_TOKENS:,})")
    elif tokens >= READ_TOKEN_WARN:
        gates.append(f"token warn (>= {READ_TOKEN_WARN:,})")
    if num_bytes >= READ_FILE_BYTE_CAP:
        if lifted:
            gates.append(f"over the {READ_FILE_BYTE_CAP:,}-byte whole read")
        else:
            gates.append(f"byte cap (>= {READ_FILE_BYTE_CAP:,})")
    elif num_bytes >= READ_BYTE_WARN:
        gates.append(f"byte warn (>= {READ_BYTE_WARN:,})")
    if lines >= READ_LINE_CAP:
        gates.append(f"line cap (>= {READ_LINE_CAP:,})")

    level = _LEVEL_NAMES[_read_level(num_bytes, tokens, lines, cli_version=cli_version)]
    advice = read_routes_advice(cli_version, fired) if fired else ""

    return {
        "path": path,
        "bytes": num_bytes,
        "kib": round(num_bytes / 1024, 1),
        "lines": lines,
        "tokens": tokens,
        "ratio": ratio,
        "content": content,
        "level": level,
        "gates": gates,
        "advice": advice,
    }


def measure_files(
    paths: list[str],
    model: str | None = None,
    content: str | None = None,
    *,
    cli_version: str = "",
) -> dict:
    """Measure a list of files; missing/unreadable paths go to `errors`."""
    files, errors = [], []
    for p in paths:
        try:
            files.append(measure_file(p, model, content, cli_version=cli_version))
        except OSError as exc:
            errors.append({"path": p, "error": str(exc)})
    return {
        "model": model or "default",
        "content": content,
        "ratio": bytes_per_token(model, content),
        "files": files,
        "errors": errors,
        "summary": {
            "total": len(files),
            "ok": sum(1 for f in files if f["level"] == "OK"),
            "warn": sum(1 for f in files if f["level"] == "WARN"),
            "over": sum(1 for f in files if f["level"] == "OVER"),
        },
    }


def format_report(result: dict) -> str:
    lines = [
        f"Read-gate measurement — ratio {result['ratio']} B/tok "
        f"(model={result['model']}"
        + (f", content={result['content']}" if result["content"] else "")
        + ")",
        "",
    ]
    for f in result["files"]:
        lines.append(f["path"])
        lines.append(f"  bytes:  {f['bytes']:,} ({f['kib']:,} KiB)")
        lines.append(f"  lines:  {f['lines']:,}")
        # Name the ratio per file when auto-detection picked a class the
        # run-level header does not show, so a mixed run stays readable.
        if f["ratio"] != result["ratio"]:
            lines.append(
                f"  tokens: ~{f['tokens']:,} (ratio {f['ratio']} B/tok, "
                f"content={f['content']} auto-detected)"
            )
        else:
            lines.append(f"  tokens: ~{f['tokens']:,}")
        detail = f" — {'; '.join(f['gates'])}" if f["gates"] else ""
        lines.append(f"  level:  {f['level']}{detail}")
        if f["advice"]:
            lines.append(f"  advice: {f['advice']}")
    s =result["summary"]
    lines.append("")
    lines.append(
        f"{s['total']} file(s): {s['ok']} OK, {s['warn']} WARN, {s['over']} OVER"
    )
    return "\n".join(lines)


def format_md(result: dict) -> str:
    rows = [
        "| File | KiB | Lines | ~Tokens | Level |",
        "|------|----:|------:|--------:|-------|",
    ]
    for f in result["files"]:
        rows.append(
            f"| {f['path']} | {f['kib']:,} | {f['lines']:,} "
            f"| ~{f['tokens']:,} | {f['level']} |"
        )
    return "\n".join(rows)


def _ceiling(text: str) -> tuple[bool, int]:
    """(whether the ceiling starts from the size before the work, as `+N` and `-N` do, N with its sign) of a typed ceiling."""
    if not re.fullmatch(r"[+-]?[0-9]+", text):
        raise argparse.ArgumentTypeError(f"{text!r} is no ceiling. Write a number such as 22000, or +500 or -500 with --before")
    return text[0] in "+-", int(text)


def _lines_of(path: str, option: str) -> list[str]:
    """The lines of a text file in UTF-8, or in the UTF-16 that a Windows shell writes."""
    try:
        with open(path, "rb") as handle:
            data = handle.read()
        text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise LimitError(f"cannot read {option} {path}: {exc}") from exc
    return text.replace("\r\n", "\n").split("\n")


def _path_key(path: str) -> str:
    """One spelling for each file."""
    return os.path.normcase(os.path.abspath(path.replace("\\", "/")))


def read_names(path: str) -> list[str]:
    """The paths of a list with one path per line, without the blank lines. A list without a path raises LimitError."""
    names = [line.strip() for line in _lines_of(path, "--names") if line.strip()]
    if not names:
        raise LimitError(f"--names {path} holds no path")
    return names


def read_report(path: str) -> tuple[str, dict[str, dict[str, int]]]:
    """(`model=...` of the header, {key of the path: {unit: size}}) of a report that `format_report` wrote."""
    lines = _lines_of(path, "--before")
    head = next((form[1] for line in lines if (form := _REPORT_HEAD_RE.fullmatch(line))), None)
    sizes: dict[str, dict[str, int]] = {}
    row: dict[str, int] = {}
    for above, line in pairwise(lines):
        form = _REPORT_SIZES_RE.fullmatch(line)
        if form and form[1] == "bytes":
            row = {}
            if sizes.setdefault(_path_key(above), row) is not row:
                raise LimitError(f"--before {path} names {above} more than once")
        if form:
            row[form[1]] = int(form[2].replace(",", ""))
    if head is None or not sizes:
        raise LimitError(f"--before {path} holds no report. Save what the script prints without --md and without a ceiling")
    return head, sizes


def check_limits(result: dict, limits: dict[str, tuple[bool, int]], before: dict | None) -> tuple[list[str], list[str]]:
    """(one line per measured file, the files that `before` does not name). Each entry of `files` gains its ceilings as `limits`."""
    lines, unnamed = [], []
    for f in result["files"]:
        old = (before or {}).get(_path_key(f["path"]), {})
        if any(plus and unit not in old for unit, (plus, _n) in limits.items()):
            unnamed.append(f["path"])
            continue
        f["limits"] = {unit: n + (old[unit] if plus else 0) for unit, (plus, n) in limits.items()}
        shown = " ".join(f"max-{unit}={f'{old[unit]}{n:+d}' if plus else n}" for unit, (plus, n) in limits.items())
        word = "OVER" if any(f[unit] > most for unit, most in f["limits"].items()) else "OK"
        lines.append(f"{word} bytes={f['bytes']} lines={f['lines']} tokens={f['tokens']} {shown} {f['path']}")
    return lines, unnamed


def _readable(paths: list[str]) -> tuple[list[str], list[dict]]:
    """(the paths that open as a file, an error entry for each other one)."""
    good, errors = [], []
    for path in paths:
        try:
            if os.path.isdir(path):
                raise IsADirectoryError("is a folder. List its files with --names")
            with open(path, "rb"):
                good.append(path)
        except OSError as exc:
            errors.append({"path": path, "error": str(exc)})
    return good, errors


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(
        description=(
            "Measure files against the Read-tool gates (tokens first, then "
            "bytes, then lines): bytes, KiB, lines, estimated tokens, level."
        )
    )
    listed = any(arg == "--names" or arg.startswith("--names=") for arg in argv)
    parser.add_argument("paths", nargs="*" if listed else "+", help="file path(s) to measure")
    parser.add_argument("--model", choices=_MODELS, default=None,
                        help="model family whose bytes-per-token ratio to use")
    parser.add_argument("--content", choices=_CONTENT_CLASSES, default=None,
                        help="content class refining the ratio (with --model)")
    parser.add_argument("--config", default=None, metavar="PATH",
                        help="config.yaml whose context.verified_cli_version "
                             "gates the allow_large advisory levels")
    parser.add_argument("--json", action="store_true",
                        help="also write a JSON temp file and print its path")
    parser.add_argument("--md", action="store_true",
                        help="emit a markdown table instead of the plain report")
    for unit in _UNITS:
        parser.add_argument(f"--max-{unit}", type=_ceiling, default=None, metavar="N",
                            help=f"exit 3 when a file has more {unit}; +N and -N start from its size in --before")
    parser.add_argument("--before", default=None, metavar="FILE",
                        help="the saved report of this script from before the work")
    parser.add_argument("--names", default=None, metavar="FILE",
                        help="a file with one path per line, beside or instead of the paths")
    args = parser.parse_args(argv)
    limits = {unit: given for unit in _UNITS if (given := getattr(args, f"max_{unit}")) is not None}
    grows = any(plus for plus, _n in limits.values())
    if grows and args.before is None:
        parser.error("a ceiling +N or -N needs --before, the saved report from before the work")
    if args.before is not None and not grows:
        parser.error("--before needs a ceiling +N, because any other ceiling reads no size from before")
    if limits and args.md:
        parser.error("--md prints a table and a ceiling prints one line per file, so leave one of them out")

    # An explicit --config that names no file is a typo, not an old config:
    # reading it as "no version" would print the hard-gate levels silently.
    if args.config and not os.path.isfile(args.config):
        print(f"ERROR: --config file not found: {args.config}", file=sys.stderr)
        return 2
    cli_version = read_verified_cli_version(args.config) if args.config else ""
    paths, before, unnamed = args.paths, None, []
    try:
        if args.names is not None:
            once: dict[str, str] = {}
            for path in [*paths, *read_names(args.names)]:
                once.setdefault(_path_key(path), path)
            paths = list(once.values())
        if args.before is not None:
            head, before = read_report(args.before)
            own = f"model={args.model or 'default'}" + (f", content={args.content}" if args.content else "")
            if limits.get("tokens", (False, 0))[0] and head != own:
                raise LimitError(f"--before was measured with {head}, and this call has {own}. Tokens of two measures do not compare")
    except LimitError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    unread = []
    if limits:
        paths, unread = _readable(paths)
    result = measure_files(paths, args.model, args.content, cli_version=cli_version)
    result["errors"] = unread + result["errors"]

    if limits:
        lines, unnamed = check_limits(result, limits, before)
        for line in lines:
            print(line)
    else:
        print(format_md(result) if args.md else format_report(result))

    if args.json:
        tmp_dir = tempfile.mkdtemp(prefix="planwise-measure-")
        json_path = os.path.join(tmp_dir, "measure.json")
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2)
        print(f"JSON: {json_path}")

    if result["errors"]:
        for e in result["errors"]:
            print(f"ERROR: {e['path']}: {e['error']}", file=sys.stderr)
    for path in unnamed:
        print(f"ERROR: {path}: --before names no size for this file. Measure it before the work, or give it a ceiling without +", file=sys.stderr)
    if unnamed:
        return 2
    if result["errors"]:
        return 1
    return 3 if any(f[unit] > most for f in result["files"] for unit, most in f.get("limits", {}).items()) else 0


if __name__ == "__main__":
    sys.exit(main())
