"""Tests for scripts/plan_texts.py: the authored sentences of a plan, the helpers that read a sentence, and the plan as a folder."""

import json
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import plan_checks as pc
import plan_texts as pt
import test_plan_checks
from test_plan_checks import run, write

root = test_plan_checks.root  # the fixture
FOLDER = "Sprint-01-Ledger/Session-01-Rows"
TASK = f"{FOLDER}/QZX-S01-01-01-Sonnet-Task1.md"
COPY = f"{FOLDER}/QZX-S01-01-Fields.json"


def tree(*sessions, **more):
    """The plan of the other test file without its Orchestrations, whose lines stand in no pair."""
    return {name: text for name, text in test_plan_checks.tree(*sessions, **more).items() if not name.endswith("-Orchestration.md")}


def texts(files, root, **more):
    plan = pc.Plan(files, root)
    return pt.authored_texts(plan.tree, plan.sessions, **more)


def said(files, root, **more):
    return [record.text for record in texts(files, root, **more)]


def filed(text, *tasks):
    """A plan whose task file holds this text behind its header."""
    return {**tree(list(tasks) or [{}]), TASK: f"# Task: Rows\n\n**Task ID:** QZX-S01-01-01\n\n{text}"}


# ---- the two sources

def test_a_step_and_the_prose_of_a_file_are_authored_and_a_pair_and_the_template_are_not(root):
    held = "**Field Source Rule:** Every declared Expected Output field names the Required Context row that supplies it."
    from scaffold_plan import DEFAULT_TEMPLATES
    line = next(line for line in (Path(DEFAULT_TEMPLATES) / "task-file.md").read_text(encoding="utf-8").splitlines() if line.startswith(held))
    files = filed(f"## Notes for Agent\n\nKeep the order.\n\n<!-- from: links -->\nThe build wrote this.\n<!-- /from: links -->\n\n{line}\n", {"steps": [{"text": "Write the rows. Sort them."}]})
    found = {record.text: record for record in texts(files, root)}
    assert {"Write the rows.", "Sort them.", "Keep the order."} == {text for text, record in found.items() if record.kind != "heading"}
    step, note = found["Sort them."], found["Keep the order."]
    assert (step.file, step.session, step.field, step.kind, step.whole) == (COPY, "S01-01", "task[0].steps[0].text", "steps.text", "Write the rows. Sort them.")
    assert step.row["text"] == step.whole and step.row in step.task["steps"] and '"Write the rows. Sort them."' in files[COPY].split("\n")[step.line - 1]
    assert (note.file, note.line, note.session, note.field, note.kind) == (TASK, 7, "S01-01", "S01-01-01 Notes for Agent", "line")
    assert note.row is None and note.task["name"] == "Task1"


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_a_folder_gives_the_records_of_the_tree(root, newline):
    files = filed("## Notes for Agent\n\nKeep the\norder. Sort\nthem.\n", {"steps": [{"text": "Write \u00e4 row."}]})
    folder = write(root / "plans" / "My L\u00e4dger", files, newline)
    inside, outside = texts(files, root), texts(folder, root)
    assert [record._replace(file=f"plans/My L\u00e4dger/{record.file}") for record in inside] == outside
    assert [(record.text, record.line) for record in inside if record.kind == "line"] == [("Keep the order.", 7), ("Sort them.", 8)]


@pytest.mark.parametrize("indent", [None, 1])
def test_the_line_of_a_field_is_its_own_also_when_a_text_stands_twice(root, indent):
    files = tree([{"title": "Write the rows.", "steps": [{"text": "Write the rows."}, {"text": "Gr\u00fc\u00dfe: \"a\\b\"."}, {"text": "Write the rows."}]}])
    for ascii_only in (True, False):
        files[COPY] = json.dumps(json.loads(files[COPY]), indent=indent, ensure_ascii=ascii_only)
        lines = files[COPY].split("\n")
        for record in texts(files, root):
            assert f'"{record.kind.split(".")[1]}"' in lines[record.line - 1], record
        assert len({record.line for record in texts(files, root)}) == (4 if indent else 1)


def test_a_shared_text_counts_once_and_an_own_one_names_its_session(root):
    files = tree([{}], [{}], facts=[{"id": "S01-02.rows", "kind": "measured", "counted": "Rows with a key"}])
    for name in [name for name in files if name.endswith("Fields.json")]:
        data = json.loads(files[name])
        data["plan"]["items"] = [{"id": "G1", "statement": "No row is lost."}, {"statement": "One."}, {"statement": "Two."}]
        data["sprint"]["purpose"] = "Write the ledger."
        files[name] = json.dumps(data, indent=1)
    found = [(record.field, record.session, record.text) for record in texts(files, root) if record.kind != "tasks.title"]
    assert found == [("facts[S01-02.rows].counted", "S01-02", "Rows with a key"), ("items[G1].statement", "", "No row is lost."), ("items[1].statement", "", "One."),
                     ("items[2].statement", "", "Two."), ("S01.purpose", "", "Write the ledger.")]


def test_a_command_a_path_and_an_id_are_no_text(root):
    task = {"steps": [{"text": "Go.", "covers": ["N1"], "runs": [{"command": "ls docs"}], "reads": [{"path": "docs/a.md", "for": "The rows"}]}], "outputs": [{"path": "docs/b.md"}]}
    assert said(tree([task]), root) == ["Go.", "The rows"]


# ---- the lines of a plan file

@pytest.mark.parametrize(("text", "found"), [
    ("- Keep one.\n- [ ] Keep\n  two.\n1. Keep three.", ["Keep one.", "Keep two.", "Keep three."]),
    ("Keep one.\n| Keep two. | b |\n|---|---|\nKeep three.", ["Keep one.", "| Keep two. | b |", "Keep three."]),
    ("> [!note] Rows\n> Keep one.\n\n```\nKeep two.\n```\n\n- Run\n  ```\n  Keep three.\n  ```\n\nKeep four.", ["Run", "Keep four."]),
    ("<!-- FILL: {Notes} -->\n<!-- Keep one.\nKeep two. -->Keep three. <!-- Keep four. -->", ["Keep three."]),
    ("Type `<!-- a -->` here.", ["Type `<!-- a -->` here."]), ("---\n\n", []), ("", []),
    ("<!-- from: rows -->\nNobody closes this.\n\n## Next\n\nKeep one.", ["Keep one."])])
def test_the_lines_of_a_person_are_read(root, text, found):
    assert [record.text for record in texts(filed(f"## Notes for Agent\n\n{text}\n"), root) if record.kind != "heading"] == found


@pytest.mark.parametrize(("text", "found"), [
    ("~~~\nKeep one.\n~~~\n\nKeep two.", ["Keep two."]), ("- Run\n  ~~~text\n  Keep one.\n  ~~~\n\nKeep two.", ["Run", "Keep two."]), ("~~~~\n~~~\nKeep one.\n~~~~\n\nKeep two.", ["Keep two."]),
    ("> [!note] Rows\n> ~~~\n> Keep one.\n> ~~~\n\nKeep two.", ["Keep two."]),
    ("~~~\n```\n~~~\n\nKeep one.\n\n```\nKeep two.\n```\n\nKeep three.", ["Keep one.", "Keep three."]), ("```\n~~~\n```\n\nKeep one.\n\n~~~\n```\n~~~\n\nKeep two.", ["Keep one.", "Keep two."]),
    ("~~Keep~~ one.\n\nKeep two.", ["~~Keep~~ one.", "Keep two."]), ("Type `~~~` here.\n\nKeep two.", ["Type `~~~` here.", "Keep two."])])
def test_a_fence_with_tildes_is_code_like_any_other(root, text, found):
    assert [record.text for record in texts(filed(f"## Notes for Agent\n\n{text}\n"), root) if record.kind != "heading"] == found


def test_the_code_and_the_callouts_come_on_demand(root):
    files = filed("## Notes for Agent\n\nKeep.\n\n> [!note] Rows\n> Keep one.\n\n```\n  Keep two.\n```\n\n<!-- from: a -->\n> Built.\n<!-- /from: a -->\n")
    assert [(record.kind, record.text, record.line) for record in texts(files, root, code=True) if record.kind in ("callout", "code")] == [
        ("callout", "[!note] Rows", 9), ("callout", "Keep one.", 10), ("code", "  Keep two.", 13)]
    plan = pc.Plan(files, root)
    assert len(plan.texts_with_code) == len(plan.texts) + 3 and plan.texts is plan.texts


def test_a_filled_place_of_the_template_gives_its_words_only(root):
    line = "| Callers | S2 | Several rows in `a.py` | - | {on list?} |"
    several = "**Ledger treatment of the `verified-absent` class:** One row for each. State the choice"
    found = texts(filed(f"### Change-Surface Census\n\n{line}\n- S1: `Grep pattern='rows' path='tools/a.py' output_mode='content'`\n**Measured:** 2030-01-02 by a script\n"), root)
    assert not [record for record in found if "Callers" in record.text or "Measured" in record.text]
    plan = {**tree([{}]), "Sprint-01-Ledger/QZX-S01-Sprint-Plan.md": f"# S\n\n## Rows\n\n{several}\nhere \u2014 a sweep reads this line to know how many rows to expect.\n"}
    assert [(record.kind, record.text, record.line) for record in texts(plan, root) if record.kind != "heading"] == [("fill", "One row for each", 5)]


def test_the_text_below_a_step_is_authored_and_the_generated_lines_are_not(root):
    steps = "<!-- from: steps -->\n1. Write the rows.\n   - **Performs:** D1: Built.\n\n   Sort them first.\n\n   ```\n   Built.\n   ```\n\n2. Count.\n<!-- /from: steps -->\n"
    found = [record for record in texts(filed(f"## Execution Steps\n\n{steps}", {"steps": [{"text": "Write the rows."}, {"text": "Count."}]}), root) if record.file == TASK and record.kind != "heading"]
    assert [(record.text, record.line, record.field) for record in found] == [("Sort them first.", 11, "S01-01-01 Execution Steps")]
    assert found[0].row["text"] == "Write the rows."


def test_a_line_that_waits_for_its_body_is_no_text(root):
    files = {**tree([{}]), "QZX-Master-Plan.md": "# X\n\n## References\n\n- [](path) - <!-- FILL: {What it provides} -->\n- [Rows](docs/rows.md) - The rows.\n"}
    assert [record.line for record in texts(files, root) if record.kind == "item"] == [6]


def test_a_recovery_file_an_output_and_a_session_of_version_1_are_not_read(root):
    text = "# X\n\n## Notes for Agent\n\nKeep it.\n"
    files = {**tree([{}]), f"{FOLDER}/QZX-S01-01-Recovery.md": text, f"{FOLDER}/Outputs/QZX-S01-01-01-Sonnet-Report.md": text, f"{FOLDER}/Notes.md": text}
    assert said(files, root) == []
    data = json.loads(files[COPY])
    data["session"]["spec_version"] = data["plan"].pop("spec_version")
    mixed = {**files, COPY: json.dumps(data), "QZX-Master-Plan.md": text, "Sprint-01-Ledger/QZX-S01-Sprint-Plan.md": text,
             "Sprint-01-Ledger/Session-02-Old/QZX-S01-02-01-Sonnet-Old.md": text, TASK: text}
    assert [record.file for record in texts(mixed, root) if record.kind == "line"] == [TASK]
    whole = {**files, "QZX-Master-Plan.md": text, "Sprint-01-Ledger/QZX-S01-Sprint-Plan.md": text}
    assert [record.field for record in texts(whole, root) if record.kind == "line"] == ["MASTER Notes for Agent", "S01 Notes for Agent"]


@pytest.mark.parametrize("task", [{"steps": "x"}, {"steps": [{"text": 4}, 7, None]}, {"number": "1", "steps": [{"text": "Go."}]}, {"title": ["a"], "criteria": {"text": "Go."}}])
def test_a_wrong_type_ends_in_no_traceback(root, task):
    texts(filed("## Execution Steps\n\n<!-- from: steps -->\n1. Go.\n\n   More.\n9. Go.\n   x\n<!-- /from: steps -->\n", task), root)


def test_the_built_sample_gives_what_its_author_wrote(tmp_path):
    from test_typed_surfaces import _build
    built = _build(tmp_path)
    found = texts(built / "planwise" / "Plans" / "OrchardLedger", built)
    assert "Write the parser and its notes." in [record.text for record in found]
    odd = [record for record in found if record.kind in ("line", "item", "row") and "Body for" not in record.text]
    assert odd == []
    for record in found:
        if record.kind != "heading" and record.file.endswith(".md"):
            assert record.text[:20] in (built / record.file).read_text(encoding="utf-8").split("\n")[record.line - 1]


# ---- a file that is no plan file

def test_a_design_file_gives_its_text_with_its_headings():
    text = "---\ntitle: Several rows\n---\n\nFirst.\n\n## Rows\r\n\r\nKeep the order.\r\n\r\n<!-- from: x -->\nMore."
    found = pt.texts_of("docs/design.md", text, session="S01-01", doc="design")
    assert [(record.text, record.line, record.field, record.kind) for record in found] == [
        ("First.", 5, "design", "line"), ("Rows", 7, "design Rows", "heading"), ("Keep the order.", 9, "design Rows", "line"), ("More.", 12, "design Rows", "line")]
    assert {(record.file, record.session) for record in found} == {("docs/design.md", "S01-01")} and pt.texts_of("a.md", "") == []


# ---- the helpers

@pytest.mark.parametrize(("text", "parts"), [
    ("Go. Stop.", 2), ("Read `a. B`. Go.", 2), ("Use a tool, e.g. Ruff. Go.", 2), ("Take 1.5 rows. Go!", 2), ("See No. 4. Go.", 2), ("See the file a.md now.", 1),
    ("He said \"Go.\" Then stop.", 2), ("One. two", 1), ("Go.\n`x` runs.", 2), ("1. Write", 2), ("", 0), ("No stop", 1), ("Gehe. \u00c4ndere es.", 2), ("Go. {fact:a} counts.", 2)])
def test_a_sentence_ends_at_a_full_stop_in_front_of_a_new_one(text, parts):
    found = pt.sentences(text)
    assert len(found) == parts and all(text[at:at + len(part)] == part for at, part in found)


def test_marks_and_quotes_are_blanked_in_place():
    text = "Take `near` or \"near\" or 'near' and don't stop, it's near."
    assert "near" in pt.unmarked(text)[8:] and len(pt.unquoted(text)) == len(text) and pt.unquoted(text).count("near") == 1
    assert pt.words("as needed", "near").findall("As  needed: nearby, near-miss, linear, Near") == ["As  needed", "Near"]


# ---- the plan as a folder

def test_a_tree_in_memory_stands_on_the_disk_once_and_each_path_comes_back(root):
    files = {**tree([{}]), "../out.md": "x", f"{FOLDER}/My n\u00f6te.md": "a\n"}
    plan = pc.Plan(files, root)
    folder = plan.disk.folder
    assert plan.disk.folder == folder and (folder / FOLDER / "My n\u00f6te.md").read_bytes() == b"a\n" and not (folder.parent / "out.md").exists()
    for path in (str(folder / TASK), TASK, f"./{TASK}"):
        assert plan.disk.name(path) == TASK == plan.disk.shown(path)
    assert plan.disk.name(root / "docs" / "a.md") is None and plan.disk.shown("/else/a.md") == "/else/a.md"
    from lint_gate_checks_verify import _lint_project_root
    assert _lint_project_root(folder) == root.resolve()
    plan.disk.close()
    assert not folder.exists()


def test_a_plan_in_a_folder_stays_where_it_is(root):
    folder = write(root / "plans" / "Ledger", tree([{}]))
    plan = pc.Plan(folder, root)
    assert plan.disk.folder == folder and plan.disk.shown(folder / TASK) == f"plans/Ledger/{TASK}" == plan.disk.shown(TASK)
    plan.disk.close()
    assert folder.is_dir()


def test_the_folder_goes_also_when_a_check_raises(root, monkeypatch):
    seen = []

    def broken(plan):
        seen.append(plan.disk.folder)
        assert seen[-1].is_dir()
        raise KeyError("rows")
    entries = tuple(test_plan_checks.entry(name, broken) for name in ("one", "two"))
    monkeypatch.setattr(pc, "CHECKS", entries)
    assert len(run(tree([{}]), root)) == 2
    assert seen[0] == seen[1] and not seen[0].exists()


def test_the_texts_are_read_once_for_all_checks(root, monkeypatch):
    calls = []
    monkeypatch.setattr(pc, "authored_texts", lambda *args, **more: calls.append(more) or [])
    monkeypatch.setattr(pc, "CHECKS", tuple(test_plan_checks.entry(name, lambda plan: plan.texts) for name in ("one", "two")))
    run(tree([{}]), root)
    assert calls == [{}]


def test_the_example_of_the_docstring_runs(root, monkeypatch):
    import re
    import textwrap
    code = textwrap.dedent(pt.__doc__.split("tuple `CHECKS` of the script:\n")[1].split("What it cannot see")[0])
    space = {**vars(pt), "TODO": re.compile("TODO"), "SEVERITY_WARNING": "WARNING"}
    exec(code, space)  # noqa: S102 -- the text of the own docstring
    monkeypatch.setattr(pc, "CHECKS", space["CHECKS"])
    entry = space["CHECKS"][0]
    assert [row["command"] for row in run(entry["bad"]["tree"], root)] == ["TODO: write the rows."] and run(entry["good"]["tree"], root) == []


def test_a_meta_plan_gives_the_doc_ids_of_its_files(root):
    text = "# X\n\n## Notes for Agent\n\nKeep it.\n"
    files = {name.replace("QZX-S", "QZX-META-S"): held for name, held in filed(text).items()}
    files["QZX-META-Master-Plan.md"] = text
    assert [record.field for record in texts(files, root) if record.kind == "line"] == ["MASTER Notes for Agent", "S01-01-01 Notes for Agent"]
