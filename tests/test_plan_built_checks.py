"""Tests for scripts/plan_built_checks.py: dead links, leftovers of the template, broken tables and fences, and versioned plugin paths in built files."""

import json
import os
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import plan_built_checks as bc
import plan_checks as pc
import test_plan_checks
import test_typed_build
from test_plan_checks import one, run, tree, write
from test_plan_wording_checks import with_plan
from test_render_rows import make_meta

root = test_plan_checks.root  # the fixtures
plan = test_typed_build.plan
FOLDER = "Sprint-01-Ledger/Session-01-Rows"
TASK = f"{FOLDER}/QZX-S01-01-01-Sonnet-Task1.md"
NAMES = ("dead-link", "leftover", "table-shape", "plugin-path", "fence-shape")
PLAN = "planwise/Plans/Ledger"


def note(text, **more):
    """A plan in memory whose task file holds this text below a heading."""
    return {**tree([more]), TASK: f"# Task\n\n## Notes for Agent\n\n{text}\n"}


def on_disk(root, files, newline="\n"):
    write(root, {f"{PLAN}/{name}": text for name, text in files.items()}, newline)
    return root / PLAN


def lines_of(files, root, name, **more):
    return [row["line"] for row in run(files, root, name, **more)]


def test_the_entries_are_in_the_list_with_their_moments():
    assert tuple(row["id"] for row in bc.CHECKS) == NAMES and set(NAMES) < {row["id"] for row in pc.CHECKS}
    for row in bc.CHECKS:
        assert (row["versions"], row["moments"], row["severity"]) == ((2,), ("build", "review", "dispatch"), "ERROR")


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("moment", ["lint", "build", "review", "dispatch", "close"])
def test_each_entry_reports_its_faulty_sample_and_passes_its_good_one(root, name, moment):
    held = next(row for row in bc.CHECKS if row["id"] == name)
    assert len(run(held["bad"]["tree"], root, name, at=moment)) == (moment in held["moments"])
    assert [row for row in run(held["good"]["tree"], root, at=moment) if row["check"] in NAMES] == []


def test_a_session_of_version_1_gives_no_hit(root):
    text = "[a](b.md) `~/.claude/plugins/cache/a/planwise/1.2.3/x`\n\n| a |\n|---|\n| 1 | 2 |\n\n```\n```x\n```\n<!-- FILL: {a} -->\n\n## Empty\n"
    old = {**tree([{}], version=1), TASK: text, "QZX-Master-Plan.md": text}
    assert [row for row in run(old, root) if row["check"] in NAMES] == []


@pytest.mark.parametrize("kind", ["DIRECT", "DELEGATED", "Meta"])
def test_a_correct_built_plan_gives_no_hit(plan, kind):
    if kind == "Meta":
        make_meta(plan)
        plan.out = plan.root / "planwise" / "Plans" / "OrchardLedger"
    else:
        for sprint in plan.spec["sprints"]:
            for session in sprint["sessions"]:
                session.update(mode=kind, mode_reason="One short task.")
    plan.fill()
    _code, lines = plan.run("build")
    out = next(path.parent for path in plan.out.rglob("*-Master-Plan.md"))
    assert next(out.rglob("*-Fields.json"), None), lines
    for moment in ("lint", "build", "review", "dispatch"):
        assert [row for row in run(out, plan.root, at=moment) if row["check"] in (*NAMES, "blind-values", "text-code") or "crash" in row["message"]] == [], moment


# ---- dead-link

@pytest.mark.parametrize("target", ["../Session-02-Build/", "../Session-02-Build/QZX-S01-02-Orchestration.md", "../session-02-rows/", "none.md", "qzx-s01-01-01-sonnet-task1.md",
                                    "../../../../../docs/none.md", "<../../../../../docs/the rows.md>", "#no-part", "QZX-S01-01-Orchestration.md#no-part"])
def test_a_link_that_leads_nowhere_is_reported(root, target):
    files = {**tree([{}], [{}]), TASK: f"# Task\n\n## Notes for Agent\n\nRead [this]({target}) first.\n"}
    row = one(run(on_disk(root, files), root, "dead-link"), "ERROR", target.strip("<>"))
    assert (row["file"], row["line"], row["session"], row["field"], row["command"]) == (f"{PLAN}/{TASK}", 5, "S01-01", "S01-01-01 Notes for Agent", f"Read [this]({target}) first.")


@pytest.mark.parametrize("target", ["../Session-02-Rows/", "../Session-02-Rows", "./QZX-S01-01-Orchestration.md", "QZX-S01-01-Orchestration.md#execution-strategy", "#notes-for-agent", "#own-place",
                                    "../../../../../docs/the%20rows.md", "<../../../../../docs/the rows.md>", "../../../../../docs/%C3%A9t%C3%A9.md#l%C3%A9gende", "https://example.org/a.md",
                                    "mailto:a@example.org", "{plugin_root}/scripts/a.py", "../../../../../docs/a.py#L12", '../../QZX-Master-Plan.md "The plan"', "..\\Session-02-Rows"])
def test_a_link_that_leads_somewhere_passes(root, target):
    write(root, {"docs/the rows.md": "# Rows\n", "docs/\u00e9t\u00e9.md": "# \u00c9t\u00e9\n\n## L\u00e9gende\n", "docs/a.py": "x = 1\n"})
    files = {**tree([{}], [{}]), TASK: f"# Task\n\n## Notes for Agent\n\n<a id=\"own-place\"></a>Read [this]({target}) first.\n"}
    assert run(on_disk(root, files), root, "dead-link") == []


@pytest.mark.parametrize("line", ["[the report](Outputs/none.md) (not written yet)", "`[a](none.md)`", "```\n[a](none.md)\n```", "<!-- [a](none.md) -->", "rows\\[0](none.md) and rows[0]", "Write \"see [a](none.md)\" there."])
def test_a_text_that_is_no_link_of_this_file_or_waits_for_the_run_passes(root, line):
    files = note(line)
    assert [row for row in run(on_disk(root, files), root, "dead-link") if "rows" not in line] == []
    assert len(run(on_disk(root, note("[one](Outputs/none.md) (not written yet) and [two](none.md)")), root, "dead-link")) == 1


def test_a_link_to_an_output_of_the_plan_passes(root):
    files = note("Read [the rows](../../../../../docs/rows.md).", outputs=[{"path": "docs/rows.md", "action": "create"}])
    assert run(on_disk(root, files), root, "dead-link") == []


def test_a_link_to_a_report_of_the_session_passes_whatever_the_name_of_the_folder(root):
    outputs = [{"path": "Outputs/report.md", "action": "create"}]
    files = on_disk(root, note("Read [it](Outputs/report.md) and [none](Outputs/none.md).", outputs=outputs))
    assert [row["message"].split()[3] for row in run(files, root, "dead-link")] == ["Outputs/none.md"]
    write(root, {"planwise/config.yaml": "project:\n  name: \"Orchard\"\n  plans_dir: Elsewhere\n"})
    assert len(run(files, root, "dead-link")) == 1


@pytest.mark.parametrize(("target", "hits"), [("../../../../../../lost/x.md", 1), ("../../../../../../lost/", 1), ("../../../../../../../x.md#rows", 1), ("../../../../../README.md", 0), ("../../../../../new/", 0),
                                              ("../../../../../new/rows.md#keys", 0), ("../../../../../new/none.md", 1), ("/far", 0), ("/far/off", 0), ("/far/off/", 0), ("/fa", 1), ("/off", 1)])
def test_an_output_at_the_root_plans_no_link_out_of_the_project(root, target, hits):
    outputs = [{"path": "README.md", "action": "create"}, {"path": "new/rows.md", "action": "create"}, {"path": "far/off/deep/x.md", "action": "create"}]
    assert len(run(on_disk(root, note(f"Read [this]({target}).", outputs=outputs)), root, "dead-link")) == hits


@pytest.mark.parametrize(("heading", "anchor"), [("## The `a_b` Rows, and more!", "the-a_b-rows-and-more"), ("## Rows <!-- REQUIRED -->", "rows"), ("## 1. Rows", "1-rows"), ("## Rows ##", "rows"),
                                                 ("## Rows\n\n## Rows", "rows-1"), ("Rows\n====", "rows"), ("## [Rows](a.md) here", "rows-here"), ("> ## Rows", "rows"), ("## Rows \u2014 Part", "rows--part")])
def test_the_anchors_of_a_heading(heading, anchor):
    assert anchor in bc.anchors(f"# Top\n\n{heading}\n\nText.\n")
    assert "rows" not in bc.anchors("```\n## Rows\n```\n")


def test_a_plan_in_memory_judges_only_the_links_inside_of_it(root):
    assert lines_of(note("[a](../../../docs/none.md) [b](/docs/none.md) [c](C:/none.md) [d](../../QZX-Master-Plan.md)"), root, "dead-link") == []
    assert lines_of(note("[a](../../QZX-Plan.md)"), root, "dead-link") == [5]


# ---- leftover

@pytest.mark.parametrize("text", ["<!-- FILL: {the notes} -->", "```\n<!-- FILL: {command} -->\n```", "> <!-- NEEDS-COMMAND -->", "```\n<!-- NEEDS-COMMAND -->\n```",
                                  "```\n# C1.1 \u00b7 runner \u00b7 work \u2192 expect exit 0\n```", "```\ngrep a b\n# C1.1 \u00b7 runner \u00b7 work\n# C1.2 \u00b7 runner \u00b7 work\n```", "Text.\n\n### Rows"])
def test_what_the_build_left_behind_is_reported(root, text):
    one(run(note(text), root, "leftover"), "ERROR")


@pytest.mark.parametrize("text", ["Search for `<!-- FILL: {name} -->`.", "```\ngrep -F '<!-- FILL:' a.md\n```", "Write `{name}` or {name}.", "Write \"{What it provides}\".", "Fill `{run:folder}`, {plugin_root} and {1, 2}.",
                                  "```\ngrep a b\n# C1.1 \u00b7 runner \u00b7 work\n```", "```\n# id: K1\ngrep a b\n```", "```bash\nawk '{print $1}' a\n```", "### Rows\n\n#### Deep\n\nText.",
                                  "### Rows\n\n<!-- OMITTED: Rows: none is needed -->", "### Rows\n\n```\n### x\n```", "Text.\n\n<!-- REQUIRED --> <!-- from: x -->\n<!-- /from: x -->"])
def test_a_text_that_only_looks_like_a_leftover_passes(root, text):
    assert run(note(text), root, "leftover") == []


def test_a_heading_that_omit_sections_names_passes(root):
    more = {"omit_sections": [{"name": "Rows", "reason": "No row."}]}
    assert run(note("Text.\n\n### Rows", **more), root, "leftover") == []
    assert len(run(note("Text.\n\n### Other", **more), root, "leftover")) == 1
    assert run({**note("Text."), TASK: "# Task\n"}, root, "leftover") == []  # a title can stand alone


def test_a_comment_and_a_place_of_the_template_are_reported(root):
    names, comments, _targets = bc._of_template("sprint")
    assert comments and names
    base = note("Text.")
    name = "Sprint-01-Ledger/QZX-S01-Sprint-Plan.md"
    row = one(run({**base, name: f"# Sprint\n\n{comments[0]}\n"}, root, "leftover"), "ERROR", "comment of the template")
    assert row["line"] == 3 and row["session"] == ""
    place = next(name for name in sorted(bc._of_template("master")[0]) if " " in name and ":" not in name)
    one(run({**base, "QZX-Master-Plan.md": f"# Plan\n\nThe rows: {{{place}}}\n"}, root, "leftover"), "ERROR", f"{{{place}}}")
    assert run({**base, "QZX-Master-Plan.md": f"# Plan\n\nThe rows: `{{{place}}}`\n"}, root, "leftover") == []


def test_a_fence_with_tildes_is_code_and_hides_nothing_behind_it(root):
    place = next(name for name in sorted(bc._of_template("master")[0]) if " " in name and ":" not in name)
    text = f"# Plan\n\n~~~\n```\n{{{place}}}\n~~~\n\nThe rows: {{{place}}}\n"
    assert lines_of({**note("Text."), "QZX-Master-Plan.md": text}, root, "leftover") == [8]
    assert lines_of(note("~~~\n```\n[a](none.md)\n~~~\n\n[b](none.md)\n\n```\n[c](none.md)\n```"), root, "dead-link") == [10]


# ---- table-shape

@pytest.mark.parametrize("row", ["| 1 |", "| 1 | 2 | 3 |", "| 1 | `a | b` |", "| 1 | 2 | |"])
@pytest.mark.parametrize("front", ["", "> ", "  "])
def test_a_row_with_another_number_of_cells_is_reported(root, row, front):
    table = "\n".join(front + line for line in ("| Id | Text |", "|---|---|", "| 0 | x |", row))
    found = one(run(note(table), root, "table-shape"), "ERROR", "its header has 2")
    assert found["line"] == 8 and found["command"] == (front + row).strip()


@pytest.mark.parametrize("text", ["| Id | Text |\n|---|---|\n| 1 | a \\| b |\n| 2 | `a \\| b` |\n| 3 | |", "| 1 | 2 |\n| 3 |", "```\n| a |\n|---|\n| 1 | 2 |\n```", "| a |\n|---|\n\n| 1 | 2 |",
                                  "| a |\n|:-:|\n| 1 |\n\n| a | b |\n|---|--:|\n| 1 | 2 |"])
def test_a_correct_table_passes(root, text):
    assert run(note(text), root, "table-shape") == []


def test_a_separator_with_another_number_of_cells_is_reported(root):
    assert lines_of(note("| a | b |\n|---|\n| 1 | 2 |"), root, "table-shape") == [6]


BROKEN = "# Notes\n\n## Keys\n\n| a | b |\n|---|---|\n| 1 |\n\n## Order\n\n| a | b |\n|---|---|\n| 1 | 2 |\n"


@pytest.mark.parametrize(("more", "field"), [
    ({"changes": [{"kind": "copy", "old": "docs/the notes.md ## Keys", "new": "docs/b.md"}]}, "task[0].changes[0].old"),
    ({"steps": [{"text": "Copy it.", "reads": [{"path": "./docs/the notes.md", "part": "## Keys", "use": "copy", "for": "The table"}]}]}, "task[0].steps[0].reads[0].path")])
def test_a_broken_row_in_a_block_that_a_change_copies_is_reported(root, more, field):
    write(root, {"docs/the notes.md": BROKEN}, newline="\r\n")
    row = one(run(tree([more]), root, "table-shape"), "ERROR", "its header has 2")
    assert (row["file"], row["line"], row["field"], row["session"], row["command"]) == ("docs/the notes.md", 7, field, "S01-01", "| 1 |")
    assert run(tree([json.loads(json.dumps(more).replace("## Keys", "## Order"))]), root, "table-shape") == []
    assert run(tree([json.loads(json.dumps(more).replace('"copy"', '"search"'))]), root, "table-shape") == []


@pytest.mark.parametrize("design", ["docs/notes.md", ["docs/notes.md"], ["docs/notes.md ## Keys", "docs/notes.md"]])
def test_a_design_file_is_read_once(root, design):
    write(root, {"docs/notes.md": BROKEN + "\n```\n```python\n```\n```\n"})
    files = with_plan(tree([{}], [{}]), design=design)
    assert [(row["file"], row["line"], row["field"]) for row in run(files, root) if row["check"] in ("table-shape", "fence-shape")] == [
        ("docs/notes.md", 7, "plan.design"), ("docs/notes.md", 16, "plan.design")]


@pytest.mark.parametrize("part", ["", "## Keys"])
def test_a_line_ends_only_where_an_editor_ends_it(root, part):
    write(root, {"docs/notes.md": ""})
    (root / "docs" / "notes.md").write_bytes(BROKEN.replace("\n", "\u2028\x0c\x85\n", 1).replace("\n", "\r\n", 3).encode())
    files = tree([{"steps": [{"text": "Copy it.", "reads": [{"path": "docs/notes.md", **({"part": part} if part else {}), "use": "copy", "for": "The table"}]}]}])
    assert lines_of(files, root, "table-shape") == [7]


def test_a_design_file_in_the_home_folder_is_read(root, monkeypatch, tmp_path):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    write(tmp_path / "home", {"notes/design.md": BROKEN})
    row = one(run(with_plan(tree([{}]), design="~/notes/design.md"), root, "table-shape"), "ERROR")
    assert (row["file"], row["line"]) == ("~/notes/design.md", 7)


@pytest.mark.parametrize("more", [{"design": "docs/notes.md"}, {}])
def test_a_source_that_nobody_can_read_leaves_both_checks_incomplete(root, more):
    write(root, {"docs/notes.md": "x"})
    (root / "docs" / "notes.md").write_bytes(b"\xff\xfe\x00")
    files, done, notes = with_plan(tree([{} if more else {"steps": [{"text": "Copy it.", "reads": [{"path": "docs/notes.md", "use": "copy", "for": "Rows"}]}]}]), **more), {}, []
    run(files, root, ran=done, notes=notes)
    assert "leftover" in done and not {"table-shape", "fence-shape"} & done.keys()
    assert sum("docs/notes.md" in note and "shape" in note for note in notes) == 2


@pytest.mark.parametrize("design", ["none because the guide states it", "docs/none.md", 7, None, [7, None], {"a": 1}])
def test_a_design_that_names_no_file_raises_nothing(root, design):
    assert [row for row in run(with_plan(tree([{}]), design=design), root) if row["check"] in NAMES or "crash" in row["message"]] == []


# ---- plugin-path

@pytest.mark.parametrize("path", ["C:/Users/x/.claude/plugins/cache/shop/planwise/1.0.15/scripts/a.py", "~/.claude/plugins/cache/shop/planwise/1.0.15", "C:\\x\\plugins\\cache\\shop\\planwise\\1.2.3\\a.py",
                                  "/home/x/.claude/plugins/cache/shop/other/2.0.0-beta.1/a.md", "plugins/planwise/1.0.15/scripts/a.py"])
@pytest.mark.parametrize("form", ["Run `python {}`.", "```\npython \"{}\"\n```", "> Read {} first."])
def test_a_path_into_a_versioned_plugin_folder_is_reported(root, path, form):
    one(run(note(form.replace("{}", path)), root, "plugin-path"), "ERROR", "{plugin_root}")


@pytest.mark.parametrize("text", ["`{plugin_root}/scripts/a.py`", "planwise 1.2.3", "planwise--v1.2.3", "https://example.org/planwise/1.2.3/notes", "~/.claude/plugins/cache/shop/planwise/", "my-planwise/1.2.3/a", "docs/1.2.3/a.md"])
def test_a_text_that_names_no_versioned_folder_passes(root, text):
    assert run(note(text), root, "plugin-path") == []


# ---- fence-shape

@pytest.mark.parametrize("text", ["```\nx\n```python\ny\n```\n```", "```markdown\n```bash\nx\n```\n```", "~~~\n~~~x\n~~~\n~~~", "> ```\n> ```x\n> ```\n> ```", "- ```\n  ```x\n  ```\n  ```", "```\n````x\n````\n```"])
def test_a_fence_inside_a_fence_that_it_closes_is_reported(root, text):
    row = one(run(note(text), root, "fence-shape"), "ERROR", "line 5")
    assert row["line"] in (6, 7)


@pytest.mark.parametrize("text", ["````\n```python\nx\n```\n````", "~~~\n```x\n```\n~~~", "```\na\n```\n\n```python\nb\n```", "```\n``x``\n```", "> ```\n> a\n\n```python\nb\n```", "```a``` is code\n\n```python\nb\n```"])
def test_a_correct_fence_passes(root, text):
    assert run(note(text), root, "fence-shape") == []


# ---- the files

def test_the_files_of_a_run_count_only_before_it_begins(root):
    recovery = f"{FOLDER}/QZX-S01-01-Recovery.md"
    steps = "## Step Completion Status\n\n| Step | Task | Agent | Status |\n|---|---|---|---|\n| 1 | A | Sonnet | {} |\n\n| a |\n|---|\n| 1 | 2 |\n"
    files = {**tree([{}]), recovery: steps.format("PENDING"), "Sprint-01-Ledger/QZX-S01-Sprint-Signoff.md": "**Status:** NOT STARTED\n\n[a](none.md) {Free form}\n", f"{FOLDER}/Outputs/x.md": "[a](none.md)\n"}
    folder = on_disk(root, files)
    assert (lines_of(folder, root, "table-shape"), lines_of(folder, root, "dead-link"), lines_of(folder, root, "leftover")) == ([9], [3], [])
    assert lines_of(folder, root, "table-shape", at="dispatch") == lines_of(folder, root, "dead-link", at="dispatch") == []


def test_a_plan_with_a_session_of_each_version_reads_the_new_files_only(root):
    new, old = tree([{}]), tree([{}], [{}], version=1)
    files = {**{name: "[a](none.md)\n" for name in old if name.endswith(".md")}, **new, TASK: "# Task\n\n[a](none.md)\n"}
    copy = json.loads(files[f"{FOLDER}/QZX-S01-01-Fields.json"])
    copy["plan"].pop("spec_version")
    copy["session"]["spec_version"] = 2
    files[f"{FOLDER}/QZX-S01-01-Fields.json"] = json.dumps(copy)
    files["QZX-Master-Plan.md"] = "[a](none.md)\n"
    assert [(row["file"], row["line"]) for row in run(files, root, "dead-link")] == [(TASK, 3)]


@pytest.mark.skipif(os.path.normcase("A") == "A", reason="this system tells two spellings of one name apart")
@pytest.mark.parametrize("whole", [False, True])
@pytest.mark.parametrize("spell", [str.lower, str.upper, str.swapcase])
def test_a_plan_path_in_another_letter_case_gives_the_same_findings(root, spell, whole):
    """A link into the plan is judged by the names on the disk, and not by the spelling of the given path."""
    files = on_disk(root, note("[a](../../../Ledger/QZX-Master-Plan.md) [b](../../../ledger/QZX-Master-Plan.md) [c](none.md)\n\n### Rows"))
    found = run(files, root)
    assert sorted(row["check"] for row in found if row["check"] in NAMES) == ["dead-link", "dead-link", "leftover"]
    assert run(Path(spell(str(files))) if whole else root / spell(PLAN), root) == found
    assert run(files, Path(spell(str(root)))) == found


def test_a_plan_file_with_crlf_gives_the_same_lines(root):
    text = "| a |\n|---|\n| 1 | 2 |\n\n[a](none.md)\n\n```\n```x\n```\n```\n\n### Rows"
    folder = on_disk(root, note(text), newline="\r\n")
    assert sorted((row["check"], row["line"]) for row in run(folder, root) if row["check"] in NAMES) == [("dead-link", 9), ("fence-shape", 12), ("leftover", 16), ("table-shape", 7)]
