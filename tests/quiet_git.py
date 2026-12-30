"""Git settings for the test suite: no background maintenance in a repository that a test builds.

The repo-root `conftest.py` calls `stop_background_maintenance` before any test runs.

Why. `git commit` ends by starting `git maintenance run --auto --detach`. That process outlives the
commit, and it holds `.git/objects/maintenance.lock` for a moment. A test that commits and then
compares the tree before and after a script can list the lock in one listing and not in the other.
It then fails on a file that the script never touched. Measured 2026-12-29: 3 of 4 pushes to `main`
failed this way on the Ubuntu job, in two different test modules, with git 2.56.1.
"""

import os

# Git reads its settings from numbered pairs of these variables, and every child process inherits
# them. A config file would not do: each test gets an empty home folder, and so no global config.
COUNT_VAR = "GIT_CONFIG_COUNT"
KEY_VAR = "GIT_CONFIG_KEY_{}"
VALUE_VAR = "GIT_CONFIG_VALUE_{}"
SETTING = ("maintenance.auto", "false")


def stop_background_maintenance(environ=os.environ) -> None:
    """Turn automatic maintenance off for every git process that this process or a child starts.

    The setting goes after the pairs that the caller already exports. An xdist worker or a child
    pytest inherits it, so a second call finds it as the last pair and adds nothing.
    """
    count = int(environ.get(COUNT_VAR) or 0)
    last = (environ.get(KEY_VAR.format(count - 1)), environ.get(VALUE_VAR.format(count - 1)))
    if count and last == SETTING:
        return
    environ[KEY_VAR.format(count)], environ[VALUE_VAR.format(count)] = SETTING
    environ[COUNT_VAR] = str(count + 1)
