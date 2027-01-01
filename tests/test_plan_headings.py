"""Tests for scripts/plan_headings.py: the commands `check-headings` and `check-scope-line`."""

import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import scaffold_plan as sp
import scaffold_samples
from scaffold_samples import ORCH_DELEGATED, ORCH_DIRECT, TEMPLATES, _write, make_spec

# pytest finds a fixture by its name in the module of the test.
rendered = scaffold_samples.rendered

# ---- check-headings

def test_check_headings_fresh_render_has_no_stray(tmp_path, rendered):
    out = _write(tmp_path, rendered)
    results = sp.check_headings([out], TEMPLATES)
    assert len([r for r in results if r["kind"]]) == 10
    assert [r for r in results if r["stray"]] == []
    assert sp.main(["check-headings", str(out)]) == 0


def test_check_headings_flags_a_hand_added_h2(tmp_path, rendered):
    out = _write(tmp_path, rendered)
    target = out / "QZX-Master-Plan.md"
    target.write_bytes(target.read_bytes().replace(b"## Dependencies", b"## Ledger Notes\n\nx\n\n## Dependencies"))
    results = sp.check_headings([target], TEMPLATES)
    assert results[0]["stray"] == ["## Ledger Notes"]
    assert sp.main(["check-headings", str(out)]) == 1


def test_check_headings_plan_specific_h3_accepted_and_later_h2_stray(tmp_path):
    spec = make_spec()
    spec["optional_sections"] = ["Plan-Specific Sections"]
    files, _rec = sp.render_all(spec, TEMPLATES)
    text = files["QZX-Master-Plan.md"]
    assert "\n## Plan-Specific Sections" in text
    ok = text + "\n### Ledger Notes\n\nkept\n"
    assert sp.check_text(ok, *sp.template_heading_sets(TEMPLATES)["master"])[1] == []
    bad = ok + "\n## References\n"
    assert sp.check_text(bad, *sp.template_heading_sets(TEMPLATES)["master"])[1] == ["## References"]


def _scaffolding_master_text():
    """A Master Plan body filled from the scaffolding template's own fenced body."""
    return sp.read_lf(TEMPLATES / "scaffolding-master-plan.md").split("```markdown\n", 1)[1].split("\n```\n", 1)[0] + "\n"


def test_check_headings_grades_a_scaffolding_master_against_its_own_template(tmp_path, capsys):
    target = tmp_path / "QZX-Master-Plan.md"
    target.write_text(_scaffolding_master_text(), encoding="utf-8", newline="\n")
    results = sp.check_headings([target], TEMPLATES)
    assert (results[0]["kind"], results[0]["stray"]) == ("scaffolding-master", [])
    assert results[0]["h2"] == 16
    assert sp.main(["check-headings", str(target)]) == 0
    out = capsys.readouterr().out
    assert "kind=scaffolding-master" in out and "stray=0" in out and "stray_h2=0 files=1" in out


SHARED_MASTER_SECTIONS = ("## Execution Ordering", "## Decisions (Locked)")


def _master_sections_that_differ(master, scaffolding):
    """The shared headings that either template lacks, or whose two sections differ."""
    def sections(template):
        _pre, secs = sp.split_sections(sp.extract_body(template))
        return {sp.norm_heading(sec[0]): sec for sec in secs}

    a, b = sections(master), sections(scaffolding)
    return [h for h in SHARED_MASTER_SECTIONS if h not in a or h not in b or a[h] != b[h]]


def test_the_two_master_templates_hold_the_same_ordering_and_decisions_sections():
    assert _master_sections_that_differ(
        TEMPLATES / "master-plan.md", TEMPLATES / "scaffolding-master-plan.md") == []


@pytest.mark.parametrize("heading, old, new", [
    ("## Execution Ordering", b"**Declared ordering:**", b"**Declared Ordering:**"),
    ("## Decisions (Locked)", b"| D1 |", b"| D2 |"),
])
def test_the_master_section_parity_check_names_a_changed_section(tmp_path, heading, old, new):
    data = (TEMPLATES / "scaffolding-master-plan.md").read_bytes()
    assert data.count(old) == 1
    changed = tmp_path / "scaffolding-master-plan.md"
    changed.write_bytes(data.replace(old, new))
    assert _master_sections_that_differ(TEMPLATES / "master-plan.md", changed) == [heading]


def test_check_headings_keeps_grading_a_standard_master_as_master(tmp_path, rendered):
    out = _write(tmp_path, rendered)
    target = out / "QZX-Master-Plan.md"
    target.write_bytes(target.read_bytes().replace(
        b"## Dependencies", b"## Sprint-to-Part Mapping\n\nx\n\n## Dependencies"))
    results = sp.check_headings([target], TEMPLATES)
    assert (results[0]["kind"], results[0]["stray"]) == ("master", ["## Sprint-to-Part Mapping"])


def test_check_headings_flags_an_h2_after_the_scaffolding_catch_all(tmp_path):
    target = tmp_path / "QZX-Master-Plan.md"
    target.write_text(_scaffolding_master_text() + "\n## Unknown Notes\n\nx\n", encoding="utf-8", newline="\n")
    results = sp.check_headings([target], TEMPLATES)
    assert (results[0]["kind"], results[0]["stray"]) == ("scaffolding-master", ["## Unknown Notes"])


def test_check_headings_ignores_h2_inside_a_fence():
    patterns, catch = sp.template_heading_sets(TEMPLATES)["task"]
    text = "## Objective\n\n```markdown\n## Not A Section\n```\n\n## Notes for Agent\n"
    assert sp.check_text(text, patterns, catch) == (2, [])


# ---- check-scope-line

SCOPE_CLAUSE = "Execute ONLY"


def test_check_scope_line_fresh_render_passes_and_skips_direct(tmp_path, rendered):
    out = _write(tmp_path, rendered)
    results = sp.check_scope_lines([out])
    assert [(Path(r["path"]).name, r["count"]) for r in results] == [("QZX-S01-01-Orchestration.md", 1)]
    assert sp.main(["check-scope-line", str(out)]) == 0


def test_check_scope_line_flags_a_removed_clause(tmp_path, rendered):
    out = _write(tmp_path, rendered)
    target = out / ORCH_DELEGATED
    target.write_bytes(target.read_bytes().replace(SCOPE_CLAUSE.encode(), b"Run"))
    assert sp.check_scope_lines([target])[0]["count"] == 0
    assert sp.main(["check-scope-line", str(out)]) == 1


def test_check_scope_line_flags_a_duplicated_clause(tmp_path, rendered):
    out = _write(tmp_path, rendered)
    target = out / ORCH_DELEGATED
    target.write_bytes(target.read_bytes() + b"\n" + SCOPE_CLAUSE.encode() + b" QZX-S01-01-01.\n")
    assert sp.check_scope_lines([target])[0]["count"] == 2
    assert sp.main(["check-scope-line", str(out)]) == 1


def test_check_scope_line_skips_a_direct_orchestration_and_reports_a_missing_path(tmp_path, rendered):
    out = _write(tmp_path, rendered)
    direct = out / ORCH_DIRECT
    direct.write_bytes(direct.read_bytes().replace(SCOPE_CLAUSE.encode(), b"Run"))
    assert sp.check_scope_lines([direct]) == []
    assert sp.main(["check-scope-line", str(direct)]) == 0
    assert sp.main(["check-scope-line", str(tmp_path / "no-such-folder")]) == 2
