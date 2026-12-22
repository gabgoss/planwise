"""A marker-less eval run must cost nothing.

`pytest -c evals/pytest.ini evals` with no `-m` collects the live-spend case
rows under `evals/cases/`. Each row must skip from inside its module-scoped
`scratch` fixture, before the fixture builds a scratch root. A skip in the
test body runs after fixture setup, so it still builds a scratch root and
copies the plugin subtree on every marker-less run.

This module runs the real case modules once, marker-less, in a child pytest
whose PATH starts with a recording stub `claude`, and counts two costs:

* scratch roots, counted by calls to `ScratchRoot.create` (a plugin wraps it),
  because the fixture teardown deletes the root, so a count of leftover
  `planwise-evals-*` folders reads 0 even when a root was built;
* transcript entries under the child's isolated home, which the stub writes
  on every call, the same folder `ScratchRoot.report_transcript_delta` counts.

The second test plants a body-level skip in a copy of the real tree and
proves the same checker fails there.
"""

from __future__ import annotations

import ast
import os
import platform
import re
import shutil
import site
import subprocess
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
EVALS = REPO / "evals"
CASES = EVALS / "cases"

CHILD_TIMEOUT_S = 120
FIXTURE_SKIP_REASON = "live-spend smoke rows"
CLI_SKIP_REASON = "`claude` CLI not found"
PLANT_ANCHOR = "not request.config.option.markexpr"
_CACHE_DIR_NAMES = ("__pycache__", ".pytest_cache")
_DROPPED_ENV = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "PLANWISE_EVAL_REQUIRE_CLI",
)

_STUB_PY = '''import pathlib
import sys
import uuid

with open({log!r}, "a", encoding="utf-8") as fh:
    fh.write("call " + " ".join(sys.argv[1:]) + "\\n")
entry = pathlib.Path({transcripts!r}) / ("stub-" + uuid.uuid4().hex)
entry.mkdir(parents=True)
print('{{"type": "result", "is_error": true, "result": "recording stub"}}')
sys.exit(1)
'''

_PROBE_PLUGIN = '''import pytest


def pytest_sessionstart(session):
    from harness.scratch import ScratchRoot

    original = ScratchRoot.__dict__["create"].__func__

    def create(cls, *args, **kwargs):
        with open({log!r}, "a", encoding="utf-8") as fh:
            fh.write("create\\n")
        return original(cls, *args, **kwargs)

    ScratchRoot.create = classmethod(create)
'''

_PLANTED_HOOK = '''

@pytest.hookimpl(tryfirst=True)
def pytest_runtest_call(item):
    # Planted by tests/test_eval_marker_less_spend.py: the old body-level skip.
    if not item.config.option.markexpr:
        pytest.skip("planted body-level skip")
'''


@dataclass
class Sandbox:
    env: dict
    stub: Path
    stub_log: Path
    create_log: Path
    transcripts: Path
    temp: Path
    work: Path


@dataclass
class Measurement:
    create_calls: int
    stub_calls: int
    transcript_delta: int
    residue: int
    junit_cases: int
    fixture_skips: int
    cli_skips: int
    returncode: int
    output: str


def _count_lines(path: Path) -> int:
    if not path.exists():
        return 0
    return len(path.read_text(encoding="utf-8").splitlines())


def _count_entries(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(1 for _ in path.iterdir())


def _write_stub(bin_dir: Path, log: Path, transcripts: Path) -> Path:
    """A `claude` on PATH that records each call and writes one transcript
    entry, so a call can never reach a real CLI and is always counted."""
    bin_dir.mkdir(parents=True)
    stub_py = bin_dir / "claude_stub.py"
    stub_py.write_text(
        _STUB_PY.format(log=str(log), transcripts=str(transcripts)),
        encoding="utf-8",
    )
    if os.name == "nt":
        stub = bin_dir / "claude.cmd"
        stub.write_text(
            f'@"{sys.executable}" -B "{stub_py}" %*\n', encoding="utf-8"
        )
    else:
        stub = bin_dir / "claude"
        stub.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" -B "{stub_py}" "$@"\n',
            encoding="utf-8",
        )
        stub.chmod(0o755)
    return stub


def _write_probe_plugin(probe_dir: Path, log: Path) -> None:
    probe_dir.mkdir(parents=True)
    (probe_dir / "_spend_probe.py").write_text(
        _PROBE_PLUGIN.format(log=str(log)), encoding="utf-8"
    )


def _child_env(bin_dir: Path, probe_dir: Path, home: Path, temp: Path) -> dict:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in _DROPPED_ENV and not k.startswith("PYTEST_")
    }
    env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
    env["HOME"] = str(home)
    env["USERPROFILE"] = str(home)
    for key in ("TEMP", "TMP", "TMPDIR"):
        env[key] = str(temp)
    # A user-site pytest stays importable after HOME moves.
    env.setdefault("PYTHONUSERBASE", site.getuserbase())
    env["PYTHONPATH"] = str(probe_dir)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _resolve_claude_like_conftest(env: dict) -> str | None:
    """The same branch as `_resolve_cli` in evals/conftest.py, run with the
    child's environment: PowerShell's Get-Command on Windows, `shutil.which`
    on POSIX."""
    if platform.system() == "Windows":
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "(Get-Command claude -ErrorAction SilentlyContinue).Source",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
            env=env,
        )
        return proc.stdout.strip() or None
    return shutil.which("claude", path=env["PATH"])


def _sandbox(tmp_path: Path) -> Sandbox:
    """Build the child's environment and prove that `claude` resolves to the
    stub before any child pytest starts, so no paid run can begin."""
    home = tmp_path / "home"
    transcripts = home / ".claude" / "projects"
    transcripts.mkdir(parents=True)
    temp = tmp_path / "temp"
    temp.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    stub_log = tmp_path / "stub-calls.log"
    create_log = tmp_path / "create-calls.log"
    stub = _write_stub(tmp_path / "bin", stub_log, transcripts)
    probe_dir = tmp_path / "probe"
    _write_probe_plugin(probe_dir, create_log)
    env = _child_env(tmp_path / "bin", probe_dir, home, temp)

    resolved = _resolve_claude_like_conftest(env)
    if resolved is None or not os.path.samefile(resolved, stub):
        pytest.fail(
            f"`claude` resolves to {resolved!r} in the child environment, not "
            f"the recording stub {stub}; refusing to start a child pytest"
        )
    return Sandbox(env, stub, stub_log, create_log, transcripts, temp, work)


def _case_modules(evals_dir: Path) -> list[Path]:
    return sorted((evals_dir / "cases").glob("eval_*.py"))


def _count_case_tests(evals_dir: Path) -> int:
    count = 0
    for module in _case_modules(evals_dir):
        tree = ast.parse(module.read_text(encoding="utf-8"))
        count += sum(
            1
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name.startswith("test_")
        )
    return count


def _cache_dirs(evals_dir: Path) -> set[str]:
    return {
        os.path.relpath(os.path.join(root, d), evals_dir)
        for root, dirs, _ in os.walk(evals_dir)
        for d in dirs
        if d in _CACHE_DIR_NAMES
    }


def _run_cases(evals_dir: Path, box: Sandbox, tag: str) -> Measurement:
    """Run the case modules marker-less in a child pytest and measure both
    spend counters, the leftover scratch roots and the junit report."""
    junit = box.work / f"{tag}-junit.xml"
    stub_before = _count_lines(box.stub_log)
    create_before = _count_lines(box.create_log)
    transcripts_before = _count_entries(box.transcripts)
    proc = subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "pytest",
            "-c",
            str(evals_dir / "pytest.ini"),
            str(evals_dir / "cases"),
            "-p",
            "no:cacheprovider",
            "-p",
            "_spend_probe",
            f"--junitxml={junit}",
        ],
        cwd=str(box.work),
        env=box.env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=CHILD_TIMEOUT_S,
        check=False,
    )
    output = proc.stdout + proc.stderr
    cases = fixture_skips = cli_skips = 0
    if junit.exists():
        for case in ET.parse(junit).getroot().iter("testcase"):
            cases += 1
            for skipped in case.iter("skipped"):
                message = (skipped.get("message") or "") + (skipped.text or "")
                fixture_skips += FIXTURE_SKIP_REASON in message
                cli_skips += CLI_SKIP_REASON in message
    return Measurement(
        create_calls=_count_lines(box.create_log) - create_before,
        stub_calls=_count_lines(box.stub_log) - stub_before,
        transcript_delta=_count_entries(box.transcripts) - transcripts_before,
        residue=len(list(box.temp.glob("planwise-evals-*"))),
        junit_cases=cases,
        fixture_skips=fixture_skips,
        cli_skips=cli_skips,
        returncode=proc.returncode,
        output=output,
    )


def _run_cases_resolved(evals_dir: Path, box: Sandbox, tag: str) -> Measurement:
    """`_run_cases`, run again once when the child's own CLI lookup failed.

    The parent has already proved that `claude` resolves to the stub. The
    child's `evals/conftest.py` repeats the lookup with a 10 s PowerShell
    timeout and reads a timeout as "no CLI", which skips each case module
    at collection. That is a slow start, not a cost reading, so it gets one
    more run before the counts are asserted.
    """
    m = _run_cases(evals_dir, box, tag)
    if m.cli_skips:
        m = _run_cases(evals_dir, box, f"{tag}-again")
    assert m.cli_skips == 0, (
        "the child's `claude` lookup failed twice although the parent "
        "resolved the stub; evals/conftest.py `_resolve_cli` allows 10 s\n"
        + m.output
    )
    return m


def _assert_zero_cost(m: Measurement) -> None:
    """The cost check both arms share: no scratch root built, no CLI call,
    no transcript entry, no leftover scratch root."""
    assert m.create_calls == 0, f"scratch roots built: {m.create_calls}\n{m.output}"
    assert m.stub_calls == 0, f"CLI calls: {m.stub_calls}\n{m.output}"
    assert m.transcript_delta == 0, f"transcript entries: {m.transcript_delta}"
    assert m.residue == 0, f"leftover scratch roots: {m.residue}"


def _plant_body_level_skip(tmp_path: Path) -> Path:
    """Copy the real evals tree and move its skip out of the fixture: cut the
    markexpr guard from each `scratch` fixture and skip at the call phase."""
    repo = tmp_path / "repo"
    evals_copy = repo / "evals"
    shutil.copytree(
        EVALS, evals_copy, ignore=shutil.ignore_patterns(*_CACHE_DIR_NAMES)
    )
    plugin = repo / "plugins" / "planwise"
    plugin.mkdir(parents=True)
    (plugin / "README.md").write_text("planted plugin copy\n", encoding="utf-8")

    for module in _case_modules(evals_copy):
        text = module.read_text(encoding="utf-8", newline="")
        tree = ast.parse(text)
        anchors = []
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name == "scratch":
                body = node.body
                if body and isinstance(body[0], ast.Expr) and isinstance(
                    getattr(body[0], "value", None), ast.Constant
                ):
                    body = body[1:]
                if (
                    body
                    and isinstance(body[0], ast.If)
                    and ast.unparse(body[0].test) == PLANT_ANCHOR
                ):
                    anchors.append(body[0])
        if len(anchors) != 1:
            pytest.fail(
                f"{module.name}: plant anchor not found -- re-derive from the "
                "real fixture"
            )
        lines = text.splitlines(keepends=True)
        guard = anchors[0]
        del lines[guard.lineno - 1 : guard.end_lineno]
        module.write_text("".join(lines), encoding="utf-8", newline="")

    conftest = evals_copy / "conftest.py"
    with conftest.open("a", encoding="utf-8") as fh:
        fh.write(_PLANTED_HOOK)
    return evals_copy


def test_marker_less_live_rows_build_no_scratch_root_and_call_no_cli(tmp_path):
    box = _sandbox(tmp_path)

    # Positive control: one call through the resolver moves both counters.
    subprocess.run(
        [str(box.stub), "--version"],
        env=box.env,
        capture_output=True,
        timeout=60,
        check=False,
    )
    assert _count_lines(box.stub_log) == 1
    assert _count_entries(box.transcripts) == 1

    expected_cases = _count_case_tests(EVALS)
    assert expected_cases >= 1, "no `def test_*` found under evals/cases"
    caches_before = _cache_dirs(EVALS)

    m = _run_cases_resolved(EVALS, box, "real")

    assert m.returncode == 0, m.output
    assert m.junit_cases == expected_cases, m.output
    assert m.fixture_skips == m.junit_cases, m.output
    assert m.cli_skips == 0, m.output
    _assert_zero_cost(m)
    assert _cache_dirs(EVALS) == caches_before


def test_zero_cost_check_fails_on_planted_body_level_skip(tmp_path):
    box = _sandbox(tmp_path)
    planted = _plant_body_level_skip(tmp_path)
    modules = len(_case_modules(planted))
    assert modules >= 1

    m = _run_cases_resolved(planted, box, "planted")

    assert m.returncode == 0, m.output
    assert m.junit_cases == _count_case_tests(planted), m.output
    assert m.cli_skips == 0, m.output
    assert m.create_calls == modules, m.output
    assert m.stub_calls == 0, m.output
    with pytest.raises(AssertionError):
        _assert_zero_cost(m)
    assert re.search(r"\d+ skipped", m.output), m.output
