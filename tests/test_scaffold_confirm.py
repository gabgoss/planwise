"""Tests for scripts/scaffold_confirm.py: the Scaffolding Write Confirmation block.

Source sizes are derived from measure_files' own ratio, so the bounds hold whatever the table says.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import scaffold_confirm
from measure_files import measure_file

SCRIPT = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts" / "scaffold_confirm.py"


def _source(folder: Path, name: str, tokens: int) -> str:
    probe = folder / "probe.md"
    probe.write_text("x" * 100000, encoding="utf-8", newline="\n")
    ratio = measure_file(str(probe))["ratio"]
    path = folder / name
    path.write_text("x" * round(tokens * ratio), encoding="utf-8", newline="\n")
    return str(path)


def _run(folder: Path, data, window=1_000_000, flags=(), config_text=None):
    """The child's pipes default to cp1252, the Windows case, on every platform."""
    config = folder / "config.yaml"
    config.write_text(config_text or f"project:\n  name: fixture\ncontext:\n  context_window: {window}\n",
                      encoding="utf-8")
    text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
    done = subprocess.run([sys.executable, "-B", str(SCRIPT), "--config", str(config), *flags],
                          input=text.encode("utf-8"), capture_output=True, check=False,
                          env={**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"})
    return subprocess.CompletedProcess(done.args, done.returncode, done.stdout.decode("utf-8"),
                                       done.stderr.decode("utf-8"))


def _plan(folder: Path, shared=100_000, own=50_000):
    """Two sprints that share one reference source: one with two sessions of three tasks, one with one of two."""
    reference = _source(folder, "shared.md", shared)
    return {
        "plan": "Ledger (LDG)", "next": "Exec-LDG/LDG-Master-Plan.md",
        "sprints": [
            {"id": "S01", "primary": [_source(folder, "one.md", own)], "reference": [reference],
             "sessions": [{"id": "01", "tasks": 3}, {"id": "02", "tasks": 3}]},
            {"id": "S02", "primary": [_source(folder, "two.md", own)], "reference": [reference],
             "sessions": [{"id": "01", "tasks": 2}]},
        ],
    }


def test_a_fan_out_pass_prints_one_fit_line_per_sprint_and_every_unit(tmp_path):
    result = _run(tmp_path, _plan(tmp_path))
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "CONTEXT LOADED",
        "Plan: Ledger (LDG)",
        "Expected outputs: 1 Master Plan + 2 Execution Inputs + 2 Sprint Plans",
        "Per-sprint session count: S01: 2 sessions, S02: 1 sessions",
        "Total file count: 22 files",
        # The shared source counts once here and once in each sprint below.
        "FAN_OUT: S_src=200000 inline_estimate=400000 limit=400000 -> inline",
        "Next Action: Write Exec-LDG/LDG-Master-Plan.md",
    ]
    over = _run(tmp_path, _plan(tmp_path, own=60_000))
    assert over.stdout.splitlines()[5:] == [
        "FAN_OUT: S_src=220000 inline_estimate=440000 limit=400000 -> fan-out",
        "AGENT_FIT: S01 S_src=160000 estimate=374000 (overhead 54000 assumed) limit=400000 -> fits",
        "AGENT_FIT: S02 S_src=160000 estimate=374000 (overhead 54000 assumed) limit=400000 -> fits",
        "SCAFFOLD_UNITS: S01 U1 | 01 | none | 5 files",
        "SCAFFOLD_UNITS: S01 U2 | 02 | none | 5 files",
        "SCAFFOLD_UNITS: S01 U3 | close | Sprint Plan, Sprint Signoff | 2 files",
        # A sprint of one unit names its Sprint Plan, or no scaffolder fills it.
        "SCAFFOLD_UNITS: S02 U1 | 01 | Sprint Plan | 5 files",
        "Next Action: Write Exec-LDG/LDG-Master-Plan.md",
    ]


BOTH = ["Sprint Plan", "Sprint Signoff"]
NAMED = "Sprint Plan, Sprint Signoff"


@pytest.mark.parametrize(("sessions", "sprint_files", "expected"), [
    ([("01", 3), ("02", 3)], BOTH, [("01", "none", 5), ("02", "none", 5), ("close", NAMED, 2)]),
    ([("01", 1), ("02", 1)], BOTH, [("01, 02", NAMED, 8)]),
    ([("01", 1), ("02", 1), ("03", 4)], BOTH, [("01, 02", "none", 6), ("03", "none", 6), ("close", NAMED, 2)]),
    ([("01", 9)], ["Sprint Plan"], [("01", "none", 11), ("close", "Sprint Plan", 1)]),
], ids=["twelve_files_split", "eight_is_one_unit", "sessions_grouped", "one_session_over_the_cap"])
def test_units_group_whole_sessions_under_the_cap(sessions, sprint_files, expected):
    assert scaffold_confirm.units(sessions, sprint_files) == expected


@pytest.mark.parametrize(("sources", "reference", "verdict"), [
    (172_999, 0, "fits"), (173_000, 100_000, "split"), (200_000, 173_000, "over"),
], ids=["under", "at_the_bound", "reference_alone_reaches_it"])
def test_the_fit_verdict(sources, reference, verdict):
    assert scaffold_confirm.fit_verdict(sources, reference, 400_000, 54_000) == verdict


@pytest.mark.parametrize(("median", "printed"), [
    (70_000, "estimate=390000 (overhead 70000) limit=400000 -> fits"),
    (80_000, "estimate=400000 (overhead 80000) limit=400000 -> split"),
    (0, "estimate=374000 (overhead 54000 assumed) limit=400000 -> fits"),
], ids=["measured", "measured_at_the_bound", "a_range_of_0"])
def test_the_estimate_takes_the_measured_start_cost(tmp_path, median, printed):
    config = ("project:\n  name: fixture\ncontext:\n  context_window: 1000000\n  token_saver_session_start_range:\n"
              f"    min: {median}\n    median: {median}\n    max: {median}\n")
    lines = _run(tmp_path, _plan(tmp_path, own=60_000), config_text=config).stdout.splitlines()
    assert lines[6] == f"AGENT_FIT: S01 S_src=160000 {printed}"


def test_a_200k_window_takes_the_smaller_limit(tmp_path):
    result = _run(tmp_path, _plan(tmp_path, shared=10_000, own=30_000), window=200_000)
    assert "FAN_OUT: S_src=70000 inline_estimate=140000 limit=100000 -> fan-out" in result.stdout


@pytest.mark.parametrize("broken", ["not json", {"plan": "x", "next": "y", "sprints": []}, {"sprints": []}],
                         ids=["not_json", "no_sprint", "no_plan"])
def test_malformed_input_exits_2_with_nothing_printed(tmp_path, broken):
    result = _run(tmp_path, broken)
    assert (result.returncode, result.stdout) == (2, "")
    assert result.stderr.startswith("scaffold_confirm: ")


def test_a_source_that_is_not_there_exits_2(tmp_path):
    plan = _plan(tmp_path)
    plan["sprints"][0]["primary"] = [str(tmp_path / "absent.md")]
    assert _run(tmp_path, plan).returncode == 2


def test_a_forced_fan_out_prints_the_unit_rows_below_the_threshold(tmp_path):
    lines = _run(tmp_path, _plan(tmp_path), flags=["--force-fan-out"]).stdout.splitlines()
    assert lines[5] == "FAN_OUT: S_src=200000 inline_estimate=400000 limit=400000 -> fan-out (forced)"
    assert sum(line.startswith("AGENT_FIT: ") for line in lines) == 2
    assert sum(line.startswith("SCAFFOLD_UNITS: ") for line in lines) == 4


def test_a_non_ascii_path_and_name_survive_a_pipe_with_a_byte_order_mark(tmp_path):
    folder = tmp_path / "Jos\u00e9"
    folder.mkdir()
    plan = _plan(folder)
    plan["plan"] = "Caf\u00e9 \u2192 Ledger (LDG)"
    result = _run(tmp_path, "\ufeff" + json.dumps(plan, ensure_ascii=False))
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[1] == f"Plan: {plan['plan']}"


@pytest.mark.parametrize("config_text", ["context: max\n", "context:\n\tcontext_window: [1\n", "context:\n  context_window: .inf\n"],
                         ids=["scalar_context", "bad_yaml", "infinite_window"])
def test_a_broken_config_exits_2_without_a_traceback(tmp_path, config_text):
    result = _run(tmp_path, _plan(tmp_path), config_text=config_text)
    assert (result.returncode, result.stdout) == (2, ""), result.stderr
    assert result.stderr.startswith("scaffold_confirm: "), result.stderr
    assert "Traceback" not in result.stderr
