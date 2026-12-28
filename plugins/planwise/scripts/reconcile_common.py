#!/usr/bin/env python3
"""Shared scaffolding for index-drift reconcile scripts.

A reconcile script (e.g. one comparing a denormalized index against its
source of truth) pairs a read-only `detect_drift(config)` with a
race-safe `reconcile(config)` and exposes both through an identical
`--config`/`--write`/`--json` CLI. The domain logic — what counts as
drift, and how to heal it — is intentionally NOT here; only the
scaffolding that would otherwise be re-implemented identically by every
such script lives in this module:

  - `write_json_result(result, prefix)`: write a detect_drift result to a
    JSON temp file, returning its path.
  - `format_drift_report(...)`: the shared drift/anomaly report banner
    shape, parameterized by the caller's domain-specific messages and
    per-row line renderers.
  - `run_reconcile_cli(...)`: the shared `--config`/`--write`/`--json`
    argparse wiring and control flow, parameterized by the caller's own
    config loader, index-path resolver, and detect_drift/reconcile/
    format_report functions.
  - `read_text_preserving_newlines` / `write_text_preserving_newlines`:
    the race-safe-reread + CRLF discipline a destructive reconcile write
    depends on. A destructive write must re-read the index immediately
    before writing (race-safe: a row healed by a concurrent writer since
    an earlier detect() call is read as non-drifted and left untouched)
    and must preserve the file's original line endings exactly — reading
    and writing with `newline=""` disables Python's universal-newline
    translation, so a CRLF file's `\\r\\n` round-trips byte-for-byte
    instead of being rewritten to the platform's `os.linesep` on every
    line, including ones the caller never touched.
  - `AnchoredEdit` / `Rename` / `apply_anchored_edits`: a verified write
    transaction. Every anchor must match exactly once (or sit at a pinned
    offset), an optional pre-state check and a caller invariant must hold,
    and any refusal writes nothing. `prose_mentions` lists the `*.md`
    lines that still name a token, for a caller that reports instead of
    rewriting prose.
  - `run_then(action, steps, errors)`: run one write and then the steps
    behind it, such as an undo or a report. Neither a failed write nor an
    interrupt skips a step.

Stdlib-only.
"""

import argparse
import json
import os
import re
import stat
import sys
import tempfile
import traceback
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__
from atomic_replace import discard_temp, rename_retrying, replace_retrying


def read_text_preserving_newlines(path: Path) -> str:
    """Read a file's raw text with newline="" so its original line endings
    (LF or CRLF) survive untranslated into the returned string. Pair with
    `write_text_preserving_newlines` for a byte-exact round-trip on any
    line the caller does not modify. See the module docstring for the
    full race-safe-reread + CRLF discipline this supports.
    """
    with open(path, "r", encoding="utf-8", newline="") as f:
        return f.read()


def write_text_preserving_newlines(path: Path, content: str) -> None:
    """Write text verbatim with newline="" so no os.linesep translation
    occurs, preserving the file's original CRLF/LF exactly.

    Atomic: the content goes to a temp file in the same directory, named
    `.{name}.tmp-*` so no `*.md` glob matches it, and a replace, retried
    while Windows refuses it, then swaps it onto the target. A failure at
    any step removes the temp file and re-raises, leaving the target's
    original bytes untouched. The temp file is created exclusively, so a
    file that already has its name stops the write and stays. The name adds
    14 characters at most, because Windows can limit the length of a path.
    """
    path = Path(path)
    temp = path.with_name(f".{path.name}.tmp-{os.urandom(4).hex()}")
    nothing_left: list[bool] = []  # filled when this call has no temp file to remove

    def create(name: str, flags: int) -> int:
        try:
            return os.open(name, flags | os.O_EXCL, 0o600)  # a new file, for its owner only
        except OSError:
            nothing_left.append(True)  # a file with this name came from somewhere else
            raise

    def write() -> None:
        with open(temp, "w", encoding="utf-8", newline="", opener=create) as f:
            f.write(content)
        if path.exists():
            os.chmod(temp, stat.S_IMODE(path.stat().st_mode))
        replace_retrying(temp, path)
        nothing_left.append(True)

    errors: list[BaseException] = []
    run_then(write, lambda: [] if nothing_left else [partial(discard_temp, temp)], errors)
    if errors:
        raise _to_raise(errors)


class AnchoredWriteError(Exception):
    """An anchored write was refused before any file changed.

    Raised by `apply_anchored_edits` for a zero-match or multi-match anchor,
    an anchor not at its pinned offset, a failed pre-state or invariant
    check, an overlapping edit, a missing rename source or an existing
    rename target, or two edited paths that are one file. An I/O failure is
    raised as itself, after the undo: see `not_undone`.
    """


@dataclass(frozen=True)
class AnchoredEdit:
    """One text replacement in one file.

    `anchor` must occur exactly once in the file's text. When `at` is set,
    the anchor must instead sit at that character offset, so a strip of a
    line whose text also repeats elsewhere (for example inside a code
    fence) stays legal. `expect_pre`, when set, receives the file's text
    before any edit and returns True when the file is in the expected
    state. A file's edits are all located against its original text and
    must not overlap.
    """

    path: Path
    anchor: str
    replacement: str
    at: int | None = None
    expect_pre: Callable[[str], bool] | None = None


@dataclass(frozen=True)
class Rename:
    """Move `src` to `dst` after the edits are written. `dst` must be free."""

    src: Path
    dst: Path


def _locate_edit(text: str, edit: AnchoredEdit) -> int:
    """Return the offset where `edit.anchor` applies, or raise."""
    if not edit.anchor:
        raise AnchoredWriteError(f"{edit.path}: empty anchor")
    if edit.at is not None:
        if text[edit.at : edit.at + len(edit.anchor)] != edit.anchor:
            raise AnchoredWriteError(f"{edit.path}: anchor {edit.anchor!r} is not at offset {edit.at}")
        return edit.at
    count = text.count(edit.anchor)
    if count != 1:
        raise AnchoredWriteError(f"{edit.path}: anchor {edit.anchor!r} matches {count} times, expected exactly 1")
    return text.index(edit.anchor)


def _plan_edits(edits: Sequence[AnchoredEdit]) -> tuple[dict[Path, str], dict[Path, str]]:
    """Phase 1: read each file once, validate every edit, return (original, planned) texts."""
    by_path: dict[Path, list[AnchoredEdit]] = {}
    for edit in edits:
        by_path.setdefault(Path(edit.path), []).append(edit)
    originals: dict[Path, str] = {}
    planned: dict[Path, str] = {}
    for path, group in by_path.items():
        try:
            text = read_text_preserving_newlines(path)
        except OSError as exc:
            raise AnchoredWriteError(f"{path}: cannot read ({exc})") from exc
        for edit in group:
            if edit.expect_pre is not None and not edit.expect_pre(text):
                raise AnchoredWriteError(f"{path}: pre-state check failed")
        spans = sorted(((_locate_edit(text, e), e) for e in group), key=lambda span: span[0])
        end_of_previous = 0
        for start, edit in spans:
            if start < end_of_previous:
                raise AnchoredWriteError(f"{path}: two edits overlap at offset {start}")
            end_of_previous = start + len(edit.anchor)
        out = text
        for start, edit in reversed(spans):
            out = out[:start] + edit.replacement + out[start + len(edit.anchor) :]
        originals[path] = text
        planned[path] = out
    return originals, planned


def _write_targets(paths: Iterable[Path]) -> dict[Path, Path]:
    """The path to write for each edited path. A replace would turn a symbolic link into a plain
    file, so a link gives the file behind it, and any other path gives itself. Raise when two
    paths are one file, because the second write would drop the first."""
    targets: dict[Path, Path] = {}
    seen: dict[str, Path] = {}
    for path in paths:
        real = os.path.realpath(path)
        other = seen.setdefault(os.path.normcase(real), path)
        if other is not path:
            raise AnchoredWriteError(f"{other} and {path} are the same file; edit it through one path")
        targets[path] = Path(real) if os.path.islink(path) else path
    return targets


def _check_renames(renames: Sequence[Rename]) -> None:
    targets: set[str] = set()
    for rename in renames:
        src, dst = Path(rename.src), Path(rename.dst)
        if not src.exists():
            raise AnchoredWriteError(f"{src}: rename source does not exist")
        if os.path.lexists(dst):
            raise AnchoredWriteError(f"{dst}: rename target already exists")
        key = os.path.normcase(str(dst))
        if key in targets:
            raise AnchoredWriteError(f"{dst}: two renames share this target")
        targets.add(key)


# How often the steps of `run_then` go on after an exception.
_ATTEMPTS = 5


def run_then(action: Callable[[], object], steps: Callable[[], list], errors: list[BaseException]) -> list:
    """Run `action` at most once, and then each step that `steps()` returns. Return the
    results of the steps, fewer than there are steps when exceptions came again and again.

    Up to `_ATTEMPTS` exceptions skip no step, and `errors` takes each one, in order. An
    interrupt can come at any moment, also while another exception is handled. So the calls are
    nested, and the action runs in the innermost one. What escapes a call, its handler included,
    reaches the handler of the call around it, and that call goes on with the steps. A step that
    was stopped runs again, so it must look at the disk first. A step that returned does not.
    `steps()` is read after the action ended, and must then give the same list each time. An
    interrupt that comes before the action keeps it from starting."""
    results: list = []

    def level(number: int) -> None:
        try:
            if number:
                level(number - 1)
            else:
                action()
            todo = steps()
            while len(results) < len(todo):
                results.append(todo[len(results)]())
        except BaseException as exc:  # noqa: BLE001 - the caller raises it again
            # An interrupt can stop the `with` that closes a file. The stopped calls hold that file
            # open, and Windows moves, replaces or deletes no open file.
            traceback.clear_frames(exc.__traceback__)
            errors.append(exc)

    level(_ATTEMPTS)
    return results


def _to_raise(errors: list[BaseException]) -> BaseException:
    """The last interrupt in `errors`, or the first error when there is none."""
    return next((exc for exc in reversed(errors) if not isinstance(exc, Exception)), errors[0])


def not_undone(exc: BaseException) -> list[str]:
    """What `apply_anchored_edits` could not put back before it raised `exc`, one text
    for each path. Empty when every path is back."""
    return list(getattr(exc, "not_undone", ()))


def _identity(path: Path) -> tuple[int, int] | None:
    """What tells a file or folder apart from another one at the same path, or None when
    nothing is there."""
    try:
        info = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    return info.st_dev, info.st_ino


def _undo_rename(rename: Rename, moved: tuple[int, int]) -> str | None:
    """Move `rename.dst` back when it is what this call moved and `rename.src` is free.
    Return what is not back, or None."""
    try:
        if _identity(rename.src) is None and _identity(rename.dst) == moved:
            rename_retrying(rename.dst, rename.src)
    except OSError:
        pass
    try:
        back = _identity(rename.src) == moved
    except OSError:
        back = False
    return None if back else f"{rename.dst} did not go back to {rename.src}"


def _undo_write(path: Path, target: Path, original: str, planned: str) -> str | None:
    """Write `original` back when `target` holds the text of this call. Another text came from
    somewhere else and stays. Return what is not back, or None. `path` is the name to report."""
    try:
        now = read_text_preserving_newlines(target)
        if now == planned:
            write_text_preserving_newlines(target, original)
            now = read_text_preserving_newlines(target)
        if now == original:
            return None
    except (OSError, ValueError):
        pass
    return f"{path} does not hold its first text"


def apply_anchored_edits(
    edits: Sequence[AnchoredEdit],
    renames: Sequence[Rename] = (),
    invariant: Callable[[dict[Path, str]], str | None] | None = None,
) -> list[str]:
    """Apply anchored edits and renames as one verified transaction.

    Phase 1 reads each file once and plans every edit in memory. An
    unpinned anchor must occur exactly once, a pinned anchor must sit at
    its offset, and an `expect_pre` check must hold. Phase 2 runs
    `invariant(planned)`, where `planned` maps each edited path to its
    post-edit text. The invariant returns None when the planned state is
    sound, or a message when it is not. Any refusal raises
    `AnchoredWriteError` having written nothing.

    Phase 3 writes each changed file once through
    `write_text_preserving_newlines`, then runs the renames. A symbolic
    link stays a link: the write and its undo go to the file behind it. Two
    edited paths that are one file are refused. On an I/O
    error or an interrupt the helper reverses the renames, restores each
    written file from memory and re-raises. Each step is recorded before it
    runs, and the undo looks at the disk, so a step that was interrupted
    after its write is undone too. The undo leaves a file or folder that came
    from somewhere else alone. `not_undone` reads from the raised exception
    what is not back. An interrupt is raised after the undo, also when it came
    while an I/O error was handled.
    Cross-file atomicity is therefore per-file `os.replace` plus in-memory
    rollback, not one OS transaction.

    Returns one report line per changed file and per rename.
    """
    originals, planned = _plan_edits(edits)
    targets = _write_targets(planned)
    _check_renames(renames)
    if invariant is not None:
        problem = invariant(dict(planned))
        if problem:
            raise AnchoredWriteError(f"invariant failed: {problem}")

    writes: list[Callable[[], str | None]] = []
    moves: list[Callable[[], str | None]] = []
    report: list[str] = []
    finished: list[bool] = []

    def write() -> None:
        for path, text in planned.items():
            if text == originals[path]:
                continue
            writes.append(partial(_undo_write, path, targets[path], originals[path], text))
            write_text_preserving_newlines(targets[path], text)
            report.append(f"{path}: edited")
        for rename in renames:
            moved = _identity(rename.src)
            if moved is None:
                raise FileNotFoundError(f"{rename.src}: rename source does not exist")
            if os.path.lexists(rename.dst):  # POSIX would replace it
                raise FileExistsError(f"{rename.dst}: rename target already exists")
            moves.append(partial(_undo_rename, rename, moved))
            rename_retrying(rename.src, rename.dst)
            report.append(f"{rename.src} -> {rename.dst}")
        finished.append(True)

    def undo() -> list:
        # The renames go back first, the last one first: a file is edited at its old path.
        return [] if finished else [*reversed(moves), *writes]

    errors: list[BaseException] = []
    results = run_then(write, undo, errors)
    if errors:
        raised = _to_raise(errors)
        raised.not_undone = [result for result in results if result]
        if len(results) < len(undo()):
            raised.not_undone.append("the undo was interrupted again and again, so look at every path of this call")
        if raised is not errors[0]:
            raise raised from errors[0]
        raise raised
    return report


def prose_mentions(root: Path, token: str) -> list[str]:
    """List `path:line` rows for each `*.md` line under `root` that names `token`.

    The match is `(?<![\\w-])TOKEN(?!\\d)`, so the token `ID-12` does not
    match `ID-123` or `XID-12`. Paths print relative to `root` with forward
    slashes. A file that is not valid UTF-8 is skipped.
    """
    pattern = re.compile(r"(?<![\w-])" + re.escape(token) + r"(?!\d)")
    root = Path(root)
    rows: list[str] = []
    for md in sorted(root.rglob("*.md")):
        try:
            text = read_text_preserving_newlines(md)
        except (OSError, UnicodeDecodeError):
            continue
        rel = md.relative_to(root).as_posix()
        for number, line in enumerate(text.splitlines(), start=1):
            if pattern.search(line):
                rows.append(f"{rel}:{number}")
    return rows


def regenerate_index(script_name: str, config: dict) -> int:
    """Run a sibling index generator with `--write` and return its exit code.

    `script_name` is a file beside this module, for example
    `generate_lessons_index.py`. The config path is the `config.yaml` that
    sits in the planwise root, which is where `config_loader` reads it.
    The generator's output is printed so the caller's report carries it.
    """
    import subprocess

    script = Path(__file__).resolve().parent / script_name
    config_file = Path(config["_planwise_root"]) / "config.yaml"
    done = subprocess.run(
        [sys.executable, "-B", str(script), "--config", str(config_file), "--write"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    for stream in (done.stdout, done.stderr):
        if stream.strip():
            print(stream.rstrip())
    return done.returncode


def write_json_result(result: dict, prefix: str) -> str:
    """Write a detect_drift result to a JSON temp file and return its path.

    `prefix` names the caller (e.g. "reconcile-plans-") so concurrent
    callers' temp directories stay distinguishable.
    """
    tmp_dir = tempfile.mkdtemp(prefix=prefix)
    json_path = os.path.join(tmp_dir, "drift.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
    return json_path


def format_drift_report(
    result: dict,
    *,
    no_drift_message: str,
    no_drift_only_message: str,
    drift_header: str,
    drift_line: Callable[[dict], str],
    anomaly_line: Callable[[dict], str],
) -> str:
    """Render a human-readable drift + anomaly report.

    Shared banner shape: an early-return "nothing to report" message when
    both `result["drifts"]` and `result["anomalies"]` are empty; otherwise
    a drift section (the caller-supplied header followed by one
    `drift_line` per drift, or `no_drift_only_message` when there are
    anomalies but no drifts) followed by a blank-line-separated anomaly
    section when anomalies exist. `drift_header` is a fully-formatted
    string (it already embeds the drift count) rather than a template,
    since callers' headers differ beyond a simple count substitution.
    `drift_line`/`anomaly_line` render one row each, since callers'
    drift/anomaly dict shapes differ.
    """
    drifts = result["drifts"]
    anomalies = result["anomalies"]
    lines = []

    if not drifts and not anomalies:
        return no_drift_message

    if drifts:
        lines.append(drift_header)
        for d in drifts:
            lines.append(drift_line(d))
    else:
        lines.append(no_drift_only_message)

    if anomalies:
        if lines:
            lines.append("")
        lines.append(f"Anomalies ({len(anomalies)}):")
        for a in anomalies:
            lines.append(anomaly_line(a))

    return "\n".join(lines)


def run_reconcile_cli(
    *,
    description: str,
    load_config: Callable[[], dict],
    resolve_index_path: Callable[[dict], Path],
    missing_index_message: Callable[[Path], str],
    detect_drift: Callable[[dict], dict],
    reconcile: Callable[[dict], int],
    format_report: Callable[[dict], str],
    json_prefix: str,
    write_message: Callable[[int], str] = lambda n: f"Reconciled {n} row(s).",
    mode_flags: tuple[str, ...] = (),
) -> None:
    """Shared CLI scaffold for a reconcile script's `main()`.

    Builds the `--config`/`--write`/`--json` argparse surface, resolves
    the index path, exits 1 with `missing_index_message(index_path)` on
    stderr if it does not exist, then dispatches: `--write` reconciles
    (printing `write_message(count)`, plus a fresh `--json` detect_drift
    dump if requested); otherwise runs `detect_drift` and prints
    `format_report(result)` (plus `--json` if requested).

    Domain logic stays with the caller: `load_config`,
    `resolve_index_path`, `detect_drift`, `reconcile`, and `format_report`
    are all supplied by it, since different callers locate their index
    differently (a function call vs. a config dict key) and implement
    different drift semantics. `--config` is declared so `parse_args`
    accepts an explicit `--config <path>` on the command line;
    `load_config` itself is responsible for reading it back out of
    `sys.argv` (matching `config_loader.load_config`'s own contract), not
    this scaffold. An unrecognized flag exits 2. `write_message` is optional. It
    defaults to "Reconciled N row(s).", and a caller whose `--write` does
    not reconcile rows passes its own noun. `mode_flags` names flags the caller
    already consumed in its own pre-parse. The scaffold declares each one so
    the main parse accepts it, and ignores its value.
    """
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument(
        "--config",
        type=str,
        default=None,
        help="Path to config.yaml; overrides default config search.",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="Reconcile drifted rows (re-reads the index immediately before writing).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Additionally write a JSON temp file and print its path.",
    )
    for flag in mode_flags:
        parser.add_argument(flag, action="store_true", help="Mode switch, read before this parser runs.")

    args = parser.parse_args()

    config = load_config()
    index_path = resolve_index_path(config)

    if not index_path.exists():
        print(missing_index_message(index_path), file=sys.stderr)
        sys.exit(1)

    if args.write:
        written = reconcile(config)
        print(write_message(written))
        if args.json:
            result = detect_drift(config)
            json_path = write_json_result(result, json_prefix)
            print(f"JSON: {json_path}")
        return

    result = detect_drift(config)
    print(format_report(result))

    if args.json:
        json_path = write_json_result(result, json_prefix)
        print(f"JSON: {json_path}")
