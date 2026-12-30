"""Tests for scripts/plan_open_slots.py: the template slots of a plan of version 2 that nothing filled.

Each case renders the sample plan of version 2 from a copy of the shipped templates, and `filled` puts a body into each author marker.
"""

import shutil
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_build as pb
import plan_fields as pf
import plan_open_slots as ps
import scaffold_plan as sp
from test_plan_fields import Sample
from test_render_rows import INDEX, MASTER, ORCHESTRATION, PARSE, PLAN, REPORT
from test_scaffold_plan import TEMPLATES
from test_typed_build import Plan, built_line, lints

SIGNOFF = "Sprint-01-LedgerCore/QZX-S01-Sprint-Signoff.md"
GOAL = "Clear, specific goal for this task - what must be accomplished"


@pytest.fixture
def sample(tmp_path):
    return Sample(tmp_path)


@pytest.fixture
def templates(tmp_path):
    return shutil.copytree(TEMPLATES, tmp_path / "templates")


def add_line(templates, line, name="task-file.md", before="## Objective"):
    """Put a line into a template, in front of its first line that starts with `before`."""
    path = templates / name
    lines = path.read_bytes().decode("utf-8").replace("\r\n", "\n").split("\n")
    at = next(k for k, row in enumerate(lines) if row.startswith(before))
    path.write_bytes("\n".join([*lines[:at], *line.split("\n"), "", *lines[at:]]).encode("utf-8"))


def render(sample, templates, version=2):
    spec, errors = sample.derived()
    assert errors == []
    shared = {}
    core = pf.to_core(spec, sample.root, shared=shared)
    fields = spec if version == 2 else None
    skeleton, _rec = sp.render_all(core, templates, project_root=sample.root, plan_dir=sample.root / PLAN, fields=fields, shared=shared)
    return spec, skeleton


def filled(skeleton, templates, leave=(), text="A written text."):
    """The tree with a body in each author marker, less the names in `leave`."""
    docs = {doc: {"source": "bodies", "sections": {}, "fills": {(name, None): text for name, _h2, _h3 in info["markers"] if name not in leave}}
            for doc, info in pb.doc_index(skeleton, templates).items()}
    files, _left = pb.apply_bodies(skeleton, docs, templates)
    return files


def found(sample, templates, **more):
    _spec, skeleton = render(sample, templates)
    return ps.open_slots(skeleton, filled(skeleton, templates, **more), templates)


def test_the_filled_sample_holds_no_open_slot(sample, templates):
    assert found(sample, templates) == {}


def test_a_slot_that_nothing_fills_is_open_in_each_file_of_its_template(sample, templates):
    add_line(templates, "Owner: {owner name}")
    slots = found(sample, templates, leave=["owner name"])
    assert slots == {rel: ["owner name"] for rel in (PARSE, INDEX, REPORT)}
    assert ps.slot_errors(slots)[0] == f"{PARSE}: no field, no body and no run time name fills the slot {{owner name}}"
    assert found(sample, templates) == {}  # with a body it is no open slot


def test_a_body_that_nobody_wrote_leaves_an_open_slot(sample, templates):
    _spec, skeleton = render(sample, templates)
    slots = ps.open_slots(skeleton, skeleton, templates)
    assert GOAL in slots[PARSE] and MASTER in slots
    assert not {rel for rel in slots if rel.endswith(("-Recovery.md", "-Orchestration.md", "-Sprint-Signoff.md"))}


@pytest.mark.parametrize("line", ["Base: {run:base}", "Root: {plugin_root}", "Row: {writeback:measured}"])
def test_a_run_time_name_is_no_open_slot(sample, templates, line):
    add_line(templates, line)
    _spec, skeleton = render(sample, templates)
    assert line in skeleton[PARSE]
    assert ps.open_slots(skeleton, filled(skeleton, templates), templates) == {}


@pytest.mark.parametrize("line", [
    "| Owner | {owner name} |", "Owner: {owner name} since {start day}", "- [ ] 3 files of `{owner name}` | {start day}", "{owner name}",
    "From {start day} by {owner name}",
])
def test_the_place_of_a_slot_on_its_line_does_not_matter(sample, templates, line):
    add_line(templates, line)
    assert found(sample, templates, leave=["owner name"])[PARSE] == ["owner name"]
    # A body of more lines in the other slot moves the words beside it.
    assert found(sample, templates, leave=["owner name"], text="one\ntwo")[PARSE] == ["owner name"]


def test_a_citation_that_nothing_replaced_is_open(sample, templates):
    add_line(templates, "Row size: {fact:row_size}")
    assert found(sample, templates, leave=["fact:row_size"])[PARSE] == ["fact:row_size"]


def test_a_write_back_of_a_figure_does_not_hide_a_slot(sample, templates):
    add_line(templates, "Cost: ~12.5K for {owner name}")
    _spec, skeleton = render(sample, templates)
    files = {rel: text.replace("~12.5K for", "~7K for") for rel, text in filled(skeleton, templates, leave=["owner name"]).items()}
    assert ps.open_slots(skeleton, files, templates)[PARSE] == ["owner name"]


@pytest.mark.parametrize("text", [
    "Run awk '{print $1}' on {owner name}.", "The form is `{owner name}`.", "The marker <!-- FILL: {owner name} --> is filled.",
])
def test_a_brace_in_a_body_text_is_no_slot(sample, templates, text):
    add_line(templates, "{owner name}")
    assert found(sample, templates, text=text) == {}


def test_a_brace_in_a_typed_value_is_no_slot(sample, templates):
    sample.task["steps"][0]["text"] = "Print {N} and {path} of each row with awk '{print $1}'"
    _spec, skeleton = render(sample, templates)
    assert "{print $1}" in skeleton[PARSE] and "{path}" in skeleton[PARSE]
    assert ps.open_slots(skeleton, filled(skeleton, templates), templates) == {}


def test_a_slot_in_a_comment_of_the_template_reaches_no_file(sample, templates):
    add_line(templates, "<!-- Owner: {owner name} -->")
    assert found(sample, templates) == {}


@pytest.mark.parametrize("line", ["> Owner: {owner name}", "```\nOwner: {owner name}\n```"])
def test_a_brace_in_a_callout_or_a_fence_shows_a_form(sample, templates, line):
    add_line(templates, line)
    assert found(sample, templates) == {}


def test_the_signoff_keeps_the_names_that_the_close_fills(sample, templates):
    add_line(templates, "Owner: {owner name}", name="sprint-signoff.md", before="## Verdict")
    _spec, skeleton = render(sample, templates)
    assert "Owner: {owner name}" in skeleton[SIGNOFF]
    assert ps.open_slots(skeleton, skeleton, templates).get(SIGNOFF) is None


def test_an_author_marker_in_the_signoff_is_open_because_no_body_reaches_it(sample, templates):
    add_line(templates, "Owner of {Abbrev}: {owner name}", name="sprint-signoff.md", before="## Verdict")
    assert found(sample, templates) == {SIGNOFF: ["owner name"]}


def test_a_marker_whose_name_the_template_lacks_is_no_slot_of_it(templates):
    tree = {PARSE: "# Task\n\nThe text quotes <!-- FILL: {another name} -->.\n"}
    assert ps.open_slots(tree, tree, templates) == {}


BARE = "| Owner {row} | {owner name} |"


@pytest.mark.parametrize(("line", "slots"), [
    ("| Owner 1 | {owner name} |", {ORCHESTRATION: ["owner name"]}),  # the render passed the slot through
    ("| Owner 1 | the {owner name} of a row |", {}),                  # a typed text that holds the same name
    ("| Reader 1 | {owner name} |", {}),                              # a row of another table
    ("> | Owner 1 | {owner name} |", {}),
])
def test_a_bare_slot_counts_only_in_the_place_of_its_template(templates, line, slots):
    add_line(templates, BARE, name="orchestration.md", before="## ")
    tree = {ORCHESTRATION: f"# Title\n\n{line}\n"}
    assert ps.open_slots(tree, tree, templates) == slots
    assert ps.open_slots(tree, {ORCHESTRATION: "# Title\n\n| Owner 1 | Ana |\n"}, templates) == {}


def test_only_the_files_of_version_2_count_with_the_spec(sample, templates):
    add_line(templates, "Owner: {owner name}")
    spec, skeleton = render(sample, templates)
    files = filled(skeleton, templates, leave=["owner name"])
    assert set(ps.open_slots(skeleton, files, templates, spec)) == {PARSE, INDEX, REPORT}
    sessions = spec["sprints"][0]["sessions"]
    old = {**spec, "spec_version": 1, "sprints": [{**spec["sprints"][0], "sessions": [sessions[0], {**sessions[1], "spec_version": 2}]}]}
    assert set(ps.open_slots(skeleton, skeleton, templates, old)) == {REPORT}
    old["sprints"][0]["sessions"][1] = sessions[1]
    assert ps.open_slots(skeleton, skeleton, templates, old) == {}


def test_a_file_that_is_no_plan_document_holds_no_slot(templates):
    tree = {"Session-01/Outputs/.gitkeep": "", "Session-01/QZX-S01-01-Fields.json": '{"a": "{owner name}"}'}
    assert ps.open_slots(tree, tree, templates) == {}


# ---- the build

def test_a_build_with_an_open_slot_writes_nothing(tmp_path, capsys, templates):
    plan = Plan(tmp_path, capsys)
    add_line(templates, "Owner: {owner name}")
    plan.fill()
    code, lines = plan.run("build", "--templates", str(templates))
    assert code == 2 and not plan.out.exists() and not plan.manifest.exists()
    found = lints(lines)
    assert len(found) == 3 and all(line.endswith("fills the slot {owner name}") for line in found)


def test_a_build_keeps_the_braces_of_a_typed_text(tmp_path, capsys):
    plan = Plan(tmp_path, capsys)
    plan.task["steps"][0]["text"] = "Print {path} with awk '{print $1}'"
    plan.fill()
    _code, lines = plan.run("build")
    assert built_line(lines).endswith("fill_remaining=0; surviving_placeholders=0")
    assert "{print $1}" in plan.text(PARSE)
