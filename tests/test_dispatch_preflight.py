"""Tests for scripts/dispatch_preflight.py: the preflight set checks and the blind check."""

import io
import re
import shutil
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import dispatch_preflight as dp
import scaffold_plan as sp
from test_scaffold_plan import make_spec
from test_spawn_prompt import (  # noqa: F401  -- pytest takes the fixtures `built` and `run` from here
    built_fixture,
    run_fixture,
)


def _w(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# --- overlap ----------------------------------------------------------------


def _task(tmp_path, name, output_line):
    return _w(tmp_path / name, f"# Task\n\n**Output:** {output_line}\n\n## Objective\n")


def test_overlap_known_bad_fires(tmp_path, capsys):
    cand = _task(tmp_path, "c.md", "`scripts/a.py`, `tests/test_a.py` (new); `PIN_NAME` only")
    run = _task(tmp_path, "r.md", "`scripts\\a.py`; `docs/b.md`")
    assert dp.main(["overlap", "--candidate", str(cand), "--running", str(run)]) == 1
    out = capsys.readouterr().out
    assert "candidate output paths: 2" in out
    assert "  scripts/a.py" in out


def test_overlap_repaired_is_disjoint(tmp_path, capsys):
    cand = _task(tmp_path, "c.md", "`scripts/a.py`, `tests/test_a.py`")
    run = _task(tmp_path, "r.md", "`scripts/c.py`; `docs/b.md`")
    assert dp.main(["overlap", "--candidate", str(cand), "--running", str(run)]) == 0
    assert "disjoint" in capsys.readouterr().out


def test_output_paths_is_importable_and_skips_non_paths():
    assert dp.output_paths("**Output:** `a/b.md`, `NAME_ONLY`, `c.py`") == {"a/b.md", "c.py"}
    assert dp.output_paths("no output line here") is None


def test_overlap_missing_output_line_is_input_error(tmp_path):
    cand = _w(tmp_path / "c.md", "# Task with no output line\n")
    run = _task(tmp_path, "r.md", "`x.md`")
    assert dp.main(["overlap", "--candidate", str(cand), "--running", str(run)]) == 2


def test_overlap_without_running_is_disjoint(tmp_path, capsys):
    cand = _task(tmp_path, "c.md", "`scripts/a.py`")
    assert dp.main(["overlap", "--candidate", str(cand)]) == 0
    out = capsys.readouterr().out
    assert "running tasks: 0" in out
    assert "disjoint" in out


def test_overlap_without_running_still_checks_the_candidate(tmp_path, capsys):
    cand = _w(tmp_path / "c.md", "# Task with no output line\n")
    assert dp.main(["overlap", "--candidate", str(cand)]) == 2
    assert "no **Output:** line" in capsys.readouterr().out


def test_overlap_running_none_is_the_empty_set(tmp_path, capsys):
    cand = _task(tmp_path, "c.md", "`scripts/a.py`")
    assert dp.main(["overlap", "--candidate", str(cand), "--running", "none"]) == 0
    out = capsys.readouterr().out
    assert "running tasks: 0" in out
    assert "disjoint" in out


def test_overlap_running_none_ignores_case(tmp_path, capsys):
    cand = _task(tmp_path, "c.md", "`scripts/a.py`")
    assert dp.main(["overlap", "--candidate", str(cand), "--running", "NONE"]) == 0
    assert "running tasks: 0" in capsys.readouterr().out


def test_overlap_running_none_beside_a_path_is_input_error(tmp_path, capsys):
    cand = _task(tmp_path, "c.md", "`scripts/a.py`")
    run = _task(tmp_path, "r.md", "`docs/b.md`")
    assert dp.main(["overlap", "--candidate", str(cand), "--running", "none", str(run)]) == 2
    assert "cannot be combined" in capsys.readouterr().out


# A conditional split written inside one code span, after the unsplit path.
SPLIT_SPAN = (
    "`Outputs/X.md (or, when its split step fires, Xa.md plus Xb.md in the same folder, "
    "and no unsplit file)`"
)


def test_overlap_wrapped_split_span_reads_every_path(tmp_path, capsys):
    cand = _task(tmp_path, "c.md", SPLIT_SPAN)
    run = _task(tmp_path, "r.md", "`Outputs/Xa.md`")
    assert dp.main(["overlap", "--candidate", str(cand), "--running", str(run)]) == 1
    out = capsys.readouterr().out
    assert "candidate output paths: 3" in out
    assert "  Outputs/Xa.md" in out


def test_overlap_prose_before_the_path_in_a_span(tmp_path, capsys):
    cand = _task(tmp_path, "c.md", "`the file Outputs/X.md`")
    run = _task(tmp_path, "r.md", "`the file Outputs/X.md`")
    assert dp.main(["overlap", "--candidate", str(cand), "--running", str(run)]) == 1
    assert "  Outputs/X.md" in capsys.readouterr().out


def test_overlap_no_parsed_path_is_exit_two(tmp_path, capsys):
    cand = _task(tmp_path, "c.md", "the three consolidated files")
    run = _task(tmp_path, "r.md", "`docs/b.md`")
    assert dp.main(["overlap", "--candidate", str(cand), "--running", str(run)]) == 2
    out = capsys.readouterr().out
    assert "error: no output path parsed in" in out
    assert "disjoint" not in out


@pytest.mark.parametrize("value", ["none (read-only gates)", "**None**", "N/A", "`n/a`"])
def test_overlap_declared_none_is_the_empty_set(tmp_path, capsys, value):
    cand = _task(tmp_path, "c.md", value)
    run = _task(tmp_path, "r.md", "`docs/b.md`")
    assert dp.main(["overlap", "--candidate", str(cand), "--running", str(run)]) == 0
    assert "candidate output paths: 0" in capsys.readouterr().out


def test_overlap_longer_spelling_of_the_same_path_is_shared(tmp_path, capsys):
    cand = _task(tmp_path, "c.md", "`Outputs/X.md`")
    run = _task(tmp_path, "r.md", "`planwise/Plans/P/s/Outputs/X.md`")
    assert dp.main(["overlap", "--candidate", str(cand), "--running", str(run)]) == 1
    assert "  Outputs/X.md" in capsys.readouterr().out


@pytest.mark.parametrize("value,expected", [
    ("Outputs/X.md", {"Outputs/X.md"}),
    ("Modified files in scripts/", {"scripts/"}),
    ("MEMORY.md", {"MEMORY.md"}),
    ("In-place edits to `a/b.md` and Outputs/C.md", {"a/b.md", "Outputs/C.md"}),
    ("`a/b.md`; README.md stays as it is", {"a/b.md"}),
    ("none (Outputs/X.md stays as it is)", set()),
])
def test_write_targets_reads_a_path_written_without_a_code_span(value, expected):
    assert dp.write_targets(f"**Output:** {value}\n") == expected


def test_write_targets_reads_the_list_under_an_empty_output_line():
    text = "**Output:**\n- Scripts:\n  - `scripts/a.py`\n- Outputs/B.md\n\n## Objective\n- `not/this.md`\n"
    assert dp.write_targets(text) == {"scripts/a.py", "Outputs/B.md"}


def test_write_targets_reads_the_list_under_a_value_that_ends_in_a_colon():
    text = "**Output:** Two files edited in place:\n1. `a/help.md`\n2. `a/SKILL.md`\n\n---\n"
    assert dp.write_targets(text) == {"a/help.md", "a/SKILL.md"}


@pytest.mark.parametrize("value,expected", [
    ("`a/b.md` (new / updated)", {"a/b.md"}),
    ("**Outputs/A.md**.", {"Outputs/A.md"}),
    ("`a/b.md`; *docs/c.md*:", {"a/b.md", "docs/c.md"}),
    ("`python tools/gen.py --check` report in `Outputs/r.md`", {"Outputs/r.md"}),
    ("none. Writes Outputs/x.md", {"Outputs/x.md"}),
    ("None of the old files; writes Outputs/x.md", {"Outputs/x.md"}),
    ("none - read only", set()),
    ("`Outputs/X.md` in `Outputs/`", {"Outputs/X.md", "Outputs/"}),
    ("`config.yaml.template` and `scripts/loader.py` in `plugins/planwise/`",
     {"config.yaml.template", "scripts/loader.py"}),
    ("`scripts/a.py` plus the new `tests/` tree", {"scripts/a.py", "tests/"}),
])
def test_write_targets_review_cases(value, expected):
    assert dp.write_targets(f"**Output:** {value}\n") == expected


def test_write_targets_reads_past_a_blank_line_and_a_continuation_line():
    text = "**Output:** Two files:\n\n- `a/x.md`\n  and its copy `a/copy.md`\n\n- `a/y.md`\n\n## Objective\n- `not/this.md`\n"
    assert dp.write_targets(text) == {"a/x.md", "a/copy.md", "a/y.md"}


@pytest.mark.parametrize("folder,other,code", [
    ("Modified files in scripts/", "`scripts/a.py`", 1),
    ("`scripts/`", "`repo/scripts/a.py`", 1),
    ("`scripts/`", "`tools/a.py`", 0),
    ("`Outputs/`", "`Outputs/ABC-S01-01-02-Report.md`", 0),
])
def test_overlap_a_folder_output_covers_the_files_under_it(tmp_path, folder, other, code):
    cand = _task(tmp_path, "c.md", folder)
    run = _task(tmp_path, "r.md", other)
    assert dp.main(["overlap", "--candidate", str(cand), "--running", str(run)]) == code
    assert dp.main(["overlap", "--candidate", str(run), "--running", str(cand)]) == code


def test_write_targets_skips_prose_slash_words():
    assert dp.write_targets("**Output:** `a/b.md and/or c.md`") == {"a/b.md", "a/c.md"}


def test_write_targets_skips_abbreviations_and_versions():
    text = "**Output:** `a/b.md (new in 2.1, e.g. a table; i.e. one file).`"
    assert dp.write_targets(text) == {"a/b.md"}


# --- prereq -----------------------------------------------------------------


def _plan_tree(tmp_path, prereq_line):
    root = tmp_path / "Exec"
    for n in (1, 2, 3, 5, 7, 8):
        (root / f"Sprint-{n:02d}-X").mkdir(parents=True)
    plan = _w(root / "Sprint-07-X" / "plan.md", f"# Plan\n\n## Prerequisites\n\n{prereq_line}\n")
    return plan, root


def test_prereq_known_bad_fires(tmp_path, capsys):
    plan, root = _plan_tree(tmp_path, "**Prerequisite:** Sprints 01-03 ALL COMPLETE")
    assert dp.main(["prereq", "--sprint-plan", str(plan), "--sprint-folder", str(root)]) == 1
    out = capsys.readouterr().out
    assert "derived, not enumerated: [5, 8]" in out


def test_prereq_repaired_is_equal(tmp_path, capsys):
    plan, root = _plan_tree(tmp_path, "**Prerequisite:** Sprints 01-03, 05 and 08 ALL COMPLETE")
    assert dp.main(["prereq", "--sprint-plan", str(plan), "--sprint-folder", str(root)]) == 0
    out = capsys.readouterr().out
    assert "quantified lines with an enumeration: 1" in out
    assert "equal: every quantified enumeration matches its derived set" in out
    assert "not checked:" not in out


_OLD_PIN_NOTE = "note: --sprint-folder names this plan's own Sprint-NN folder"
_SCOPE_LINE = "scope: sprint-level prerequisite lines"


def test_prereq_own_sprint_folder_reads_the_plan_folder(tmp_path, capsys):
    # The Orchestration once told the orchestrator to pass the sprint's own folder.
    # Already scaffolded plans still hold that form, so it runs and says which folder it read.
    plan, _root = _plan_tree(tmp_path, "**Prerequisite:** Sprints 01-03, 05 and 08 ALL COMPLETE")
    (plan.parent / "Session-01-X").mkdir()
    assert dp.main(["prereq", "--sprint-plan", str(plan), "--sprint-folder", str(plan.parent)]) == 0
    out = capsys.readouterr().out
    assert _OLD_PIN_NOTE in out
    assert "sprint folders listed: 6" in out
    assert "equal: every quantified enumeration matches its derived set" in out


def test_prereq_own_sprint_folder_without_quantified_line_is_not_checked(tmp_path, capsys):
    plan, _root = _plan_tree(tmp_path, "**Prerequisite:** Sprint 03")
    (plan.parent / "Session-01-X").mkdir()
    assert dp.main(["prereq", "--sprint-plan", str(plan), "--sprint-folder", str(plan.parent)]) == 0
    out = capsys.readouterr().out
    assert _OLD_PIN_NOTE in out
    assert "sprint folders listed: 6" in out
    assert "not checked:" in out
    assert "equal:" not in out


def test_prereq_without_sprint_folder_derives_the_plan_folder(tmp_path, capsys):
    plan, _root = _plan_tree(tmp_path, "**Prerequisite:** Sprints 01-03 ALL COMPLETE")
    assert dp.main(["prereq", "--sprint-plan", str(plan)]) == 1
    out = capsys.readouterr().out
    assert "derived, not enumerated: [5, 8]" in out
    assert "note:" not in out


def test_prereq_without_sprint_folder_outside_a_sprint_folder_is_not_run(tmp_path, capsys):
    plan = _w(tmp_path / "Exec" / "plan.md", "# Plan\n\n## Prerequisites\n\n**Prerequisite:** all of S01\n")
    assert dp.main(["prereq", "--sprint-plan", str(plan)]) == 2
    out = capsys.readouterr().out
    assert "not run: the Sprint Plan is in no Sprint-NN folder" in out
    assert "equal:" not in out


def test_prereq_prints_the_scope_it_reads(tmp_path, capsys):
    plan, root = _plan_tree(tmp_path, "**Prerequisite:** Sprints 01-03, 05 and 08 ALL COMPLETE")
    assert dp.main(["prereq", "--sprint-plan", str(plan), "--sprint-folder", str(root)]) == 0
    assert _SCOPE_LINE in capsys.readouterr().out
    _w(plan, "# Plan\n")
    assert dp.main(["prereq", "--sprint-plan", str(plan)]) == 2
    assert _SCOPE_LINE in capsys.readouterr().out


def test_prereq_folder_without_own_sprint_is_not_run(tmp_path, capsys):
    # A folder that lists sprints but not this plan's own sprint is the wrong folder.
    plan, _root = _plan_tree(tmp_path, "**Prerequisite:** Sprints 01-03, 05 and 08 ALL COMPLETE")
    other = tmp_path / "Other"
    (other / "Sprint-01-X").mkdir(parents=True)
    assert dp.main(["prereq", "--sprint-plan", str(plan), "--sprint-folder", str(other)]) == 2
    out = capsys.readouterr().out
    assert "sprint folders listed: 1" in out
    assert "not run:" in out
    assert "equal:" not in out


def test_prereq_prior_restricts_to_lower_numbers(tmp_path):
    plan, root = _plan_tree(tmp_path, "**Prerequisite:** all prior sprints: Sprints 01-03 and 05")
    assert dp.main(["prereq", "--sprint-plan", str(plan), "--sprint-folder", str(root)]) == 0


def test_prereq_unquantified_line_is_not_checked(tmp_path, capsys):
    plan, root = _plan_tree(tmp_path, "**Prerequisite:** Sprint 03")
    assert dp.main(["prereq", "--sprint-plan", str(plan), "--sprint-folder", str(root)]) == 0
    out = capsys.readouterr().out
    assert "quantified lines with an enumeration: 0" in out
    assert "not checked: no quantified prerequisite line enumerates sprints" in out
    assert "equal:" not in out


def test_short_form_skips_task_id_segments():
    assert dp.enumerated_sprints("consumes RFH-S04-01 output") == set()
    assert dp.enumerated_sprints("consumes S04-01 output") == set()
    assert dp.enumerated_sprints("needs S04 and ES7") == {4, 7}


def test_short_form_range_expands():
    assert dp.enumerated_sprints("all of S01–S03") == {1, 2, 3}
    assert dp.enumerated_sprints("all of S01-S03") == {1, 2, 3}
    assert dp.enumerated_sprints("all of S01 to S03") == {1, 2, 3}
    assert dp.enumerated_sprints("Sprints 01 to 03") == {1, 2, 3}


@pytest.mark.parametrize("line,sprints", [
    ("Sprints 01, 02, and 04 COMPLETE", {1, 2, 4}),
    ("Sprints 01, 02, & 04 COMPLETE", {1, 2, 4}),
    ("Sprint-01 to Sprint-03 COMPLETE", {1, 2, 3}),
    ("Sprint 01 to Sprint 03 COMPLETE", {1, 2, 3}),
    ("Sprint-01 to Sprint-03, and 05", {1, 2, 3, 5}),
    ("Sprints 01 through 03", {1, 2, 3}),
    ("S01 through S03", {1, 2, 3}),
    ("Sprints 01, 02 and 04", {1, 2, 4}),
    ("Sprint-01 to PNT-S03-01", {1}),
    ("see Review-2030-01-15-Sprint-06-Part-2", {6}),
    ("Sprint-01–Sprint-03", {1, 2, 3}),
    ("Sprint 100", {100}),
    ("Sprints 001-003", {1, 2, 3}),
    ("Sprints 98 to 101", {98, 99, 100, 101}),
])
def test_sprint_list_is_read_whole(line, sprints):
    assert dp.enumerated_sprints(line) == sprints


@pytest.mark.parametrize("line,sprints", [
    ("Sprint-01 — Sprint-03 supplies the schema", {1, 3}),
    ("Sprint-01 - Sprint-03 supplies the schema", {1, 3}),
    ("Sprint-01, and 3 signoffs", {1}),
    ("Sprint-05, and 376 tests", {5}),
    ("Sprints 01, and 2030-01-15", {1}),
    ("Sprints 01, 02, and 2030-01-15", {1, 2}),
    ("Sprint 01 through 2030-01-15", {1}),
    ("Sprint 01 to 2030-01-15", {1}),
])
def test_sprint_list_stops_at_a_dash_a_count_or_a_date(line, sprints):
    assert dp.enumerated_sprints(line) == sprints


@pytest.mark.parametrize("line,sprints", [
    ("Sprints 01, 02 and 3 signoffs", {1, 2, 3}),
    ("Sprints 01, 02, and 3 signoffs", {1, 2, 3}),
    ("Sprints 01, 02, and 03 land first", {1, 2, 3}),
    ("Sprint-01 to 4 tasks", {1, 2, 3, 4}),
    ("Sprint-01 through 4 tasks", {1, 2, 3, 4}),
])
def test_sprint_list_takes_a_count_after_it_as_a_sprint(line, sprints):
    """A known limit: no sign tells the count from a sprint, and a dropped sprint would show nowhere."""
    assert dp.enumerated_sprints(line) == sprints


@pytest.mark.parametrize("listed", ["Sprints 01, 02, 03, and 05", "Sprint-01 to Sprint-03, and Sprint-05"])
def test_prereq_serial_comma_and_repeated_word_are_equal(tmp_path, listed):
    plan, root = _plan_tree(tmp_path, f"**Prerequisite:** all prior sprints: {listed}")
    assert dp.main(["prereq", "--sprint-plan", str(plan), "--sprint-folder", str(root)]) == 0


def test_prereq_short_range_known_bad_and_repaired(tmp_path):
    plan, root = _plan_tree(tmp_path, "**Prerequisite:** all of S01-S03 and S05")
    assert dp.main(["prereq", "--sprint-plan", str(plan), "--sprint-folder", str(root)]) == 1
    plan, root = _plan_tree(tmp_path / "b", "**Prerequisite:** all of S01-S03, S05 and S08")
    assert dp.main(["prereq", "--sprint-plan", str(plan), "--sprint-folder", str(root)]) == 0


def test_prereq_reads_only_the_prerequisites_section(tmp_path, capsys):
    plan, root = _plan_tree(tmp_path, "- **Prerequisite:** all prior sprints: Sprints 01-03 and 05")
    outside = (
        "\n## Cross-Sprint File Touches\n\n"
        "Every pair is ordered, so no pair runs concurrently. The S05 writer of each row opens with a"
        " prerequisite grep gate.\n"
        "\n## Change Log\n\n"
        "| Date | Change |\n|---|---|\n"
        "| 2026-11-20 | Every session re-estimated; the prerequisite total for Sprints 700K is final |\n"
    )
    _w(plan, plan.read_text(encoding="utf-8") + outside)
    assert dp.main(["prereq", "--sprint-plan", str(plan), "--sprint-folder", str(root)]) == 0
    out = capsys.readouterr().out
    assert "prerequisite lines: 1" in out
    assert "difference on:" not in out
    assert "equal: every quantified enumeration matches its derived set" in out


def test_prereq_without_prerequisites_section_is_not_run(tmp_path, capsys):
    plan, root = _plan_tree(tmp_path, "unused")
    _w(plan, "# Plan\n\n**Prerequisite:** Sprints 01-03, 05 and 08 ALL COMPLETE\n")
    assert dp.main(["prereq", "--sprint-plan", str(plan), "--sprint-folder", str(root)]) == 2
    out = capsys.readouterr().out
    assert "not run: no Prerequisites section" in out
    assert "equal:" not in out


def test_prereq_title_naming_prerequisites_is_not_the_section(tmp_path, capsys):
    # The title folds to a text that contains "prerequisites". A level-1 pick would read the whole plan.
    plan, root = _plan_tree(tmp_path, "unused")
    title = "# Sprint 07: PrerequisiteScope\n\n"
    section = "## Prerequisites <!-- REQUIRED -->\n\n- **Prerequisite:** all prior sprints: Sprints 01-03 and 05\n\n"
    log = "## Change Log\n\n| 2026-11-20 | the prerequisite total for all Sprints 700K is final |\n"
    args = ["prereq", "--sprint-plan", str(plan), "--sprint-folder", str(root)]
    _w(plan, title + section + log)
    assert dp.main(args) == 0
    assert "prerequisite lines: 1" in capsys.readouterr().out
    _w(plan, title + log)
    assert dp.main(args) == 2
    assert "not run: no Prerequisites section" in capsys.readouterr().out


def test_prereq_longer_heading_above_the_section_is_not_picked(tmp_path, capsys):
    plan, root = _plan_tree(tmp_path, "unused")
    other = "## Cross-Sprint Prerequisites\n\n- No prerequisite lists a sprint here.\n\n"
    section = "## Prerequisites <!-- REQUIRED -->\n\n- **Prerequisite:** Sprints 01-03 ALL COMPLETE\n"
    _w(plan, "# Plan\n\n" + other + section)
    assert dp.main(["prereq", "--sprint-plan", str(plan), "--sprint-folder", str(root)]) == 1
    assert "derived, not enumerated: [5, 8]" in capsys.readouterr().out


# --- fences -----------------------------------------------------------------


def test_unfenced_follows_the_commonmark_close_rule():
    lines = ["```", "~~~", "in fence", "~~~", "```", "out"]
    assert dp.unfenced(lines) == ["out"]
    assert dp.unfenced(["````", "```", "still in", "````", "out"]) == ["out"]
    assert dp.unfenced(["~~~", "x", "~~~ info", "y", "~~~", "out"]) == ["out"]
    assert dp.unfenced(["```py `x`", "not a fence"]) == ["```py `x`", "not a fence"]


def test_heading_inside_fence_is_not_a_section():
    text = "# R\n\n```\n~~~\n## Files Modified\n- `a/fake.md`\n~~~\n```\n"
    assert dp.section_lines(text, "Files Modified") is None
    assert dp.files_modified(text) == set()


# --- siblings ---------------------------------------------------------------

RECOVERY = """# Recovery

## Change Log

| Date | Step | Status |
|---|---|---|
| {date} | 1 | COMPLETE |

## Files Modified

- `plugins/x/references/shared.md`
- tests/test_other.py
"""


def _siblings_args(tmp_path, date, edit_lines):
    rec = _w(tmp_path / "rec.md", RECOVERY.format(date=date))
    edit = _w(tmp_path / "edit.txt", "\n".join(edit_lines) + "\n")
    return ["siblings", "--since", "2026-01-10", "--recoveries", str(rec), "--edit-set", str(edit)]


def test_siblings_known_bad_fires(tmp_path, capsys):
    args = _siblings_args(tmp_path, "2026-01-12", ["# sweep set", "repo/plugins/x/references/shared.md"])
    assert dp.main(args) == 1
    assert "  plugins/x/references/shared.md" in capsys.readouterr().out


def test_siblings_repaired_is_none(tmp_path, capsys):
    args = _siblings_args(tmp_path, "2026-01-12", ["repo/plugins/x/references/other.md"])
    assert dp.main(args) == 0
    assert "recoveries on or after 2026-01-10: 1" in capsys.readouterr().out


def test_siblings_closed_before_since_is_out_of_window(tmp_path, capsys):
    args = _siblings_args(tmp_path, "2026-01-01", ["plugins/x/references/shared.md"])
    assert dp.main(args) == 0
    assert "recoveries on or after 2026-01-10: 0" in capsys.readouterr().out


def test_siblings_recoveries_none_is_the_empty_set(tmp_path, capsys):
    edit = _w(tmp_path / "edit.txt", "plugins/x/references/shared.md\n")
    args = ["siblings", "--since", "2026-01-10", "--recoveries", "none", "--edit-set", str(edit)]
    assert dp.main(args) == 0
    assert "recoveries given: 0" in capsys.readouterr().out


def test_paths_meet_needs_a_component_boundary():
    assert dp.paths_meet("a/b/shared.md", "b/shared.md")
    assert not dp.paths_meet("a/b/unshared.md", "shared.md")


@pytest.mark.parametrize(
    ("line", "met"),
    [
        ("- plugins/planwise/scripts/feedback_post.py, handlers/feedback.md", "handlers/feedback.md"),
        ("- `plugins/planwise/scripts/feedback_post.py`, handlers/feedback.md", "handlers/feedback.md"),
        ("- plugins/planwise/handlers/feedback.md -- added the route question", "plugins/planwise/handlers/feedback.md"),
        ("- `plugins/planwise/scripts/feedback_post.py`, `handlers/feedback.md`", "handlers/feedback.md"),
        ("| handlers/feedback.md | +12/-0 |", "handlers/feedback.md"),
        ("- [the handler](plugins/planwise/handlers/feedback.md): two rows.", "plugins/planwise/handlers/feedback.md"),
        ("- **handlers/feedback.md:** added the route question", "handlers/feedback.md"),
        ('- "handlers/feedback.md".', "handlers/feedback.md"),
        ("- [handlers/feedback.md]", "handlers/feedback.md"),
    ],
)
def test_every_path_token_on_a_files_modified_line_is_read(line, met):
    text = f"## Files Modified\n\n{line}\n"
    edit = {"plugins/planwise/handlers/feedback.md"}
    assert dp.intersect(dp.files_modified(text), edit) == {met}


def test_bare_path_tokens_reads_a_bare_path_and_not_a_code_span_path():
    assert dp.bare_path_tokens("- plugins/x/a.md, and `plugins/x/b.md`") == {"plugins/x/a.md"}
    assert dp.bare_path_tokens("- `plugins/x/b.md`") == set()


def test_siblings_two_path_bullet_meets_the_second_path(tmp_path, capsys):
    rec = _w(
        tmp_path / "rec.md",
        "# Recovery\n\nDate: 2026-01-12\n\n## Files Modified\n\n"
        "- plugins/planwise/scripts/feedback_post.py, handlers/feedback.md\n",
    )
    edit = _w(tmp_path / "edit.txt", "plugins/planwise/handlers/feedback.md\n")
    args = ["siblings", "--since", "2026-01-10", "--recoveries", str(rec), "--edit-set", str(edit)]
    assert dp.main(args) == 1
    assert "  handlers/feedback.md" in capsys.readouterr().out


# --- decomposition ----------------------------------------------------------

MATRIX = """# Matrix

| Surface | Mode |
|---|---|
| S-run-sequential | one |
| S-run-delegated | two |
"""


def _decomp_args(tmp_path, output_text):
    m = _w(tmp_path / "matrix.md", MATRIX)
    o = _w(tmp_path / "out.md", output_text)
    return ["decomposition", "--matrix", str(m), "--output", str(o), "--heading-prefix", "S-"]


def test_decomposition_known_bad_lists_both_sides(tmp_path, capsys):
    out_text = "# Out\n\n## S-run-sequential\n\n## S-extra\n\n## Notes\n"
    assert dp.main(_decomp_args(tmp_path, out_text)) == 1
    out = capsys.readouterr().out
    assert "rows with no section: 1" in out and "  s-run-delegated" in out
    assert "sections with no row: 1" in out and "  s-extra" in out


def test_decomposition_repaired_is_empty_both_ways(tmp_path, capsys):
    out_text = "# Out\n\n## S-run-sequential\n\n## `S-run-delegated`\n\n## Notes\n"
    assert dp.main(_decomp_args(tmp_path, out_text)) == 0
    out = capsys.readouterr().out
    assert "decomposition rows: 2" in out and "output sections: 2" in out


# --- upstream ---------------------------------------------------------------

# One Required Context row of a real sprint sweep task, with its plan abbreviation replaced.
UPSTREAM_ROW = (
    "| 1 | the four session sweep Outputs (`Outputs/ABC-S04-01-10-CodeRowLedgerAndSessionSweep.md`, "
    "`Outputs/ABC-S04-02-09-DecisionRecordAndSweep.md`, `Outputs/ABC-S04-03-05-SessionSweep.md`, "
    "`Outputs/ABC-S04-04-05-SessionSweep.md`, each in its session folder) "
    "— their gate sections; the decision record is the second Output's first half "
    "| 20.4 (ceiling: the Outputs do not exist at authoring) | ~8.0K | the session readings |"
)
LIVE_FOUR = (
    "s1/Outputs/ABC-S04-01-10-CodeRowLedgerAndSessionSweep.md",
    "s2/Outputs/ABC-S04-02-09-DecisionRecord.md",
    "s3/Outputs/ABC-S04-03-05-SessionSweep.md",
    "s4/Outputs/ABC-S04-04-05-SessionSweep.md",
)


def _upstream_args(tmp_path, live_files, row=UPSTREAM_ROW, after=""):
    """Build a plan folder holding ``live_files`` and one task file; return the CLI argument list."""
    root = tmp_path / "plan"
    for rel in live_files:
        _w(root / rel, "# produced\n")
    task = _w(
        root / "s5" / "ABC-S04-05-06-Sonnet-Sweep.md",
        "# Task\n\n## Required Context\n\n| Priority | File | KiB | ~Tokens | Purpose |\n"
        f"|---|---|--:|--:|---|\n{row}\n\n## Objective\n\n{after}\n",
    )
    return ["upstream", "--candidate", str(task), "--plan-root", str(root)]


def test_upstream_drift_names_the_live_file(tmp_path, capsys):
    assert dp.main(_upstream_args(tmp_path, LIVE_FOUR)) == 1
    out = capsys.readouterr().out
    assert out.splitlines()[0] == "required-context output paths: 4"
    assert out.count("resolved: ") == 3
    assert (
        "drift: Outputs/ABC-S04-02-09-DecisionRecordAndSweep.md -> s2/Outputs/ABC-S04-02-09-DecisionRecord.md" in out
    )


def test_upstream_live_name_is_resolved(tmp_path, capsys):
    row = UPSTREAM_ROW.replace("DecisionRecordAndSweep", "DecisionRecord")
    assert dp.main(_upstream_args(tmp_path, LIVE_FOUR, row=row)) == 0
    out = capsys.readouterr().out
    assert "required-context output paths: 4" in out and out.count("resolved: ") == 4
    assert "drift" not in out and "missing" not in out


def test_upstream_absent_producer_is_missing(tmp_path, capsys):
    live = [p for p in LIVE_FOUR if "02-09" not in p]
    assert dp.main(_upstream_args(tmp_path, live)) == 1
    out = capsys.readouterr().out
    assert "missing: Outputs/ABC-S04-02-09-DecisionRecordAndSweep.md" in out
    assert "drift" not in out


def test_upstream_two_hits_are_ambiguous_and_never_picked(tmp_path, capsys):
    live = [*LIVE_FOUR, "s6/Outputs/ABC-S04-02-09-DecisionRecordDraft.md"]
    assert dp.main(_upstream_args(tmp_path, live)) == 1
    out = capsys.readouterr().out
    line = next(ln for ln in out.splitlines() if ln.startswith("ambiguous: "))
    assert "s2/Outputs/ABC-S04-02-09-DecisionRecord.md" in line
    assert "s6/Outputs/ABC-S04-02-09-DecisionRecordDraft.md" in line
    assert "drift" not in out


def test_upstream_zero_paths_is_clean(tmp_path, capsys):
    row = "| 1 | `../Sprint-Signoff.md` | 24.9 | ~9.8K | the anchors to run |"
    assert dp.main(_upstream_args(tmp_path, LIVE_FOUR, row=row)) == 0
    assert "required-context output paths: 0" in capsys.readouterr().out


def test_upstream_name_with_no_task_id_and_no_file_is_unresolved(tmp_path, capsys):
    row = "| 1 | `Outputs/notes.md` | 1 | ~1K | notes |"
    assert dp.main(_upstream_args(tmp_path, LIVE_FOUR, row=row)) == 1
    assert "unresolved: Outputs/notes.md" in capsys.readouterr().out


def test_upstream_path_beside_the_task_file_is_resolved(tmp_path, capsys):
    row = "| 1 | `Outputs/ABC-S04-05-01-Local.md` | 1 | ~1K | local |"
    live = [*LIVE_FOUR, "s5/Outputs/ABC-S04-05-01-Local.md", "s6/Outputs/ABC-S04-05-01-Local.md"]
    assert dp.main(_upstream_args(tmp_path, live, row=row)) == 0
    assert "resolved: Outputs/ABC-S04-05-01-Local.md" in capsys.readouterr().out


def test_upstream_same_basename_in_two_folders_is_ambiguous(tmp_path, capsys):
    row = "| 1 | `Outputs/notes.md` | 1 | ~1K | notes |"
    live = [*LIVE_FOUR, "s6/Outputs/notes.md", "s7/Outputs/notes.md"]
    assert dp.main(_upstream_args(tmp_path, live, row=row)) == 1
    assert "ambiguous: Outputs/notes.md -> s6/Outputs/notes.md, s7/Outputs/notes.md" in capsys.readouterr().out


def test_upstream_reads_only_the_required_context_section(tmp_path, capsys):
    row = "| 1 | `../Sprint-Signoff.md` | 24.9 | ~9.8K | the anchors to run |"
    after = "Write `Outputs/ABC-S04-09-09-Elsewhere.md` and see `Outputs/ABC-S04-*-Glob.md`."
    assert dp.main(_upstream_args(tmp_path, LIVE_FOUR, row=row, after=after)) == 0
    assert "required-context output paths: 0" in capsys.readouterr().out


def test_upstream_glob_and_placeholder_spans_name_no_one_file(tmp_path, capsys):
    row = "| 1 | `Outputs/ABC-S04-*-Sweep.md`, `Outputs/{ABBREV}-S01-01-01-X.md` | 1 | ~1K | globs |"
    assert dp.main(_upstream_args(tmp_path, LIVE_FOUR, row=row)) == 0
    assert "required-context output paths: 0" in capsys.readouterr().out


def test_upstream_unreadable_input_is_exit_two(tmp_path, capsys):
    args = _upstream_args(tmp_path, LIVE_FOUR)
    missing = ["upstream", "--candidate", str(tmp_path / "none.md"), "--plan-root", args[4]]
    assert dp.main(missing) == 2
    no_root = ["upstream", "--candidate", args[2], "--plan-root", str(tmp_path / "no-such-folder")]
    assert dp.main(no_root) == 2
    bare = _w(tmp_path / "bare.md", "# Task\n\n## Objective\n\n`Outputs/ABC-S04-02-09-X.md`\n")
    assert dp.main(["upstream", "--candidate", str(bare), "--plan-root", args[4]]) == 2
    assert "no Required Context section" in capsys.readouterr().out


def _project_tree(tmp_path, live_names):
    """A project with two plan folders; the task sits in ThisPlan and reads OtherPlan's Outputs."""
    plans = tmp_path / "planwise" / "Plans"
    folder = "planwise/Plans/OtherPlan/Sprint-01-A/Outputs"
    for name in live_names:
        _w(tmp_path / folder / name, "# produced\n")
    rows = "\n".join(
        f"| {n} | `{folder}/{name}` | 1 | ~1K | upstream |"
        for n, name in enumerate(("OTH-S01-01-01-result.md", "summary.md"), start=1)
    )
    task = _w(
        plans / "ThisPlan" / "s5" / "ABC-S04-05-06-Sonnet-Sweep.md",
        "# Task\n\n## Required Context\n\n| Priority | File | KiB | ~Tokens | Purpose |\n"
        f"|---|---|--:|--:|---|\n{rows}\n\n## Objective\n",
    )
    return ["upstream", "--candidate", str(task), "--plan-root", str(plans / "ThisPlan")]


def test_upstream_project_rooted_row_is_resolved(tmp_path, capsys):
    args = _project_tree(tmp_path, ("OTH-S01-01-01-result.md", "summary.md"))
    assert dp.main(args) == 0
    assert capsys.readouterr().out.count("resolved: ") == 2


def test_upstream_project_rooted_absent_row_is_missing(tmp_path, capsys):
    assert dp.main(_project_tree(tmp_path, ("summary.md",))) == 1
    out = capsys.readouterr().out
    assert "missing: planwise/Plans/OtherPlan/Sprint-01-A/Outputs/OTH-S01-01-01-result.md" in out
    assert out.count("resolved: ") == 1


def test_upstream_search_stops_at_the_project_root(tmp_path, capsys):
    # a linked worktree has the main checkout above it: a copy there is not this tree's file
    name = "OTH-S01-01-01-result.md"
    row_path = f"planwise/Plans/OtherPlan/Sprint-01-A/Outputs/{name}"
    _w(tmp_path / row_path, "# older copy above the project\n")
    project = tmp_path / "wt"
    _w(project / ".git", "gitdir: elsewhere\n")
    args = _project_tree(project, ())
    assert dp.main(args) == 1
    assert f"missing: {row_path}" in capsys.readouterr().out


def test_upstream_parent_relative_row_is_not_searched_up_the_tree(tmp_path, capsys):
    # the row is relative to the task folder, so a same-shaped file higher up is not it
    _w(tmp_path / "Outputs" / "ABC-S04-02-09-Elsewhere.md", "# produced\n")
    row = "| 1 | `../Outputs/ABC-S04-02-09-Elsewhere.md` | 1 | ~1K | elsewhere |"
    assert dp.main(_upstream_args(tmp_path, (), row=row)) == 1
    assert "missing: ../Outputs/ABC-S04-02-09-Elsewhere.md" in capsys.readouterr().out


# --- depends ----------------------------------------------------------------
# Every tree is the one the renderer writes for test_scaffold_plan's sample spec:
# session 1 task 02 depends on task 01, and each Recovery row starts PENDING.

SESSION_1 = "Sprint-01-LedgerCore/Session-01-ReadPath"
SESSION_2 = "Sprint-01-LedgerCore/Session-02-WritePath"
RECOVERY_1 = f"{SESSION_1}/QZX-S01-01-Recovery.md"
TASK_1_1 = f"{SESSION_1}/QZX-S01-01-01-Sonnet-ParseRows.md"
TASK_1_2 = f"{SESSION_1}/QZX-S01-01-02-Opus-IndexRows.md"
TASK_2_1 = f"{SESSION_2}/QZX-S01-02-01-Sonnet-WriteRows.md"


@pytest.fixture
def plan(tmp_path):
    files, _rec = sp.render_all(make_spec(), sp.DEFAULT_TEMPLATES)
    root = tmp_path / "plan"
    sp.write_tree(files, root)
    return root


def _rewrite(path: Path, pattern: str, replacement: str) -> None:
    """Replace one match, byte for byte, so the file keeps its line endings."""
    text, count = re.subn(pattern, lambda _m: replacement, path.read_bytes().decode("utf-8"), count=1)
    assert count == 1, pattern
    path.write_bytes(text.encode("utf-8"))


def _set_depends(root, task, value):
    _rewrite(root / task, r"\*\*Depends On:\*\*[^\r\n]*", f"**Depends On:** {value}")


def _set_status(root, step, status, recovery=RECOVERY_1):
    path = root / recovery
    row = re.search(rf"(?m)^(\| {step} \|[^|]*\|[^|]*\|) PENDING \|", path.read_bytes().decode("utf-8"))
    assert row, step
    _rewrite(path, re.escape(row.group(0)), f"{row.group(1)} {status} |")


def _depends(capsys, root, task):
    code = dp.main(["depends", "--candidate", str(root / task), "--plan-root", str(root)])
    return code, capsys.readouterr().out.splitlines()


def test_depends_pending_producer_stops(plan, capsys):
    code, out = _depends(capsys, plan, TASK_1_2)
    assert (code, out) == (1, ["depends-on entries: 1", "not-complete: 01 (PENDING)"])


def test_depends_complete_producer_passes(plan, capsys):
    _set_status(plan, 1, "COMPLETE")
    code, out = _depends(capsys, plan, TASK_1_2)
    assert (code, out) == (0, ["depends-on entries: 1", "complete: 01"])


def test_depends_no_producer(plan, capsys):
    assert _depends(capsys, plan, TASK_1_1) == (0, ["depends-on entries: 0"])


@pytest.mark.parametrize("value", ["", "None", "n/a", "- (parallel group; cross-sprint gate in Step 1)"])
def test_depends_empty_spellings_name_no_producer(plan, capsys, value):
    _set_depends(plan, TASK_1_2, value)
    assert _depends(capsys, plan, TASK_1_2) == (0, ["depends-on entries: 0"])


def test_depends_missing_line_names_no_producer(plan, capsys):
    _rewrite(plan / TASK_1_2, r"\*\*Depends On:\*\*[^\r\n]*\r?\n", "")
    assert _depends(capsys, plan, TASK_1_2) == (0, ["depends-on entries: 0"])


@pytest.mark.parametrize("value", ["1", "Task 01", "`01`", "01 (`RUN_BASE`; the row ledger)",
                                   "01 <!-- the parser -->", "**01**", "01, 01"])
def test_depends_same_session_spellings(plan, capsys, value):
    _set_depends(plan, TASK_1_2, value)
    code, out = _depends(capsys, plan, TASK_1_2)
    assert (code, out[0]) == (1, "depends-on entries: 1")
    assert out[1].startswith("not-complete: ")
    _set_status(plan, 1, "COMPLETE")
    code, out = _depends(capsys, plan, TASK_1_2)
    assert code == 0, out


@pytest.mark.parametrize("value", ["1-2", "1 to 2", "01–02", "Tasks 1 - 2"])
def test_depends_range_names_every_task_in_it(plan, capsys, value):
    _set_depends(plan, TASK_1_1, value)
    _set_status(plan, 1, "COMPLETE")
    code, out = _depends(capsys, plan, TASK_1_1)
    assert code == 1, out
    assert out[0] == "depends-on entries: 2"
    assert any(ln.startswith("not-complete: ") and ln.endswith("(PENDING)") for ln in out), out
    _set_status(plan, 2, "COMPLETE")
    assert _depends(capsys, plan, TASK_1_1)[0] == 0


@pytest.mark.parametrize("status", ["COMPLETE", "✅ COMPLETE", "**COMPLETE**", "COMPLETE (verified)", "Complete"])
def test_depends_completion_cells_that_pass(plan, capsys, status):
    _set_status(plan, 1, status)
    code, out = _depends(capsys, plan, TASK_1_2)
    assert code == 0, out


@pytest.mark.parametrize("status", ["NOT COMPLETE", "PARTIALLY COMPLETE", "INCOMPLETE", "PARTIAL",
                                    "IN_PROGRESS", "-"])
def test_depends_completion_cells_that_stop(plan, capsys, status):
    _set_status(plan, 1, status)
    code, out = _depends(capsys, plan, TASK_1_2)
    assert (code, out[1]) == (1, f"not-complete: 01 ({status})")


def test_depends_latest_attempt_row_wins(plan, capsys):
    _set_status(plan, 1, "PARTIAL")
    _rewrite(plan / RECOVERY_1, r"(?m)^\| 2 \|", "| 1 (attempt 2) | ParseRows | Sonnet | COMPLETE | - |\n| 2 |")
    code, out = _depends(capsys, plan, TASK_1_2)
    assert code == 0, out


def test_depends_missing_step_row(plan, capsys):
    _set_depends(plan, TASK_1_2, "07")
    code, out = _depends(capsys, plan, TASK_1_2)
    assert (code, out[1]) == (1, "not-complete: 07 (no step row)")


def test_depends_missing_recovery(plan, capsys):
    (plan / RECOVERY_1).unlink()
    code, out = _depends(capsys, plan, TASK_1_2)
    assert (code, out[1]) == (1, "not-complete: 01 (no Recovery)")


@pytest.mark.parametrize("value", ["cross-session: QZX-S01-01-02", "QZX-S01-01-02",
                                   "cross-sprint: `QZX-S01-01-02`"])
def test_depends_remote_producer(plan, capsys, value):
    _set_depends(plan, TASK_2_1, value)
    code, out = _depends(capsys, plan, TASK_2_1)
    assert (code, out[1]) == (1, "not-complete: QZX-S01-01-02 (PENDING)")
    _set_status(plan, 2, "COMPLETE")
    code, out = _depends(capsys, plan, TASK_2_1)
    assert (code, out[1]) == (0, "complete: QZX-S01-01-02")


def test_depends_meta_plan_id(plan, capsys):
    _set_status(plan, 2, "COMPLETE")
    meta = plan / "Sprint-01-Discovery" / "QZX-META-S01-01-Recovery.md"
    _w(meta, (plan / RECOVERY_1).read_text(encoding="utf-8"))
    _set_depends(plan, TASK_2_1, "cross-sprint: QZX-META-S01-01-02")
    code, out = _depends(capsys, plan, TASK_2_1)
    assert (code, out[1]) == (0, "complete: QZX-META-S01-01-02")


def test_depends_remote_producer_with_no_recovery_is_unresolved(plan, capsys):
    _set_depends(plan, TASK_2_1, "cross-session: QZX-S01-09-02")
    code, out = _depends(capsys, plan, TASK_2_1)
    assert code == 1
    assert out[1].startswith("unresolved: QZX-S01-09-02"), out


def test_depends_two_recoveries_of_one_name_are_ambiguous(plan, capsys):
    _set_status(plan, 2, "COMPLETE")
    _w(plan / "Archive" / "QZX-S01-01-Recovery.md", (plan / RECOVERY_1).read_text(encoding="utf-8"))
    _set_depends(plan, TASK_2_1, "cross-session: QZX-S01-01-02")
    code, out = _depends(capsys, plan, TASK_2_1)
    assert code == 1
    assert out[1].startswith("ambiguous: QZX-S01-01-02"), out


@pytest.mark.parametrize("value", ["01 and 02", "1 & 2", "QZX-S01-01-01 and QZX-S01-01-02"])
def test_depends_joined_entries_are_two_producers(plan, capsys, value):
    _set_depends(plan, TASK_2_1 if "QZX" in value else TASK_1_1, value)
    task = TASK_2_1 if "QZX" in value else TASK_1_1
    _set_status(plan, 1, "COMPLETE")
    code, out = _depends(capsys, plan, task)
    assert (code, out[0]) == (1, "depends-on entries: 2"), out
    _set_status(plan, 2, "COMPLETE")
    assert _depends(capsys, plan, task)[0] == 0


def test_depends_an_id_whose_abbreviation_is_a_word_is_not_split(plan, capsys):
    _set_depends(plan, TASK_2_1, "cross-session: AND-S01-09-02")
    code, out = _depends(capsys, plan, TASK_2_1)
    assert (code, out[1]) == (1, "unresolved: AND-S01-09-02 (no Recovery under the plan root)")


@pytest.mark.parametrize("value", ["the ledger audit", "cross-session: QZX-S01-01", "3-1", "{task numbers}"])
def test_depends_never_guesses(plan, capsys, value):
    _set_status(plan, 1, "COMPLETE")
    _set_depends(plan, TASK_1_2, value)
    code, out = _depends(capsys, plan, TASK_1_2)
    assert code == 1, out
    assert out[1].startswith("unresolved: "), out


@pytest.mark.parametrize("value", ["- (cross-sprint: QZX-S01-01-02 -- the index)",
                                   "- (see (also QZX-S01-01-02))",
                                   "- (reads QZX-S01-01-02-Index.md)"])
def test_depends_a_producer_inside_parentheses_is_checked(plan, capsys, value):
    _set_depends(plan, TASK_2_1, value)
    code, out = _depends(capsys, plan, TASK_2_1)
    assert (code, out) == (1, ["depends-on entries: 1", "not-complete: QZX-S01-01-02 (PENDING)"])
    _set_status(plan, 2, "COMPLETE")
    assert _depends(capsys, plan, TASK_2_1)[0] == 0


def test_depends_a_listed_task_does_not_hide_a_parenthesised_one(plan, capsys):
    _set_status(plan, 1, "COMPLETE")
    _set_depends(plan, TASK_1_2, "01 (+ cross-session: QZX-S01-09-02)")
    code, out = _depends(capsys, plan, TASK_1_2)
    assert code == 1, out
    assert out[2].startswith("unresolved: QZX-S01-09-02"), out


def test_depends_a_session_id_inside_parentheses_is_unresolved(plan, capsys):
    _set_depends(plan, TASK_2_1, "- (cross-session: QZX-S01-01 first)")
    code, out = _depends(capsys, plan, TASK_2_1)
    assert (code, out) == (1, ["depends-on entries: 1", "unresolved: cross-session: QZX-S01-01"])


def test_depends_a_note_after_the_label_is_not_a_target(plan, capsys):
    _set_depends(plan, TASK_2_1, "- (cross-sprint: consumes `parse()` from QZX-S01-01-02)")
    code, out = _depends(capsys, plan, TASK_2_1)
    assert (code, out) == (1, ["depends-on entries: 1", "not-complete: QZX-S01-01-02 (PENDING)"])
    _set_depends(plan, TASK_2_1, "- (cross-sprint: session-entry gate only)")
    assert _depends(capsys, plan, TASK_2_1) == (0, ["depends-on entries: 0"])


def test_depends_a_sprint_folder_target_inside_parentheses_is_unresolved(plan, capsys):
    _set_depends(plan, TASK_2_1, "- (cross-sprint: Sprint-01 COMPLETE)")
    code, out = _depends(capsys, plan, TASK_2_1)
    assert (code, out) == (1, ["depends-on entries: 1", "unresolved: cross-sprint: Sprint-01"])


@pytest.mark.parametrize("header", ["**Agent:** Opus | **Depends On:** 01", "**Depends on:** 01",
                                    "**Depends On**: 01"])
def test_depends_header_shapes_are_read(plan, capsys, header):
    _rewrite(plan / TASK_1_2, r"\*\*Depends On:\*\*[^\r\n]*", header)
    code, out = _depends(capsys, plan, TASK_1_2)
    assert (code, out) == (1, ["depends-on entries: 1", "not-complete: 01 (PENDING)"])


@pytest.mark.parametrize("header", ["**Depends On:**\n- 01\n- 02", "**Depends On:** 01,\n02"])
def test_depends_a_value_on_a_second_line_stops(plan, capsys, header):
    _set_status(plan, 1, "COMPLETE")
    _rewrite(plan / TASK_1_2, r"\*\*Depends On:\*\*[^\r\n]*", header)
    code, out = _depends(capsys, plan, TASK_1_2)
    assert code == 1, out
    assert "unresolved: the Depends On value runs onto the next line" in out


def test_depends_a_range_covers_lettered_steps(plan, capsys):
    _set_status(plan, 1, "COMPLETE")
    _set_status(plan, 2, "COMPLETE")
    _rewrite(plan / RECOVERY_1, r"(?m)^\| 2 \|", "| 1b | Extra | Opus | PENDING | - |\n| 2 |")
    _set_depends(plan, TASK_2_1, "1-2")
    _w(plan / SESSION_2 / "QZX-S01-02-Recovery.md", (plan / RECOVERY_1).read_text(encoding="utf-8"))
    code, out = _depends(capsys, plan, TASK_2_1)
    assert (code, out) == (1, ["depends-on entries: 3", "complete: 01", "not-complete: 01b (PENDING)",
                               "complete: 02"])


def test_depends_reads_only_the_header(plan, capsys):
    _set_depends(plan, TASK_1_2, "-")
    _rewrite(plan / TASK_1_2, r"(?m)^## Objective[^\r\n]*", "## Objective\n\n**Depends On:** 07")
    assert _depends(capsys, plan, TASK_1_2) == (0, ["depends-on entries: 0"])


def test_depends_crlf_files(plan, capsys):
    for rel in (TASK_1_2, RECOVERY_1):
        path = plan / rel
        path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    code, out = _depends(capsys, plan, TASK_1_2)
    assert (code, out[1]) == (1, "not-complete: 01 (PENDING)")


def test_depends_unreadable_input_is_exit_two(plan, capsys):
    assert _depends(capsys, plan, f"{SESSION_1}/none.md")[0] == 2
    code, out = _depends(capsys, plan, RECOVERY_1)
    assert code == 2
    assert "no **Task ID:** line" in out[0]
    assert dp.main(["depends", "--candidate", str(plan / TASK_1_2), "--plan-root", str(plan / "absent")]) == 2


# --- prompt -----------------------------------------------------------------
# The skeleton is the shipped template, the real producer of every spawn prompt.

TEMPLATE = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "templates" / "orchestration.md"
WRAPPED = "{explicit list from the task file's Output}"


def _filled() -> str:
    """The template's skeleton fence with every placeholder outside a code span replaced by ``X``."""
    text = "\n".join(dp.skeleton_fence(TEMPLATE.read_text(encoding="utf-8")))
    spans = re.findall(r"`[^`\n]*`", text)
    text = re.sub(r"`[^`\n]*`", "\x00", text)
    found = 1
    while found:  # inner braces first, so a nested placeholder goes too
        text, found = re.subn(r"\{[^{}]*\}", "X", text)
    for span in spans:
        text = text.replace("\x00", span, 1)
    return text + "\n"


def _prompt(tmp_path, capsys, text, *extra):
    task = _w(tmp_path / "ABC-S01-01-01-Task.md", "# Task\n")
    text = text.replace("Task file:        X\n", f"Task file:        {task}\n")
    path = _w(tmp_path / "prompt.md", text)
    code = dp.main(["prompt", "--prompt", str(path), *extra])
    return code, capsys.readouterr().out.splitlines()


def _findings(out):
    return [line for line in out if line.startswith(("PLACEHOLDER ", "MISSING "))]


class TestPromptCheck:
    def test_filled_prompt_is_clean(self, tmp_path, capsys):
        code, out = _prompt(tmp_path, capsys, _filled())
        assert (code, _findings(out)) == (0, [])
        assert "canonical constraints: 9" in out
        assert out[0] == f"skeleton: {TEMPLATE.as_posix()}"

    def test_one_placeholder_left_is_named(self, tmp_path, capsys):
        text = _filled().replace("Execute ONLY X.", "Execute ONLY {prompt:task_id}.")
        assert "{prompt:task_id}" in text
        code, out = _prompt(tmp_path, capsys, text)
        assert (code, _findings(out)) == (1, ["PLACEHOLDER {prompt:task_id}"])

    def test_wrapped_placeholder_is_named_once(self, tmp_path, capsys):
        wrapped = "Files you may write: {explicit list from the\ntask file's Output}."
        slot = "Files you may write: {prompt:write_list}."
        template = TEMPLATE.read_text(encoding="utf-8")
        assert slot in template and "Files you may write: X." in _filled()
        older = _w(tmp_path / "older.md", template.replace(slot, wrapped))
        code, out = _prompt(tmp_path, capsys, _filled().replace("Files you may write: X.", wrapped),
                            "--skeleton", str(older))
        assert (code, _findings(out)) == (1, [f"PLACEHOLDER {WRAPPED}"])

    def test_dropped_constraint_is_named(self, tmp_path, capsys):
        text = _filled().replace("3. Do NOT spawn sub-agents or create teams\n", "")
        code, out = _prompt(tmp_path, capsys, text)
        assert (code, _findings(out)) == (1, ["MISSING 3. Do NOT spawn sub-agents or create teams"])

    def test_stdin_reads_as_a_file_does(self, tmp_path, capsys, monkeypatch):
        text = _filled().replace("Execute ONLY X.", "Execute ONLY {prompt:task_id}.")
        from_file = _prompt(tmp_path, capsys, text)
        text = (tmp_path / "prompt.md").read_text(encoding="utf-8")
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(text.encode("utf-8")), encoding="utf-8"))
        code = dp.main(["prompt", "--prompt", "-"])
        assert (code, capsys.readouterr().out.splitlines()) == from_file

    def _beside_orchestration(self, tmp_path):
        text = TEMPLATE.read_text(encoding="utf-8")
        assert text.count("Execute ONLY {prompt:task_id}.") == 1
        orchestration = _w(tmp_path / "ABC-S01-01-Orchestration.md",
                           text.replace("Execute ONLY {prompt:task_id}.", "Execute ONLY {prompt:task_id}. See {plan-token}."))
        assert "Task file:        X\n" in _filled()
        return orchestration, _filled()

    def test_the_orchestration_beside_the_task_file_is_the_skeleton(self, tmp_path, capsys):
        orchestration, filled = self._beside_orchestration(tmp_path)
        code, out = _prompt(tmp_path, capsys, filled + "See {plan-token}.\n")
        assert out[0] == f"skeleton: {orchestration.as_posix()}"
        assert (code, _findings(out)) == (1, ["PLACEHOLDER {plan-token}"])

    def test_pinned_block_text_is_not_scanned(self, tmp_path, capsys):
        _, filled = self._beside_orchestration(tmp_path)
        assert "\nPinned blocks:    X" in filled
        for held in ("rows: a {plan-token} row", "rows:\nrow {prompt:task_id}\n{plan-token}"):
            code, out = _prompt(tmp_path, capsys,
                                filled.replace("Pinned blocks:    X", f"Pinned blocks:    {held}"))
            assert (code, _findings(out)) == (0, []), held

    def test_an_unfilled_pinned_blocks_line_is_named(self, tmp_path, capsys):
        text = _filled().replace("Pinned blocks:    X",
                                 "Pinned blocks:    {prompt:pinned_blocks}")
        code, out = _prompt(tmp_path, capsys, text)
        assert (code, _findings(out)) == (1, ["PLACEHOLDER {prompt:pinned_blocks}"])

    def test_a_pinned_skeleton_that_quotes_the_scratch_line_stays_pinned(self, tmp_path, capsys):
        quoted = "Pinned blocks:    skeleton:\nScratch prefix:   {prompt:task_id}-\n\n## HARD CONSTRAINTS\n{prompt:task_id} here"
        assert "Pinned blocks:    X" in _filled()
        code, out = _prompt(tmp_path, capsys, _filled().replace("Pinned blocks:    X", quoted))
        assert (code, _findings(out)) == (0, [])

    def test_a_wrapped_code_span_does_not_hide_the_next_placeholder(self, tmp_path, capsys):
        line = "- **In scope:** X\n"
        assert line in _filled()
        wrapped = "- **In scope:** see `git show\n  x` files: {prompt:task_id} and `y`\n"
        code, out = _prompt(tmp_path, capsys, _filled().replace(line, wrapped))
        assert (code, _findings(out)) == (1, ["PLACEHOLDER {prompt:task_id}"])

    @pytest.mark.parametrize("path", ["no-such-folder/ABC-S01-01-01-Task.md", "ABC-S01-01-01-Absent.md"])
    def test_a_task_file_path_that_names_no_file_is_exit_two(self, tmp_path, capsys, path):
        assert "Task file:        X\n" in _filled()
        text = _filled().replace("Task file:        X\n", f"Task file:        {tmp_path / path}\n")
        code, out = _prompt(tmp_path, capsys, text)
        assert code == 2 and "names no file" in out[0]

    def test_a_token_inside_backticks_is_literal(self, tmp_path, capsys):
        line = "- **In scope:** X\n"
        assert line in _filled()
        literal = "- **In scope:** templates/orchestration.md (`{prompt:task_id}` line)\n"
        code, out = _prompt(tmp_path, capsys, _filled().replace(line, literal))
        assert (code, _findings(out)) == (0, [])
        code, out = _prompt(tmp_path, capsys, _filled().replace(line, literal.replace("`", "")))
        assert (code, _findings(out)) == (1, ["PLACEHOLDER {prompt:task_id}"])

    def test_a_shell_variable_is_not_a_placeholder(self, tmp_path, capsys):
        line = "- **In scope:** X\n"
        assert line in _filled()
        shell = "- **In scope:** run echo ${name} ${N} ${prompt:task_id}\n"
        code, out = _prompt(tmp_path, capsys, _filled().replace(line, shell))
        assert (code, _findings(out)) == (0, [])
        code, out = _prompt(tmp_path, capsys, _filled().replace(line, shell.replace("$", "")))
        assert code == 1 and "PLACEHOLDER {prompt:task_id}" in out

    def test_the_runner_notation_of_constraint_five_is_not_a_placeholder(self, tmp_path, capsys):
        filled = _filled()
        assert "`git show \"{rev}:{path}\" > {copy}`" in filled
        assert _prompt(tmp_path, capsys, filled)[0] == 0

    def test_unfilled_template_reports_every_placeholder(self, tmp_path, capsys):
        code, out = _prompt(tmp_path, capsys, TEMPLATE.read_text(encoding="utf-8"), "--skeleton", str(TEMPLATE))
        count = int(next(ln for ln in out if ln.startswith("skeleton placeholders: ")).split(": ")[1])
        assert code == 1 and count > 0
        assert len(_findings(out)) == count and all(ln.startswith("PLACEHOLDER ") for ln in _findings(out))
        assert "PLACEHOLDER {rev}" not in out

    def test_two_orchestrations_or_no_skeleton_is_exit_two(self, tmp_path, capsys):
        _, filled = self._beside_orchestration(tmp_path)
        _w(tmp_path / "ABC-S01-02-Orchestration.md", "# Other\n")
        code, out = _prompt(tmp_path, capsys, filled)
        assert code == 2 and "more than one Orchestration" in out[0]
        bare = _w(tmp_path / "bare.md", "# No skeleton\n")
        code, out = _prompt(tmp_path, capsys, filled, "--skeleton", str(bare))
        assert code == 2 and "no Spawn-Prompt Skeleton fence" in out[0]
        assert dp.main(["prompt", "--prompt", str(tmp_path / "absent.md")]) == 2


# The addenda come from the run handler, the producer of the blocks a dispatch adds.
RUN_HANDLER = TEMPLATE.parent.parent / "handlers" / "run.md"


def _addenda() -> list[str]:
    """The fenced addenda of the run handler: environment block, write-by line, blind block."""
    text = RUN_HANDLER.read_text(encoding="utf-8")
    region = text.split("addenda go on top of the filled skeleton", 1)[1].split("**Plugin root:**", 1)[0]
    blocks = re.findall(r"^```\n(.*?)^```$", region, re.MULTILINE | re.DOTALL)
    assert [block.split()[0] for block in blocks] == ["##", "Write", "##"]
    return blocks


class TestPromptCheckAddenda:
    def test_the_addendum_tokens_come_from_the_shipped_files(self):
        found = dp.addendum_tokens(
            RUN_HANDLER.read_text(encoding="utf-8"),
            dp._ENVIRONMENT_REFERENCE.read_text(encoding="utf-8"),
        )
        assert {"{env-interpreter-path}", "{env-linter-path}", "{env-runner-path}", "{project-precheck}",
                "{W}", "{recovery-file-absolute-path}", "{suite}", "{progress-probe}"} <= set(found)
        assert "{repo-path}" not in found

    def test_an_unfilled_write_by_line_is_named(self, tmp_path, capsys):
        write_by = _addenda()[1]
        code, out = _prompt(tmp_path, capsys, _filled() + write_by)
        assert (code, _findings(out)) == (1, ["PLACEHOLDER {W}"])
        code, out = _prompt(tmp_path, capsys, _filled() + write_by.replace("{W}", "40"))
        assert (code, _findings(out)) == (0, [])

    def test_an_environment_block_is_named_until_it_is_filled(self, tmp_path, capsys):
        block = _addenda()[0]
        names = ["{env-interpreter-path}", "{env-linter-path}", "{env-runner-path}", "{project-precheck}"]
        code, out = _prompt(tmp_path, capsys, _filled() + block)
        assert (code, _findings(out)) == (1, [f"PLACEHOLDER {name}" for name in names])
        for name in names[:-1]:
            block = block.replace(name, ".venv/bin/python")
        code, out = _prompt(tmp_path, capsys, _filled() + block)
        assert (code, _findings(out)) == (1, ["PLACEHOLDER {project-precheck}"])
        code, out = _prompt(tmp_path, capsys, _filled() + block.replace("{project-precheck}", "-V"))
        assert (code, _findings(out)) == (0, [])

    def test_an_unfilled_blind_block_is_named_until_it_is_filled(self, tmp_path, capsys):
        block = _addenda()[2]
        names = [
            "{entries}",
            "{the withheld paths the blind check prints, or none}",
            "{the file the ENVIRONMENT DISCIPLINE paths came from, or none}",
        ]
        code, out = _prompt(tmp_path, capsys, _filled() + block)
        assert (code, _findings(out)) == (1, [f"PLACEHOLDER {name}" for name in names])
        for name in names:
            block = block.replace(name, "none")
        code, out = _prompt(tmp_path, capsys, _filled() + block)
        assert (code, _findings(out)) == (0, [])

    def test_an_unfilled_recovery_line_is_named(self, tmp_path, capsys):
        line = "Recovery file: {recovery-file-absolute-path}"
        assert f"`{line}`" in RUN_HANDLER.read_text(encoding="utf-8")
        code, out = _prompt(tmp_path, capsys, _filled() + line + "\n")
        assert (code, _findings(out)) == (1, ["PLACEHOLDER {recovery-file-absolute-path}"])

    def test_a_handler_with_no_addenda_is_exit_two(self, tmp_path, capsys, monkeypatch):
        monkeypatch.setattr(dp, "_RUN_HANDLER", _w(tmp_path / "run.md", "# Run\n\n```\n{W}\n```\n"))
        monkeypatch.setattr(dp, "_ENVIRONMENT_REFERENCE", _w(tmp_path / "ref.md", "# Ref\n"))
        code, out = _prompt(tmp_path, capsys, _filled())
        assert code == 2 and "no dispatch addenda" in out[0]


# --- blind ------------------------------------------------------------------
# Every plan file is rendered by scaffold_plan.py from the real templates, so a
# case meets the shape a run meets. Session 1 task 02 is the blind task; task 01
# writes ``Outputs/QZX-parse.md``, which the blind task must not see.

PLUGIN = TEMPLATE.parent.parent
BLIND_TASK = TASK_1_2
LISTED_OUTPUT = f"{SESSION_1}/Outputs/QZX-parse.md"
ORCHESTRATION_1 = f"{SESSION_1}/QZX-S01-01-Orchestration.md"
LISTED_VALUE = "4127"
FINDING = "The ledger parser drops the last row when the file ends without a newline."
OUTPUT_LINE = "Row 12 of the ledger carries a second total that the parser never adds up."


class Blind:
    """One project: a config, a CLAUDE.md, the rendered plan and the files the blind task reads."""

    def __init__(self, tmp_path, capsys, blind_to: str | None = "01, census:ref_count"):
        self.root = tmp_path / "project"
        self.capsys = capsys
        _w(self.root / "planwise" / "config.yaml",
           f'plugin_root: "{PLUGIN.as_posix()}"\nproject:\n  planwise_root: "planwise"\n')
        spec = make_spec()
        if blind_to is not None:
            spec["sprints"][0]["sessions"][0]["tasks"][1]["blind_to"] = blind_to
        files, _rec = sp.render_all(spec, sp.DEFAULT_TEMPLATES)
        self.plan = self.root / "planwise" / "Plans" / "OrchardLedger"
        sp.write_tree(files, self.plan)
        _w(self.root / "src" / "orchard" / "ledger.py", "TOTALS = []\n")
        _w(self.plan / LISTED_OUTPUT, f"# Parse report\n\n{OUTPUT_LINE}\n")
        self.task = self.plan / BLIND_TASK
        self.recovery = self.plan / RECOVERY_1
        self.record("CENSUS ref_count = " + LISTED_VALUE + " (scaffold 4100; references/*.md at abc1234; 2030-01-16)")
        self.record(f"- {FINDING}")

    def record(self, line):
        _rewrite(self.recovery, r"## Key Findings", f"## Key Findings\n\n{line}")

    def row(self, cell):
        """Add one Required Context row to the blind task."""
        _rewrite(self.task, r"(?m)^\| 1 \| `src/orchard/ledger\.py`", f"| 1 | {cell} | 1.0 | ~0.4K | READ | x |\n"
                 "| 1 | `src/orchard/ledger.py`")

    def check(self, *extra):
        code = dp.main(["blind", "--candidate", str(self.task), "--recovery", str(self.recovery), *extra])
        return code, self.capsys.readouterr().out.splitlines()

    def fills(self):
        """Every placeholder of the template skeleton, filled as a correct dispatch fills it."""
        return {
            "{task-id}": "QZX-S01-01-02", "{task-file-absolute-path}": str(self.task), "{Abbrev}": "QZX",
            "{XX}": "01", "{YY}": "01", "{value of config.yaml plugin_root, read at dispatch}": PLUGIN.as_posix(),
            "{project root absolute path, resolved at dispatch}": str(self.root),
            "{output-dir-absolute-path}": str(self.task.parent / "Outputs"),
            "{resolved SHA literal}": "0a1b2c3d4e5f", "{block name}": "objective", "{n}": "1", "{n+1}": "3",
            "{explicit list from the task file's Output}": "`src/orchard/index.py`",
            "{commands}": "`src/orchard/ledger.py`", "{paths}": "`src/orchard/index.py`",
            '{URLs or "none"}': "none", "{N}": "3", "{X}": "20", "{T}": "12", "{P}": "12", "{maxTurns}": "50",
            "{files/modules this task modifies}": "`src/orchard/index.py`",
            "{adjacent files/modules this task must NOT touch}": "`src/orchard/ledger.py`",
            "{prompt:task_id}": "QZX-S01-01-02", "{prompt:task_file}": str(self.task), "{prompt:base}": "0a1b2c3d4e5f",
            "{prompt:plugin_root}": PLUGIN.as_posix(), "{prompt:project_root}": str(self.root),
            "{prompt:output_dir}": str(self.task.parent / "Outputs"), "{prompt:dispatched_with}": "none",
            "{prompt:write_list}": "`src/orchard/index.py`", "{prompt:out_of_scope}": "`src/orchard/ledger.py`",
            "{prompt:permitted}": "Step 1: launches `src/orchard/ledger.py`, writes `src/orchard/index.py`, fetches none",
            "{prompt:branches}": "`src/orchard/index.py`", "{prompt:write_by}": "40", "{prompt:next_task}": "3",
            "{prompt:ceiling}": "- **Edit ceiling:** ~3 file edits expected (ceiling: 25 per dispatch)\n"
                                "- **Context ceiling:** ~20K expected context load\n"
                                "- **Turn ceiling:** ~12 tool calls expected (12 per dispatch); harness limit 50 turns",
        }

    def prompt(self, **changes):
        """A spawn prompt built from the skeleton alone: every optional line out, every placeholder filled."""
        fence = dp.prompt_sources(self.plan / ORCHESTRATION_1)["skeleton"]
        text = "\n".join(fence)
        text = text.split("\nResume clause", 1)[0]
        text = re.sub(r"(?m)^(Census|Pinned blocks):[^\n]*\n", "", text)
        text = re.sub(r"(?m)^## Operational Ceiling Notice\nFiller line[^\n]*\n", "## Operational Ceiling Notice\n", text)
        text = re.sub(r'\{one entry per branch[\s\S]*?escalate\}"\}', "`src/orchard/index.py`", text)
        fills = {**self.fills(), **changes}
        text = "\n".join(line for line in text.split("\n")
                         if line in changes or not re.match(r"(Recovery file|Files you may read):|\{prompt:\w+\}  ", line))
        text = text.replace("{explicit list from the\ntask file's Output}",
                            fills["{explicit list from the task file's Output}"])
        for token, value in [*changes.items(), *fills.items()]:
            text = text.replace(token, value)
        return text + "\n"

    def blind_block(self, withheld, env_source="none"):
        block = "\n".join(dp.prompt_sources(None)["blind"])
        return (block.replace("{entries}", "01, census:ref_count")
                .replace("{the withheld paths the blind check prints, or none}", withheld)
                .replace("{the file the ENVIRONMENT DISCIPLINE paths came from, or none}", env_source)) + "\n"

    def send(self, prompt, *extra):
        path = _w(self.task.parent / "Outputs" / "QZX-S01-01-02-blind-prompt.md", prompt)
        return self.check("--prompt", str(path), *extra)


@pytest.fixture
def blind(tmp_path, capsys):
    return Blind(tmp_path, capsys)


def _said(out, opening):
    return [line for line in out if line.startswith(opening)]


def _relayed(blind, extra):
    """Exit code and relay lines of a correct prompt with ``extra`` added."""
    code, out = blind.send(blind.prompt() + extra)
    return code, _said(out, "relay: ")


WITHHELD = "planwise/Plans/OrchardLedger/" + LISTED_OUTPUT
ORCHESTRATION_SHOWN = "planwise/Plans/OrchardLedger/" + ORCHESTRATION_1


class TestBlindPathsAndContent:
    def test_a_clean_blind_task_passes(self, blind):
        code, out = blind.check()
        assert code == 0, out
        assert "blind entries: 2" in out
        listed = sorted([WITHHELD, ORCHESTRATION_SHOWN, "src/orchard/parse.py"])
        assert _said(out, "withheld paths: ") == [f"withheld paths: {', '.join(listed)}"]

    @pytest.mark.parametrize(("cell", "reason"), [
        ("`QZX-S01-01-Recovery.md`", "(Recovery file)"),
        ("`Outputs/QZX-parse.md`", "(Output of task 01)"),
        ("`QZX-S01-01-Orchestration.md`", "(session Orchestration, which holds the census table)"),
    ])
    def test_a_withheld_row_stops(self, blind, cell, reason):
        blind.row(cell)
        code, out = blind.check()
        assert code == 1, out
        assert [line.endswith(reason) for line in _said(out, "withheld: ")] == [True], out

    def test_an_accepted_row_passes_and_leaves_the_withheld_paths(self, blind):
        blind.row("`Outputs/QZX-parse.md`")
        code, out = blind.check("--accept", "Outputs/QZX-parse.md")
        assert code == 0, out
        assert _said(out, "accepted: Outputs/QZX-parse.md")
        assert WITHHELD not in _said(out, "withheld paths: ")[0]

    def test_the_listed_value_in_the_task_file_stops(self, blind):
        _rewrite(blind.task, r"## Notes for Agent", f"## Notes for Agent\n\nThe tree holds {LISTED_VALUE} rows.")
        code, out = blind.check()
        assert code == 1 and _said(out, "holds: ")[0].endswith("(census:ref_count)"), out

    @pytest.mark.parametrize("where", ["src/orchard/ledger.py", "CLAUDE.md"])
    def test_the_listed_value_in_a_read_file_stops(self, blind, where):
        _w(blind.root / where, f"# Note\n\nThere are {LISTED_VALUE} references.\n")
        code, out = blind.check()
        assert code == 1 and _said(out, "holds: ")[0].startswith(f"holds: {where}:3 "), out

    def test_a_value_inside_a_longer_number_is_not_a_hit(self, blind):
        _w(blind.root / "src" / "orchard" / "ledger.py", f"A = {LISTED_VALUE}0\nB = 1.{LISTED_VALUE}\n")
        assert blind.check()[0] == 0

    def test_a_long_line_of_a_listed_output_stops(self, blind):
        _w(blind.root / "src" / "orchard" / "ledger.py", f"# {OUTPUT_LINE}\n")
        code, out = blind.check()
        assert code == 1 and _said(out, "holds: ")[0].endswith("(01)"), out

    def test_a_two_digit_value_asks_for_a_look(self, blind):
        blind.record("CENSUS tiny = 37 (scaffold 36; x at abc1234; 2030-01-16)")
        _w(blind.root / "src" / "orchard" / "ledger.py", "A = 37\n")
        code, out = blind.check("--blind-to", "census:tiny")
        assert code == 0 and _said(out, "look: src/orchard/ledger.py:1"), out

    def test_a_command_corpus_row_is_unresolved_until_accepted(self, blind):
        cell = "Grep parse over src/ — 12 lines / 900 bytes returned"
        blind.row(cell)
        code, out = blind.check()
        assert code == 1 and _said(out, "unresolved: ") == [f"unresolved: {cell}"], out
        code, out = blind.check("--accept", cell)
        assert code == 0 and _said(out, "accepted: ") == [f"accepted: {cell}"], out

    def test_a_name_with_no_recorded_value_is_unresolved(self, blind):
        code, out = blind.check("--blind-to", "consumes:RowCount")
        assert code == 1 and _said(out, "unresolved: ") == ["unresolved: consumes:RowCount"], out

    def test_a_census_the_task_names_conflicts(self, blind):
        _rewrite(blind.task, r"## Success Criteria[^\r\n]*", "## Success Criteria\n\n- [ ] count: {census:ref_count}")
        code, out = blind.check()
        assert (code, _said(out, "conflict: ")) == (1, ["conflict: census:ref_count"]), out

    def test_a_main_session_task_conflicts(self, blind):
        template = (PLUGIN / "templates" / "task-file.md").read_text(encoding="utf-8")
        line = next(ln for ln in template.splitlines() if ln.startswith("**Runs In:**"))
        value = line.split("<!--")[0].replace("{n}", "2").replace("{cause}", "asks the user").strip()
        _rewrite(blind.task, r"\*\*Depends On:\*\*[^\r\n]*", f"**Depends On:** 01\n{value}")
        code, out = blind.check()
        assert (code, _said(out, "conflict: ")) == (1, ["conflict: runs-in main session"]), out

    def test_unreadable_input_is_exit_two(self, blind):
        blind.recovery.unlink()
        code, out = blind.check()
        assert code == 2 and out[0].startswith("error: "), out


class TestBlindCue:
    SENTENCE = "Label each row by hand, blind to the parser's own labels."

    def _project(self, tmp_path, capsys, cell=None):
        blind = Blind(tmp_path, capsys, blind_to=None)
        if cell:
            blind.row(cell)
        _rewrite(blind.task, r"## Notes for Agent", f"## Notes for Agent\n\n{self.SENTENCE}")
        return blind

    def test_a_cue_with_no_field_is_undeclared(self, tmp_path, capsys):
        code, out = self._project(tmp_path, capsys).check()
        assert (code, out) == (0, ["blind entries: 0", f"undeclared: {self.SENTENCE}"])

    def test_the_recovery_row_passes_when_the_field_is_removed(self, tmp_path, capsys):
        code, out = self._project(tmp_path, capsys, "`QZX-S01-01-Recovery.md`").check()
        assert (code, _said(out, "withheld: ")) == (0, []), out

    def test_a_task_with_no_cue_is_not_blind(self, tmp_path, capsys):
        blind = Blind(tmp_path, capsys, blind_to=None)
        assert blind.check() == (0, ["blind entries: 0", "not blind"])

    @pytest.mark.parametrize(("text", "found"), [
        ("Judge the answer before you read the report.", True),
        ("A blind spot-check of ten rows.", True),
        ("Re-classify the rows blind.", True),
        ("The blind is closed. Judge the rows.", False),
        ("```\nLabel it blind.\n```", False),
        ("<!-- a blind judging task -->", False),
        # A real task file's verification line: a command in a fence inside a blockquote.
        ("> ```\n> Grep pattern='x'   # the label is in use, so a 0 above it is not a blind scan\n> ```", False),
        ("> Judge the ten rows blind.", True),
        ("The report is blind\n> to the labels.", False),
        ("Rejudge the rows blind.", True),
        ("Relabel every row blind.", True),
    ])
    def test_blind_cue_reads_one_sentence_outside_a_fence(self, text, found):
        assert bool(dp.blind_cue(text)) is found


class TestBlindPrompt:
    def test_the_five_sources_are_read_from_the_plugin_tree(self, blind):
        sources = dp.prompt_sources(blind.plan / ORCHESTRATION_1)
        assert set(sources) == {"skeleton", "environment", "blind", "write-by", "status"}
        assert all(sources.values()), {name: len(lines) for name, lines in sources.items()}
        assert "## BLIND DISPATCH — Recovery Handling" in sources["blind"]

    def test_a_prompt_from_the_skeleton_alone_passes(self, blind):
        code, out = blind.send(blind.prompt())
        assert (code, _said(out, "relay: ")) == (0, []), out

    def test_the_blind_block_with_the_printed_list_passes(self, blind):
        listed = _said(blind.check()[1], "withheld paths: ")[0].split(": ", 1)[1]
        code, out = blind.send(blind.prompt() + blind.blind_block(listed))
        assert (code, _said(out, "relay: ")) == (0, []), out
        code, out = blind.send(blind.prompt() + blind.blind_block("none"))
        assert code == 1 and _said(out, "relay: ") == ["relay: Withheld paths: none"], out

    @pytest.mark.parametrize("extra", [
        "The last reviewer found the totals wrong.",
        "Findings to fix: F1 at `src/orchard/index.py:4` — the total; one line per",
        f"Note from the last task: {FINDING}",
        "Census:           ref_count=4127",
        "Recovery file: QZX-S01-01-Recovery.md",
        "finding. An Output path alone is not a finding list.",
    ])
    def test_a_line_from_elsewhere_is_relayed(self, blind, extra):
        code, relayed = _relayed(blind, extra + "\n")
        assert (code, relayed) == (1, [f"relay: {extra}"])

    def test_a_fill_that_holds_a_listed_value_is_relayed(self, blind):
        code, out = blind.send(blind.prompt().replace("~12 tool calls", f"~{LISTED_VALUE} tool calls"))
        assert code == 1 and any(LISTED_VALUE in line for line in _said(out, "relay: ")), out

    def test_an_unlisted_placeholder_takes_only_task_file_text(self, blind):
        orchestration = blind.plan / ORCHESTRATION_1
        _rewrite(orchestration, r"(?m)^Session ID:       [^\r\n]*",
                 "Session ID:       QZX-S01-01\nReminder:         {reminder}")
        code, out = blind.send(blind.prompt(**{"{reminder}": "the module"}))
        assert (code, _said(out, "relay: ")) == (0, []), out
        code, out = blind.send(blind.prompt(**{"{reminder}": "unbelievably wrong totals"}))
        assert (code, _said(out, "relay: ")) == (1, ["relay: Reminder:         unbelievably wrong totals"]), out

    def test_the_write_by_line_takes_the_estimate_figure(self, blind):
        block = "\n".join(dp.prompt_sources(None)["write-by"]) + "\n"
        code, out = blind.send(blind.prompt() + block.replace("{W}", "40"))
        assert (code, _said(out, "relay: ")) == (0, []), out
        code, out = blind.send(blind.prompt() + block.replace("{W}", "51"))
        assert code == 1 and _said(out, "relay: "), out

    ENVIRONMENT = (
        "# Project\n\nInterpreter `.venv/bin/python`, linter `.venv/bin/ruff`, runner `.venv/bin/pytest`.\n"
        'Precheck: `-c "import orchard"`.\n'
    )

    def _environment(self, blind, **changes):
        _w(blind.root / "CLAUDE.md", self.ENVIRONMENT)
        for name in ("python", "ruff", "pytest"):
            _w(blind.root / ".venv" / "bin" / name, "")
        fills = {"{env-interpreter-path}": ".venv/bin/python", "{env-linter-path}": ".venv/bin/ruff",
                 "{env-runner-path}": ".venv/bin/pytest", "{project-precheck}": '-c "import orchard"',
                 "{repo-path}": "{repo-path}"}
        block = "\n".join(dp.prompt_sources(None)["environment"]) + "\n"
        for token, value in {**fills, **changes}.items():
            block = block.replace(token, value)
        return blind.send(blind.prompt() + block)

    def test_a_declared_environment_passes(self, blind):
        code, out = self._environment(blind)
        assert (code, _said(out, "relay: ")) == (0, []), out

    @pytest.mark.parametrize(("token", "value"), [
        ("{project-precheck}", "-c pass"),
        ("{env-interpreter-path}", "/opt/other/python"),
    ])
    def test_an_environment_fill_from_nowhere_is_relayed(self, blind, token, value):
        code, out = self._environment(blind, **{token: value})
        assert code == 1 and any(value in line for line in _said(out, "relay: ")), out

    def test_a_census_pair_must_be_recorded_named_and_visible(self, blind):
        blind.record("CENSUS open_rows = 9911 (scaffold 9900; x at abc1234; 2030-01-16)")
        _rewrite(blind.task, r"## Success Criteria[^\r\n]*",
                 "## Success Criteria\n\n- [ ] open rows: {census:open_rows}")
        assert _relayed(blind, "Census:           open_rows=9911\n") == (0, [])
        for line in ("Census:           open_rows=9912", f"Census:           ref_count={LISTED_VALUE}"):
            assert _relayed(blind, line + "\n") == (1, [f"relay: {line}"])


class TestBlindNoWayThrough:
    """Each case is a way a withheld value or finding could reach the runner, or a correct dispatch refused."""

    @pytest.mark.parametrize("line", [
        f"Pinned blocks:    ref_count is {LISTED_VALUE}: Objective",
        "Pinned blocks:    totals are unbelievably wrong: Objective",
        f"Pinned blocks:    objective: the module\n{FINDING}",
    ])
    def test_a_pinned_block_name_and_continuation_are_checked(self, blind, line):
        text = blind.prompt().replace("Scratch prefix:", f"{line}\nScratch prefix:")
        code, out = blind.send(text)
        assert code == 1 and _said(out, "relay: "), out

    def test_a_pinned_block_of_the_task_file_passes(self, blind):
        text = blind.prompt().replace("Scratch prefix:", "Pinned blocks:    objective: the module\nScratch prefix:")
        code, out = blind.send(text)
        assert (code, _said(out, "relay: ")) == (0, []), out

    @pytest.mark.parametrize("changes", [
        {"{prompt:permitted}": "Step 1: launches `src/orchard/ledger.py` because the earlier total was unbelievably wrong, "
                                "writes `src/orchard/index.py`, fetches none"},
        {"{prompt:write_list}": "`src/orchard/index.py`. The parser drops rows"},
        {"{prompt:write_list}": "`src/orchard/index.py`, `The parser drops rows`"},
    ])
    def test_prose_in_a_path_fill_is_relayed(self, blind, changes):
        code, out = blind.send(blind.prompt(**changes))
        assert code == 1 and _said(out, "relay: "), out

    def test_prose_before_a_permitted_step_is_relayed(self, blind):
        text = blind.prompt().replace("Step 1:", "Step 1: the earlier total was wrong,", 1)
        code, out = blind.send(text)
        assert code == 1 and _said(out, "relay: "), out

    def test_a_finding_between_two_constraints_is_relayed(self, blind):
        code, out = blind.send(blind.prompt().replace("\n7. ", f"\n{FINDING}\n7. "))
        assert code == 1 and _said(out, "relay: "), out

    def test_prose_beside_the_entries_is_relayed(self, blind):
        listed = _said(blind.check()[1], "withheld paths: ")[0].split(": ", 1)[1]
        block = blind.blind_block(listed).replace("census:ref_count.", "census:ref_count (row 12 is wrong).")
        code, out = blind.send(blind.prompt() + block)
        assert code == 1 and _said(out, "relay: "), out

    @pytest.mark.parametrize("value", ["**Blind To:** 01,\ncensus:ref_count", "**Blind To:**\n- 01"])
    def test_a_value_that_wraps_never_passes(self, blind, value):
        _rewrite(blind.task, r"\*\*Blind To:\*\*[^\r\n]*", value)
        code, out = blind.check()
        assert code == 1 and any("runs onto the next line" in line for line in out), out

    def test_an_older_orchestration_takes_the_template_constraints(self, blind):
        orchestration = blind.plan / ORCHESTRATION_1
        _rewrite(orchestration, r"(?ms)^8\. Run every test.*?(?=^## SCOPE BOUNDARY)", "")
        template = dp.skeleton_fence((PLUGIN / "templates" / "orchestration.md").read_text(encoding="utf-8"))
        items = "\n".join(template)
        items = items[items.index("8. Run every test"):items.index("## SCOPE BOUNDARY")]
        text = blind.prompt()
        assert "8. Run every test" not in text
        code, out = blind.send(text.replace("## SCOPE BOUNDARY", items + "## SCOPE BOUNDARY"))
        assert (code, _said(out, "relay: ")) == (0, []), out

    def test_an_output_not_yet_produced_waits_for_the_run_before_the_spawn(self, blind):
        blind.row("`Outputs/QZX-later.md`")
        code, out = blind.check()
        assert code == 0 and _said(out, "pending: ") == ["pending: Outputs/QZX-later.md"], out
        code, out = blind.send(blind.prompt())
        assert code == 1 and _said(out, "unresolved: ") == ["unresolved: Outputs/QZX-later.md"], out

    def test_a_banner_and_an_import_of_a_listed_output_are_no_finding(self, blind):
        shared = "# " + "-" * 60 + "\nfrom orchard.ledger import read_all_rows, write_all_rows, total\n"
        _w(blind.plan / LISTED_OUTPUT, shared)
        _w(blind.root / "src" / "orchard" / "ledger.py", shared)
        assert blind.check()[0] == 0

    def test_an_accept_releases_one_holds_line_and_no_other(self, blind):
        _w(blind.root / "CLAUDE.md", f"There are {LISTED_VALUE} references.\nAgain {LISTED_VALUE}.\n")
        assert blind.check()[0] == 1
        code, out = blind.check("--accept", "CLAUDE.md")
        assert code == 1 and len(_said(out, "holds: ")) == 2, out
        code, out = blind.check("--accept", "CLAUDE.md:1")
        assert code == 1 and [ln.split(" ")[1] for ln in _said(out, "holds: ")] == ["CLAUDE.md:2"], out
        code, out = blind.check("--accept", "CLAUDE.md:1", "--accept", "CLAUDE.md:2")
        assert code == 0 and len(_said(out, "accepted: ")) == 2, out

    def test_an_output_that_names_no_path_is_unresolved(self, blind):
        _rewrite(blind.plan / TASK_1_1, r"(?m)^\*\*Output:\*\*[^\r\n]*", "**Output:** see the report below")
        code, out = blind.check()
        assert code == 1 and "unresolved: 01" in out, out

    def test_a_folder_output_is_read(self, blind):
        _rewrite(blind.plan / TASK_1_1, r"(?m)^\*\*Output:\*\*[^\r\n]*", "**Output:** `Outputs/rows/`")
        _w(blind.plan / SESSION_1 / "Outputs" / "rows" / "r1.md", f"{OUTPUT_LINE}\n")
        _w(blind.root / "src" / "orchard" / "ledger.py", f"# {OUTPUT_LINE}\n")
        code, out = blind.check()
        assert code == 1 and _said(out, "holds: ")[0].endswith("(01)"), out

    def test_a_task_with_no_context_table_is_unresolved(self, blind):
        _rewrite(blind.task, r"\| Priority \| File \|", "| Priority | Name |")
        code, out = blind.check()
        assert code == 1 and "unresolved: no Required Context table row was read" in out, out

    def test_a_range_reaches_a_lettered_task(self):
        steps = {(1, ""), (2, ""), (2, "a")}
        assert [entry.text for entry in dp.blind_entries("1-2", "QZX-S01-01", steps)] == ["01", "02", "02a"]


class TestBlindSecondRound:
    @pytest.mark.parametrize("output", ["`Outputs/`", "`Outputs/rows-*.md`", "`Outputs/QZX-rows-{N}.md`",
                                        "`Outputs/rows.md`"])
    def test_an_output_named_by_a_pattern_or_split_is_withheld(self, blind, output):
        _rewrite(blind.plan / TASK_1_1, r"(?m)^\*\*Output:\*\*[^\r\n]*", f"**Output:** {output}")
        outputs = blind.plan / SESSION_1 / "Outputs"
        for name in ("rows-1.md", "QZX-rows-1.md", "rows-Part-2-Totals.md", "rows.md"):
            _w(outputs / name, f"{OUTPUT_LINE}\n")
        row = {"`Outputs/rows-*.md`": "rows-1.md", "`Outputs/QZX-rows-{N}.md`": "QZX-rows-1.md",
               "`Outputs/rows.md`": "rows-Part-2-Totals.md"}.get(output, "rows.md")
        blind.row(f"`Outputs/{row}`")
        code, out = blind.check()
        assert code == 1, out
        assert "unresolved: 01" in out if output == "`Outputs/`" else _said(out, "withheld: "), out

    def test_a_value_in_the_orchestration_skeleton_is_relayed(self, blind):
        orchestration = blind.plan / ORCHESTRATION_1
        _rewrite(orchestration, r"(?m)^- \*\*Out of scope:\*\*[^\r\n]*",
                 f"- **Out of scope:** the other modules; the ledger holds {LISTED_VALUE} rows")
        code, out = blind.send(blind.prompt())
        assert code == 1 and any(LISTED_VALUE in line for line in _said(out, "relay: ")), out

    @pytest.mark.parametrize("line", [
        "| 0017 | 4.82 | 0.91 | 0.77 | 0.65 | 0.40 | 118 | DROP |",
        "using the cached total drops the last ledger row on every single run",
    ])
    def test_a_result_row_and_a_sentence_that_opens_with_using_are_findings(self, blind, line):
        _w(blind.plan / LISTED_OUTPUT, f"{line}\n")
        _w(blind.root / "src" / "orchard" / "ledger.py", f"# {line}\n")
        code, out = blind.check()
        assert code == 1 and _said(out, "holds: "), out

    @pytest.mark.parametrize("steps", ["### Step 1 — Prove the instrument", "1. Count the rows."])
    def test_both_step_forms_are_step_numbers(self, steps):
        assert dp._step_numbers(f"# T\n\n## Execution Steps\n\n{steps}\n") == {"1"}

    def test_a_scope_fill_may_use_the_template_words(self, blind):
        text = blind.prompt().replace("## SCOPE BOUNDARY", "## SCOPE BOUNDARY\n\"the module → STOP and escalate\"")
        code, out = blind.send(text)
        assert (code, _said(out, "relay: ")) == (0, []), out

    def test_a_file_an_earlier_task_will_create_is_pending(self, blind):
        blind.row("`src/orchard/parse.py`")
        code, out = blind.check("--blind-to", "census:ref_count")
        assert code == 0 and _said(out, "pending: ") == ["pending: src/orchard/parse.py"], out

    @pytest.mark.parametrize("line", ["row 12 is off by 3: the", "objective: the"])
    def test_a_short_pinned_line_is_relayed(self, blind, line):
        text = blind.prompt().replace("Scratch prefix:", f"Pinned blocks:    {line}\nScratch prefix:")
        code, out = blind.send(text)
        assert code == 1 and _said(out, "relay: "), out


def _grant(blind, line):
    """Write ``line`` under the Recovery file's Scope-Expansion Decisions."""
    _rewrite(blind.recovery, r"## Scope-Expansion Decisions[^\n]*", f"## Scope-Expansion Decisions\n\n{line}")


class TestBlindRecoveryLines:
    """``BLIND`` and ``BLIND-ACCEPT`` lines of the Recovery file count as ``--blind-to`` and ``--accept``."""

    @pytest.mark.parametrize("line", [
        "BLIND QZX-S01-01-02 = 01, census:ref_count",
        "- **BLIND** `QZX-S01-01-02` = 01, census:ref_count",
        "BLIND 2 = 01, census:ref_count",
        "| 3 | BLIND task 02 = 01, census:ref_count |",
    ])
    def test_a_blind_line_declares_the_entries(self, tmp_path, capsys, line):
        blind = Blind(tmp_path, capsys, blind_to=None)
        blind.record(line)
        code, out = blind.check()
        assert code == 0 and "blind entries: 2" in out, out
        assert WITHHELD in _said(out, "withheld paths: ")[0], out

    def test_a_blind_line_adds_to_the_task_entries(self, tmp_path, capsys):
        blind = Blind(tmp_path, capsys, blind_to="01")
        blind.record("BLIND 2 = 01, census:ref_count")
        code, out = blind.check()
        assert code == 0 and "blind entries: 2" in out, out

    @pytest.mark.parametrize("line", [
        "BLIND QZX-S01-01-03 = 01", "BLIND 1 = 01", "BLIND {task} = {entries}", "Blind 2 runners were sent.",
    ])
    def test_another_line_declares_nothing(self, tmp_path, capsys, line):
        blind = Blind(tmp_path, capsys, blind_to=None)
        blind.record(line)
        assert blind.check() == (0, ["blind entries: 0", "not blind"])

    @pytest.mark.parametrize("line", [
        "BLIND-ACCEPT QZX-S01-01-02 Outputs/QZX-parse.md",
        "| 3 | - | BLIND-ACCEPT 2 `Outputs/QZX-parse.md` | - |",
    ])
    def test_an_accept_line_releases_a_row(self, blind, line):
        blind.row("`Outputs/QZX-parse.md`")
        _grant(blind, line)
        code, out = blind.check()
        assert code == 0 and _said(out, "accepted: "), out
        assert WITHHELD not in _said(out, "withheld paths: ")[0], out
        assert _said(out, "released paths: ") == [f"released paths: {WITHHELD}"], out

    @pytest.mark.parametrize("line", [
        "BLIND-ACCEPT QZX-S01-01-03 Outputs/QZX-parse.md", "BLIND-ACCEPT 2 Outputs/QZX-other.md",
    ])
    def test_an_accept_line_for_something_else_releases_nothing(self, blind, line):
        blind.row("`Outputs/QZX-parse.md`")
        _grant(blind, line)
        code, out = blind.check()
        assert code == 1 and _said(out, "withheld: "), out

    def test_an_accept_line_outside_the_decisions_releases_nothing(self, blind):
        # Key Findings holds what runners returned, so a line there is no decision of the user.
        blind.row("`Outputs/QZX-parse.md`")
        blind.record("BLIND-ACCEPT QZX-S01-01-02 Outputs/QZX-parse.md")
        code, out = blind.check()
        assert code == 1 and _said(out, "withheld: "), out

    @pytest.mark.parametrize("line", [
        "BLIND-ACCEPT 2 tests/**/*.py", "**BLIND-ACCEPT** **2** tests/**/*.py", "**BLIND-ACCEPT 2 tests/**/*.py**",
    ])
    def test_an_accept_line_keeps_the_asterisks_of_its_row(self, blind, line):
        blind.row("`tests/**/*.py`")
        _grant(blind, line)
        code, out = blind.check()
        assert code == 0 and "accepted: tests/**/*.py" in out, out

    def test_an_accept_line_releases_one_held_line(self, blind):
        _w(blind.root / "src" / "orchard" / "ledger.py", f"# {LISTED_VALUE}\n# {LISTED_VALUE}\n")
        _grant(blind, "BLIND-ACCEPT 2 src/orchard/ledger.py:1")
        code, out = blind.check()
        assert code == 1, out
        assert _said(out, "holds: ") == ["holds: src/orchard/ledger.py:2 (census:ref_count)"], out

    def test_a_quoted_heading_makes_no_prompt_blind(self, tmp_path, capsys):
        blind = Blind(tmp_path, capsys, blind_to=None)
        code, out = blind.send(blind.prompt() + "Pinned blocks: `## BLIND DISPATCH — Recovery Handling`\n")
        assert (code, out) == (0, ["blind entries: 0", "not blind"])

    def test_a_blind_prompt_with_no_entry_stops(self, tmp_path, capsys):
        blind = Blind(tmp_path, capsys, blind_to=None)
        code, out = blind.send(blind.prompt() + blind.blind_block("none"))
        assert code == 1 and _said(out, "unresolved: a BLIND DISPATCH prompt"), out


class TestBlindThirdRound:
    def test_a_line_both_briefs_pin_is_no_finding(self, blind):
        header = "| Row | File | Label | Evidence line | Confidence of the label |"
        _rewrite(blind.plan / TASK_1_1, r"## Notes for Agent[^\n]*", f"## Notes for Agent\n\n{header}")
        _rewrite(blind.task, r"## Notes for Agent[^\n]*", f"## Notes for Agent\n\n{header}")
        _w(blind.plan / LISTED_OUTPUT, f"{header}\n")
        code, out = blind.check()
        assert code == 0, out

    @pytest.mark.parametrize("text", ["There are about 4,127 references.", "| references | 4,127 |"])
    def test_a_grouped_number_is_the_value(self, blind, text):
        _w(blind.root / "src" / "orchard" / "ledger.py", f"# {text}\n")
        code, out = blind.check()
        assert code == 1 and _said(out, "holds: "), out

    @pytest.mark.parametrize("line", [OUTPUT_LINE, f"2. {OUTPUT_LINE}"])
    def test_a_finding_copied_with_another_list_marker_is_held(self, blind, line):
        _w(blind.plan / LISTED_OUTPUT, f"- {OUTPUT_LINE}\n")
        _w(blind.root / "src" / "orchard" / "ledger.py", f"{line}\n")
        code, out = blind.check()
        assert code == 1 and _said(out, "holds: "), out

    def test_upstream_never_resolves_to_a_blind_prompt_file(self, tmp_path, capsys):
        row = "| 1 | `Outputs/ABC-S04-02-09-Report.md` | 1 | ~1K | report |"
        live = ["s2/Outputs/ABC-S04-02-09-blind-prompt.md"]
        assert dp.main(_upstream_args(tmp_path, live, row=row)) == 1
        assert "missing: Outputs/ABC-S04-02-09-Report.md" in capsys.readouterr().out

    def test_an_older_skeleton_takes_the_template_header_lines(self, blind):
        _rewrite(blind.plan / ORCHESTRATION_1, r"(?m)^Project root:[^\r\n]*\r?\n", "")
        text = blind.prompt()
        assert "Project root:" not in text
        code, out = blind.send(text.replace("Output directory:", f"Project root:     {blind.root}\nOutput directory:"))
        assert (code, _said(out, "relay: ")) == (0, []), out

    def test_a_block_pinned_in_the_orchestration_passes_and_a_census_row_does_not(self, blind):
        orchestration = blind.plan / ORCHESTRATION_1
        _rewrite(orchestration, r"## Success Criteria", "## Plan-Specific Sections\n\n"
                 "Sweep pattern: every ledger total that is added twice\n\n## Success Criteria")
        block = "Pinned blocks:    Sweep pattern: every ledger total that is added twice"
        _rewrite(blind.task, r"## Notes for Agent", "## Notes for Agent\n\nUse the Sweep pattern block.")
        code, out = blind.send(blind.prompt().replace("Scratch prefix:", f"{block}\nScratch prefix:"))
        assert (code, _said(out, "relay: ")) == (0, []), out
        row = next(ln for ln in orchestration.read_text(encoding="utf-8").splitlines() if ln.endswith("| halt |"))
        code, out = blind.send(blind.prompt().replace("Scratch prefix:", f"Pinned blocks:\n{row}\nScratch prefix:"))
        assert code == 1 and _said(out, "relay: "), out


@pytest.mark.parametrize("cell, paths", [
    ("Outputs/ (all)", ["Outputs/"]), ("Outputs/ (all — t)", ["Outputs/"]), ("Outputs/ (all, f(x)) (b)", ["Outputs/"]),
    ("docs/notes/ (all — t)", ["docs/notes"]), ("docs/a.md (edit — b)", ["docs/a.md"]), ("two words (edit — b)", [])])
def test_a_note_does_not_hide_the_path_of_a_row(cell, paths):
    assert dp._row_paths(cell) == paths


# ---- the blind check beside an old folder or an old task file

def _blind_of(run, task):
    run.capsys.readouterr()
    code = dp.main(["blind", "--candidate", str(task), "--recovery", str(task.parent / run.recovery.name), "--blind-to", "01"])
    return code, run.capsys.readouterr().out


@pytest.mark.parametrize("kind", ["sprint", "session", "other session", "task"])
def test_the_blind_check_refuses_beside_an_old_folder_or_task_file(run, tmp_path, kind):
    session = run.task.parent
    second = next(session.glob("QZX-S01-01-02-*.md"))
    first = {"sprint": session.parent, "session": session, "other session": next(session.parent.glob("Session-02-*")), "task": run.task}[kind]
    before = _blind_of(run, second)
    assert before[1].startswith("blind entries: 1")
    old = first.with_name(f"{first.name[:10]}-Zebra" if kind != "task" else first.name.replace("-Sonnet-", "-Haiku-"))
    shutil.copy2(first, old) if kind == "task" else shutil.copytree(first, old)
    twins = {"sprint": [old / session.name / second.name], "session": [old / second.name]}.get(kind, [])
    for task in (second, *twins):
        code, out = _blind_of(run, task)
        assert code == 2 and out.startswith("error: ") and str(first) in out and str(old) in out, out
    old.rename(tmp_path / "taken")
    assert _blind_of(run, second) == before


@pytest.mark.parametrize("is_mixed", [False, True])
def test_the_blind_check_of_a_session_of_version_1_ignores_its_two_folders(run, monkeypatch, is_mixed):
    import plan_copies
    session = run.task.parent
    second = next(session.glob("QZX-S01-01-02-*.md"))
    for path in session.glob("*-Fields.json") if is_mixed else list(run.plan.rglob("*-Fields.json")):
        path.unlink()
    before = _blind_of(run, second)
    shutil.copytree(session, session.with_name("Session-01-Zebra"))
    after = _blind_of(run, second)
    monkeypatch.setattr(plan_copies, "check_folders", lambda *_words: None)
    assert after == _blind_of(run, second) == before and before[0] != 2
