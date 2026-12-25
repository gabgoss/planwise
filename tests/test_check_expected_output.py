"""Tests for scripts/check_expected_output.py: Output tokens against the declared budget.

The Output sizes are derived from measure_files' own ratio, so the 110 % and
130 % cases hold whatever the tokenizer table says.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import check_expected_output
from measure_files import measure_file

SCRIPT = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts" / "check_expected_output.py"

TASK = """# Task: Topic

**Context subtotal:** ~20.0K (reads) + ~10.0K (output) + ~5.0K (working) = **~35K total**
"""


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _write(path: Path, text: str) -> str:
    path.write_text(text, encoding="utf-8", newline="\n")
    return str(path)


def _output_at(tmp_path: Path, tokens: int, name: str = "out.md") -> str:
    """An Output file that measure_files estimates at about ``tokens`` tokens."""
    probe = Path(_write(tmp_path / "probe.md", "x" * 100000))
    ratio = measure_file(str(probe), "opus")["ratio"]
    return _write(tmp_path / name, "x" * round(tokens * ratio))


def test_two_outputs_are_summed_against_the_one_figure(tmp_path):
    task = _write(tmp_path / "task.md", TASK)
    first = _output_at(tmp_path, 6000, "first.md")
    second = _output_at(tmp_path, 5000, "second.md")
    result = _run("--task", task, "--output", first, second, "--model", "opus")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "2 Output file(s): 11000 tokens against a declared 10000" in result.stdout
    # A repeated flag adds a file. It never replaces the earlier one.
    repeated = _run("--task", task, "--output", first, "--output", second, "--model", "opus")
    assert repeated.stdout == result.stdout
    # One part alone is under the figure.
    alone = _run("--task", task, "--output", _output_at(tmp_path, 5500, "alone.md"), "--model", "opus")
    assert alone.returncode == 1, alone.stdout + alone.stderr
    assert "1 Output file(s): 5500 tokens" in alone.stdout


def test_each_output_line_names_its_read_gate_level(tmp_path):
    task = _write(tmp_path / "task.md", TASK)
    small = _output_at(tmp_path, 6000, "small.md")
    large = _output_at(tmp_path, 23000, "large.md")
    result = _run("--task", task, "--output", small, large, "--model", "opus")
    assert f"{small}: 6000 tokens, Read gates OK" in result.stdout.splitlines()
    assert f"{large}: 23000 tokens, Read gates WARN" in result.stdout.splitlines()


def test_one_unreadable_output_of_two_exits_2(tmp_path):
    task = _write(tmp_path / "task.md", TASK)
    absent = str(tmp_path / "absent.md")
    result = _run("--task", task, "--output", _output_at(tmp_path, 11000), absent)
    assert result.returncode == 2
    assert f"cannot measure {absent}" in result.stderr
    assert result.stdout == ""


def test_positive_output_at_110_percent_exits_0(tmp_path):
    task = _write(tmp_path / "task.md", TASK)
    result = _run("--task", task, "--output", _output_at(tmp_path, 11000), "--model", "opus")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "within tolerance" in result.stdout


def test_mutation_output_at_130_percent_exits_1(tmp_path):
    # Breaks §1.4: a deviation above 20 % of the declared budget.
    task = _write(tmp_path / "task.md", TASK)
    result = _run("--task", task, "--output", _output_at(tmp_path, 13000), "--model", "opus")
    assert result.returncode == 1
    assert "review before the next dispatch" in result.stdout


def test_task_without_output_figure_exits_2(tmp_path):
    task = _write(tmp_path / "task.md", TASK.replace(" + ~10.0K (output)", ""))
    result = _run("--task", task, "--output", _output_at(tmp_path, 11000))
    assert result.returncode == 2
    assert "(output)" in result.stderr


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", *args],
        capture_output=True,
        check=True,
    )


def test_an_output_that_head_holds_is_not_compared(tmp_path):
    # A whole edited file is not what the task wrote, so its size says nothing about the figure.
    _git(tmp_path, "init", "-q")
    task = _write(tmp_path / "task.md", TASK)
    edited = _output_at(tmp_path, 9000, "edited.md")
    _git(tmp_path, "add", "edited.md")
    _git(tmp_path, "commit", "-q", "--no-verify", "-m", "base")
    new = _output_at(tmp_path, 2000, "new.md")
    result = _run("--task", task, "--output", new, edited, "--model", "opus")
    assert result.returncode == 2, result.stdout + result.stderr
    assert f"not compared: HEAD already holds {edited}" in result.stderr
    assert new not in result.stderr
    assert f"{edited}: 9000 tokens, Read gates OK" in result.stdout.splitlines()
    assert f"{new}: 2000 tokens, Read gates OK" in result.stdout.splitlines()
    assert "Output file(s)" not in result.stdout
    # A file that the repository does not hold is still compared.
    fresh = _run("--task", task, "--output", _output_at(tmp_path, 11000, "fresh.md"), "--model", "opus")
    assert fresh.returncode == 0, fresh.stdout + fresh.stderr


def test_a_repository_that_git_cannot_read_is_not_compared(tmp_path):
    # A broken repository is not the same answer as "this file is new".
    _write(tmp_path / ".git", "gitdir: nowhere\n")
    task = _write(tmp_path / "task.md", TASK)
    output = _output_at(tmp_path, 11000)
    result = _run("--task", task, "--output", output, "--model", "opus")
    assert result.returncode == 2, result.stdout + result.stderr
    assert f"git could not say whether HEAD holds {output}" in result.stderr
    assert "Output file(s)" not in result.stdout


def test_a_wrapped_subtotal_line_is_read():
    wrapped = (
        "**Context subtotal:** ~33.3K (reads) - ~5.2K (discount)\n"
        "                      + ~5.9K output = ~34.0K total\n"
    )
    assert check_expected_output.declared_budget(wrapped) == 5900
    # The wrap may fall between the figure and its word, after a trailing space.
    for word in ("output", "(output)"):
        split = f"**Context subtotal:** ~33.3K (reads) + ~5.9K \n                      {word} = ~39.2K total\n"
        assert check_expected_output.declared_budget(split) == 5900, word
    # The read stops at the end of the field, so a later line is never taken for the figure.
    for gap in ("\n", "**Measured:** today\n", "## Execution Steps\n", "> ~9.0K output\n"):
        text = "**Context subtotal:** ~33.3K (reads)\n" + gap + "~9.0K output\n"
        assert check_expected_output.declared_budget(text) is None, gap


def test_usage_errors_exit_2(tmp_path):
    assert _run().returncode == 2
    task = _write(tmp_path / "task.md", TASK)
    assert _run("--task", task, "--output", str(tmp_path / "absent.md")).returncode == 2
    assert _run("--task", str(tmp_path / "absent.md"), "--output", task).returncode == 2


def test_bare_output_figure_is_read_and_checked(tmp_path):
    # templates/task-file.md writes `~33.3K reads + ~5.9K output = ~39.2K`, with no parentheses.
    bare = "**Context subtotal:** ~33.3K reads + ~10.0K output = ~43.3K\n"
    assert check_expected_output.declared_budget(bare) == 10000
    task = _write(tmp_path / "task.md", bare)
    result = _run("--task", task, "--output", _output_at(tmp_path, 11000), "--model", "opus")
    assert result.returncode == 0, result.stdout + result.stderr
    result = _run("--task", task, "--output", _output_at(tmp_path, 13000), "--model", "opus")
    assert result.returncode == 1


def test_mutation_bare_output_without_a_tilde_figure_is_not_read():
    assert check_expected_output.declared_budget("**Context subtotal:** ~33.3K reads + 10.0K output\n") is None
    assert check_expected_output.declared_budget("**Context subtotal:** ~33.3K reads + ~10.0K outputs\n") is None


def test_declared_budget_reads_the_subtotal_line():
    assert check_expected_output.declared_budget(TASK) == 10000
    assert check_expected_output.declared_budget("~10.0K (output)\n") is None
