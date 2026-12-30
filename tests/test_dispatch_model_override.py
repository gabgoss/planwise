"""Controls for scripts/dispatch_model_override.py (delegated reference §1.19 and §1.20)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts" / "dispatch_model_override.py"


def task_file(tmp_path: Path, agent: str = "Sonnet", subtotal: str | None = None,
              budget: str | None = None) -> Path:
    # The search for a config goes upward to the first folder with `.git`, so it never leaves `tmp_path`.
    (tmp_path / ".git").mkdir(exist_ok=True)
    if subtotal is None:
        subtotal = "~25.1K (reads: 4.6 + 20.5) + ~12.0K (output) + ~14.9K (working) = **~52K total**"
    lines = ["# Task: Sample", "", "**Task ID:** ABC-T01", f"**Agent:** {agent}"]
    if budget is not None:
        lines.append(f"**Token Budget:** {budget}")
    lines += ["", f"**Context subtotal:** {subtotal}", ""]
    path = tmp_path / "task.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-B", str(SCRIPT), *args],
                          capture_output=True, text=True, encoding="utf-8", check=False)


def test_positive_small_total_and_surface_keep_declared_model(tmp_path):
    # Live figure: init_project.py --doctor flagged ~16202 tokens on 2026-11-12.
    result = run(str(task_file(tmp_path)), "--surface-tokens", "16202", "--token-saver", "off")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "model: Sonnet"
    assert "MODEL FLOOR: inert for ABC-T01 Sonnet" in result.stdout
    # Header figures are multiplied by HEADER_DRIFT (2): 25.1K reads and 12.0K output.
    assert "inputs ~50.2K (header x2)" in result.stdout and "output ~24K (header x2)" in result.stdout
    # Sonnet has a 1M window: 1000K window minus 35K headroom.
    assert "safe budget ~965K" in result.stdout


BIG_SUBTOTAL = "~90.0K (reads: 90.0) + ~12.0K (output) + ~14.9K (working) = **~117K total**"


def test_mutation_total_above_165k_raises(tmp_path):
    # §1.19 trip point: the --doctor figure measured 2026-11-12 is ~16202 tokens.
    # Header figures 90.0K and 12.0K become 180K and 24K. 180K + 16.2K + 54K + 24K = 274.2K > 165K,
    # so the floor fires on a 200K-window model (Haiku 4.5).
    result = run(str(task_file(tmp_path, agent="Haiku 4.5", subtotal=BIG_SUBTOTAL)),
                 "--surface-tokens", "16202", "--token-saver", "off")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "model: Opus"
    assert "MODEL FLOOR: raised ABC-T01 Haiku 4.5→1M" in result.stdout
    assert "= ~274.2K > Haiku 4.5 safe budget ~165K" in result.stdout


def test_measured_figures_keep_the_old_172k_trip_point(tmp_path):
    # --input-k and --output-k are measured figures, so no factor applies:
    # 90.0K + 16.2K + 54K + 12.0K = 172.2K > 165K.
    result = run(str(task_file(tmp_path, agent="Haiku 4.5", subtotal=BIG_SUBTOTAL)),
                 "--surface-tokens", "16202", "--token-saver", "off",
                 "--input-k", "90", "--output-k", "12")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "model: Opus"
    assert "= ~172.2K > Haiku 4.5 safe budget ~165K" in result.stdout
    assert "(header" not in result.stdout


SMALL_HEADER = "~40.0K (reads: 40.0) + ~20.0K (output) + ~5.0K (working) = **~65K total**"


def test_header_estimate_doubling_raises_where_the_raw_figure_does_not(tmp_path):
    # The failing example. A 60K header estimate (40K reads, 20K output) with a 10K rule surface
    # projects 40 + 10 + 54 + 20 = 124K raw, which fits Haiku 4.5's 165K budget and keeps the model.
    # Measured runs came in at 2.1x to 2.3x the header, so the doubled figures project
    # 80 + 10 + 54 + 40 = 184K, above the budget, and the floor raises the model.
    raw = run(str(task_file(tmp_path, agent="Haiku 4.5", subtotal=SMALL_HEADER)),
              "--surface-tokens", "10000", "--token-saver", "off", "--input-k", "40", "--output-k", "20")
    assert raw.stdout.splitlines()[0] == "model: Haiku 4.5"
    assert "= ~124K <= Haiku 4.5 safe budget ~165K" in raw.stdout
    doubled = run(str(task_file(tmp_path, agent="Haiku 4.5", subtotal=SMALL_HEADER)),
                  "--surface-tokens", "10000", "--token-saver", "off")
    assert doubled.returncode == 0, doubled.stderr
    assert doubled.stdout.splitlines()[0] == "model: Opus"
    assert "= ~184K > Haiku 4.5 safe budget ~165K" in doubled.stdout


def test_measured_task_row_projects_above_the_200k_window(tmp_path):
    # A task declared for a 200K-window model: header estimate 119K (80K reads, 39K output) and a
    # 48K path-scoped rule surface. The 110K surface trigger does not fire. The doubled header
    # projects 160 + 48 + 54 + 78 = 340K, well above the 200K window, so the model is raised.
    subtotal = "~80.0K (reads: 80.0) + ~39.0K (output) = **~119K total**"
    result = run(str(task_file(tmp_path, agent="Haiku 4.5", subtotal=subtotal)),
                 "--surface-tokens", "48000", "--token-saver", "off")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "model: Opus"
    assert "= ~340K > Haiku 4.5 safe budget ~165K" in result.stdout


def test_sonnet_at_274k_keeps_its_1m_window(tmp_path):
    # The same 274.2K load fits Sonnet's 1M window, so the floor stays inert.
    result = run(str(task_file(tmp_path, subtotal=BIG_SUBTOTAL)), "--surface-tokens", "16202",
                 "--token-saver", "off")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "model: Sonnet"
    assert "MODEL FLOOR: inert for ABC-T01 Sonnet" in result.stdout


def test_bare_haiku_is_haiku_5_5_with_a_1m_window(tmp_path):
    result = run(str(task_file(tmp_path, agent="Haiku", subtotal=BIG_SUBTOTAL)),
                 "--surface-tokens", "16202", "--token-saver", "off")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "model: Haiku"
    assert "MODEL FLOOR: inert" in result.stdout


def test_haiku_4_5_spellings_and_fable_parse(tmp_path):
    result = run(str(task_file(tmp_path, agent="haiku-4.5", subtotal=BIG_SUBTOTAL)),
                 "--surface-tokens", "16202", "--token-saver", "off")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "model: Opus"
    result = run(str(task_file(tmp_path, agent="Fable", subtotal=BIG_SUBTOTAL)),
                 "--surface-tokens", "16202", "--token-saver", "off")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "model: Fable"


def test_mutation_surface_at_110k_alone_raises(tmp_path):
    # Breaks §1.19 step 3: a flagged surface of ~110K trips the floor by itself.
    subtotal = "~1.0K (reads: 1.0) + ~0.5K (output) + ~1.0K (working) = **~2K total**"
    result = run(str(task_file(tmp_path, agent="Haiku 4.5", subtotal=subtotal)),
                 "--surface-tokens", "110000", "--token-saver", "off")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "model: Opus"
    assert "MODEL FLOOR: raised" in result.stdout


def test_mutation_1m_exception_raises_to_opus(tmp_path):
    # Breaks §1.20: a 1M-exception flagged task on a 200K-window model under Token
    # Saver on goes to Opus/1M.
    path = task_file(tmp_path, agent="Haiku 4.5", budget="~210K (1M-exception: cost)")
    result = run(str(path), "--surface-tokens", "16202", "--token-saver", "on")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "model: Opus"
    assert "1M EXCEPTION: raised ABC-T01 Haiku 4.5→1M" in result.stdout


def test_1m_exception_inert_for_a_1m_window_model(tmp_path):
    path = task_file(tmp_path, budget="~240K (exception: 1M (cost))")
    result = run(str(path), "--surface-tokens", "16202", "--token-saver", "on")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "model: Sonnet"
    assert "1M EXCEPTION: inert for ABC-T01 Sonnet" in result.stdout


def test_template_cost_marker_raises_and_logs_the_1m_line(tmp_path):
    # templates/task-file.md writes the marker as `1M (cost)` inside `(exception: ...)`.
    path = task_file(tmp_path, agent="Haiku 4.5", budget="~240K (exception: 1M (cost))")
    result = run(str(path), "--surface-tokens", "16202", "--token-saver", "on")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "model: Opus"
    assert "1M EXCEPTION: raised ABC-T01 Haiku 4.5→1M" in result.stdout


def test_mutation_template_cost_marker_inert_when_token_saver_off(tmp_path):
    path = task_file(tmp_path, budget="~240K (exception: 1M (cost))")
    result = run(str(path), "--surface-tokens", "16202", "--token-saver", "off")
    assert result.stdout.splitlines()[0] == "model: Sonnet"
    assert "1M EXCEPTION" not in result.stdout


def test_mutation_template_none_marker_does_not_raise(tmp_path):
    path = task_file(tmp_path, budget="~40K (exception: none)")
    result = run(str(path), "--surface-tokens", "16202", "--token-saver", "on")
    assert result.stdout.splitlines()[0] == "model: Sonnet"
    assert "1M EXCEPTION" not in result.stdout


def test_template_paged_read_marker_keeps_the_paged_read_branch(tmp_path):
    path = task_file(tmp_path, budget="~40K (exception: paged-read (read))")
    result = run(str(path), "--surface-tokens", "16202", "--token-saver", "on")
    assert result.stdout.splitlines()[0] == "model: Sonnet"
    assert "paged-read required: ABC-T01 keeps Sonnet" in result.stdout
    assert "1M EXCEPTION" not in result.stdout


def test_bare_output_figure_parses_both_figures(tmp_path):
    # templates/task-file.md writes `~33.3K reads + ~5.9K output = ~39.2K`, with no parentheses.
    subtotal = "~33.3K reads + ~5.9K output = ~39.2K"
    result = run(str(task_file(tmp_path, subtotal=subtotal)), "--surface-tokens", "16202",
                 "--token-saver", "off")
    assert result.returncode == 0, result.stderr
    assert "inputs ~66.6K" in result.stdout and "output ~11.8K" in result.stdout


def test_mutation_bare_output_word_without_a_figure_exits_2(tmp_path):
    subtotal = "~33.3K reads + 5.9K output = ~39.2K"
    result = run(str(task_file(tmp_path, subtotal=subtotal)), "--surface-tokens", "16202",
                 "--token-saver", "off")
    assert result.returncode == 2


def test_1m_exception_inert_when_token_saver_off(tmp_path):
    path = task_file(tmp_path, budget="~210K (1M-exception: cost)")
    result = run(str(path), "--surface-tokens", "16202", "--token-saver", "off")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "model: Sonnet"
    assert "1M EXCEPTION" not in result.stdout


def test_read_reason_critical_logs_paged_read_and_keeps_model(tmp_path):
    # §1.20 Window != Readability: a read-reason Critical never raises.
    path = task_file(tmp_path, budget="Critical (read-reason, 30K-token file)")
    result = run(str(path), "--surface-tokens", "16202", "--token-saver", "on")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "model: Sonnet"
    assert "paged-read required: ABC-T01 keeps Sonnet" in result.stdout
    assert "1M EXCEPTION" not in result.stdout


def test_declared_opus_is_never_raised(tmp_path):
    result = run(str(task_file(tmp_path, agent="Opus", subtotal=BIG_SUBTOTAL)),
                 "--surface-tokens", "16202", "--token-saver", "off")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "model: Opus"
    assert "MODEL FLOOR: inert" in result.stdout


def measured_config(tmp_path: Path, context: str) -> None:
    folder = tmp_path / "planwise"
    folder.mkdir()
    (folder / "config.yaml").write_text(f"project:\n  name: fixture\n{context}", encoding="utf-8")


START_RANGE = "context:\n  token_saver_session_start_range:\n    min: {0}\n    median: {1}\n    max: {2}\n"


def test_a_measured_start_cost_replaces_the_assumed_one(tmp_path):
    measured_config(tmp_path, START_RANGE.format(61000, 70000, 82000))
    result = run(str(task_file(tmp_path)), "--surface-tokens", "10000", "--token-saver", "off",
                 "--input-k", "40", "--output-k", "20")
    assert result.returncode == 0, result.stderr
    assert "overhead ~70K + output ~20K = ~140K" in result.stdout
    assert "assumed" not in result.stdout


@pytest.mark.parametrize("context", [None, "", START_RANGE.format(0, 0, 0), "context: [\n"],
                         ids=["no_config", "no_range", "a_range_of_0", "an_unreadable_config"])
def test_a_start_cost_that_nobody_measured_is_printed_as_assumed(tmp_path, context):
    if context is not None:
        measured_config(tmp_path, context)
    result = run(str(task_file(tmp_path)), "--surface-tokens", "10000", "--token-saver", "off",
                 "--input-k", "40", "--output-k", "20")
    assert result.returncode == 0, result.stderr
    assert "overhead ~54K (assumed) + output ~20K = ~124K" in result.stdout


def test_doctor_report_input(tmp_path):
    report = tmp_path / "doctor.txt"
    report.write_text("Total always-on injected budget from flagged rules: ~16202 tokens\n", encoding="utf-8")
    result = run(str(task_file(tmp_path)), "--doctor-report", str(report), "--token-saver", "off")
    assert result.returncode == 0, result.stderr
    assert "plan-path rules ~16.2K" in result.stdout
    report.write_text("No overscoped rules found.\n", encoding="utf-8")
    result = run(str(task_file(tmp_path)), "--doctor-report", str(report), "--token-saver", "off")
    assert result.returncode == 0 and "plan-path rules ~0K" in result.stdout


def test_usage_errors_exit_2(tmp_path):
    assert run(str(tmp_path / "missing.md"), "--surface-tokens", "0", "--token-saver", "off").returncode == 2
    assert run(str(task_file(tmp_path)), "--token-saver", "off").returncode == 2
    no_subtotal = tmp_path / "bare.md"
    no_subtotal.write_text("**Agent:** Sonnet\n", encoding="utf-8")
    assert run(str(no_subtotal), "--surface-tokens", "0", "--token-saver", "off").returncode == 2
    assert run(str(task_file(tmp_path, agent="Gpt")), "--surface-tokens", "0",
               "--token-saver", "off").returncode == 2
    bad_report = tmp_path / "bad.txt"
    bad_report.write_text("nothing here\n", encoding="utf-8")
    assert run(str(task_file(tmp_path)), "--doctor-report", str(bad_report),
               "--token-saver", "off").returncode == 2
