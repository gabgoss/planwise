"""A read-only command never initializes a project from its Config Gate.

`doctor`, `list` and `token-saver status` only report. When no `config.yaml` exists, each one
points at `/planwise init` and stops. Initializing there writes a project structure that the
user did not ask for.
"""

import re
from pathlib import Path

HANDLERS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "handlers"
AUTO_INIT = "--auto-from"


def config_gate(name: str) -> str:
    """Return the Config Gate section of one handler, up to the next level-two heading."""
    text = (HANDLERS / name).read_text(encoding="utf-8")
    match = re.search(r"^## Config Gate[^\n]*\n(.*?)(?=^## )", text, re.MULTILINE | re.DOTALL)
    assert match, f"{name} has no Config Gate section"
    return match.group(1)


def token_saver_branches(gate: str) -> tuple[str, str]:
    """Return the not-found bullet for `status` and the bullet for every other form."""
    bullets = [line for line in gate.splitlines() if line.startswith("   - **")]
    status = [line for line in bullets if line.startswith("   - **`status`")]
    other = [line for line in bullets if line.startswith("   - **Any other form")]
    assert len(status) == 1 and len(other) == 1, "token-saver.md must split the not-found step by subcommand"
    return status[0], other[0]


def test_doctor_and_list_never_auto_init():
    for name in ("doctor.md", "list.md"):
        gate = config_gate(name)
        assert AUTO_INIT not in gate, name
        assert "/planwise init" in gate, name


def test_token_saver_status_stops_instead_of_auto_init():
    status, _ = token_saver_branches(config_gate("token-saver.md"))
    assert AUTO_INIT not in status
    assert "/planwise init" in status
    assert "**STOP**" in status


def test_token_saver_auto_inits_only_in_the_writing_branch():
    gate = config_gate("token-saver.md")
    _, other = token_saver_branches(gate)
    assert AUTO_INIT in other
    assert gate.count(AUTO_INIT) == 1
