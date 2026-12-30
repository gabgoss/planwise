"""Tests for scripts/plan_change_rules.py: the place and the callers of each change of a task, and what it keeps."""

import copy
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_change_rules as rules
import plan_fields as pf
import scaffold_plan as sp
import test_scaffold_plan as base
from check_identifier_leaks import git_env
from test_scaffold_plan import (
    GONE,
    TEMPLATES,
    _changed,
    _only,
    _task_error,
)

# pytest finds a fixture by its name in the module of the test.
orchard = base.orchard

FIRST, SECOND = _task_error(0, ".changes[0]"), _task_error(1, ".changes[0]")
STAGES = "# Notes\n\n## Stage 8\n\nIt sorts the rows.\n\n### Stage 8b\n\nIt prints them.\n\n## Stage 10\n\nIt stops.\n"
WORKS = {"given": "one row", "kind": "works", "result": "one row", "test": "tests/test_parse.py::test_row"}
FAILS = {"given": "no cell", "kind": "fails", "result": "ValueError", "test": "tests/test_parse.py::test_short"}


def _lint(orchard, spec, **more):
    return sp.lint_spec(spec, TEMPLATES, orchard.root, config=orchard.config, **more)


def _with_change(k=1, spec=None, **keys):
    """The sample in which these keys of the first change of a task differ. GONE drops a key."""
    def change(task):
        task["changes"][0] = {key: value for key, value in {**task["changes"][0], **keys}.items() if value is not GONE}
    return _changed(k, change, spec)


def _adds(after="## Stage 8", new="## Stage 9", spec=None, **keys):
    """The sample whose second task adds this text to the notes."""
    return _with_change(1, spec, kind="add", old=GONE, search=GONE, after=after, new=new, **keys)


def _notes(orchard, text):
    (orchard.root / "docs" / "index-notes.md").write_text(text, encoding="utf-8")


# ---- the place of a change

def test_a_changed_text_without_a_search_is_refused():
    assert sp.lint_spec(_with_change(old="20 surfaces", new="21 surfaces", search="20 surfaces"), TEMPLATES) == []
    _only(sp.lint_spec(_with_change(old="20 surfaces", new="21 surfaces", search=GONE), TEMPLATES), f"{SECOND}: missing required key 'search'")


@pytest.mark.parametrize("kind", ["rename", "change signature"])
def test_a_rename_needs_no_search_because_its_old_name_is_one(kind):
    cases = {"cases": [WORKS, FAILS]} if kind == "change signature" else {}
    assert sp.lint_spec(_with_change(kind=kind, search=GONE, **cases), TEMPLATES) == []


@pytest.mark.parametrize(("kind", "key", "owed"), [
    ("change text", "old", True), ("rename", "old", True), ("rename", "new", True), ("remove", "new", False), ("remove", "old", True), ("remove", "search", True)])
def test_a_change_owes_its_old_and_its_new_text(kind, key, owed):
    more = {"keeps": ["The rows"], "keeps_from": "docs/orchard-guide.md ## Rows"} if kind == "remove" else {}
    errors = sp.lint_spec(_covering(["D1"], _with_change(kind=kind, **{**more, key: GONE})), TEMPLATES)
    if owed:
        _only(errors, f"{SECOND}: missing required key '{key}'")
    else:
        assert errors == []


def _second_output(**out):
    def change(task):
        task["outputs"].append({"path": "docs/orchard-guide.md", "action": "edit", "adds_bytes": "2 lines", "holds": [
            {"name": "## Ledger", "from": "step 1"}], **out})
        task["changes"][0]["home"] = ["docs/index-notes.md"]
    return change


@pytest.mark.parametrize(("out", "ok"), [
    ({}, False), ({"made_by": "python tools/guide.py"}, True), ({"action": "delete"}, False), ({"action": "move", "moved_from": "docs/old.md"}, False),
    ({"action": "create", "path": "docs/new.md"}, True), ({"action": "create", "path": "src/new.py"}, False)],
    ids=["edit", "made_by", "delete", "move", "new_text", "new_code"])
def test_each_changed_file_stands_in_home_of_a_change(out, ok):
    spec = _changed(1, _second_output(**out))
    path = out.get("path", "docs/orchard-guide.md")
    errors = [e for e in sp.lint_spec(spec, TEMPLATES) if "`home`" in e]
    if ok:
        assert errors == []
    else:
        _only(errors, _task_error(1, f".outputs[1]: {path} stands in `home` of no change"))


@pytest.mark.parametrize(("home", "ok"), [
    ("docs/index-notes.md", True), ("index-notes.md", True), ("./docs/index-notes.md", True), ("docs\\index-notes.md", True),
    ("docs/old-notes.md", False), ("notes.md", False), ("index-notes", False)])
def test_each_home_is_an_output_of_the_task(home, ok):
    errors = [e for e in sp.lint_spec(_with_change(home=[home]), TEMPLATES) if "'home'" in e]
    if ok:
        assert errors == []
    else:
        _only(errors, f"{SECOND}: 'home' names {home}, which is no output of the task")


def test_a_home_may_be_the_old_path_of_a_move_and_a_part_of_a_split():
    out = {"path": "docs/new.md", "moved_from": "docs/old.md", "split": ["part-1.md"]}
    task = {"outputs": [out, {"path": "docs/a.md"}, {"path": "{fact:notes}"}]}
    up = {"plan": {"spec_version": 2, "facts": [{"id": "notes", "kind": "name", "value": "docs/b.md"}]}}
    for name in ("docs/new.md", "docs/old.md", "old.md", "docs/part-1.md"):
        assert sp._home_outputs({"home": [name]}, task, up) == [out], name
    assert sp._home_outputs({"home": ["docs/b.md"]}, task, up) == [task["outputs"][2]]
    assert sp._home_outputs({"home": ["docs/c.md"]}, task, up) == []


def test_new_text_in_a_file_that_exists_owes_its_place():
    assert sp.lint_spec(_adds(), TEMPLATES) == []
    _only(sp.lint_spec(_adds(after=GONE), TEMPLATES), f"{SECOND}: missing required key 'after'")


@pytest.mark.parametrize(("after", "said"), [
    ("Stage 8", "'after' must be a heading such as"), ('""', "'after' must be a heading such as"), ("behind the rows", "'after' must be a heading such as"),
    ("## Stage 7", "docs/index-notes.md does not hold"), ("### Stage 8", "docs/index-notes.md does not hold"), ('"It sorts the cells"', "does not hold"),
    ('"It"', "which stands 3 times in docs/index-notes.md"), ("## Stage 8", None), ('"It sorts the rows."', None), ('"It sorts   the rows"', None)])
def test_the_place_of_new_text_stands_once_in_the_file(orchard, after, said):
    _notes(orchard, STAGES)
    errors = _lint(orchard, _adds(after, "One more line."))
    if said:
        _only(errors, f"{SECOND}: ")
        assert said in errors[0]
    else:
        assert errors == []


def test_a_heading_that_stands_twice_is_no_place(orchard):
    _notes(orchard, "## Rows\n\nA.\n\n## Keys\n\n## Rows\n")
    errors = _lint(orchard, _adds("## Rows", "A line."))
    _only(errors, f"{SECOND}: 'after' is ## Rows, which stands 2 times")
    _notes(orchard, "## Rows\n\nA.\n\n```\n## Rows\n```\n")
    assert _lint(orchard, _adds("## Rows", "A line.")) == []


@pytest.mark.parametrize("after", ["## Rows", '"one row"'])
def test_a_place_in_a_fenced_block_is_refused(orchard, after):
    _notes(orchard, "# Notes\n\n```\n## Rows\none row\n```\n")
    _only(_lint(orchard, _adds(after, "A line.")), f"{SECOND}: 'after' is {after}, which stands in a fenced block")


@pytest.mark.parametrize(("after", "old", "home", "ok"), [
    ('"the rows"', "It sorts the rows.", "docs/index-notes.md", False), ("## Stage 8", "## Stage 8\n\nIt sorts the rows.", "docs/index-notes.md", False),
    ("## Stage 8", "Stage 8 sorts", "docs/index-notes.md", True), ('"the row"', "It sorts the rows.", "docs/index-notes.md", True),
    ('"the rows"', "It sorts the rows.", "docs/orchard-guide.md", True)])
def test_a_place_that_another_change_takes_away_is_refused(after, old, home, ok):
    def change(task):
        _second_output()(task)
        task["steps"][0]["reads"].append({"path": "docs/orchard-guide.md", "part": "## Ledger", "for": "The old text"})
        task["changes"][0]["step"] = 1
        task["changes"].append({"kind": "change text", "old": old, "new": "x", "search": "x", "step": 1, "home": [home]})
        if home == "docs/index-notes.md":
            task["changes"][1]["home"] = [home, "docs/orchard-guide.md"]
    errors = [e for e in sp.lint_spec(_changed(1, change, _adds(after, "A line.")), TEMPLATES) if "'after'" in e]
    if ok:
        assert errors == []
    else:
        _only(errors, f"{SECOND}: 'after' is {after}, which stands in `old` of another change of docs/index-notes.md")


@pytest.mark.parametrize(("after", "ok"), [("## Stage 10", False), ('"It stops."', False), ("### Stage 8b", True), ("## Stage 8", True), ('"It prints them."', True)])
def test_a_place_outside_the_section_of_the_output_is_refused(orchard, after, ok):
    _notes(orchard, STAGES)
    spec = _adds(after, "A line.")
    spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0]["section"] = "## Stage 8"
    errors = _lint(orchard, spec)
    if ok:
        assert errors == []
    else:
        _only(errors, f"{SECOND}: 'after' names a place outside `## Stage 8`")


def test_new_text_goes_behind_the_last_subsection_of_its_heading(orchard):
    _notes(orchard, STAGES)
    notes = []
    assert _lint(orchard, _adds(), notes=notes) == []
    assert notes == [f"{SECOND}: the new text in docs/index-notes.md goes behind `### Stage 8b` and in front of `## Stage 10`"]
    _notes(orchard, STAGES.partition("## Stage 10")[0])
    notes.clear()
    assert _lint(orchard, _adds('"It prints them."', "A line."), notes=notes) == []
    assert notes[0].endswith("goes behind `### Stage 8b` and in front of the end of the file")


@pytest.mark.parametrize(("after", "new", "said"), [
    ("### Stage 8", "## Stage 9", "would take `### Stage 8b`"), ('"It sorts the rows."', "## Stage 9: Publish", "would take `### Stage 8b`"),
    ("### Stage 8", "### Stage 9", "would stand in front of `### Stage 8b`"), ("### Stage 8", "Stage 9", "would stand in front of `### Stage 8b`"),
    ("### Stage 8b", "### Stage 9", None), ("### Stage 8", "### Stage 8a", None), ("### Stage 8", "It also counts them.", None), ("### Stage 8", "#### Detail", None)])
def test_a_new_stage_does_not_separate_a_stage_from_its_second_half(orchard, after, new, said):
    _notes(orchard, "# Notes\n\n### Stage 8\n\nIt sorts the rows.\n\n### Stage 8b\n\nIt prints them.\n\n### Stage 10\n".replace(
        "### Stage 10", "### Stage 10" if new.startswith("###") or said is None or new == "Stage 9" else "## Stage 10"))
    errors = _lint(orchard, _adds(after, new))
    if said:
        _only(errors, f"{SECOND}: the new ")
        assert said in errors[0] and "Put it behind `### Stage 8b`" in errors[0]
    else:
        assert errors == []


@pytest.mark.parametrize("titles", [("1.2", "1.1", "1.3"), ("8", "3", "9"), ("8", "10", "9")])
def test_a_descending_list_and_a_new_count_are_no_second_half(orchard, titles):
    own, below, new = titles
    _notes(orchard, f"# Notes\n\n## {own} Rows\n\n## {below} Keys\n")
    assert _lint(orchard, _adds(f"## {own} Rows", f"## {new} More")) == []


def test_a_place_in_a_file_that_an_earlier_task_changes_is_not_tested(orchard):
    _notes(orchard, STAGES)
    spec = _adds("## Stage 7")
    assert len(_lint(orchard, spec)) == 1

    def earlier(task):
        task["outputs"].append({"path": "docs/index-notes.md", "action": "edit", "adds_bytes": "2 lines", "section": "## Stage 7",
                                "holds": [{"name": "## Stage 7", "from": "step 1", "criterion": "C2"}]})
        task["steps"][0]["reads"].append({"path": "docs/index-notes.md", "part": "## Stage 7", "for": "The old text"})
        task["changes"].append({"kind": "change text", "old": old, "new": "b", "search": "a", "step": 1, "criterion": "C2", "home": ["docs/index-notes.md"]})
    spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0]["section"] = "## Stage 9"

    def places(spec):
        return [e for e in _lint(orchard, _changed(0, earlier, spec)) if "'after'" in e]
    old = "a"
    assert places(copy.deepcopy(spec)) == []
    old = "## Stage 7\n\nIt ends."
    _only(places(spec), f"{SECOND}: 'after' is ## Stage 7, which stands in `old` of another change of docs/index-notes.md")


def test_words_of_a_code_file_are_a_place_and_a_heading_is_none(orchard):
    (orchard.root / "src" / "orchard").mkdir(parents=True)
    (orchard.root / "src" / "orchard" / "parse.py").write_text("# Rows\ndef old():\n    pass\n", encoding="utf-8")

    def edited(after):
        def change(task):
            task["outputs"][0]["action"] = "edit"
            task["changes"][0]["after"] = after
        return [e for e in _lint(orchard, _changed(0, change)) if "'after'" in e]
    assert edited('"def old():"') == []
    _only(edited("# Rows"), f"{FIRST}: 'after' is the heading \"# Rows\", and no file of `home` has headings")
    _only(edited('"def gone():"'), f"{FIRST}: 'after' is \"def gone():\", which src/orchard/parse.py does not hold")


# ---- the callers of a new name

def test_a_new_flag_that_nothing_uses_is_refused():
    assert sp.lint_spec(_with_change(0, new="--strict", wired_at=["handlers/run.md \"Run it with --strict\""]), TEMPLATES) == []
    _only(sp.lint_spec(_with_change(0, new="--strict", wired_at=GONE), TEMPLATES), f"{FIRST}: missing required key 'wired_at'")


@pytest.mark.parametrize(("path", "new", "owed"), [
    ("agents/reader.md", "SendMessage", True), ("agents/reader.md", "the tool SendMessage", True), ("agents/reader.md", "tools: Read, SendMessage", True),
    ("skills/print/SKILL.md", "Bash(git log *)", True), ("skills/print/SKILL.md", "allowed-tools: Read", True), (".claude/settings.json", '"allow": ["Read"]', True),
    ("config/settings.local.json", "nightly", True), ("agents/reader.md", "## Results", False), ("agents/reader.md", "Send each result to the caller.", False),
    ("agents/reader.md", "Note: read the file first.", False), ("docs/tools.md", "SendMessage", False)])
def test_a_new_tool_that_no_sentence_uses_is_refused(path, new, owed):
    def spec(**keys):
        def change(task):
            task["outputs"][0]["path"] = path
            task["steps"][0]["reads"][0]["path"] = path
        return _changed(1, change, _adds('"Read the file"', new, **keys))
    errors = [e for e in sp.lint_spec(spec(), TEMPLATES) if "wired_at" in e]
    if owed:
        _only(errors, f"{SECOND}: missing required key 'wired_at' (owed when a tool, a permission or an option is new in {path})")
    else:
        assert errors == []
    assert not [e for e in sp.lint_spec(spec(wired_at=[f'{path} "Send the result"']), TEMPLATES) if "wired_at" in e]


@pytest.mark.parametrize(("entry", "kind", "said"), [
    ("src/orchard/index.py index_rows", "add", None), ("src/orchard/index.py::index_rows", "add", None), ("src/orchard/index.py: index_rows", "add", None), ("src/orchard/index.py#index_rows", "add", None),
    ("QZX-S01-01-02 wires it", "add", None), ("src/orchard/index.py:", "add", "names no symbol"), ("src/orchard/parse.py: parse_rows", "add", "names the new name itself"),
    ("C:/x/index.py index_rows", "add", None), ("QZX-S01-01-02", "add", None),
    ("QZX-S01-01-02: src/orchard/index.py index_rows", "add", None), ("none, the tests call it", "add", None), ("Makefile check", "add", None),
    ("none", "add", "gives no reason"), ("none, ", "add", "gives no reason"), ("none, {reason}", "add", "gives no reason"),
    ("src/orchard/index.py", "add", "names no symbol"), ("index_rows", "add", "names no path"), ("the handler calls it", "add", "names no path"),
    ("PressPlan", "add", "names no path"), ("src/orchard/parse.py parse_rows", "add", "names the new name itself"), ("src/orchard/parse.py main", "add", None),
    ("PressPlan", "design", None), ("PressPlan src/later.py print_rows", "design", None), ("QZX-S01-01-02", "design", None),
    ("none, the owner decides", "design", None), ("later", "design", "names no path"), ("TBD", "design", "names no path"), ("none", "design", "gives no reason")])
def test_an_entry_of_wired_at_names_a_caller(entry, kind, said):
    errors = sp.lint_spec(_with_change(0, kind=kind, wired_at=[entry]), TEMPLATES)
    if said:
        _only(errors, f"{FIRST}: 'wired_at' holds ")
        assert said in errors[0]
    else:
        assert errors == []


def test_a_design_change_owes_who_wires_it():
    cases = [WORKS, FAILS]
    keys = {"kind": "design", "old": GONE, "search": GONE, "cases": cases}
    _only(sp.lint_spec(_with_change(**keys), TEMPLATES), f"{SECOND}: missing required key 'wired_at' (owed when `kind` is design)")
    assert sp.lint_spec(_with_change(**keys, wired_at=["none, the owner decides"]), TEMPLATES) == []


# ---- what a cut or a move keeps

SECTIONS = [f"## Step {n}" for n in range(1, 10)]
HANDLER = "# Run\n\n" + "\n\n".join(f"{title}\n\nIt does part {n}." for n, title in enumerate(SECTIONS, 1)) + "\n"
NOTES, PART_2 = "docs/index-notes.md", "docs/index-part-2.md"


def _moves(kind, keeps, source=f"{NOTES} sections at base", first=None, second=None, **keys):
    """The sample whose second task takes text out of the notes and writes a second file."""
    def change(task):
        task["outputs"] = [{"path": NOTES, "action": "edit", "adds_bytes": f"-0.5 x {NOTES}", "holds": [{"name": "## Rows", "from": "step 1"}], **(first or {})},
                           {"path": PART_2, "action": "create", "adds_bytes": f"0.5 x {NOTES}", "holds": [{"name": "## Keys", "from": "step 1"}], **(second or {})}]
        task["steps"][0]["reads"][0].pop("part")
        task["changes"] = [{"kind": kind, "old": NOTES, "new": f"{NOTES} and {PART_2}", "search": "index-notes", "home": [NOTES, PART_2], "step": 1,
                            "keeps": keeps, "keeps_from": source, **keys}]
    return _changed(1, change)


def _halves(*left_out):
    return [f"{title} -> {'stays' if n < 5 else PART_2}" for n, title in enumerate(SECTIONS) if title not in left_out]


def test_a_split_that_leaves_a_section_in_neither_list_is_refused(orchard):
    _notes(orchard, HANDLER)
    assert _lint(orchard, _moves("split", _halves())) == []
    _only(_lint(orchard, _moves("split", _halves("## Step 7"))), f"{SECOND}: 'keeps' leaves out what {NOTES} holds: `## Step 7`")
    listed = _lint(orchard, _moves("split", _halves("## Step 2", "## Step 7")))
    _only(listed, f"{SECOND}: 'keeps' leaves out")
    assert "`## Step 2`, `## Step 7`" in listed[0]


def _numbered_split(orchard, keeps):
    return _lint(orchard, _moves("split", [f"{title} -> {'stays' if k == 0 else PART_2}" for k, title in enumerate(keeps)]))


def test_a_split_keeps_the_numbered_headings_that_derive_lists(orchard):
    titles = ["## 7. Rows", "## 8. Rows", "## 9) Print"]
    _notes(orchard, "".join(f"{title}\n\nIt goes on.\n\n" for title in titles))
    for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=Orchard", "-c", "user.email=orchard@example.org", "commit", "-q", "-m", "Rows"]):
        subprocess.run(["git", "-C", str(orchard.root), *args], check=True, capture_output=True, env=git_env())
    spec = _moves("split", ["## 7. Rows -> stays"])
    pf.derive(spec, orchard.root, config=orchard.config)
    listed = [entry.partition(" -> ")[0] for entry in sp._plan_tasks(spec)[1]["changes"][0]["keeps"]]
    assert sorted(listed) == sorted(titles)
    assert _numbered_split(orchard, listed) == []
    # The number belongs to the name of a heading, so the two headings with one word stay two members.
    assert _numbered_split(orchard, [title.lstrip("# ") for title in listed]) == []
    for title in ("## 7. Rows", "## 8. Rows"):
        _only(_numbered_split(orchard, [one for one in listed if one != title]), f"{SECOND}: 'keeps' leaves out what {NOTES} holds: `{title}`.")


def test_a_move_of_one_numbered_section_lists_only_what_it_holds(orchard):
    _notes(orchard, "# Run\n\n## 7. Rows\n\n### 7.1 Order\n\nA.\n\n### 7.2 Size\n\nB.\n\n## 8. Print\n\nC.\n")

    def moved(*keeps):
        return _lint(orchard, _moves("move", [f"{title} -> {PART_2}" for title in keeps], old="## 7. Rows"))
    assert moved("### 7.1 Order", "### 7.2 Size") == []
    _only(moved("### 7.1 Order"), f"{SECOND}: 'keeps' leaves out what {NOTES} holds: `### 7.2 Size`.")


def test_a_section_that_another_change_removes_is_not_left_out(orchard):
    _notes(orchard, HANDLER)
    spec = _moves("split", _halves("## Step 7"))
    task = spec["sprints"][0]["sessions"][0]["tasks"][1]
    task["steps"][0]["covers"] = ["D1"]
    task["changes"].append({"kind": "remove", "old": "## Step 7", "search": "Step 7", "home": [NOTES], "step": 1, "keeps": ["## Step 8"],
                            "keeps_from": f"{NOTES} sections at base"})
    assert _lint(orchard, spec) == []


def test_a_section_may_be_listed_by_its_subsections(orchard):
    _notes(orchard, "# Run\n\n## Load\n\n### Read\n\nA.\n\n### Parse\n\nB.\n\n## Print\n\nC.\n\n```\n## No Heading\n```\n")
    assert _lint(orchard, _moves("split", ["## Load -> stays", f"Print -> {PART_2}"])) == []
    assert _lint(orchard, _moves("split", ["### Read -> stays", f"### Parse -> {PART_2}", f"## Print -> {PART_2}"])) == []
    _only(_lint(orchard, _moves("split", ["### Read -> stays", f"## Print -> {PART_2}"])), f"{SECOND}: 'keeps' leaves out what {NOTES} holds: `### Parse`.")


@pytest.mark.parametrize(("entry", "said"), [
    ("## Rows -> stays", None), (f"## Rows -> {PART_2}", None), ("## Rows -> index-part-2.md", None), (f"## Rows -> `{PART_2}`", None),
    (f"## Rows -> {PART_2} ## Rows and Keys", None), (f"## Rows \u2192 {PART_2}", None), ("a -> b -> stays", None),
    ("## Rows", "names no file"), ("## Rows ->", "names no file"), (f"## Rows -> {NOTES}, {PART_2}", "names two places"), (f"## Rows -> stays and {PART_2}", "names two places"),
    ("## Rows -> docs/other.md", "names docs/other.md, which is no file in `home`"), ("## Rows -> somewhere", "names somewhere, which is no file in `home`")])
@pytest.mark.parametrize("kind", ["split", "move"])
def test_each_member_goes_to_one_file(kind, entry, said):
    # A move out of one file into another one has one goal, so a member needs no file there.
    errors = sp.lint_spec(_moves(kind, [entry]), TEMPLATES)
    if said is None or (kind == "move" and entry == "## Rows"):
        assert errors == []
    else:
        _only(errors, f"{SECOND}: 'keeps' holds ")
        assert said in errors[0]


@pytest.mark.parametrize(("path", "target", "said"), [
    ("docs/search-and-replace.md", "docs/search-and-replace.md", None), ("docs/search-and-replace.md", "`search-and-replace.md`", None), ("docs/+page.md", "docs/+page.md", None),
    ("docs/search-and-replace.md", "./docs/search-and-replace.md", None),
    ("docs/search-and-replace.md", f"docs/search-and-replace.md and {NOTES}", "names two places"), ("docs/search-and-replace.md", f"{NOTES}, docs/search-and-replace.md", "names two places"),
    ("docs/b.md", "docs/a.md and docs/b.md", "names two places"), ("b.md", "docs/a.md and docs/b.md", "names two places"), ("docs/+page.md", f"docs/+page.md + {NOTES}", "names two places"),
    ("docs/search-and-replace.md", "docs/search-and-sort.md", "names docs/search-and-sort.md, which is no file")])
def test_a_file_name_with_a_separator_is_one_place(path, target, said):
    errors = sp.lint_spec(_moves("split", [f"## Words -> {target}"], second={"path": path}, home=[NOTES, path]), TEMPLATES)
    if said is None:
        assert errors == []
    else:
        _only(errors, f"{SECOND}: 'keeps' holds ")
        assert said in errors[0]


ARROW = "# Notes\n\n## Old -> New names\n\nA.\n\n## Keys\n\nB.\n"


@pytest.mark.parametrize(("keeps", "said"), [
    (["## Old -> New names", "## Keys"], None), (["Old -> New names", "## Keys"], None), ([f"## Old -> New names -> {PART_2}", f"## Keys -> {PART_2}"], None),
    (["## Old -> New names", "## Keys -> docs/other.md"], "'keeps' holds \"## Keys -> docs/other.md\", which names docs/other.md, which is no file in `home`"),
    (["## Old -> New names -> docs/other.md", "## Keys"], "which names docs/other.md, which is no file in `home`"),
    (["## Old -> Odd names", "## Keys"], "which names Odd names, which is no file in `home`")])
def test_a_heading_with_an_arrow_is_one_member(orchard, keeps, said):
    _notes(orchard, ARROW)
    errors = _lint(orchard, _moves("move", keeps, source=f"{NOTES} headings at base"))
    if said:
        assert said in errors[0], errors
    else:
        assert errors == []


def test_a_heading_with_an_arrow_owes_its_file_in_a_split(orchard):
    _notes(orchard, ARROW)
    assert _lint(orchard, _moves("split", ["## Old -> New names -> stays", f"## Keys -> {PART_2}"])) == []
    _only(_lint(orchard, _moves("split", ["## Old -> New names", f"## Keys -> {PART_2}"])), f"{SECOND}: 'keeps' holds \"## Old -> New names\", which names no file")


def test_an_arrow_behind_the_target_is_not_read():
    assert sp.lint_spec(_moves("split", ["## Rows -> stays -> docs/index-notes.md"]), TEMPLATES) == []


def test_a_member_in_two_files_is_refused(orchard):
    twice = ["## Rows -> stays", f"Rows -> {PART_2}"]
    _only(sp.lint_spec(_moves("split", twice), TEMPLATES), f"{SECOND}: 'keeps' sends \"Rows\" to two places")
    assert sp.lint_spec(_moves("split", [twice[0], "Rows -> stays"]), TEMPLATES) == []
    # Two sections may bear one name, and each one goes to one file.
    _notes(orchard, "# Run\n\n## Rows\n\nA.\n\n## Keys\n\nB.\n\n## Rows\n\nC.\n")
    assert _lint(orchard, _moves("split", [*twice, "## Keys -> stays"])) == []


def test_nothing_stays_in_a_file_that_the_task_deletes():
    gone = {"action": "delete", "adds_bytes": GONE}
    def spec(entry):
        spec = _moves("move", [entry], first=gone)
        spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0].pop("adds_bytes")
        return spec
    _only([e for e in sp.lint_spec(spec("## Rows -> stays"), TEMPLATES) if "'keeps'" in e], f"{SECOND}: 'keeps' holds \"## Rows -> stays\", and the task takes {NOTES} away")
    assert [e for e in sp.lint_spec(spec(f"## Rows -> {PART_2}"), TEMPLATES) if "'keeps'" in e] == []


def test_a_merge_lists_each_section_of_its_source(orchard):
    _notes(orchard, "# Notes\n\n## Rows\n\nA.\n\n## Keys\n\nB.\n")
    assert _lint(orchard, _moves("merge", ["## Rows", "## Keys"])) == []
    _only(_lint(orchard, _moves("merge", ["## Rows"])), f"{SECOND}: 'keeps' leaves out what {NOTES} holds: `## Keys`")


@pytest.mark.parametrize(("old", "source", "keeps", "left"), [
    ("## Rows", "## Rows at base", ["## Rows"], None), ("## Rows", "sections at base", ["## Rows"], None), ("## Rows", "sections at base", ["- one", "two"], None),
    ("## Rows", "## Rows at base", ["one"], "`two`"), ("## Rows", "sections at base", ["one"], "`two`"), ("## Keys", "## Keys at base", ["### Short", "### Long"], None),
    ("## Keys", "## Keys at base", ["### Short"], "`### Long`"), ("## Keys", "sections at base", ["### Short"], "`### Long`"), ("## End", "## End at base", ["It ends."], None),
    ("Rows and more", "sections at base", ["## Rows"], "`## Keys`, `## End`")])
def test_a_move_of_one_section_lists_what_that_section_holds(orchard, old, source, keeps, left):
    _notes(orchard, "# Notes\n\n## Rows\n\n- one\n- two\n\n## Keys\n\n### Short\n\nA.\n\n### Long\n\nB.\n\n## End\n\nIt ends.\n")
    spec = _covering(["D1"], _moves("move", keeps, source=f"{NOTES} {source}", old=old, new=old))
    if left:
        _only(_lint(orchard, spec), f"{SECOND}: 'keeps' leaves out what {NOTES}")
        assert f"holds: {left}. List" in _lint(orchard, spec)[0]
    else:
        assert _lint(orchard, spec) == []


def test_a_split_of_a_module_lists_each_function(orchard):
    (orchard.root / "src").mkdir()
    (orchard.root / "src" / "rows.py").write_text("def load(x):\n    def inner(): ...\n\n\nclass Row: ...\n\n\nasync def save(): ...\n", encoding="utf-8")
    def found(*keeps):
        return [e for e in _lint(orchard, _moves("split", list(keeps), source="src/rows.py functions")) if "'keeps'" in e]
    assert found("load -> stays", "Row -> stays", f"save() -> {PART_2}") == []
    _only(found("load -> stays", f"save -> {PART_2}"), f"{SECOND}: 'keeps' leaves out what src/rows.py holds: `Row`")


def test_a_kept_statement_stands_in_its_source(orchard):
    _notes(orchard, "# Notes\n\n## Limits\n\n- It holds **500** rows.\n- One user writes it.\n\n## Keys\n\nSorted.\n")
    def cut(*keeps, part="## Limits"):
        return _covering(["D1"], _with_change(kind="remove", old="- One user writes it.", new=GONE, keeps=list(keeps), keeps_from=f"{NOTES} {part} at base"))
    assert _lint(orchard, cut("It holds 500 rows")) == []
    _only(_lint(orchard, cut("It holds 600 rows")), f"{SECOND}: 'keeps' holds \"It holds 600 rows\", which {NOTES} ## Limits does not hold")
    _only(_lint(orchard, cut("Sorted.")), f"{SECOND}: 'keeps' holds \"Sorted.\", which")
    _only(_lint(orchard, cut("Sorted.", part="## Bounds")), f"{SECOND}: 'keeps_from' names ## Bounds, which {NOTES} does not hold")
    assert _lint(orchard, cut("none, the part goes as a whole")) == []


def test_a_source_is_read_at_its_commit(orchard):
    def git(*args):
        return subprocess.run(["git", "-C", str(orchard.root), "-c", "user.name=a", "-c", "user.email=a@b.c", *args],
                              check=True, capture_output=True, text=True, env=git_env()).stdout.strip()
    _notes(orchard, "# Notes\n\n## Rows\n\nA.\n\n## Keys\n\nB.\n")
    git("init", "-q")
    git("add", "docs")
    git("commit", "-q", "-m", "a")
    commit = git("rev-parse", "HEAD")
    _notes(orchard, "# Notes\n\n## Rows\n\nA.\n")
    for at, lacking in ((commit, True), (commit[:8], True), ("base", False), ("0" * 40, False)):
        errors = _lint(orchard, _moves("merge", ["## Rows"], source=f"{NOTES} sections at {at}"))
        assert [e for e in errors if "leaves out" in e and "`## Keys`" in e] == errors and bool(errors) == lacking, (at, errors)


def test_a_source_that_is_an_output_of_the_task_is_refused():
    errors = sp.lint_spec(_moves("split", ["## Rows -> stays"], source=f"{PART_2} ## Rows"), TEMPLATES)
    _only(errors, f"{SECOND}: 'keeps_from' names the work of the task itself")


def test_a_changed_member_list_owes_the_members_that_stay(orchard):
    _notes(orchard, "# Notes\n\n## Commands\n\n- `load` reads\n- `print` prints\n- `sort` sorts\n")
    def listed(**keys):
        return _with_change(**{"kind": "change member list", "old": "load, print, sort", "new": "load, print, sort, trim", "keeps": ["load", "print", "sort"],
                               "keeps_from": f"{NOTES} ## Commands at base", **keys})
    assert _lint(orchard, listed()) == []
    _only(_lint(orchard, listed(keeps=GONE, keeps_from=GONE)), f"{SECOND}: missing required key 'keeps'")
    _only(_lint(orchard, listed(keeps_from=GONE)), f"{SECOND}: missing required key 'keeps_from'")
    _only(_lint(orchard, listed(old="load", new="load, trim", keeps=["load", "print"])), f"{SECOND}: 'keeps' leaves out what {NOTES} ## Commands holds: `sort` sorts.")
    _only(_lint(orchard, listed(new="load, print", keeps=["load", "print"])), f"{SECOND}: the task drops \"sort\"")


def test_a_member_with_a_separator_in_its_name_is_one_member():
    def dropped(old, *keeps):
        return rules._dropped({"kind": "change member list", "old": old, "new": "trim"}, keeps, {})
    assert dropped("load, search-and-replace and print", "load", "search-and-replace", "print") == []
    assert dropped("load, search-and-replace, and print", "load", "print") == ["search-and-replace"]
    assert dropped("load and print", "load") == ["print"]


@pytest.mark.parametrize("adds", [-400, "-20 lines", f"-0.2 x {NOTES}", f"0.6 x {NOTES}", "-0.1 x reads"])
def test_an_output_that_shrinks_owes_a_change_that_cuts(adds):
    def shrinks(kind, home=None):
        def change(task):
            task["outputs"][0]["adds_bytes"] = adds
            task["steps"][0]["covers"] = ["D1"]
            if kind:
                task["changes"][0].update(kind=kind, keeps=["The rows"], keeps_from=f"{NOTES} ## Keys at base")
        return [e for e in sp.lint_spec(_changed(1, change), TEMPLATES) if "gets smaller" in e]
    for kind in (None, "copy", "change member list"):
        _only(shrinks(kind), _task_error(1, f".outputs[0]: {NOTES} gets smaller, and no change"))
    for kind in ("remove", "move", "split", "merge", "shorten"):
        assert shrinks(kind) == [], kind


@pytest.mark.parametrize("adds", [0, 400, "20 lines", "0.6 x docs/orchard-guide.md", f"1.2 x {NOTES}"])
def test_an_output_that_grows_owes_no_cut(adds):
    def change(task):
        task["outputs"][0]["adds_bytes"] = adds
    assert sp.lint_spec(_changed(1, change), TEMPLATES) == []


def _covering(ids, spec):
    spec["sprints"][0]["sessions"][0]["tasks"][1]["steps"][0]["covers"] = ids
    return spec


def _deletes(old, keeps=("The rows",), new=GONE, kind="remove"):
    return _with_change(kind=kind, old=old, new=new, keeps=list(keeps), keeps_from=f"{NOTES} ## Limits at base")


LIMIT = "- It holds 500 rows."


def test_a_deleted_statement_that_no_item_asks_for_is_refused():
    lost = f"{SECOND}: the task drops \"It holds 500 rows.\""
    _only(sp.lint_spec(_deletes(LIMIT), TEMPLATES), lost)
    _only(sp.lint_spec(_covering(["R1"], _deletes(LIMIT)), TEMPLATES), lost)  # a rule asks for no cut
    notes = []
    assert sp.lint_spec(_covering(["D1"], _deletes(LIMIT)), TEMPLATES, notes=notes) == []
    broken = _covering(["D1"], _deletes(LIMIT))
    broken["items"].append({"id": ["D1"], "kind": "decision"})
    assert any("plan.items" in error and "'id'" in error for error in sp.lint_spec(broken, TEMPLATES)), "a wrong type names its place"
    assert [n for n in notes if "drops" in n] == [f"{SECOND}: the task drops \"It holds 500 rows.\" for D1: \"The ledger stays flat.\""]


@pytest.mark.parametrize(("old", "new", "keeps", "lost"), [
    ("It reads. It prints.", "It reads.", ["The rows"], ["It prints."]), ("It reads. It prints.", "it   reads", ["It prints"], []),
    ("It reads.\nIt prints the\nrows.", "Short.", ["the rows"], ["It reads.", "It prints the rows."]),
    ("- one row\n- two rows", "- one row", ["The rows"], ["two rows"]), ("| a | 1 |\n|---|---|\n| b | 2 |", "| a | 1 |", ["The rows"], ["b | 2"]),
    ("It holds 500 rows.", "Less.", ["holds 500 rows"], []), ("It holds 500 rows.", "Less.", ["500 rows"], ["It holds 500 rows."]), ("It holds no more than 500 rows today.", "Less.", ["rows"], ["It holds no more than 500 rows today."]),
    ("## Limits\nIt reads.", "It reads.", ["The rows"], ["## Limits"]),
    ("Rows - one per key.", "Less.", ["Rows one per key"], ["Rows - one per key."])])
def test_each_statement_of_old_is_looked_up(old, new, keeps, lost):
    errors = sp.lint_spec(_deletes(old, keeps, new, "shorten"), TEMPLATES)
    if lost:
        _only(errors, f"{SECOND}: the task drops {', '.join(sp._quoted(one) for one in lost)}, ")
    else:
        assert errors == []


# ---- a repair

def _repairs(cases=(WORKS, FAILS), **keys):
    return _with_change(0, kind="repair", old="parse_rows", search="parse_rows", cases=list(cases),
                        **{"wired_at": GONE, "defect": "It drops the last row.", **keys})


def test_a_repair_without_a_failing_case_is_refused(orchard):
    assert _lint(orchard, _repairs()) == []
    errors = _lint(orchard, _repairs([WORKS], defect=GONE))
    assert [e.partition(" (owed")[0].partition(". Add")[0] for e in errors] == [
        f"{FIRST}: missing required key 'defect'"] or len(errors) == 2, errors
    _only(_lint(orchard, _repairs([WORKS])), f"{FIRST}: 'cases' holds no case of the kind fails. Add one whose test shows the defect")
    none = {"given": "none", "kind": "fails", "result": "no input can fail", "test": "none"}
    _only(_lint(orchard, _repairs([WORKS, none])), f"{FIRST}: a repair needs a case of the kind fails with an input")
    _only(_lint(orchard, _repairs(defect="broken")), f"{FIRST}: 'defect' must say the fault in one sentence")


def _writes_test(step, name="tests/test_new.py", action="create", k=0, **keys):
    """A repair in step 2 whose failing test this step writes."""
    def change(task):
        task["steps"].insert(0, {"number": 1, "text": "Write the test."})
        task["steps"][1].update(number=2, text="Repair the parser.")
        task["outputs"].append({"path": name, "action": action, "adds_bytes": "9 lines"})
        task["changes"][0].update(step=2, home=["src/orchard/parse.py"])
        task["changes"].append({"kind": "change text" if action == "edit" else "add", "new": "test_short", "home": [name], "step": step, "criterion": "C1",
                                **({"old": "test_row", "search": "test_row"} if action == "edit" else {"wired_at": ["none, pytest finds it"], "cases": [WORKS, FAILS]})})
    return _changed(k, change, _repairs([WORKS, {**FAILS, "test": f"{name}::{keys.get('test', 'test_short')}"}]))


@pytest.mark.parametrize(("step", "ok"), [(1, True), (2, False), (3, False)])
def test_the_test_of_a_repair_is_written_before_the_edit(orchard, step, ok):
    errors = [e for e in _lint(orchard, _writes_test(step)) if e.startswith(FIRST)]
    if ok:
        assert errors == []
    else:
        _only(errors, f"{FIRST}: no earlier step than the repair writes tests/test_new.py")


def test_a_test_that_stands_today_has_no_order(orchard):
    # The file holds test_row today. A new test in the same file is still to write.
    def found(test):
        return [e for e in _lint(orchard, _writes_test(2, "tests/test_parse.py", "edit", test=test)) if e.startswith(FIRST)]
    assert found("test_row") == []
    _only(found("test_short"), f"{FIRST}: no earlier step than the repair writes tests/test_parse.py")


def test_a_later_task_writes_no_test_for_a_repair(orchard):
    def change(task):
        task["outputs"].append({"path": "tests/test_new.py", "action": "create", "adds_bytes": "9 lines"})
        task["changes"][0].update(home=[NOTES, "tests/test_new.py"], step=1)
    spec = _changed(1, change, _repairs([WORKS, {**FAILS, "test": "tests/test_new.py::test_short"}]))
    _only([e for e in _lint(orchard, spec) if e.startswith(FIRST)], f"{FIRST}: no earlier step than the repair writes tests/test_new.py")


# ---- a copied and a used helper

def _copies(**keys):
    return _with_change(0, **{"kind": "copy", "old": "src/orchard/io.py read_lf", "new": "read_lf", "cases": GONE, "wired_at": GONE,
                              "keeps": ["each line end is LF"], "keeps_from": "src/orchard/io.py read_lf", **keys})


def test_a_copy_names_its_old_place_and_what_it_keeps():
    assert sp.lint_spec(_copies(), TEMPLATES) == []
    errors = sp.lint_spec(_copies(old=GONE, keeps=GONE, keeps_from=GONE), TEMPLATES)
    assert len(errors) == 2 and errors[0].startswith(f"{FIRST}: missing required key 'old'") and errors[1].startswith(f"{FIRST}: missing required key 'keeps'")
    _only(sp.lint_spec(_copies(old="read_lf"), TEMPLATES), f"{FIRST}: 'old' of a copy must be the path and the name")


@pytest.mark.parametrize(("old", "said"), [
    ("src/orchard/io.py read_lf", None), ("src/orchard/io.py::read_lf", None), ("src/orchard/io.py", None), ("`src/orchard/io.py` `read_lf(path)`", None),
    ("src/orchard/io.py read_crlf", "holds no read_crlf"), ("src/orchard/io.py read", "holds no read,"), ("src/orchard/oi.py read_lf", "neither the disk nor an earlier task holds")])
def test_the_old_place_of_a_copy_exists(orchard, old, said):
    _helper(orchard)
    errors = _lint(orchard, _copies(old=old))
    if said:
        _only(errors, f"{FIRST}: 'old' names ")
        assert said in errors[0]
    else:
        assert errors == []


def _helper(orchard, text="def read_lf(path): ...\n", name="io.py"):
    (orchard.root / "src" / "orchard").mkdir(parents=True, exist_ok=True)
    (orchard.root / "src" / "orchard" / name).write_text(text, encoding="utf-8")


@pytest.mark.parametrize(("new", "text", "noted"), [
    ("read_lf(path)", "def read_lf(path): ...\n", True), ("def read_lf(path):\n    return 1", "async def read_lf(): ...\n", True), ("read_lf", "def read_lf(): ...\n", True),
    ("read_lf(path)", "def read_lfs(path): ...\n", False), ("read_lf(path)", "read_lf('a')\n", False), ("read_lf(path)", "class A:\n    def read_lf(self): ...\n", False),
    ("main()", "def main(): ...\n", False)])
def test_a_second_definition_of_a_name_is_noted(orchard, new, text, noted):
    _helper(orchard, text)
    _helper(orchard, text, "parse.py")  # the file of the change itself does not count
    notes = []
    spec = _with_change(0, new=new)
    spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][0]["action"] = "edit"
    _lint(orchard, spec, notes=notes)
    found = [n for n in notes if "already stands" in n]
    assert len(found) == noted and all(n.startswith(f"{FIRST}: a function read_lf already stands in src/orchard/io.py. Copy it") for n in found)


def _uses(claim=None, path="src/orchard/merge.py", part="add_keys", **read):
    def change(task):
        task["steps"].append({"text": "Add the keys.", "reads": [{"path": path, "for": "It adds the keys", "use": "run", **({"part": part} if part else {}), **read}]})
        task["claims"] = [{"kind": "behavior", "statement": "It adds nested keys.", **claim}] if claim else []
    return _changed(1, change)


@pytest.mark.parametrize(("command", "part", "ok"), [
    ("python -c \"from orchard.merge import add_keys; print(add_keys({}, {'a': {'b': 1}}))\"", "add_keys", True), ("python -m orchard.merge a.json", None, True),
    ("python src/orchard/merge.py a.json", None, True), ("python src/orchard/merge.py a.json", "add_keys", False), ("grep -n add_keys src/orchard/merge.py", "add_keys", False),
    ("python -m pytest tests/test_other.py", None, False), ("python -c \"add_keys_twice()\"", "add_keys", False), ("python src/orchard/merge.py --help", None, False)])
def test_a_used_helper_owes_a_claim_on_its_behavior(command, part, ok):
    where = _task_error(1, ".steps[1].reads[0]: no claim of the kind behavior runs ")
    _only(sp.lint_spec(_uses(part=part), TEMPLATES), where)
    errors = sp.lint_spec(_uses({"command": command}, part=part), TEMPLATES)
    if ok:
        assert errors == []
        _only(sp.lint_spec(_uses({"command": command, "kind": "status"}, part=part), TEMPLATES), where)
    else:
        _only(errors, where)


def test_only_a_helper_of_today_owes_the_claim(orchard):
    assert sp.lint_spec(_uses(use="copy"), TEMPLATES) == []
    # The first task writes this module, so nobody can run it yet.
    assert sp.lint_spec(_uses(path="src/orchard/parse.py", part="parse_rows"), TEMPLATES) == []
    assert not [e for e in sp.lint_spec(_uses(path="docs/orchard-guide.md", part=None), TEMPLATES) if "behavior" in e]


def test_a_function_that_a_change_extends_owes_the_claim():
    def extends(kind="change signature", old="parse_rows(text)", action="edit", claims=()):
        spec = _with_change(0, kind=kind, old=old, new="parse_rows(text, nested)", search="parse_rows", wired_at=GONE)
        task = spec["sprints"][0]["sessions"][0]["tasks"][0]
        task["outputs"][0]["action"] = action
        task["claims"] += claims
        return [e for e in sp.lint_spec(spec, TEMPLATES) if "behavior" in e]
    owed = f"{FIRST}: no claim of the kind behavior runs parse_rows"
    _only(extends(), owed)
    _only(extends("change text", "def parse_rows(text):\n    return []"), owed)
    assert extends("change text", "It prints the rows.") == []
    assert extends(claims=[{"kind": "behavior", "statement": "It is flat.", "command": "python -c \"import parse; print(parse.parse_rows('a'))\""}]) == []


def test_the_rules_run_in_their_order():
    assert [name for name, _rule in rules.CHANGE_RULES] == ["places", "cases", "callers", "keeps", "repairs", "helpers"]


def test_a_claim_that_runs_a_file_of_a_list_shows_what_the_file_does():
    def shown(value, path="src/orchard/merge.py"):
        task = {"claims": [{"kind": "behavior", "command": "python {fact:listed}"}]}
        return rules._shown(None, path, task, {"plan": {"facts": [{"id": "listed", "value": value}]}, "task": task, "site": sp.Site(None, None, [])})
    assert shown("src/orchard/merge.py") and shown(["src/orchard/merge.py", "docs/rows.md"])
    assert not shown(["src/orchard/parse.py", "docs/rows.md"])
