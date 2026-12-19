"""The one place of the node probe the tests share.

A test that runs TypeScript under node asks `usable_node()` for the executable. Node must be
able to run TypeScript (type stripping or transform). Under CI a missing node, or one without
type stripping, fails the caller. Elsewhere it skips with the reason.
"""

import os
import shutil
import subprocess
from typing import NoReturn

import pytest

NODE = shutil.which("node")


def _unusable(reason: str) -> NoReturn:
    if os.environ.get("CI"):
        pytest.fail(reason)
    pytest.skip(reason)


def usable_node() -> str:
    """The node executable, after a probe shows it can run TypeScript."""
    if NODE is None:
        _unusable("node is not on PATH")
    probe = subprocess.run([NODE, "-p", "process.features.typescript"], capture_output=True, text=True, encoding="utf-8", check=False)
    kind = probe.stdout.strip()
    if probe.returncode != 0 or kind not in ("strip", "transform"):
        _unusable(f"node cannot run TypeScript (process.features.typescript = {kind or probe.stderr.strip()!r})")
    return NODE
