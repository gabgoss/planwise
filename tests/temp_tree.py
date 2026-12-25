"""Temp folders for the test suite: one root per run, and a delete that works on a git repository.

`tests/` modules import `remove_tree`. The repo-root `conftest.py` calls `start_run` and `end_run`.

Why one root per run. A test folder used to sit directly in the system temp folder. On Windows a
leaked one stayed there for good, and `config_loader.find_config_upward()` lists every child of
every parent folder. Measured 2026-12-24 on a temp folder of 27,000 entries: 32 tests that call it
took 170 s, and 15 s with an empty temp folder.

Why one folder per xdist worker below it. The same walk accepts the `config.yaml` of any sibling
folder. With one folder for all workers, a test without a config of its own could read the config
that another worker's test had there at that moment, and then it failed.
"""

import contextlib
import os
import shutil
import stat
import sys
import tempfile
import time
from pathlib import Path

# Holds the run's root. A child process that finds it set, an xdist worker included, uses that root.
RUN_ROOT_VAR = "PLANWISE_TEST_TEMP_ROOT"
ROOT_PREFIX = "planwise-test-temp-"
# Set by pytest-xdist in each worker, such as `gw3`. A child process of a worker inherits it.
WORKER_VAR = "PYTEST_XDIST_WORKER"
# A run that was killed leaves its root behind. No run takes this long, so an older root is dead.
STALE_AFTER_S = 24 * 3600


def _force_remove(func, path, _exc):
    """Clear the read-only bit and try the failed call once more. Git marks its object files
    read-only, and Windows refuses to delete a read-only file."""
    os.chmod(path, stat.S_IWRITE)
    func(path)


def remove_tree(path) -> None:
    """Delete `path` and everything in it, read-only files included. Raises when a file stays.

    `shutil.rmtree(path, ignore_errors=True)` leaves every git repository on disk on Windows and
    reports nothing, so a test that builds one cleans up with this function instead.
    """
    if not os.path.lexists(path):
        return
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_force_remove)
    else:
        shutil.rmtree(path, onerror=_force_remove)


def stop_config_walk(tree) -> Path:
    """Mark `tree` as a checkout root, so the config walk of a lint or a loader stops there.

    A tree made in the run's shared temp folder would otherwise read a sibling test's
    `config.yaml`, because the walk looks one folder down from every parent. Call it on the
    test's own temp folder, before anything reads a config from inside it.
    """
    (Path(tree) / ".git").mkdir(exist_ok=True)
    return Path(tree)


def _base_folders(system_temp: Path) -> list:
    """Where a run's root may go, best first.

    On Windows that is beside the system temp folder, not in it: the config walk lists every
    parent, so a root inside a crowded temp folder would pay for the crowd. Elsewhere the parent
    of the temp folder is usually not writable, and the system empties the temp folder itself.
    """
    return [system_temp.parent, system_temp] if os.name == "nt" else [system_temp]


def _remove_stale(base: Path) -> None:
    limit = time.time() - STALE_AFTER_S
    for root in base.glob(ROOT_PREFIX + "*"):
        with contextlib.suppress(OSError):
            if root.stat().st_mtime < limit:
                remove_tree(root)


def _create_root(system_temp: Path) -> Path:
    bases = _base_folders(system_temp)
    for base in bases:
        _remove_stale(base)
        try:
            return Path(tempfile.mkdtemp(prefix=ROOT_PREFIX, dir=base)).resolve()
        except OSError:
            if base == bases[-1]:
                raise
    raise AssertionError("unreachable: the last base either returns or raises")


def start_run(environ=os.environ):
    """Point the temp folder of this process and its children at the run's root, or at the folder
    of its xdist worker in that root.

    Returns the root when this process created it and so must remove it, or None when it
    inherited one. Every returned or exported path is resolved: on Windows, TEMP can be an 8.3
    short path, and a test that compares it with a resolved path would see two spellings.
    """
    inherited = environ.get(RUN_ROOT_VAR)
    created = None
    if inherited and os.path.isdir(inherited):
        root = Path(inherited)
    else:
        created = root = _create_root(Path(tempfile.gettempdir()).resolve())
        environ[RUN_ROOT_VAR] = str(root)
    if environ.get(WORKER_VAR):
        root = root / environ[WORKER_VAR]
        root.mkdir(exist_ok=True)
    tempfile.tempdir = str(root)
    # tempfile reads TMPDIR first, then TEMP, then TMP. Windows programs read TEMP and TMP.
    always = ("TEMP", "TMP") if os.name == "nt" else ("TMPDIR",)
    for var in ("TMPDIR", "TEMP", "TMP"):
        if var in always or var in environ:
            environ[var] = str(root)
    return created


def end_run(root) -> None:
    """Remove a root that `start_run` created. A process that is still closing can hold a file for
    a moment, so this tries again for 2 s. A root that stays is removed by a run a day later."""
    if root is None:
        return
    for _ in range(10):
        try:
            remove_tree(root)
            return
        except OSError:
            time.sleep(0.2)
