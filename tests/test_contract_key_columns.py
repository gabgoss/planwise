"""The `## Contract Keys` register reads the same on both plan paths.

The standard and the scaffolding Master Plan templates each carry the register,
and the scaffolding handler and the sprint scaffolder restate its columns. The
write-back copies a Master Plan row into a Sprint Plan by column position, so a
surface that keeps an older column list produces rows the reader misreads.
"""

import re
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
STANDARD = PLUGIN / "templates" / "master-plan.md"
SCAFFOLDING = PLUGIN / "templates" / "scaffolding-master-plan.md"
SPRINT = PLUGIN / "templates" / "sprint-plan.md"
HEADING = "## Contract Keys <!-- OPTIONAL -->"
COLUMN_LIST = re.compile(r"`(Key \\?\| Kind [^`\n]*)`")


def _register(path):
    text = path.read_text(encoding="utf-8")
    assert text.count(HEADING) == 1, path.name
    return text.split(HEADING, 1)[1].split("\n---\n", 1)[0].strip()


def _columns(line):
    return [cell.strip() for cell in line.replace("\\|", "|").strip().strip("|").split("|")]


def _header(path):
    return _columns(next(row for row in _register(path).splitlines() if row.startswith("| Key |")))


def test_both_master_plan_templates_carry_one_register():
    assert _register(SCAFFOLDING).replace("{ABBREV}", "{Abbrev}") == _register(STANDARD)


def test_the_sprint_plan_register_has_the_master_plan_columns():
    assert _header(SPRINT) == _header(STANDARD)


@pytest.mark.parametrize(
    "surface",
    [
        "handlers/plan-Part-2-GatherAndGenerate.md",
        "handlers/plan-scaffolding.md",
        "agents/sprint-scaffolder.md",
    ],
)
def test_a_restated_column_list_matches_the_template(surface):
    lists = COLUMN_LIST.findall((PLUGIN / surface).read_text(encoding="utf-8"))
    assert lists, f"{surface} names no Contract Keys column list"
    for columns in lists:
        assert _columns(columns) == _header(STANDARD), surface
