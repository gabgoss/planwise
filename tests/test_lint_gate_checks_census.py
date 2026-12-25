"""Tests for the Change-Surface Census lint check in ``lint_gate_checks_census``.

The clean fixture is the census section of the shipped ``templates/task-file.md`` with its
slots filled, so it follows the template that writes these sections. Every tree is built
under ``tmp_path``.
"""

import re
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
sys.path.insert(0, str(PLUGIN / "scripts"))

import lint_gate_checks_census as census_module
import lint_verification_gates as lint_module

_TEMPLATE_FILLS = {
    "{file:line list, or 0}": "scripts/a.py:3",
    "{hits above, or the control id and its count}": "hits above",
    "{yes / no — reason}": "yes",
    "{test groups needing an explicit opt-out; construction sites that ship the change}": "tests/test_a.py",
}

# The 4-column table that the template wrote before it gained the Control column.
_OLD_HEADER = "| Surface | Search run | Hits | On Output line? |\n|---------|------------|------|-----------------|\n"
_HEADER = "| Surface | Search run | Hits | Control | On Output line? |\n|---|---|---|---|---|\n"
_HEADING = "### Change-Surface Census\n\n"


def _template_section() -> str:
    text = (PLUGIN / "templates" / "task-file.md").read_text(encoding="utf-8").replace("\r\n", "\n")
    start = text.index("### Change-Surface Census")
    return text[start:text.index("\n### ", start + 4) + 1]


def _filled_template() -> str:
    section = _template_section()
    for slot, value in _TEMPLATE_FILLS.items():
        section = section.replace(slot, value)
    return re.sub(r"\{[^{}]*\}", "name", section)


def _lint(root: Path, body: str, check: int = 93) -> list:
    path = root / "Session-01-Work" / "ABC-01-01-Sonnet-Work.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"# Task: ABC-01-01\n\n{body}\n", encoding="utf-8", newline="\n")
    return [f for f in lint_module.lint_plan(root, execute=False) if f["check"] == check]


def _messages(root: Path, body: str) -> list:
    return [f["message"] for f in _lint(root, body)]


def _table(row: str, lines: str = "", header: str = _HEADER) -> str:
    return f"{_HEADING}{header}{row}\n\n{lines}"


def _row(search: str, hits: str, control: str = "hits above") -> str:
    return f"| Callers | {search} | {hits} | {control} | yes |"


_S1 = "- S1: `Grep pattern='run_report' path='scripts' output_mode='content'`\n"
_C1 = "- C1: `Grep pattern='run_report' path='scripts/report.py' output_mode='count'`\n"


def test_the_filled_template_section_is_clean(tmp_path):
    section = _filled_template()
    assert "| Callers | S2 | scripts/a.py:3 | hits above | yes |" in section
    assert _messages(tmp_path, section) == []


def test_the_unfilled_template_section_is_clean(tmp_path):
    assert _messages(tmp_path, _template_section()) == []


def test_a_zero_row_with_a_defined_control_is_clean(tmp_path):
    section = _filled_template().replace("| S2 | scripts/a.py:3 | hits above |", "| S2 | 0 | C1, 3 |")
    assert "| S2 | 0 | C1, 3 |" in section
    assert _messages(tmp_path, section) == []


def test_a_nonzero_row_with_no_control_is_clean(tmp_path):
    assert _messages(tmp_path, _table(_row("S1", "4 files", "none"), _S1)) == []


def test_a_backslash_pipe_in_a_search_cell_warns(tmp_path):
    row = _row("`Grep pattern='run_report\\|run_all' path='scripts'`", "scripts/report.py:3")
    [finding] = _lint(tmp_path, _table(row))
    assert finding["message"].startswith("This Change-Surface Census")
    assert "backslash-pipe" in finding["message"]
    assert finding["severity"] == "WARNING"
    assert finding["command"] == row
    assert finding["file"] == "Session-01-Work/ABC-01-01-Sonnet-Work.md"


@pytest.mark.parametrize("hits", [
    "0", "0 hits", "**0**", "none at plan time", "no hits: new module", "No files found", "No matches found",
])
def test_a_zero_with_no_control_warns(tmp_path, hits):
    [message] = _messages(tmp_path, _table(_row("S1", hits), _S1))
    assert "records zero hits and names no control" in message


def test_a_control_id_that_no_list_line_defines_warns(tmp_path):
    [message] = _messages(tmp_path, _table(_row("S1", "0", "C2, 3"), _S1 + _C1))
    assert "names no control" in message


@pytest.mark.parametrize("control", ["C1, 0", "C1, 0 hits", "C1 = none", "control: the same pattern on report.py → 0"])
def test_a_control_that_returned_nothing_proves_nothing(tmp_path, control):
    [message] = _messages(tmp_path, _table(_row("S1", "0", control), _S1 + _C1))
    assert "names no control" in message


@pytest.mark.parametrize("control", ["C1", "C1, 10"])
def test_a_control_with_a_nonzero_or_no_count_is_accepted(tmp_path, control):
    assert _messages(tmp_path, _table(_row("S1", "0", control), _S1 + _C1)) == []


def test_the_word_control_in_another_cell_is_no_control(tmp_path):
    row = "| Access control callers | S1 | 0 (3 -> 1 after the move) | none | yes |"
    [message] = _messages(tmp_path, _table(row, _S1))
    assert "names no control" in message


@pytest.mark.parametrize("search", ["n/a: S02 adds the caller", "see ABC-S01-02", "the S3 bucket"])
def test_a_sprint_or_service_named_in_prose_is_not_a_search_id(tmp_path, search):
    assert _messages(tmp_path, _table(_row(search, "none", "n/a"))) == []


@pytest.mark.parametrize("search", ["S1, S2", "S1 and S2", "**S1** (names only)"])
def test_a_cell_of_ids_is_a_searched_row(tmp_path, search):
    lines = _S1 + _S1.replace("S1", "S2")
    [message] = _messages(tmp_path, _table(_row(search, "0", "none"), lines))
    assert "names no control" in message


@pytest.mark.parametrize("marker", ["* S1:", "1. S1:", "- `S1`:", "- **S1:**"])
def test_a_list_line_in_another_common_spelling_defines_its_id(tmp_path, marker):
    lines = _S1.replace("- S1:", marker)
    assert _messages(tmp_path, _table(_row("S1", "scripts/a.py:3"), lines)) == []


def test_a_census_outside_a_task_file_is_not_read(tmp_path):
    report = tmp_path / "Session-01-Work" / "Outputs" / "ABC-01-01-Report.md"
    report.parent.mkdir(parents=True)
    report.write_text(f"# Report\n\n{_table('| Callers | 4 |', header='| Class | Hits |' + chr(10) + '|---|---|' + chr(10))}",
                      encoding="utf-8", newline="\n")
    assert [f for f in lint_module.lint_plan(tmp_path, execute=False) if f["check"] == 93] == []


@pytest.mark.parametrize("control", ["control: the same pattern on report.py → 3", "Control run -> 3"])
def test_a_control_written_in_words_is_accepted(tmp_path, control):
    assert _messages(tmp_path, _table(_row("S1", "0", control), _S1)) == []


@pytest.mark.parametrize("hits", ["0.5 s", "10 files", "noneXisting.py:1"])
def test_a_figure_that_only_looks_like_a_zero_is_clean(tmp_path, hits):
    assert _messages(tmp_path, _table(_row("S1", hits), _S1)) == []


def test_a_row_with_no_search_is_not_a_searched_row(tmp_path):
    assert _messages(tmp_path, _table(_row("n/a: a later task adds it", "none", "n/a"))) == []


def test_an_undefined_search_id_warns(tmp_path):
    [message] = _messages(tmp_path, _table(_row("S9", "scripts/a.py:3"), _S1))
    assert "names S9, and no list line of the section defines it" in message


def test_a_list_line_with_no_search_call_defines_nothing(tmp_path):
    [message] = _messages(tmp_path, _table(_row("S1", "scripts/a.py:3"), "- S1: search for the callers\n"))
    assert "names S1" in message


def test_a_glob_list_line_defines_its_id(tmp_path):
    lines = "- S1: `Glob pattern='**/report.py' path='scripts'`\n"
    assert _messages(tmp_path, _table(_row("S1", "scripts/report.py"), lines)) == []


@pytest.mark.parametrize("header", [
    "| Surface | Search run | Result |\n|---|---|---|\n",
    "| Surface | Hits | On Output line? |\n|---|---|---|\n",
])
def test_a_table_with_no_search_or_hits_column_warns(tmp_path, header):
    [message] = _messages(tmp_path, _table("| Callers | 4 | yes |", header=header))
    assert "has no Search or Hits column" in message


def test_an_old_format_row_with_a_cell_alternation_earns_both_shapes(tmp_path):
    row = "| Callers | `Grep pattern='render_all\\(\\|render_core\\(' path='scripts'` | 0 hits | no |"
    messages = _messages(tmp_path, _table(row, header=_OLD_HEADER))
    assert ["backslash-pipe" in messages[0], "names no control" in messages[1]] == [True, True]


def test_a_row_that_check_8_reports_is_still_reported(tmp_path):
    body = _table(_row("`Grep pattern='render_all\\|render_core' path='scripts'`", "scripts/report.py:3"))
    assert [len(_lint(tmp_path, body, check=check)) for check in (8, 93)] == [1, 1]


def test_a_wrong_row_and_a_fenced_census_are_not_read(tmp_path):
    wrong = _table(_row("S9", "0") + " WRONG")
    fenced = "```markdown\n" + _table(_row("S9", "0")) + "```\n"
    assert _messages(tmp_path, wrong) == []
    assert _messages(tmp_path, fenced) == []


def test_the_section_ends_at_the_next_heading_of_its_level(tmp_path):
    body = f"{_HEADING}No census: the task adds nothing.\n\n### Schema Pin\n\n{_HEADER}{_row('S9', '0')}\n"
    assert _messages(tmp_path, body) == []


def test_only_the_first_table_of_the_section_is_read(tmp_path):
    body = _table(_row("S1", "scripts/a.py:3"), _S1) + f"\n{_HEADER}{_row('S9', '0')}\n"
    assert _messages(tmp_path, body) == []


def test_the_check_is_registered_once_with_the_linter_severity():
    [check] = census_module.CHECKS
    assert lint_module.CHECK_REGISTRY.count(check) == 1
    assert census_module.SEVERITY_WARNING == lint_module.SEVERITY_WARNING
