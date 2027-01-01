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
    A whole file shows what a task wrote only when the task created it. Run with
    --snapshot before the dispatch: it saves each Output's lines, or that the
    file is not there, to a file in the system temp folder named from the task
    file's path, in a folder only this user can read. The compare then finds it
    by itself, and counts the whole of a new file and the new lines of an edited
    one. A second --snapshot keeps each entry it already holds, so a re-dispatch
    or a resume still compares with the state before the first dispatch. It
    takes an entry again when HEAD now holds another version of that file, or
    with --reset. It refuses a folder and then saves nothing, so name the files
    that the folder held before the first dispatch and run it again. For an Output
    the snapshot does not name, when "git rev-parse HEAD:<file>" finds it in the
    repository that holds it, or git cannot answer for that repository, nothing
    is compared.

Output: one line per file with its tokens and its Read-gate level (OK, WARN or
OVER, as measure_files.py reads them without --config), then one verdict line.

Exit: 0 when the deviation is at most --tolerance percent (default 20), and
after --snapshot; 1 above it, printing the summed tokens, the budget and the
deviation; 2 when nothing was compared: a usage error, an unreadable file, a
folder, a task file with no "(output)" figure, an Output outside the snapshot
that HEAD already holds, or a repository git cannot read. The file lines still
print in the last two cases. A Read-gate level never changes the exit code.

What it cannot see: a budget declared anywhere but the Context subtotal field,
an output file the caller leaves out, and a line a task deletes or moves. With no
snapshot, a file that an earlier task created and that is not yet committed
counts as new, with all of its content, and outside a git repository every file
counts as new. A snapshot the temp folder no longer holds is no snapshot. Token
counts are byte-ratio estimates, not tokenizer counts.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import hashlib
import json
import math
import os
import re
import stat
import subprocess
import tempfile
import time
from collections import Counter
from pathlib import Path

from measure_files import measure_file, refuse_folder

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


def _key(path) -> str:
    return os.path.normcase(str(Path(path).resolve()))


def snapshot_path(task: Path) -> Path:
    """Where the snapshot of one task file lives: the system temp folder, so no repository holds it.
    The folder's name carries the user id where there is one, because that temp folder is shared."""
    name = hashlib.sha256(_key(task).encode("utf-8")).hexdigest()[:24]
    user = f"-{os.getuid()}" if hasattr(os, "getuid") else ""
    return Path(tempfile.gettempdir()) / f"planwise-output-snapshots{user}" / f"{name}.json"


def private_to(owner: int, mode: int, user: int) -> bool:
    """A folder of this owner and mode is this user's alone."""
    return owner == user and not mode & 0o077


def _check_private(folder: Path) -> None:
    """Raise ``OSError`` when the snapshot folder is a link or another user can use it. A system with no user
    ids gives each user a temp folder of their own, so there is nothing to check there."""
    if not hasattr(os, "getuid"):
        return
    info = os.lstat(folder)
    if not stat.S_ISDIR(info.st_mode) or not private_to(info.st_uid, info.st_mode, os.getuid()):
        raise OSError(f"{folder} is not a folder that only this user can use")


def _committed(path: str) -> str | None:
    """The blob id ``HEAD`` holds for ``path``, in the repository around it, or ``""`` when it holds none.
    None means a repository is there and git could not answer for it."""
    file = Path(path).resolve()
    try:
        run = subprocess.run(["git", "-C", str(file.parent), "rev-parse", "--verify", "--quiet", f"HEAD:./{file.name}"],
                             capture_output=True, text=True, check=False)
    except OSError:
        run = None
    if run is not None and run.returncode in (0, 1):
        return run.stdout.strip() if run.returncode == 0 else ""
    return None if any((folder / ".git").exists() for folder in file.parents) else ""


def _lines(path) -> list[str]:
    """The lines without their endings, so a change of line endings alone is no written line."""
    return Path(path).read_bytes().decode("utf-8", errors="replace").splitlines()


def save_snapshot(task: Path, outputs: list[str], reset: bool = False) -> tuple[Path, int, int]:
    """Save each Output's lines, or ``None`` for one not there yet, with the blob ``HEAD`` holds for it. An
    entry an earlier snapshot holds is kept, unless ``reset`` or git reports another blob, which means this
    file was committed since. Returns the path, the count kept and the count taken again. Raises ``OSError``,
    also for a folder, and saves nothing then."""
    old = None if reset else load_snapshot(task)
    files = dict(old["files"]) if old else {}
    kept = again = 0
    for output in outputs:
        refuse_folder(output)
        key, blob = _key(output), _committed(output)
        if key in files:
            if blob is None or files[key]["blob"] == blob:
                kept += 1
                continue
            again += 1
        files[key] = {"lines": _lines(output) if Path(output).is_file() else None, "blob": blob or "",
                      "taken": time.strftime("%Y-%m-%d %H:%M:%S")}
    target = snapshot_path(task)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _check_private(target.parent)
    handle = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        json.dump({"files": files}, out)
    return target, kept, again


def load_snapshot(task: Path) -> dict | None:
    """The saved snapshot, or ``None`` when there is none or it does not read."""
    try:
        path = snapshot_path(task)
        _check_private(path.parent)
        data = json.loads(path.read_text(encoding="utf-8"))
        whole = all({"lines", "blob", "taken"} <= set(entry) for entry in data["files"].values())
        return data if whole else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def written_tokens(before: list[str], result: dict) -> int:
    """The tokens of the lines the file now holds more often than before, at its own bytes-per-token ratio.
    Counted by line, not by a diff, so a large file of repeated lines costs one pass."""
    ending = 2 if b"\r\n" in Path(result["path"]).read_bytes() else 1
    added = Counter(_lines(result["path"])) - Counter(before)
    return math.ceil(sum((len(line.encode("utf-8")) + ending) * count for line, count in added.items())
                     / result["ratio"])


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
    parser.add_argument("--snapshot", action="store_true",
                        help="before the dispatch: save the Outputs' lines, and compare nothing")
    parser.add_argument("--reset", action="store_true", help="with --snapshot: drop the entries held already")
    args = parser.parse_args(argv)
    if args.reset and not args.snapshot:
        parser.error("--reset goes with --snapshot")
    task = Path(args.task)
    if args.snapshot:
        if not task.is_file():
            print(f"check_expected_output: cannot read {task}: no such file", file=sys.stderr)
            return 2
        try:
            target, kept, again = save_snapshot(task, args.output, args.reset)
        except OSError as exc:
            print(f"check_expected_output: cannot save the snapshot: {exc}. Nothing was saved, so run it again "
                  "before the dispatch, without a file whose name is not known yet", file=sys.stderr)
            return 2
        present = sum(Path(output).is_file() for output in args.output)
        held = f", {kept} kept from the earlier snapshot" if kept else ""
        if again:
            held += f", {again} taken again because HEAD holds another version"
        print(f"snapshot: {present} existing, {len(args.output) - present} not there yet{held} -> {target}")
        return 0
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
    snapshot = load_snapshot(task)
    saved = snapshot["files"] if snapshot else {}
    written = {}
    for result in results:
        key = _key(result["path"])
        if key in saved:
            before = saved[key]["lines"]
            written[result["path"]] = result["tokens"] if before is None else written_tokens(before, result)
            if before is not None:
                print(f"{result['path']}: {written[result['path']]} tokens written since the snapshot "
                      f"of {saved[key]['taken']}")
    states = [(result["path"], in_head(result["path"])) for result in results if result["path"] not in written]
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
    measured = sum(written.get(result["path"], result["tokens"]) for result in results)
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
