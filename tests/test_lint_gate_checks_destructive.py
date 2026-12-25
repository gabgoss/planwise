"""Tests for the destructive-review lint check in ``lint_gate_checks_destructive``.

The plan under test is one ``scaffold_plan.render_all`` renders, the real producer of the task
files and Orchestrations the check reads. Each session renders its ``User-Action Gate`` section.
A case copies the plan, appends to a rendered task file or fills the gate row's cell.
"""

import shutil
import sys
import tempfile
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
sys.path.insert(0, str(PLUGIN / "scripts"))

import lint_gate_checks_destructive as destructive_module
import lint_verification_gates as lint_module
import scaffold_plan

SPRINT_ONE = "Sprint-01-LedgerCore"
SPRINT_TWO = "Sprint-02-LedgerExtras"
FIRST = f"{SPRINT_ONE}/Session-01-ReadPath"
SECOND = f"{SPRINT_TWO}/Session-01-Extras"
TASK = f"{FIRST}/QZX-S01-01-01-Sonnet-PruneRows.md"
SIBLING = f"{FIRST}/QZX-S01-01-02-Sonnet-IndexRows.md"
ORCHESTRATION = f"{FIRST}/QZX-S01-01-Orchestration.md"
LATER_ORCHESTRATION = f"{SECOND}/QZX-S02-01-Orchestration.md"
LATER_TASK = f"{SECOND}/QZX-S02-01-01-Sonnet-UsePrune.md"

CITATION = "\nFollow `references/destructive-change-requirements.md` for the prune branch.\n"
QUOTE = "\nRecord DEFERRED and name `/code-review ultra` as the route.\n"
# The rendered gate cells are FILL markers, and the build replaces each marker whole.
HANDS = "<!-- FILL: {document or summary the user reads, with its path} -->"
AFTER = "<!-- FILL: {what the next session or the Recovery file does with each answer} -->"
REVIEW = "the brief, then `/code-review ultra`"


def _task(number, name):
    return {
        "number": number, "name": name, "title": f"Step {number} of the ledger", "agent": "Sonnet",
        "estimate_k": 20, "depends_on": [], "outputs": [f"src/orchard/{name.lower()}.py"],
        "required_context": [
            {"priority": 1, "path": "src/orchard/ledger.py", "kib": 4.0, "tokens_k": 1.5, "purpose": "the module"}
        ],
    }


def _sprint(number, name, session, tasks):
    return {"number": number, "name": name, "purpose": f"Build {name}", "sessions": [
        {"number": 1, "name": session, "objective": "Work the ledger", "mode": "DELEGATED",
         "prerequisite": "None (first session)", "tasks": tasks, "optional_sections": ["User-Action Gate"]},
    ]}


_SPEC = {
    "plan_name": "OrchardLedger", "abbrev": "QZX", "created": "2030-01-15", "ordering": "Sprint one then two",
    "sprints": [
        _sprint(1, "LedgerCore", "ReadPath", [_task(1, "PruneRows"), _task(2, "IndexRows")]),
        _sprint(2, "LedgerExtras", "Extras", [_task(1, "UsePrune")]),
    ],
}


@pytest.fixture(scope="module")
def rendered(tmp_path_factory):
    assert scaffold_plan.lint_spec(_SPEC, scaffold_plan.DEFAULT_TEMPLATES) == []
    root = tmp_path_factory.mktemp("rendered") / "plan"
    files, _record = scaffold_plan.render_all(_SPEC, scaffold_plan.DEFAULT_TEMPLATES)
    scaffold_plan.write_tree(files, root)
    return root


def _append(plan, rel, text):
    path = plan / rel
    path.write_text(path.read_text(encoding="utf-8") + text, encoding="utf-8")


def _gate(plan, rel, cell=REVIEW):
    """Fill the Hands the User cell of the gate row the Orchestration renders."""
    path = plan / rel
    text = path.read_text(encoding="utf-8")
    assert text.count(HANDS) == 1
    path.write_text(text.replace(HANDS, cell), encoding="utf-8")


def _findings(rendered, appends=(), gates=()):
    """Check 94 findings on a copy of the plan after each append and each filled gate row."""
    with tempfile.TemporaryDirectory() as tmp:
        plan = Path(tmp) / "plan"
        shutil.copytree(rendered, plan)
        for rel, text in appends:
            _append(plan, rel, text)
        for rel in gates:
            _gate(plan, rel)
        return [f for f in lint_module.lint_plan(plan, execute=False) if f["check"] == 94]


def test_the_rendered_plan_draws_no_finding(rendered):
    assert _findings(rendered) == []


def test_an_unfilled_gate_row_does_not_count(rendered):
    text = (rendered / ORCHESTRATION).read_text(encoding="utf-8")
    assert HANDS in text and AFTER in text
    assert [f["file"] for f in _findings(rendered, [(TASK, CITATION)])] == [TASK]


def test_a_citing_session_with_no_review_warns_once(rendered):
    findings = _findings(rendered, [(TASK, CITATION), (SIBLING, CITATION)])
    assert [(f["severity"], f["file"]) for f in findings] == [("WARNING", TASK)]
    assert findings[0]["command"] == CITATION.strip()
    assert "names /code-review ultra" in findings[0]["message"]
    assert findings[0]["line"] > 1


def test_a_gate_row_of_the_same_session_is_silent(rendered):
    assert _findings(rendered, [(TASK, CITATION)], gates=[ORCHESTRATION]) == []


def test_a_gate_row_of_a_later_session_is_silent(rendered):
    assert _findings(rendered, [(TASK, CITATION)], gates=[LATER_ORCHESTRATION]) == []


def test_a_gate_row_of_an_earlier_session_does_not_count(rendered):
    findings = _findings(rendered, [(LATER_TASK, CITATION)], gates=[ORCHESTRATION])
    assert [f["file"] for f in findings] == [LATER_TASK]


@pytest.mark.parametrize("where", [TASK, SIBLING, ORCHESTRATION])
def test_the_command_outside_a_gate_row_does_not_count(rendered, where):
    findings = _findings(rendered, [(TASK, CITATION), (where, QUOTE)])
    assert [f["file"] for f in findings] == [TASK]


def test_a_gate_row_with_a_local_review_does_not_count(rendered):
    with tempfile.TemporaryDirectory() as tmp:
        plan = Path(tmp) / "plan"
        shutil.copytree(rendered, plan)
        _append(plan, TASK, CITATION)
        _gate(plan, ORCHESTRATION, "the diff, then `/code-review high`")
        findings = [f for f in lint_module.lint_plan(plan, execute=False) if f["check"] == 94]
    assert [f["file"] for f in findings] == [TASK]


def _lint_edited(rendered, rel, old, new):
    """Check 94 files of a plan whose task cites the reference, after one edit of ``rel``."""
    with tempfile.TemporaryDirectory() as tmp:
        plan = Path(tmp) / "plan"
        shutil.copytree(rendered, plan)
        _append(plan, TASK, CITATION)
        _gate(plan, ORCHESTRATION)
        path = plan / rel
        text = path.read_text(encoding="utf-8")
        row = next(line for line in text.split("\n") if REVIEW in line)
        path.write_text(text.replace(old.format(row=row), new.format(row=row)), encoding="utf-8")
        return [f["file"] for f in lint_module.lint_plan(plan, execute=False) if f["check"] == 94]


def test_the_command_in_another_cell_does_not_count(rendered):
    with tempfile.TemporaryDirectory() as tmp:
        plan = Path(tmp) / "plan"
        shutil.copytree(rendered, plan)
        _append(plan, TASK, CITATION)
        path = plan / ORCHESTRATION
        text = path.read_text(encoding="utf-8")
        assert text.count(AFTER) == 1
        path.write_text(text.replace(AFTER, f"record DEFERRED and name {REVIEW}"), encoding="utf-8")
        findings = [f for f in lint_module.lint_plan(plan, execute=False) if f["check"] == 94]
    assert [f["file"] for f in findings] == [TASK]


def test_a_commented_out_gate_row_does_not_count(rendered):
    assert _lint_edited(rendered, ORCHESTRATION, "{row}", "<!--\n{row}\n-->") == [TASK]


def test_a_comment_opener_in_inline_code_hides_nothing(rendered):
    quoted = f"\nKeep the `<!-- FILL` marker.\n{CITATION}"
    assert [f["file"] for f in _findings(rendered, [(TASK, quoted)])] == [TASK]


def test_a_second_table_reads_its_own_header(rendered):
    second = f"\n\n| Gate | Blocks Task | No Answer |\n|---|---|---|\n| G2 | session end | {REVIEW} |\n"
    assert _lint_edited(rendered, ORCHESTRATION, "{row}", "| G1 | 1 | a report |" + second) == [TASK]


def test_a_gate_table_in_a_callout_counts(rendered):
    with tempfile.TemporaryDirectory() as tmp:
        plan = Path(tmp) / "plan"
        shutil.copytree(rendered, plan)
        _append(plan, TASK, CITATION)
        _gate(plan, ORCHESTRATION)
        path = plan / ORCHESTRATION
        lines = path.read_text(encoding="utf-8").split("\n")
        start = next(at for at, line in enumerate(lines) if line.startswith("| Gate | Blocks Task |"))
        for at in range(start, len(lines)):
            if not lines[at].startswith("|"):
                break
            lines[at] = f"> {lines[at]}"
        path.write_text("\n".join(lines), encoding="utf-8")
        assert [f for f in lint_module.lint_plan(plan, execute=False) if f["check"] == 94] == []


def test_two_exec_plans_under_one_folder_stay_apart(rendered):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "plans"
        shutil.copytree(rendered, root / "Exec-AAA")
        shutil.copytree(rendered, root / "Exec-BBB")
        _append(root / "Exec-AAA", TASK, CITATION)
        _gate(root / "Exec-BBB", LATER_ORCHESTRATION)
        findings = [f for f in lint_module.lint_plan(root, execute=False) if f["check"] == 94]
    assert [f["file"] for f in findings] == [f"Exec-AAA/{TASK}"]


def test_a_gate_row_of_another_plan_does_not_count(rendered):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "plans"
        shutil.copytree(rendered, root / "First")
        shutil.copytree(rendered, root / "Second")
        _append(root / "First", TASK, CITATION)
        _gate(root / "Second", LATER_ORCHESTRATION)
        findings = [f for f in lint_module.lint_plan(root, execute=False) if f["check"] == 94]
    assert [f["file"] for f in findings] == [f"First/{TASK}"]


@pytest.mark.parametrize(("citing", "reviewing", "warns"), [("Meta-QZX", "Exec-QZX", False),
                                                            ("Exec-QZX", "Meta-QZX", True)])
def test_the_exec_half_is_later_than_the_meta_half(rendered, citing, reviewing, warns):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "plan"
        shutil.copytree(rendered, root / citing)
        shutil.copytree(rendered, root / reviewing)
        _append(root / citing, LATER_TASK, CITATION)
        _gate(root / reviewing, ORCHESTRATION)
        findings = [f for f in lint_module.lint_plan(root, execute=False) if f["check"] == 94]
    assert [f["file"] for f in findings] == ([f"{citing}/{LATER_TASK}"] if warns else [])


def test_a_fenced_citation_is_silent(rendered):
    assert _findings(rendered, [(TASK, f"\n```text\n{CITATION.strip()}\n```\n")]) == []


def test_check94_is_registered_once():
    check = destructive_module.CHECKS[0]
    assert lint_module.CHECK_REGISTRY.count(check) == 1
