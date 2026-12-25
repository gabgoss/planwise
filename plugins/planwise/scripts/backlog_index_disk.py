"""Backlog index disk access: lists on-disk generated files, detects their
line-ending convention, and writes the hub and shards as one atomic unit.

Re-exported unchanged by the `generate_backlog_index` facade.
"""

import contextlib
import os
import shutil
import stat
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from atomic_replace import (
    discard_temp,
    remove_retrying,
    replace_retrying,
    write_bytes_retrying,
)
from backlog_index_schema import IndexNaming, is_generated_index_file
from reconcile_common import read_text_preserving_newlines


def _list_disk_generated_files(backlog_dir: Path, archive_dir: Path, naming: IndexNaming) -> list:
    """Every on-disk file matching `is_generated_index_file` under `naming`
    (the project's real config-derived naming, never a
    hardcoded stem, so a custom `archive_dir` is actually looked in and a
    custom hub name is actually recognized), hub or Archive shard, whether
    or not this run's fresh set still produces it. The stale ones --
    present here but absent from the fresh set -- are what `--check`
    reports as drift and `--write` removes as part of the same atomic
    replace (never any other file, never an item file).
    """
    found = []
    for directory in (backlog_dir, archive_dir):
        if not directory.exists():
            continue
        for path in sorted(directory.glob("*.md")):
            if is_generated_index_file(path.name, naming):
                found.append(path)
    return found


def detect_line_ending(backlog_dir: Path, archive_dir: Path, naming: IndexNaming) -> str:
    """Detect the existing generated-file line-ending convention, once per
    `--write` run, so the hub and every shard share the SAME one.

    `build_index_files` always renders with `\\n` internally -- unchanged by
    this function, and unchanged by anything below it. This is purely a
    `--write`-time conversion applied to the staged bytes right before they
    are written, per Step 8's "write through the newline-preserving
    helpers": that requirement is to preserve the file's EXISTING style,
    not merely to avoid *translating* whichever style the write happens to
    use, so detection has to run before the convert-and-write.

    Reads the existing hub first via `read_text_preserving_newlines` (no
    universal-newline translation) -- the canonical file, named via
    `naming.hub_name`. Falls back to the first on-disk file
    `is_generated_index_file` matches when the hub does not exist yet (a
    shard can exist without a hub only in a transient state). Returns
    `"\\n"` when nothing generated exists at all -- there is no existing
    convention to preserve, so a first-ever `--write` is free to pick
    either, and `\\n` is what `build_index_files` already renders.
    """
    hub_path = backlog_dir / naming.hub_name
    candidate = hub_path if hub_path.exists() else None
    if candidate is None:
        for path in _list_disk_generated_files(backlog_dir, archive_dir, naming):
            candidate = path
            break
    if candidate is None:
        return "\n"
    content = read_text_preserving_newlines(candidate)
    crlf_count = content.count("\r\n")
    lf_count = content.count("\n") - crlf_count
    return "\r\n" if crlf_count >= lf_count else "\n"

# --------------------------------------------------------------------------
# Atomic multi-file write
# --------------------------------------------------------------------------


class IncompleteRollback(OSError):
    """A write failed and at least one file could not be put back. `unrestored` lists those files."""

    def __init__(self, cause: OSError, unrestored: list):
        super().__init__(f"{cause}. These files could not be restored: {', '.join(map(str, unrestored))}")
        self.unrestored = unrestored


def write_failure_message(exc: OSError) -> str:
    """The line a generator prints when `_atomic_write_files` raises."""
    if isinstance(exc, IncompleteRollback):
        return f"Error: write failed and was not fully rolled back: {exc}"
    path = getattr(exc, "filename", None) or "unknown path"
    return f"Error: write failed and was rolled back ({path}): {exc}"


def _backup(path: Path) -> tuple | None:
    """The bytes and permission mode of `path`, or None when there is no file."""
    if not path.exists():
        return None
    return path.read_bytes(), stat.S_IMODE(path.stat().st_mode)


def _put_back(path: Path, backup: tuple | None) -> None:
    """Return `path` to what `backup` holds: its bytes and mode, or no file."""
    if backup is None:
        if path.exists():
            remove_retrying(path)
        return
    data, mode = backup
    with contextlib.suppress(OSError):  # the file may be gone; if it cannot be written, the write says so
        os.chmod(path, stat.S_IREAD | stat.S_IWRITE)  # a read-only file refuses a write
    write_bytes_retrying(path, data)
    os.chmod(path, mode)


def _roll_back(staged: list, files_to_delete: list, backups: dict) -> tuple:
    """Put back every file the commit changed. Return the files that could not be put back, and
    the interrupt that arrived meanwhile, or None. Neither a refusal nor a second interrupt stops
    the other files. What changed is read from disk, so an interrupt between a change and the next
    line loses nothing: a file was replaced when its temp file is gone, and removed when it had
    content and is gone."""
    unrestored, interrupt = [], None
    candidates = [(final, tmp) for tmp, final in staged] + [(final, None) for final in files_to_delete]
    for final_path, tmp_path in candidates:
        try:
            if tmp_path is None:
                changed = backups[final_path] is not None and not final_path.exists()
            else:
                changed = not tmp_path.exists()
            if changed:
                _put_back(final_path, backups[final_path])
        except (OSError, KeyboardInterrupt, SystemExit) as exc:
            unrestored.append(final_path)
            if not isinstance(exc, OSError):
                interrupt = exc
    for tmp_path, _final in staged:
        discard_temp(tmp_path)
    return unrestored, interrupt


def _atomic_write_files(files_to_write: dict, files_to_delete: list) -> None:
    """Write every fresh file and remove every stale one as a single unit:
    hub and every shard together, or not at all.

    Phase 1 stages each new file's content into a temp file beside its
    final location (same directory, so the replace below is atomic on that
    file), with the mode of the file it replaces, or the umask default for a
    new one. Nothing that already exists is touched during staging. Backups
    of every final path this call is about to touch (write or delete) are
    captured before the commit phase begins. Phase 2 -- the commit -- replaces
    every staged file and then removes every stale file. A replace is atomic
    per file but cannot replace a file another process holds open, so a
    refused replace or delete is tried again. If it still raises, or an
    interrupt arrives, every change this call already committed is rolled
    back from the captured backups and every temp file is discarded -- so a
    mid-write failure leaves the prior on-disk state intact rather than a
    half-regenerated set where the hub lists shards that were never written.
    A file the roll-back cannot restore is named in `IncompleteRollback`.
    """
    staged = []  # (tmp_path, final_path)
    backups: dict = {}
    try:
        for final_path, content in files_to_write.items():
            final_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = final_path.with_name(f"{final_path.name}.{os.urandom(4).hex()}.tmp")
            with open(tmp_path, "x", encoding="utf-8", newline="") as f:  # a new file gets the umask default
                staged.append((tmp_path, final_path))  # before the write, so a failed one is discarded
                f.write(content)
            if final_path.exists():
                shutil.copymode(final_path, tmp_path)
        for final_path in [*(final for _tmp, final in staged), *files_to_delete]:
            backups[final_path] = _backup(final_path)
    except BaseException:  # nothing is replaced yet, so only the temp files are left to remove
        for tmp_path, _final in staged:
            discard_temp(tmp_path)
        raise

    try:
        for tmp_path, final_path in staged:
            replace_retrying(tmp_path, final_path)
        for final_path in files_to_delete:
            if final_path.exists():
                remove_retrying(final_path)
    except BaseException as exc:
        unrestored, interrupt = _roll_back(staged, files_to_delete, backups)
        if unrestored:
            if isinstance(exc, OSError) and interrupt is None:
                raise IncompleteRollback(exc, unrestored) from exc
            print(f"Error: the write was interrupted and these files could not be restored: "
                  f"{', '.join(map(str, unrestored))}", file=sys.stderr)  # no caller gets to say it
        if interrupt is not None:
            raise interrupt
        raise
