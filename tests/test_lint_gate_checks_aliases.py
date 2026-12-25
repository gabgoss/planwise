"""Tests for the path-alias lint check in ``lint_gate_checks_aliases``.

Every plan tree is built under ``tmp_path`` with one task file. No alias name here
is like a real folder name in any case, because Windows resolves a name without
case and a Linux runner does not.
"""

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import lint_gate_checks_aliases as aliases_module
import lint_verification_gates as lint_module

NOTE = "# expect: 1"


def _findings(root: Path, gate: str, *, preamble: str = "", fence: tuple = (),
              directory: str = "") -> list:
    """Check 87 findings as ``(severity, message)`` for one task file that holds
    ``gate``. ``preamble`` is prose above the block, ``fence`` the lines of the block
    above the gate, and ``directory`` its declared working directory."""
    body = "".join(f"> {line}\n" for line in (*fence, f"{gate}   {NOTE}"))
    declared = f"**Working directory:** `{directory}`\n\n" if directory else ""
    path = root / "Session-01-Work" / "ABC-01-01-Task.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"# Task\n\n**Output:** `OUT/x.md`\n\n{preamble}\n\n## Verification Commands\n\n{declared}"
        f"> **After:** *(runner)*\n> ```bash\n{body}> ```\n",
        encoding="utf-8", newline="\n",
    )
    return [(f["severity"], f["message"]) for f in lint_module.lint_plan(root, execute=False) if f["check"] == 87]


def test_the_check_is_registered_once():
    assert [int(check.__name__.split("_")[1].removeprefix("check")) for check in aliases_module.CHECKS] == [87]
    for check in aliases_module.CHECKS:
        assert lint_module.CHECK_REGISTRY.count(check) == 1, check.__name__


@pytest.mark.parametrize("gate, severity, alias", [
    ("grep -c 'def parse' $SRV/parse.py", "ERROR", "$SRV"),
    ("grep -c 'def parse' ${SRV}/parse.py", "ERROR", "${SRV}"),
    ("grep -c 'def parse' {SRV}/parse.py", "ERROR", "{SRV}"),
    ("grep -c 'def parse' <SRV>/parse.py", "ERROR", "<SRV>"),
    ("grep -c 'def parse' SRV/parse.py", "WARNING", "SRV"),
    ("Grep pattern='def parse' path='SRV/parse.py' output_mode='count'", "WARNING", "SRV"),
])
def test_each_alias_spelling_names_the_alias(tmp_path, gate, severity, alias):
    [(found, message)] = _findings(tmp_path, gate)
    assert found == severity
    assert f"'{alias}' in " in message


@pytest.mark.parametrize("gate", [
    "Grep pattern='def parse' path='$SRV/parse.py' output_mode='count'",
    'Grep pattern=\'def parse\' path="$HOME/parse.py" output_mode=\'count\'',
])
def test_a_native_tool_expands_no_variable(tmp_path, gate):
    [(severity, message)] = _findings(tmp_path, gate)
    assert severity == "ERROR"
    assert "a native tool expands nothing" in message


@pytest.mark.parametrize("gate", [
    "grep -c 'def parse' -- SRV/parse.py",
    "wc -l SRV/parse.py",
    "python -B SRV/parse.py",
    "git -C sub diff --stat abc1234 -- SRV/parse.py",
    "git -C SRV/inner log --oneline",
    "wc -l < SRV/parse.py",
])
def test_the_operands_of_other_commands(tmp_path, gate):
    assert len(_findings(tmp_path, gate)) == 1


def test_a_legend_is_no_definition_a_shell_reads(tmp_path):
    found = _findings(tmp_path, "wc -l SRV/parse.py", preamble="Write-Set: `SRV` = `src/orchard/`")
    assert [severity for severity, _ in found] == ["WARNING"]


@pytest.mark.parametrize("name, sentence", [
    ("ORCHARD", "`ORCHARD` stands for `src/orchard`"),
    ("orch", "`orch` stands for `src/orchard`"),
    ("orch", "`$orch`: `src/orchard`"),
])
def test_a_long_or_lower_case_alias_the_task_file_defines(tmp_path, name, sentence):
    [(severity, message)] = _findings(tmp_path, f"wc -l {name}/parse.py", preamble=sentence)
    assert severity == "WARNING"
    assert f"'{name}' in " in message


def test_an_output_line_does_not_hide_an_alias(tmp_path):
    assert [severity for severity, _ in _findings(tmp_path, "wc -l OUT/x.md")] == ["WARNING"]


def test_one_finding_names_every_alias_of_a_line(tmp_path):
    [(_, message)] = _findings(tmp_path, "wc -l SRV/parse.py LIB/util.py")
    assert "'SRV' in " in message
    assert "'LIB' in " in message


@pytest.mark.parametrize("gate", [
    "grep -c 'def parse' {plugin_root}/scripts/x.py",
    "wc -l $LOCALAPPDATA/x",
    "wc -l $RUNNER_TEMP/x",
    "wc -l '$SRV/a.py'",
    "wc -l <scratchpad>/x.md",
    "wc -l docs/spec.md",
    "git diff abc1234 -- $PATHS",
    "for f in a b; do wc -l $f/x.py; done",
    "echo 'N/A'",
    "grep -c 'SRV/parse' docs/spec.md",
    "grep -c 'x' docs/spec.md > OUT/x.md",
])
def test_no_finding(tmp_path, gate):
    assert _findings(tmp_path, gate) == []


@pytest.mark.parametrize("gate", [
    "grep -c '> **After' SRV/x.md",
    "grep -c '>' SRV/x.md",
    "grep -ne 'x' SRV/x.md",
    "grep -c -f SRV/pats.txt docs/x.md",
    "grep -c --file=SRV/pats.txt docs/x.md",
    "ls docs | xargs grep -c 'x' SRV/x.md",
    "test -f SRV/x.md",
    "wc -l SRV/x.md 2>/dev/null",
    "wc -l SRV/x.md 2>&1 | tail -1",
])
def test_the_alias_is_read_past_quotes_options_and_wrappers(tmp_path, gate):
    [(_, message)] = _findings(tmp_path, gate)
    assert "'SRV' in " in message


@pytest.mark.parametrize("gate", [
    "ls docs | xargs grep -c 'N/A'",
    "find docs -exec grep -l 'I/O' {} +",
    "test \"$(cat docs/x.md)\" != 'N/A'",
    "grep -ne 'N/A' docs/spec.md",
    "wc -l docs/x.md > OUT/y.md",
    "wc -l docs/x.md &> OUT/y.md",
    "grep -c 'x' <<< 'N/A'",
])
def test_a_pattern_a_string_or_a_written_file_is_no_path(tmp_path, gate):
    assert _findings(tmp_path, gate) == []


def test_a_folder_entered_with_cd_draws_no_finding(tmp_path):
    (tmp_path / "sub" / "LIB").mkdir(parents=True)
    assert _findings(tmp_path, "cd sub && wc -l LIB/x.py") == []
    assert len(_findings(tmp_path, "wc -l LIB/x.py")) == 1


def test_a_declared_variable_draws_no_finding(tmp_path):
    assert _findings(tmp_path, "wc -l $SRV/parse.py", fence=("SRV=src/orchard",)) == []


def test_a_real_folder_draws_no_finding(tmp_path):
    (tmp_path / "API").mkdir()
    assert _findings(tmp_path, "wc -l API/parse.py") == []


def test_a_folder_under_the_git_directory_draws_no_finding(tmp_path):
    (tmp_path / "sub" / "plugins").mkdir(parents=True)
    assert _findings(tmp_path, "git -C sub diff --stat abc1234 -- plugins/x.py") == []


def test_a_folder_under_the_declared_directory_draws_no_finding(tmp_path):
    (tmp_path / "repo" / "PKG").mkdir(parents=True)
    assert _findings(tmp_path, "wc -l PKG/x.py", directory="repo") == []
    assert len(_findings(tmp_path, "wc -l PKG/x.py")) == 1
