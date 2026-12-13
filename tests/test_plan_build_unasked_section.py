"""Tests for the unasked-section finding of scripts/plan_build.py.

A section body replaces the whole text under its heading. A body over a heading whose span holds no
marker rewrites template text nobody asked the author for. The finding is a `LINT:` error and exit 2,
except for a body the plan held before the check. A record entry of names only marks such a document, so
`lint` and `build` print one `NOTE:` line and exit as before. The build that writes counts for it records
those headings as grandfathered, and only they keep the `NOTE:` line afterwards.

Every index comes from a real render, and every manifest from a real `build`.
"""

import copy
import json
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(TESTS))

import plan_build as pb
import scaffold_plan as sp
from test_plan_build import (
    ORCH_DOC,
    TASK_DOC,
    TEMPLATES,
    Build,
    _task,
    add_keys,
    bodies_set,
    index_of,
    make_spec,
    run_lint,
    under,
)
from test_plan_build_add_sessions import NEW_BODIES, one_session_spec

UNMARKED_H2 = "## Session Objective"  # an Orchestration H2 that holds no marker in the real render
UNMARKED_H3 = "### Comparison-Task Coverage Row (Required when the task's deliverable is a comparison or reconciliation)"
MARKED_H2 = "## Objective"
CHILD_MARKED_H2 = "## Verification Commands"  # its markers sit under its child H3 only


def lint_text(doc, heading):
    return (f"LINT: doc={doc} key=section: {heading}: no marker in this doc asks for this section, so the body "
            "would replace template text. Fix: delete the body from the bodies file.")


def note_text(doc, heading):
    return (f"NOTE: doc={doc} key=section: {heading}: no marker asks for this section, and the plan was built "
            "before this check, so the build keeps the body. Fix: delete the body from the bodies file.")


def finding_lines(out):
    return [line for line in out.splitlines() if "no marker" in line and "asks for this section" in line]


@pytest.fixture(scope="module")
def rendered():
    return sp.render_all(make_spec(), TEMPLATES)[0]


@pytest.fixture(scope="module")
def index(rendered):
    return pb.doc_index(rendered, TEMPLATES)


def section(heading, text="Author text."):
    return f"<!-- section: {heading} -->\n\n{text}\n"


def test_the_fixture_headings_hold_the_marker_state_the_cases_need(index):
    orch, task = index[ORCH_DOC], index[TASK_DOC]
    assert UNMARKED_H2 in orch["headings"] and not under(index, ORCH_DOC, UNMARKED_H2)
    assert UNMARKED_H3 in task["headings"] and not under(index, TASK_DOC, UNMARKED_H3)
    assert under(index, TASK_DOC, MARKED_H2)
    child = [m for m in task["markers"] if m[1] == CHILD_MARKED_H2]
    assert child and all(m[2] for m in child)


# ---- no manifest: the LINT error

def test_no_manifest_an_unasked_h2_body_exits_2_with_one_lint_line(tmp_path, capsys, index):
    code, out = run_lint(tmp_path, capsys, add_keys(bodies_set(index), ORCH_DOC, section(UNMARKED_H2)))
    assert code == 2, out
    assert finding_lines(out) == [lint_text(ORCH_DOC, UNMARKED_H2)]


def test_no_manifest_an_unasked_h3_body_exits_2_with_one_lint_line(tmp_path, capsys, index):
    code, out = run_lint(tmp_path, capsys, add_keys(bodies_set(index), TASK_DOC, section(UNMARKED_H3)))
    assert code == 2, out
    assert finding_lines(out) == [lint_text(TASK_DOC, UNMARKED_H3)]


def test_no_manifest_build_refuses_an_unasked_body(tmp_path, capsys, index):
    code, out = Build(tmp_path, capsys, add_keys(bodies_set(index), ORCH_DOC, section(UNMARKED_H2))).run()
    assert code == 2, out
    assert finding_lines(out) == [lint_text(ORCH_DOC, UNMARKED_H2)]
    assert not (tmp_path / "Exec-QZX").exists()


# ---- a manifest that knows the doc: the NOTE line

def names_only(manifest):
    """Rewrite a built record to {doc: sorted names}, the shape every build before the counts wrote."""
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["markers"] = {doc: sorted(names) for doc, names in data["markers"].items()}
    manifest.write_text(json.dumps(data), encoding="utf-8")


def clean_build(tmp_path, capsys, index):
    """A clean build that writes the manifest with counts, then the clean lint exit it gives."""
    build = Build(tmp_path, capsys, bodies_set(index))
    assert build.run()[0] == 0
    assert ORCH_DOC in pb.marker_record(build.manifest)[0]
    clean = pb.main(["lint", "--spec", str(build.spec), "--bodies-dir", str(build.bodies)])
    capsys.readouterr()
    return build, clean


def built(tmp_path, capsys, index):
    """A plan built before the check: a clean build whose record is rewritten to the names-only shape."""
    build, clean = clean_build(tmp_path, capsys, index)
    names_only(build.manifest)
    return build, clean


def rewrite_bodies(build, bodies):
    for path in build.bodies.iterdir():
        path.unlink()
    for name, text in bodies.items():
        (build.bodies / name).write_bytes(text.encode("utf-8"))


def test_a_known_doc_prints_one_note_line_and_exits_as_the_clean_set(tmp_path, capsys, index):
    build, clean = built(tmp_path, capsys, index)
    rewrite_bodies(build, add_keys(bodies_set(index), ORCH_DOC, section(UNMARKED_H2)))
    code = pb.main(["lint", "--spec", str(build.spec), "--bodies-dir", str(build.bodies)])
    out = capsys.readouterr().out
    assert code == clean, out
    assert finding_lines(out) == [note_text(ORCH_DOC, UNMARKED_H2)]
    assert not [line for line in out.splitlines() if line.startswith("LINT:")]


def test_a_known_doc_builds_and_keeps_the_body_with_one_note_line(tmp_path, capsys, index):
    build, _clean = built(tmp_path, capsys, index)
    rewrite_bodies(build, add_keys(bodies_set(index), ORCH_DOC, section(UNMARKED_H2, "Kept author text.")))
    code, out = build.run()
    assert code == 0, out
    assert finding_lines(out) == [note_text(ORCH_DOC, UNMARKED_H2)]
    assert "Kept author text." in build.orchestration().read_text(encoding="utf-8")


def test_a_doc_the_record_does_not_know_exits_2_with_the_lint_line(tmp_path, capsys, index):
    build, _clean = built(tmp_path, capsys, index)
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"].append(_task(3, "CheckRows", "Sonnet", [2], ["src/orchard/check.py"]))
    build.spec.write_text(json.dumps(spec), encoding="utf-8")
    grown = pb.doc_index(sp.render_all(spec, TEMPLATES)[0], TEMPLATES)
    new_doc = "S01-01-03"
    assert new_doc in grown and new_doc not in pb.marker_record(build.manifest)[0]
    rewrite_bodies(build, add_keys(bodies_set(grown), new_doc, section(UNMARKED_H3)))
    code = pb.main(["lint", "--spec", str(build.spec), "--bodies-dir", str(build.bodies)])
    out = capsys.readouterr().out
    assert code == 2, out
    assert finding_lines(out) == [lint_text(new_doc, UNMARKED_H3)]


# ---- a record that holds counts: only the grandfathered headings keep the NOTE

def other_unasked(index, doc=ORCH_DOC, taken=UNMARKED_H2):
    """A second heading of `doc` that no marker asks for."""
    every = body_of(*index[doc]["headings"])
    return next(heading for heading in pb.unasked_sections(every, index[doc]) if heading != taken)


def test_after_a_clean_first_build_a_new_unasked_body_exits_2(tmp_path, capsys, index):
    build, _clean = clean_build(tmp_path, capsys, index)
    rewrite_bodies(build, add_keys(bodies_set(index), ORCH_DOC, section(UNMARKED_H2, "New author text.")))
    code, out = build.run()
    assert code == 2, out
    assert finding_lines(out) == [lint_text(ORCH_DOC, UNMARKED_H2)]
    assert "New author text." not in build.orchestration().read_text(encoding="utf-8")


def test_an_old_record_grandfathers_its_bodies_and_a_later_unasked_body_exits_2(tmp_path, capsys, index):
    build, _clean = built(tmp_path, capsys, index)
    old = add_keys(bodies_set(index), ORCH_DOC, section(UNMARKED_H2, "Kept author text."))
    rewrite_bodies(build, old)
    code, out = build.run()
    assert code == 0, out
    assert finding_lines(out) == [note_text(ORCH_DOC, UNMARKED_H2)]
    data = json.loads(build.manifest.read_text(encoding="utf-8"))
    assert isinstance(data["markers"][ORCH_DOC], dict)
    assert data["grandfathered"] == {ORCH_DOC: [UNMARKED_H2]}
    code, out = build.run()
    assert code == 0, out
    assert finding_lines(out) == [note_text(ORCH_DOC, UNMARKED_H2)]
    assert "Kept author text." in build.orchestration().read_text(encoding="utf-8")
    second = other_unasked(index)
    rewrite_bodies(build, add_keys(old, ORCH_DOC, section(second)))
    code = pb.main(["lint", "--spec", str(build.spec), "--bodies-dir", str(build.bodies)])
    out = capsys.readouterr().out
    assert code == 2, out
    assert finding_lines(out) == [lint_text(ORCH_DOC, second), note_text(ORCH_DOC, UNMARKED_H2)]


def no_record(manifest):
    """Delete the marker record from a built manifest: the shape every build before the record wrote."""
    data = json.loads(manifest.read_text(encoding="utf-8"))
    del data["markers"]
    data.pop("grandfathered", None)
    manifest.write_text(json.dumps(data), encoding="utf-8")


# The no-manifest case of the three manifest states is
# test_no_manifest_an_unasked_h2_body_exits_2_with_one_lint_line (and the build form,
# test_no_manifest_build_refuses_an_unasked_body).

def test_a_manifest_with_no_record_grandfathers_its_bodies_and_a_later_unasked_body_exits_2(tmp_path, capsys, index):
    build, clean = clean_build(tmp_path, capsys, index)
    no_record(build.manifest)
    old = add_keys(bodies_set(index), ORCH_DOC, section(UNMARKED_H2, "Kept author text."))
    rewrite_bodies(build, old)
    code = pb.main(["lint", "--spec", str(build.spec), "--bodies-dir", str(build.bodies)])
    out = capsys.readouterr().out
    assert code == clean, out
    assert finding_lines(out) == [note_text(ORCH_DOC, UNMARKED_H2)]
    code, out = build.run()
    assert code == 0, out
    assert finding_lines(out) == [note_text(ORCH_DOC, UNMARKED_H2)]
    data = json.loads(build.manifest.read_text(encoding="utf-8"))
    assert isinstance(data["markers"][ORCH_DOC], dict)
    assert data["grandfathered"] == {ORCH_DOC: [UNMARKED_H2]}
    code, out = build.run()
    assert code == 0, out
    assert finding_lines(out) == [note_text(ORCH_DOC, UNMARKED_H2)]
    assert "Kept author text." in build.orchestration().read_text(encoding="utf-8")
    second = other_unasked(index)
    rewrite_bodies(build, add_keys(old, ORCH_DOC, section(second)))
    code = pb.main(["lint", "--spec", str(build.spec), "--bodies-dir", str(build.bodies)])
    out = capsys.readouterr().out
    assert code == 2, out
    assert finding_lines(out) == [lint_text(ORCH_DOC, second), note_text(ORCH_DOC, UNMARKED_H2)]


def test_the_grandfathered_headings_round_trip_through_add_sessions(tmp_path, capsys):
    every = bodies_set(index_of(tmp_path, make_spec()))
    first = {name: text for name, text in every.items() if name != NEW_BODIES}
    first["QZX-bodies-plan.md"] = bodies_set(index_of(tmp_path, one_session_spec()))["QZX-bodies-plan.md"]
    build = Build(tmp_path, capsys, first, one_session_spec())
    assert build.run()[0] in (0, 1)
    names_only(build.manifest)
    rewrite_bodies(build, add_keys(first, ORCH_DOC, section(UNMARKED_H2)))
    assert build.run()[0] in (0, 1)
    granted = json.loads(build.manifest.read_text(encoding="utf-8"))["grandfathered"]
    assert granted == {ORCH_DOC: [UNMARKED_H2]}
    build.spec.write_text(json.dumps(make_spec()), encoding="utf-8")
    (build.bodies / "QZX-bodies-plan.md").write_bytes(every["QZX-bodies-plan.md"].encode("utf-8"))
    (build.bodies / NEW_BODIES).write_bytes(every[NEW_BODIES].encode("utf-8"))
    code = pb.main(["add-sessions", "--spec", str(build.spec), "--bodies-dir", str(build.bodies), "--out",
                    str(build.out), "--config", str(build.config), "--skip-index", "--session", "S01-02"])
    out = capsys.readouterr().out
    assert code in (0, 1), out
    assert json.loads(build.manifest.read_text(encoding="utf-8"))["grandfathered"] == granted, out
    code = pb.main(["lint", "--spec", str(build.spec), "--bodies-dir", str(build.bodies)])
    out = capsys.readouterr().out
    assert finding_lines(out) == [note_text(ORCH_DOC, UNMARKED_H2)], out


# ---- what is not a finding

def test_control_a_body_over_a_marked_heading_exits_0(tmp_path, capsys, index):
    bodies = add_keys(bodies_set(index, skip=under(index, TASK_DOC, MARKED_H2)), TASK_DOC, section(MARKED_H2))
    code, out = run_lint(tmp_path, capsys, bodies)
    assert code == 0, out
    assert finding_lines(out) == []


def test_a_marker_under_a_child_h3_asks_for_its_h2(tmp_path, capsys, index):
    bodies = add_keys(bodies_set(index, skip=under(index, TASK_DOC, CHILD_MARKED_H2)), TASK_DOC,
                      section(CHILD_MARKED_H2))
    code, out = run_lint(tmp_path, capsys, bodies)
    assert code == 0, out
    assert finding_lines(out) == []


def test_an_empty_section_body_prints_no_line(tmp_path, capsys, index):
    code, out = run_lint(tmp_path, capsys, add_keys(bodies_set(index), ORCH_DOC, f"<!-- section: {UNMARKED_H2} -->\n"))
    assert code == 0, out
    assert finding_lines(out) == []


# ---- the design's exemptions

def bare(info):
    """A real index entry with every marker removed, so no heading is asked for by a marker."""
    entry = copy.deepcopy(info)
    entry["markers"] = []
    return entry


def body_of(*headings):
    doc = pb._new_doc("test")
    doc["sections"].update({heading: "Author text." for heading in headings})
    return doc


def test_exemption_the_verification_commands_section(index):
    entry = bare(index[TASK_DOC])
    assert CHILD_MARKED_H2 in pb.UNASKED_EXEMPT
    assert pb.unasked_sections(body_of(CHILD_MARKED_H2), entry) == []
    assert pb.unasked_sections(body_of(MARKED_H2), entry) == [MARKED_H2]  # the same entry flags a plain heading


def test_exemption_the_plan_specific_sections_and_its_h3_bodies(index):
    entry = bare(index[TASK_DOC])
    parent, child = "## Plan-Specific Sections", "### Ledger Migration"
    entry["headings"] += [parent, child]
    entry["nested"].append((child, parent))
    assert parent in pb.UNASKED_EXEMPT
    assert pb.unasked_sections(body_of(parent, child), entry) == []


def test_exemption_an_absent_heading_takes_only_the_absent_error(tmp_path, capsys, index):
    code, out = run_lint(tmp_path, capsys, add_keys(bodies_set(index), TASK_DOC, section("## Ledger Notes")))
    assert code == 2, out
    assert finding_lines(out) == []
    assert f"LINT: doc={TASK_DOC} key=section: ## Ledger Notes: the heading is absent from this doc" in out.splitlines()
