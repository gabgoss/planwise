"""Runs the node tests of the hooks from pytest, so CI sees a hook module that node cannot load.

Each `tests/hooks/*.test.ts` file runs under `node --test`. Nothing else in CI starts them, so a
hook module that node cannot load (a value import from a package node does not have, a syntax
node cannot strip, a `.tsx` file that no loader stub covers) would pass every Python test and fail only when the host loads it.

`node --test` with no file exits 0, so the empty list is refused before node starts.

The real test reads the bytes of the inputs the node tests read, so that `suite.py` selects this
module when one of them changes: every hook source, `hooks.json`, the plugin manifest and both
feedback scripts. The node tests read those files and no Python test opens them.

Not seen by this test: a lab module, a module that no node test loads, and the real code behind
a stub, such as the cards.

Node must be able to run TypeScript. Under CI a missing node, or one without type stripping, fails
the module. Elsewhere it skips with the reason (see `node_runtime.py`).
"""

import re
import shutil
import subprocess
from pathlib import Path

import node_runtime
import pytest
from node_runtime import usable_node

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugins" / "planwise"
NODE_TESTS = ROOT / "tests" / "hooks"
NODE_INPUTS = (
    PLUGIN / "hooks" / "hooks.json",
    PLUGIN / ".claude-plugin" / "plugin.json",
    PLUGIN / "scripts" / "atomic_replace.py",
    PLUGIN / "scripts" / "feedback_drafts.py",
    PLUGIN / "scripts" / "feedback_post.py",
    PLUGIN / "handlers" / "run.md",
    PLUGIN / "templates" / "orchestration.md",
)
TAIL_CHARS = 3000
NOT_OK = re.compile(r"^\s*not ok ", re.MULTILINE)
PASS_COUNT = re.compile(r"^# pass (\d+)$", re.MULTILINE)


def node_problems(node: str, files: list[Path]) -> list[str]:
    """The problems a `node --test` run over the files reports. An empty list is no problem."""
    if not files:
        return ["no node test file was given: `node --test` with no file exits 0 and proves nothing"]
    try:
        done = subprocess.run([node, "--test", "--test-reporter=tap", *(str(f) for f in files)], capture_output=True, text=True, encoding="utf-8", check=False, timeout=300)
    except subprocess.TimeoutExpired as err:
        return [f"node --test ran over 300 s: {err}"]
    out = done.stdout + done.stderr
    problems = []
    if done.returncode != 0:
        problems.append(f"node --test exited {done.returncode}")
    if NOT_OK.search(out):
        problems.append("node --test reported a `not ok` line")
    counted = PASS_COUNT.search(out)
    passed = int(counted.group(1)) if counted else 0
    if passed < len(files):
        problems.append(f"node --test passed {passed} tests for {len(files)} files")
    if problems:
        problems.append("end of the output:\n" + out[-TAIL_CHARS:])
    return problems


def _node_test_files() -> list[Path]:
    return sorted(NODE_TESTS.glob("*.test.ts"))


def test_every_node_hook_test_passes() -> None:
    node = usable_node()
    files = _node_test_files()
    assert files, f"no *.test.ts file under {NODE_TESTS}"
    # Read the bytes of what the node tests read, so that suite.py selects this module.
    inputs = [*files, *(p for p in sorted((PLUGIN / "hooks").rglob("*")) if p.is_file()), *NODE_INPUTS]
    for path in inputs:
        assert path.read_bytes(), f"{path} is empty"
    problems = node_problems(node, files)
    assert not problems, "\n".join(problems)


def test_a_hook_module_that_node_cannot_load_fails(tmp_path: Path) -> None:
    node = usable_node()
    shutil.copytree(PLUGIN / "hooks", tmp_path / "plugins" / "planwise" / "hooks")
    shutil.copytree(NODE_TESTS, tmp_path / "tests" / "hooks")
    test_file = tmp_path / "tests" / "hooks" / "build-plan.test.ts"
    # Only this test file runs on the copy: agent-guard.test.ts also needs .claude-plugin/plugin.json.
    assert node_problems(node, [test_file]) == []
    module = tmp_path / "plugins" / "planwise" / "hooks" / "build-plan.ts"
    module.write_bytes(b"import { update } from 'claude-code'\n" + module.read_bytes())
    problems = node_problems(node, [test_file])
    assert problems, "a module node cannot load passed"
    assert "ERR_MODULE_NOT_FOUND" in "\n".join(problems)


@pytest.mark.parametrize(("ext", "error"), [("tsx", "ERR_UNKNOWN_FILE_EXTENSION"), ("ts", None)])
def test_a_tsx_module_register_imports_fails(tmp_path: Path, ext: str, error: str | None) -> None:
    # The ts arm is the control: the same import of a .ts module loads, so the extension fails the tsx arm.
    node = usable_node()
    hooks = tmp_path / "plugins" / "planwise" / "hooks"
    shutil.copytree(PLUGIN / "hooks", hooks)
    shutil.copytree(NODE_TESTS, tmp_path / "tests" / "hooks")
    (hooks / f"probe-card.{ext}").write_bytes(b"export const probe = 1\n")
    register = hooks / "register.ts"
    register.write_bytes(f"import {{ probe }} from './probe-card.{ext}'\nvoid probe\n".encode() + register.read_bytes())
    problems = node_problems(node, [tmp_path / "tests" / "hooks" / "register-logic.test.ts"])
    if error is None:
        assert problems == []
    else:
        assert problems, f"a register.ts that imports a .{ext} module passed"
        assert error in "\n".join(problems)


def test_an_empty_file_list_fails() -> None:
    problems = node_problems("node", [])
    assert len(problems) == 1
    assert "no node test file" in problems[0]


@pytest.mark.parametrize("in_ci", [True, False])
def test_a_missing_node_fails_in_ci_and_skips_elsewhere(monkeypatch: pytest.MonkeyPatch, in_ci: bool) -> None:
    monkeypatch.setattr(node_runtime, "NODE", None)
    if in_ci:
        monkeypatch.setenv("CI", "true")
        expected = pytest.fail.Exception
    else:
        monkeypatch.delenv("CI", raising=False)
        expected = pytest.skip.Exception
    with pytest.raises(expected, match="node is not on PATH"):
        usable_node()
