"""Tests for scripts/render_blocks.py: which section, callout and list item of a template a document keeps."""

import re
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import plan_build as pb
import plan_fields as pf
import render_blocks as rb
import scaffold_plan as sp
from plan_conditions import CONDITIONS
from test_plan_build import Build, add_keys, bodies_set, index_of, under
from test_plan_fields import Sample
from test_render_rows import (
    MASTER,
    ORCHESTRATION,
    PARSE,
    REPORT,
    SPRINT_PLAN,
    line_of,
    pairs_of,
    render_2,
)
from test_scaffold_deviations import unmarked_blocks
from test_scaffold_plan import TEMPLATES, make_spec

RECOVERY = ORCHESTRATION.replace("Orchestration", "Recovery")
DIRECT = f"{REPORT.rpartition('/')[0]}/QZX-S01-02-Orchestration.md"
WHEN_2, WHEN_1 = "<!-- REQUIRED when: spec version is 2 -->", "<!-- REQUIRED when: spec version is 1 -->"
TASK_1 = "QZX-S01-01-01"


@pytest.fixture
def sample(tmp_path):
    return Sample(tmp_path)


@pytest.fixture(scope="module")
def rendered_1():
    return sp.render_all(make_spec(), TEMPLATES)[0]


def doc(body, *holds, version=2, kind="sprint", chosen=()):
    """A template text as the renderer prints it for a document with these conditions."""
    env = SimpleNamespace(tmpl=kind, rec=sp.Rec(), vals={}, spec={}, item={}, version=version, holds={f"spec version is {version}", *holds}, typed_task=None)
    return sp.render_doc(body, env, [], chosen)


# ---- a section, a callout and a list item

def test_a_section_goes_with_all_that_stands_in_it_and_with_its_separator():
    body = f"""# Title

## A <!-- REQUIRED -->

a

---

## B <!-- REQUIRED when: gates has any -->

### C {WHEN_2}

> [!note] D {WHEN_2}
> d

---

## E <!-- REQUIRED -->

e
"""
    assert doc(body) == "# Title\n\n## A <!-- REQUIRED -->\n\na\n\n---\n\n## E <!-- REQUIRED -->\n\ne\n"
    assert doc(body, "gates has any") == body


@pytest.mark.parametrize("follows", ["### Next <!-- REQUIRED -->", "---\n\n## Next <!-- REQUIRED -->", "## Next <!-- REQUIRED -->"])
def test_a_dropped_h3_ends_at_the_next_heading_and_leaves_the_separator(follows):
    body = f"## A <!-- REQUIRED -->\n\na\n\n### B <!-- REQUIRED when: claims has any -->\n\nb\n\n#### C <!-- REQUIRED -->\n\nc\n\n{follows}\n\nn\n"
    assert doc(body) == f"## A <!-- REQUIRED -->\n\na\n\n{follows}\n\nn\n"
    assert doc(body, "claims has any") == body


@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize("mark", ["<!-- OPTIONAL — by name -->", "<!-- REQUIRED when: gates has any -->"])
def test_a_dropped_last_section_keeps_the_footer_of_the_file(version, mark):
    body = f"## A <!-- REQUIRED -->\n\na\n\n---\n\n## B {mark}\n\nb\n\n---\n\n**Next Step:** go\n"
    assert doc(body, version=version) == "## A <!-- REQUIRED -->\n\na\n\n---\n\n**Next Step:** go\n"


def test_a_dropped_last_h3_keeps_the_footer_of_the_file():
    body = "## A <!-- REQUIRED -->\n\na\n\n### B <!-- REQUIRED when: gates has any -->\n\nb\n\n---\n\n**Next Step:** go\n"
    assert doc(body) == "## A <!-- REQUIRED -->\n\na\n\n---\n\n**Next Step:** go\n"


def test_a_section_inside_a_pair_ends_with_the_pair():
    body = ("## A <!-- REQUIRED -->\n\n<!-- from: x -->\n### B <!-- REQUIRED when: gates has any -->\n\n<!-- from: y -->\nb\n<!-- /from: y -->\n"
            "<!-- /from: x -->\n\nafter\n")
    assert doc(body) == "## A <!-- REQUIRED -->\n\n<!-- from: x -->\n<!-- /from: x -->\n\nafter\n"


def test_a_callout_goes_alone_also_from_a_group_of_quotes():
    body = """## A <!-- REQUIRED -->

> [!note] One <!-- REQUIRED when: effects has any -->
> one
> [!gate] Two <!-- REQUIRED -->
> two

> plain
"""
    assert doc(body) == "## A <!-- REQUIRED -->\n\n> [!gate] Two <!-- REQUIRED -->\n> two\n\n> plain\n"
    assert doc(body, "effects has any") == body


def test_a_nested_callout_has_a_mark_of_its_own():
    body = "## A <!-- REQUIRED -->\n\n> [!note] One <!-- REQUIRED -->\n> one\n> > [!gate] Two <!-- REQUIRED when: effects has any -->\n> > two\n>\n> end\n"
    assert doc(body) == "## A <!-- REQUIRED -->\n\n> [!note] One <!-- REQUIRED -->\n> one\n>\n> end\n"
    assert doc(body, "effects has any") == body
    with pytest.raises(ValueError, match=r"callout '\[!gate\] Two' has no mark"):
        doc(body.replace(" <!-- REQUIRED when: effects has any -->", ""))


def test_a_list_item_goes_with_its_indented_lines_wherever_its_mark_stands():
    body = f"""## A <!-- REQUIRED -->

- [ ] one
- [ ] <!-- REQUIRED when: gates has any --> two
  1. step

  the end of two
- [ ] three {WHEN_1}
- [ ] four
"""
    assert doc(body) == "## A <!-- REQUIRED -->\n\n- [ ] one\n- [ ] four\n"
    assert "two\n  1. step\n\n  the end of two\n- [ ] four" in doc(body, "gates has any")


def test_an_item_ends_where_its_pair_ends():
    body = "## A <!-- REQUIRED -->\n\n<!-- from: x -->\n- [ ] one <!-- REQUIRED when: gates has any -->\n<!-- /from: x -->\n- [ ] two\n"
    assert doc(body) == "## A <!-- REQUIRED -->\n\n<!-- from: x -->\n<!-- /from: x -->\n- [ ] two\n"


def test_a_mark_in_a_fence_or_a_code_span_is_text():
    mark = "<!-- REQUIRED when: gates has any -->"
    body = f"""## A <!-- REQUIRED -->

```text
### B {mark}
> [!note] C
- [ ] D {mark}
```

> [!note] E <!-- REQUIRED -->
> ```
> [!note] F
> - G {mark}
> ```

- Write `{mark}` beside it.

A line with `{mark}`.

```markdown
## H
> [!note] I
```
"""
    assert doc(body) == body


def test_a_callout_with_its_own_condition_stays_below_a_dropped_h3():
    body = f"""## A <!-- REQUIRED -->

### B {WHEN_1}

b

> [!note] C <!-- REQUIRED when: effects has any -->
> c

> [!note] D <!-- REQUIRED when: runs has long -->
> d

> [!note] E <!-- REQUIRED -->
> e

---

## F <!-- REQUIRED -->
"""
    assert doc(body, "effects has any", "runs has long") == """## A <!-- REQUIRED -->

> [!note] C <!-- REQUIRED when: effects has any -->
> c

> [!note] D <!-- REQUIRED when: runs has long -->
> d

---

## F <!-- REQUIRED -->
"""
    assert doc(body) == "## A <!-- REQUIRED -->\n\n---\n\n## F <!-- REQUIRED -->\n"
    assert "[!note]" not in doc(body.replace("## A <!-- REQUIRED -->", "## A <!-- REQUIRED when: gates has any -->"), "effects has any")


@pytest.mark.parametrize(("marks", "one", "two"), [
    ("<!-- REQUIRED when: gates has any --> <!-- OPTIONAL — a gate -->", False, True),
    ("<!-- REQUIRED when: spec version is 1 --> <!-- OPTIONAL — a list -->", False, False),
    ("<!-- OPTIONAL — a list --> <!-- REQUIRED when: gates has any -->", False, False),
    ("<!-- REQUIRED --> <!-- REQUIRED when: claims has any -->", True, True),
    ("<!-- REQUIRED when: gates has any --> <!-- REQUIRED -->", False, True)])
def test_the_first_of_two_marks_decides_for_version_2_and_optional_for_version_1(marks, one, two):
    body = f"## A <!-- REQUIRED -->\n\n## B {marks}\n\nb\n"
    assert [("\nb\n" in doc(body, "gates has any", version=version)) for version in (1, 2)] == [one, two]
    if "OPTIONAL" in marks:
        assert "\nb\n" in doc(body, version=1, chosen=["B"])
        assert ("\nb\n" in doc(body, chosen=["B"])) == marks.startswith("<!-- OPTIONAL")


# ---- what version 2 refuses

@pytest.mark.parametrize(("line", "said"), [
    ("### Bare", r"sprint-plan\.md: the heading '### Bare' has no mark.*REQUIRED when"), ("#### Bare", "heading '#### Bare' has no mark"),
    ("> [!note] Bare", "callout .*Bare' has no mark"), ("### Old <!-- CONDITIONAL — by hand -->", "no mark"),
    ("### Old <!-- REQUIRED for DELEGATED mode -->", "no mark"), ("### Old (`<!-- x -->`) <!-- REQUIRED -->", None),
    ("### Old <!-- REQUIRED when any task asks -->", "no mark"), ("### New <!-- REQUIRED when: gates has some -->", "unknown condition 'gates has some'.*gates has any"),
    ("> [!note] New <!-- REQUIRED when: Gates has any -->", "unknown condition"), ("- [ ] New <!-- REQUIRED when: x -->", "item .*unknown condition 'x'"),
    ("A line <!-- REQUIRED when: gates has any -->", "no heading, callout or list item"), ("- [ ] An item without a mark", None),
    ("### Good <!-- REQUIRED when:  gates has any  -->", None), ("A line <!-- REQUIRED -->", None)])
def test_a_block_that_nobody_can_judge_stops_the_render_of_version_2(line, said):
    for body in (f"## A <!-- REQUIRED -->\n\n{line}\n", f"## A <!-- REQUIRED when: claims has any -->\n\n{line}\n"):
        doc(body, version=1)
        if said:
            with pytest.raises(ValueError, match=said):
                doc(body)
        else:
            doc(body)


def test_a_template_with_an_unmarked_heading_stops_the_render_of_a_version_2_plan(sample, tmp_path):
    folder = tmp_path / "templates"
    shutil.copytree(TEMPLATES, folder)
    path = folder / "task-file.md"
    path.write_text(path.read_text(encoding="utf-8").replace("## Notes for Agent <!-- REQUIRED when: spec version is 2 -->", "## Notes for Agent"), encoding="utf-8")
    assert "## Notes for Agent" in sp.render_all(make_spec(), folder)[0][PARSE].split("\n")
    spec = sample.derived()[0]
    with pytest.raises(ValueError, match=r"task-file\.md: the heading '## Notes for Agent' has no mark"):
        sp.render_all(pf.to_core(spec, sample.root), folder, project_root=sample.root, fields=spec)


def test_the_shipped_templates_render_for_version_2_without_an_unmarked_block(sample):
    _spec, files = render_2(sample)
    for rel in (MASTER, SPRINT_PLAN, ORCHESTRATION, RECOVERY, PARSE):
        # The handler of the checks writes a callout of its own, which has no mark.
        assert [line for line in unmarked_blocks(files[rel].partition("```markdown")[0]) if line.startswith("#")] == [], rel
    text = "".join(files.values())
    assert WHEN_1 not in text and not re.search(r"REQUIRED when: (?!spec version is 2)(?!" + "|".join(map(re.escape, CONDITIONS)) + ")", text)


# ---- the files of version 2

def test_the_blocks_of_a_task_file_follow_its_fields(sample):
    files = render_2(sample)[1]
    parse, report = files[PARSE], files[REPORT]
    for title, one, two in (("### Claims", True, False), ("### Change-Surface Census", True, False), ("### Schema Pin", False, False),
                            ("### Rules of the Repositories", False, False), ("### Per-File-Type Commands", False, False),
                            ("## Verification Commands", True, True), ("## Notes for Agent", True, True)):
        assert [f"\n{title}" in text for text in (parse, report)] == [one, two], title
    assert "The Context subtotal is a strict identity" not in parse and "[!verify] Before / After Commands" in parse


def test_the_blocks_of_the_other_session_mode_go(sample):
    sample.spec["sprints"][0]["sessions"][0]["mode"] = "DELEGATED"
    files = render_2(sample)[1]
    for title in ("### Context Boundary", "## Dispatch Layers", "## Spawn-Prompt Skeleton", "## Orchestrator Post-Dispatch Checklist", "## Status Block Return Contract"):
        assert [f"\n{title}" in files[rel] for rel in (ORCHESTRATION, DIRECT)] == [True, False], title
    assert "\n```markdown\n" not in files[DIRECT] and "\n## Post-Session Checklist" in files[DIRECT]


def test_the_list_items_of_the_checklist_follow_the_version(sample, rendered_1):
    for text, two in ((render_2(sample)[1][DIRECT], True), (rendered_1[ORCHESTRATION], False)):
        found = [name in text for name in ("**Guard the earlier outputs**", "**Release review**", "**Route the open flags**", "**Git commit and push, {run:repo}**")]
        assert found == [two] * 4
        assert ("**Git commit and push** " in text) == (not two)
        assert "  1. Read `git -C {run:repo} status" not in text or two


def test_the_gate_section_needs_a_gate_and_no_name_in_optional_sections(sample):
    assert not any("## User-Action Gate <!--" in text for text in render_2(sample)[1].values())
    sample.spec["sprints"][0]["sessions"][0]["gates"] = [
        {"id": "G1", "before": TASK_1, "hands": "The costs", "outcomes": [{"value": "go", "allows": "yes", "then": "start"}]}]
    files = render_2(sample)[1]
    assert {rel for rel, text in files.items() if "\n## User-Action Gate <!--" in text} == {ORCHESTRATION, RECOVERY}
    assert "\n### Paid Effects" in files[MASTER]
    asked = render_2(Sample(sample.root.parent / "other"), lambda core: core["sprints"][0]["sessions"][0].update(optional_sections=["User-Action Gate"]))[1]
    assert "\n## User-Action Gate <!--" not in asked[ORCHESTRATION]


def test_a_rule_that_only_a_body_text_names_keeps_its_section(sample):
    rule = sample.root / ".claude/rules/rows.md"
    rule.parent.mkdir(parents=True)
    rule.write_text("---\npaths:\n  - none/**\n---\n\n# Rows\n\nNo tabs.\n", encoding="utf-8")
    spec = sample.derived()[0]
    title, texts = "\n### Rules of the Repositories", {"fills": {("step 1", None): "Follow `.claude/rules/rows.md`."}, "sections": {}}
    for bodies, kept in ((None, False), ({"S01-01-01": texts}, True), ({"S01-01-02": texts}, False)):
        files = sp.render_all(pf.to_core(spec, sample.root), TEMPLATES, project_root=sample.root, fields=spec, bodies=bodies)[0]
        assert (title in files[PARSE]) == kept


# ---- omit_sections

def test_an_omitted_block_leaves_its_reason(sample):
    sample.spec["facts"].append({"id": "why", "kind": "value", "value": "one caller", "from": "assumption"})
    sample.task["omit_sections"] = [{"name": "Change-Surface Census", "reason": "The name has {fact:why}, and\n `{{x}}` --> stays"},
                                    {"name": "## Verification Commands", "reason": "No command runs {{"}]
    text = render_2(sample)[1][PARSE]
    assert "\n\n<!-- OMITTED: Change-Surface Census: The name has one caller, and `{x}` -- > stays -->\n\n" in text
    assert "\n---\n\n<!-- OMITTED: Verification Commands: No command runs { -->\n\n## Success Criteria" in text
    assert "### Change-Surface Census" not in text and "Before / After Commands" not in text and "\n### Claims" in text


def test_an_omitted_callout_leaves_its_reason(sample):
    sample.task["effects"] = [{"step": 1, "kind": "delete", "target": "docs/old.md"}]
    sample.task["omit_sections"] = [{"name": "Connectivity Precheck Placement", "reason": "No network"}]
    text = render_2(sample)[1][PARSE]
    assert "\n<!-- OMITTED: Connectivity Precheck Placement: No network -->\n" in text and "[!practice] Connectivity" not in text


@pytest.mark.parametrize("name", ["Objective", "Claim", "Per-File-Type Commands", "Plan-Specific Sections"])
def test_a_name_that_no_conditional_block_has_is_refused(sample, name):
    sample.task["omit_sections"] = [{"name": name, "reason": "Not here"}]
    with pytest.raises(ValueError, match=rf"{TASK_1}, `omit_sections`: '{name}' is no conditional block of task-file\.md.*Claims"):
        render_2(sample)


@pytest.mark.parametrize("name", ["A Command Over the Foreground Ceiling Carries a Poll and a Stall Rule", "Connectivity Precheck Placement", "Schema Pin"])
def test_a_block_whose_condition_does_not_hold_can_be_omitted(sample, name):
    assert name not in render_2(sample)[1][PARSE]
    sample.task["omit_sections"] = [{"name": name, "reason": "Not here"}]
    text = render_2(sample)[1][PARSE]
    assert text.count(name) == 1 and f"\n<!-- OMITTED: {name}: Not here -->\n" in text


def test_a_block_inside_a_dropped_section_can_be_omitted():
    body = f"## A {WHEN_2}\n\n## B <!-- REQUIRED when: gates has any -->\n\n### C <!-- REQUIRED when: gates has any -->\n\ntext"
    sections = [part.split("\n") for part in re.split(r"(?=^## )", body, flags=re.MULTILINE) if part]
    env = SimpleNamespace(tmpl="task", version=2, holds={"spec version is 2"}, rec=SimpleNamespace(names=lambda *_args: None), typed_task={"omit_sections": [{"name": "C", "reason": "No gate"}]},
                          typed_plan={"spec_version": 2}, project_root=None, spec={"abbrev": "QZX"}, sprint={"number": 1}, session={"number": 1}, task={"number": 1})
    assert "\n".join(line for part in rb.kept_sections(sections, env, "task-file.md") for line in part).strip() == f"## A {WHEN_2}"


# ---- version 1

@pytest.mark.parametrize(("line", "kept"), [
    ("### B", True), (f"### B {WHEN_1}", True), (f"### B {WHEN_2}", True), (f"> [!note] B {WHEN_2}", True), (f"- [ ] {WHEN_2} B", False), (f"- [ ] B {WHEN_1}", True),
    ("- [ ] B <!-- REQUIRED when: mode is DIRECT -->", False), ("- [ ] B <!-- REQUIRED when: mode is DELEGATED -->", True),
    ("### B <!-- REQUIRED when: mode is DIRECT -->", True), ("### B <!-- REQUIRED when: mode is DELEGATED -->", True),
    *((f"### B <!-- REQUIRED when: {name} has any -->", False) for name in ("claims", "rules", "items", "gates")), ("> [!note] B <!-- REQUIRED when: gates has any -->", False),
    *((f"### B <!-- REQUIRED when: {name} -->", True) for name in ("effects has any", "changes has any", "outputs has sql", "nobody knows this")),
    ("### B <!-- OPTIONAL -->", True)])
def test_version_1_drops_only_what_version_2_fills(line, kept):
    text = doc(f"## A <!-- REQUIRED -->\n\na\n\n{line}\n", version=1)
    assert text == f"## A <!-- REQUIRED -->\n\na\n{f'{chr(10)}{line}{chr(10)}' if kept else ''}"


def test_version_1_loses_the_parts_table_with_its_lead_sentence():
    body = "## A <!-- REQUIRED -->\n\n{what}\n\nThe table gives\nthe parts.\n\n<!-- from: parts -->\n| a |\n|---|\n<!-- /from: parts -->\n\nb\n"
    assert doc(body, version=1, kind="task") == "## A <!-- REQUIRED -->\n\n<!-- FILL: {what} -->\n\nb\n"
    assert "| a |" in doc(body, version=1, kind="sprint") and "<!-- from" not in doc(body, version=1, kind="sprint")
    other = body.replace("The table gives\nthe parts.\n\n", "")
    assert doc(other, version=1, kind="task") == "## A <!-- REQUIRED -->\n\n<!-- FILL: {what} -->\n\nb\n"


def test_a_plan_of_version_1_shows_no_empty_section_of_version_2(rendered_1):
    task, master = rendered_1[PARSE], rendered_1[MASTER]
    assert not any(title in task for title in ("### Claims", "### Rules of the Repositories", "| Output | Part | Kind |", "The table gives the literal name of each part"))
    assert "### Paid Effects" not in master and "## Requirement Traceability" not in master
    assert "## Verification Commands" in task and "{what" not in task


def test_version_1_has_one_heading_for_the_requirements():
    spec = make_spec()
    spec["optional_sections"] = ["Requirement Traceability"]
    files = sp.render_all(spec, TEMPLATES)[0]
    assert files[MASTER].count("\n## Requirement Traceability <!--") == 1
    assert "| Req | Requirement | Surface |" in files[MASTER]
    index = pb.doc_index(files, TEMPLATES)
    assert [heading for doc_id, info in index.items() if info["kind"] == "master" for heading in info["headings"]].count("## Requirement Traceability") == 1


def test_a_build_of_version_1_places_an_authored_body_once(tmp_path, capsys):
    spec = make_spec()
    spec["optional_sections"] = ["Requirement Traceability"]
    index = index_of(tmp_path, spec)
    heading = "## Requirement Traceability"
    (master,) = (name for name, info in index.items() if info["kind"] == "master")
    table = "| Req | Requirement |\n|---|---|\n| R-1 | Open the ledger |"
    bodies = add_keys(bodies_set(index, under(index, master, heading)), master, f"<!-- section: {heading} -->\n\n{table}\n")
    build = Build(tmp_path, capsys, bodies, spec)
    code, out = build.run()
    assert code == 0, out
    text = (build.out / MASTER).read_text(encoding="utf-8")
    assert text.count("R-1") == text.count(heading) == 1
    assert table in text.split(f"\n{heading} <!-- REQUIRED when: spec version is 1 -->")[1].split("\n## ")[0]


def test_the_pairs_of_a_kept_block_stand_and_those_of_a_dropped_one_go(sample):
    text = render_2(sample)[1][PARSE]
    names = [name for name, _inner in pairs_of(text)]
    assert "claims" in names and "rules" not in names and "helpers" not in names
    assert line_of(text, "### Claims").endswith("<!-- REQUIRED when: claims has any -->")
    assert rb.block_name("### Field Mapping (Required for MERGE/upsert tasks) <!-- REQUIRED when: x -->") == "Field Mapping"


# ---- the optional sections that follow their rows

def test_the_rows_of_the_build_decide_two_optional_sections_of_version_2(monkeypatch):
    import render_handovers
    import render_overview
    deferral, flags = "Deferred Authoring", "Pre-Known Cross-Task Coordination Flags"
    body = "\n".join(f"## {name} <!-- OPTIONAL -->\n\ntext\n" for name in (deferral, flags, "Other Notes"))
    for rows, chosen, master, orchestration in (([], (), [], []), ([1], (), [deferral], [flags]), ([], (deferral, flags), [], [flags]), ([1], (deferral, flags), [deferral], [flags])):
        monkeypatch.setattr(render_overview, "deferred_rows", lambda env, rows=rows: rows)
        monkeypatch.setattr(render_handovers, "flag_rows", lambda env, rows=rows: rows)
        for kind, kept in (("master", master), ("orchestration", orchestration)):
            text = doc(body, kind=kind, chosen=chosen)
            assert [name for name in (deferral, flags) if f"## {name}" in text and (kind == "master") == (name == deferral)] == kept
        old = doc(body, version=1, kind="master", chosen=chosen)
        assert [name for name in (deferral, flags) if f"## {name}" in old] == list(chosen)
