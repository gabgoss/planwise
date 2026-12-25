"""Simulated OS errors that fail the test when they never fire, and a real locked folder.

A test that fakes an `OSError` with a patch proves nothing when the code under test never makes
the patched call: the patch sits unused and the test passes anyway. Measured 2026-12-24: the test
of an unreadable folder in the config walk patched `Path.is_file`, the walk had moved to
`os.path.isfile`, and the test still passed. So every simulated `OSError` in `tests/` goes through
a `SimulatedErrors` counter, and `tests/test_simulated_errors_use_helper.py` fails on one that
does not.

    with simulated_errors() as sim:                      # or the `simulated` pytest fixture
        def flaky(src, dst):
            if dst.name == "hub.md":
                raise sim.error(OSError("simulated replace failure"))
            return real(src, dst)
        ...
    # leaving the block fails the test when no simulated error was raised

    mock.patch.object(mod, "load", side_effect=sim.side_effect(PermissionError("denied")))

A tripwire, a patch that must never fire, says so with `simulated_errors(expect=0)`.
"""

import contextlib
import os
import shutil
import stat
import subprocess

# The mark `error` puts on each exception it counts. tools/reach_probe.py reads it, so the mutation
# audit can name a simulated error that skipped the counter, which no syntax-tree check can see
# when the error is passed around in a variable.
MARK = "__planwise_simulated__"

NEVER_RAISED = (
    "the simulated error was never raised: the code under test never made the patched call. "
    "Patch the call it makes, or pass expect=0 for a patch that must not fire"
)


class SimulatedErrors:
    """Counts the simulated errors a test raises. `raised` is the count so far."""

    def __init__(self, expect=None):
        self.expect = expect
        self.raised = 0

    def error(self, exc):
        """Count one simulated error and return it, for `raise sim.error(OSError(...))`."""
        self.raised += 1
        try:
            setattr(exc, MARK, True)
        except AttributeError:  # an exception class with __slots__ takes no attribute
            pass
        return exc

    def side_effect(self, exc):
        """A mock `side_effect` that raises `exc` (an exception or a class) on each call and counts it."""
        def effect(*_args, **_kwargs):
            raise self.error(exc() if isinstance(exc, type) else exc)
        return effect

    def problem(self):
        """The failure message for the count, or None when the count is right."""
        if self.expect is None:
            return None if self.raised else NEVER_RAISED
        if self.raised != self.expect:
            return f"expected {self.expect} simulated error(s), {self.raised} raised"
        return None

    def check(self):
        message = self.problem()
        if message:
            raise AssertionError(message)


@contextlib.contextmanager
def simulated_errors(expect=None):
    """Yield a `SimulatedErrors`. A clean exit checks its count. An exit by an exception does not,
    because that exception already fails the test. In a `unittest.TestCase`, use
    `sim = self.enterContext(simulated_errors())`."""
    sim = SimulatedErrors(expect)
    yield sim
    sim.check()


# ------------------------------------------------------------------ real lock

def _user():
    return os.environ.get("USERNAME") or os.environ.get("USER") or ""


def _icacls(*args):
    return subprocess.run(["icacls", *args], capture_output=True, text=True, check=False)


@contextlib.contextmanager
def locked_folder(path):
    """Deny this user the listing and the reading of the folder `path`. Yield True when the lock holds.

    POSIX: mode 0, which binds every user but root. Windows: an ACL entry that denies this user the
    listing, the traversal and the reading of the folder and of what it holds. The owner keeps the
    right to change the ACL, so the entry comes off again. Windows still answers a stat of a file in
    the folder (the bypass-traverse right), so `os.path.isfile` there reads True and only an open
    fails, where Linux refuses the stat too.

    Yield False when the lock does not hold: a root user, or no `icacls`. The caller then simulates
    the error instead. The lock always comes off on exit, so the folder can be deleted.
    """
    path = os.fspath(path)
    if os.name == "nt":
        if shutil.which("icacls") is None or not _user():
            yield False
            return
        # RD and X only: a generic read right would also deny reading the ACL, and the entry
        # could not come off again.
        _icacls(path, "/deny", f"{_user()}:(OI)(CI)(RD,X)")
        try:
            yield _refused(path)
        finally:
            _icacls(path, "/remove:d", _user())
        return
    mode = stat.S_IMODE(os.stat(path).st_mode)
    os.chmod(path, 0)
    try:
        yield _refused(path)
    finally:
        os.chmod(path, mode or 0o755)


def _refused(path):
    try:
        os.listdir(path)
    except PermissionError:
        return True
    return False


def is_root():
    """True for a POSIX root user, which no file mode binds."""
    return hasattr(os, "geteuid") and os.geteuid() == 0
