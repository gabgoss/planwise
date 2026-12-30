"""Whether a path names a file or a folder, for a path that a person typed into a plan.

The methods of ``Path`` raise on Linux when a name is longer than the file system allows, up to
Python 3.13. The functions of ``os.path``, and the methods of ``Path`` from Python 3.14, read every
error as absent. A reader would then take another file of the same name, report a correct path as
wrong, or pass over a file that it may not read. These functions read a name that cannot exist as
absent, and raise every other error.

``has_ending`` compares the name alone with the endings of a folder output, and looks at no disk.
"""

import errno
import os
import posixpath
import stat

_ABSENT = {errno.ENOENT, errno.ENOTDIR, errno.EBADF, errno.ELOOP, errno.ENAMETOOLONG}
_ABSENT_WINDOWS = {21, 123, 1921}  # a drive that is not ready, an invalid name, a link that cannot be resolved


def _mode(path) -> int:
    """The mode of ``path``, or 0 when nothing can stand there."""
    try:
        return os.stat(path).st_mode
    except ValueError:  # a null character in the name
        return 0
    except OSError as exc:
        if exc.errno in _ABSENT or getattr(exc, "winerror", None) in _ABSENT_WINDOWS:
            return 0
        raise


def exists(path) -> bool:
    return _mode(path) != 0


def is_file(path) -> bool:
    return stat.S_ISREG(_mode(path))


def is_dir(path) -> bool:
    return stat.S_ISDIR(_mode(path))


def has_ending(path, endings) -> bool:
    """The name of a file ends with one of these endings, such as `.d.ts`. `none` stands for a name without an ending, such as `Makefile` or `.env`."""
    name = posixpath.basename(path)
    return any(not posixpath.splitext(name)[1] if ending == "none" else name.endswith(ending) for ending in endings)
