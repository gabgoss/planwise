"""Replace, rename, move, remove and put back files, retrying a refusal that passes.

On Windows, a replace, rename or remove of a file that another process holds open
raises `PermissionError`. Every helper here retries that refusal, `REPLACE_ATTEMPTS`
times with `REPLACE_PAUSE` seconds between two tries, and then raises the last
one unchanged. A failed rename or replace moves nothing, so a retry cannot apply
a move twice. No other error is retried.
"""
import contextlib
import errno
import os
import shutil
import stat
import time
from pathlib import Path

REPLACE_ATTEMPTS = 6  # tries per operation; Windows refuses while another process holds a file open
REPLACE_PAUSE = 0.1  # seconds between two tries


def _retrying(operation) -> None:
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            operation()
            return
        except PermissionError:
            if attempt == REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(REPLACE_PAUSE)


def replace_retrying(src, dst) -> None:
    """`os.replace(src, dst)`, retried while it raises `PermissionError`."""
    _retrying(lambda: os.replace(src, dst))


def rename_retrying(src, dst) -> None:
    """`os.rename(src, dst)`, retried while it raises `PermissionError`."""
    _retrying(lambda: os.rename(src, dst))


def move_retrying(src, dst) -> None:
    """Rename `src` to `dst`, retried as `rename_retrying` does. Across two file systems a
    file is copied to a new `dst` and then deleted, as `_move_file_across` does. A folder or
    a link goes to `shutil.move`, which is never retried. The rename itself replaces a `dst`
    that is there on POSIX, so a caller that must not overwrite checks first."""
    try:
        rename_retrying(src, dst)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        if os.path.isfile(src) and not os.path.islink(src):
            _move_file_across(src, dst)
        else:
            shutil.move(os.fspath(src), os.fspath(dst))


def _stamp(path) -> tuple:
    """What tells a file apart from a later version of it."""
    info = os.stat(path)
    return info.st_ino, info.st_size, info.st_mtime_ns


def _remove_unchanged(path, stamp: tuple) -> None:
    """Remove `path`, unless it changed after `stamp` was read."""
    if _stamp(path) != stamp:
        raise OSError(errno.EBUSY, "the file changed while it was copied", os.fspath(path))
    os.remove(path)


def _move_file_across(src, dst) -> None:
    """Move a file to another file system. This call creates `dst` or fails, so it never
    overwrites, and it removes only the copy it made, and only while `src` is still there.
    A source that changes after the copy started is kept. A move that fails therefore leaves
    the file at `src`, and an `OSError` says so when the copy could not be removed."""
    copy_made = moved = False
    try:
        with open(src, "rb") as source, open(dst, "xb") as target:  # "x" fails when `dst` is there
            copy_made = True
            read = _stamp(src)
            shutil.copyfileobj(source, target)
            target.flush()
            os.fsync(target.fileno())  # the copy is on the disk before the source goes
        shutil.copystat(src, dst)
        _retrying(lambda: _remove_unchanged(src, read))  # every try looks again
        moved = True
    except OSError as exc:
        if copy_made and os.path.lexists(src):
            discard_temp(dst)
            copy_made = False  # dealt with here, so the message below stays true
            if os.path.lexists(dst):
                reason = f"{exc.strerror or exc}, and a copy is left at {os.fspath(dst)}"
                raise OSError(exc.errno, reason, os.fspath(src)) from exc
        raise
    finally:  # an interrupt leaves no half copy either
        if copy_made and not moved and os.path.lexists(src):
            discard_temp(dst)


def remove_retrying(path) -> None:
    """`os.remove(path)`, retried while it raises `PermissionError`."""
    _retrying(lambda: os.remove(path))


def write_bytes_retrying(path, data: bytes) -> None:
    """Write `data` over `path` in place, retried while it raises `PermissionError`. This puts a
    file back from a copy in memory: a reader that blocks a replace often lets a write through."""
    _retrying(lambda: Path(path).write_bytes(data))


def discard_temp(path) -> None:
    """Remove a file that will not land, a temporary one or a half-moved copy, without
    raising: the error that stopped the work is the one to report. The file may be gone
    already, read-only or still held."""
    with contextlib.suppress(OSError):  # a mode that cannot change must not stop the removal
        os.chmod(path, stat.S_IREAD | stat.S_IWRITE)  # Windows will not delete a read-only file
    with contextlib.suppress(OSError):
        remove_retrying(path)  # what refused the replace may still hold this file


def write_text_atomic(path, text: str) -> None:
    """Write `text` to `path` through a temporary sibling file, so a reader never sees half
    a file. Each call uses its own sibling name, so two writers cannot mix their bytes.
    Line endings are written as given. The permission mode of an existing `path` is kept,
    and a new file gets the umask default. On any failure the temporary file is removed
    and `path` keeps its bytes."""
    tmp = f"{os.fspath(path)}.{os.urandom(6).hex()}.tmp"
    created = replaced = False
    try:
        with open(tmp, "x", encoding="utf-8", newline="") as handle:  # fails rather than reuse a file
            created = True
            handle.write(text)
        if os.path.exists(path):
            shutil.copymode(path, tmp)
        replace_retrying(tmp, path)
        replaced = True
    finally:
        if created and not replaced:
            discard_temp(tmp)
