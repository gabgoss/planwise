"""Tests for scripts/scaffold_confirm.py: the Scaffolding Write Confirmation block.

Source sizes are derived from measure_files' own ratio, so the bounds hold whatever the table says.
"""

from __future__ import annotations

import json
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


def _run(folder: Path, data, window=1_000_000):
    config = folder / "config.yaml"
    config.write_text(f"project:\n  name: fixture\ncontext:\n  context_window: {window}\n", encoding="utf-8")
    text = data if isinstance(data, str) else json.dumps(data)
    return subprocess.run([sys.executable, "-B", str(SCRIPT), "--config", str(config)], input=text,
                          capture_output=True, text=True, encoding="utf-8", check=False)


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
        "Total file count: 20 files",
        # The shared source counts once here and once in each sprint below.
        "FAN_OUT: S_src=200000 inline_estimate=400000 limit=400000 -> inline",
        "Next Action: Write Exec-LDG/LDG-Master-Plan.md",
    ]
    over = _run(tmp_path, _plan(tmp_path, own=60_000))
    assert over.stdout.splitlines()[5:] == [
        "FAN_OUT: S_src=220000 inline_estimate=440000 limit=400000 -> fan-out",
        "AGENT_FIT: S01 S_src=160000 estimate=374000 limit=400000 -> fits",
        "AGENT_FIT: S02 S_src=160000 estimate=374000 limit=400000 -> fits",
        "SCAFFOLD_UNITS: S01 U1 | 01 | 5 files",
        "SCAFFOLD_UNITS: S01 U2 | 02 | 5 files",
        "SCAFFOLD_UNITS: S01 U3 | close | 2 files",
        "SCAFFOLD_UNITS: S02 U1 | 01 | 5 files",
        "Next Action: Write Exec-LDG/LDG-Master-Plan.md",
    ]


@pytest.mark.parametrize(("sessions", "close", "expected"), [
    ([("01", 3), ("02", 3)], 2, [("01", 5), ("02", 5), ("close", 2)]),
    ([("01", 1), ("02", 1)], 2, [("01, 02", 8)]),
    ([("01", 1), ("02", 1), ("03", 4)], 2, [("01, 02", 6), ("03", 6), ("close", 2)]),
    ([("01", 9)], 1, [("01", 11), ("close", 1)]),
], ids=["twelve_files_split", "eight_is_one_unit", "sessions_grouped", "one_session_over_the_cap"])
def test_units_group_whole_sessions_under_the_cap(sessions, close, expected):
    assert scaffold_confirm.units(sessions, close) == expected


@pytest.mark.parametrize(("sources", "reference", "verdict"), [
    (172_999, 0, "fits"), (173_000, 100_000, "split"), (200_000, 173_000, "over"),
], ids=["under", "at_the_bound", "reference_alone_reaches_it"])
def test_the_fit_verdict(sources, reference, verdict):
    assert scaffold_confirm.fit_verdict(sources, reference, 400_000) == verdict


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
