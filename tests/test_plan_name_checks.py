"""Tests for scripts/plan_name_checks.py: an id, a name or a placeholder that nothing defines."""

import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import plan_checks as pc
import plan_name_checks as nc
import plan_texts as pt
import test_plan_checks
from simulated_error import simulated_errors
from test_plan_checks import one, run, tree
from test_plan_wording_checks import with_plan

root = test_plan_checks.root  # the fixture
FOLDER = "Sprint-01-Ledger/Session-01-Rows"
TASK = f"{FOLDER}/QZX-S01-01-01-Sonnet-Task1.md"
NAMES = ("id-defined", "unknown-name", "open-token")


def step(text, items=(), **more):
    return with_plan(tree([{"steps": [{"text": text}], **more}]), items=list(items))


def note(text, **more):
    return {**tree([more]), TASK: f"# Task\n\n## Notes for Agent\n\n{text}\n"}


def item(name, statement="Each row has a key."):
    return {"id": name, "kind": "rule", "statement": statement}


def reported(files, root, name):
    return [row["message"] for row in run(files, root, name, at="lint")]


def test_the_entries_are_in_the_list_with_their_moments():
    assert tuple(row["id"] for row in nc.CHECKS) == NAMES and set(NAMES) < {row["id"] for row in pc.CHECKS}
    for row in nc.CHECKS:
        assert (row["versions"], row["moments"], row["severity"]) == ((2,), ("lint", "build", "review"), "WARNING")


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("moment", ["lint", "build", "review", "dispatch", "close"])
def test_each_entry_reports_its_faulty_sample_and_passes_its_good_one(root, name, moment):
    held = next(row for row in nc.CHECKS if row["id"] == name)
    assert len(run(held["bad"]["tree"], root, name, at=moment)) == (moment in held["moments"])
    assert run(held["good"]["tree"], root, name, at=moment) == []


def test_a_session_of_version_1_gives_no_hit(root):
    old = {**tree([{}], version=1), "QZX-Master-Plan.md": "# Plan\n\n| ID | Rule |\n|---|---|\n| G7 | x |\n", TASK: "# Task\n\n## Notes for Agent\n\nApply rule G7 with `load_rows` and Step 8c.\n"}
    assert [row for row in run(old, root) if row["check"] in NAMES] == []


# ---- id-defined

@pytest.mark.parametrize("text", ["Apply rule G7.", "Sort the rows (G7).", "G7 holds here too.", "Do not break G7.", "Apply rule `G7`."])
def test_an_id_that_nothing_defines_is_reported(root, text):
    row = one(run(step(text), root, "id-defined"), "WARNING", "defines G7", "`reads`")
    assert (row["command"], row["field"], row["session"]) == (text, "task[0].steps[0].text", "S01-01")
    assert reported(step(text, [item("G7")]), root, "id-defined") == []


@pytest.mark.parametrize("text", [
    "Write an H2 heading.", "Copy it to S3.", "Read cell B7.", "Sort by P1 priority.", "Search for `G7`.", "The heading reads \"G7\".", "Read docs/G7.md.", "Keep G7-old.", "Fix ruff E501.", "Read the ASD100 page.", "Compare the MD5 sums.",
    "G7: each row has a key."])
def test_a_text_that_only_looks_like_an_id_passes(root, text):
    assert reported(step(text), root, "id-defined") == []


def test_each_place_that_can_define_an_id_counts(root):
    text = "Apply G7."
    assert reported(step(text, [item("S01-01.G7")]), root, "id-defined") == [] != reported(step(text, [item("S01-02.G7")]), root, "id-defined")
    assert reported(step(text, criteria=[{"id": "G7", "text": "x", "checks": []}]), root, "id-defined") == []
    assert reported(step(text, claims=[{"id": "G7", "kind": "count", "statement": "x"}]), root, "id-defined") == []
    assert reported(step(text, outputs=[{"path": "docs/a.md", "action": "create", "holds": [{"name": "Rule G7", "kind": "section"}]}]), root, "id-defined") == []
    assert reported({**step(text), TASK: "# Task\n\n## Notes for Agent\n\n| ID | Rule |\n|---|---|\n| G7 | Each row has a key. |\n"}, root, "id-defined") == []
    gated = step(text)
    name = f"{FOLDER}/QZX-S01-01-Fields.json"
    gated[name] = gated[name].replace('"mode": ', '"gates": [{"id": "G7", "kind": "decide"}],\n  "mode": ')
    assert reported(gated, root, "id-defined") == []


def test_a_file_of_the_reads_defines_an_id_and_an_unlisted_one_does_not(root):
    def reads(path):
        return tree([{"steps": [{"text": "Apply G7.", "reads": [{"path": path, "for": "The rules"}]}]}])
    (root / "docs" / "rules.md").write_bytes(b"# Rules\r\n\r\n### G7 Keys\r\n\r\nEach row has a key.\r\n")
    assert reported(reads("./docs/rules.md"), root, "id-defined") == [] == reported(reads("docs\\rules.md"), root, "id-defined")
    for path in ("docs/", "docs/absent.md"):
        assert len(reported(reads(path), root, "id-defined")) == 1


def test_an_id_with_two_definitions_is_reported(root):
    files = step("Prove C1.", [item("C1")], criteria=[{"id": "C1", "text": "x", "checks": []}])
    assert "C1 names an item and a criterion" in reported(files, root, "id-defined")[0]
    # The criterion of another task is none that this text can mean.
    files = with_plan(tree([{"steps": [{"text": "Prove C1."}]}, {"criteria": [{"id": "C1", "text": "x", "checks": []}]}]), items=[item("C1")])
    assert reported(files, root, "id-defined") == []


def test_an_id_that_only_the_master_plan_defines_is_reported_once(root):
    task = "# Task: Task1\n\n**Task ID:** QZX-S01-01-01\n\n## Execution Steps\n\n1. Apply G7.\n\n## Notes for Agent\n\nKeep G7.\n"
    files = {**step("Apply G7."), "QZX-Master-Plan.md": "# Plan\n\n## Rules\n\n| ID | Rule |\n|---|---|\n| G7 | Each row has a key. |\n", TASK: task}
    row = one(run(files, root, "id-defined"), "WARNING", "G7", "does not read")
    assert (row["file"], row["line"], row["session"], row["field"], row["command"]) == (TASK, 7, "S01-01", "S01-01-01", "1. Apply G7.")
    assert reported({**files, TASK: task.replace("Keep G7", "G7: each row has a key")}, root, "id-defined") == []



def test_a_step_label_of_a_handler_is_reported_without_its_file(root):
    label = min(nc._handler_steps())
    assert "is the label of a step in the plugin file" in reported(step(f"Repeat Step {label}."), root, "id-defined")[0]
    for text in (f"Repeat Step {label} of `handlers/plan.md`.", "Repeat Step 2.", f"Search for `Step {label}`.", "Repeat Step 99z."):
        assert reported(step(text), root, "id-defined") == []


def test_a_rule_number_and_a_helper_need_a_definition(root):
    assert "'rule 12'" in reported(step("Apply rule 12."), root, "id-defined")[0]
    assert "helper load_rows" in reported(step("Use the helper load_rows()."), root, "id-defined")[0]
    assert reported(step("Use the helper load_rows().", changes=[{"kind": "add", "new": "load_rows(path)"}]), root, "id-defined") == []
    for text in ("Apply rule 12 of `docs/rules.md`.", "Apply rule 12 of the guide.", "Rule 12: keep the keys.", "Use a helper for the rows."):
        assert reported(step(text), root, "id-defined") == [], text


def test_a_label_that_differs_from_the_title_of_its_id_is_reported(root):
    def cites(text):
        return tree([{"title": "Read the ledger rows"}, {"title": "Sort the index", "steps": [{"text": text}]}])
    for text in ("Wait for QZX-S01-01-01 (Read the ledger keys).", "Wait for S01-01-01 (Sort the index).", "Wait for S01-01-01 \"Count rows\"."):
        assert "has the title 'Read the ledger rows'" in reported(cites(text), root, "id-defined")[0], text
    for text in ("Wait for S01-01-01 (Read the ledger rows).", "Wait for S01-01-01 (Sonnet).", "Wait for S01-01-01 (it reads the ledger).", "Wait for S01-01-01 (ledger rows).", "Wait for S01-09-01 (Sort the index)."):
        assert reported(cites(text), root, "id-defined") == [], text


def test_the_reader_of_ids_takes_a_design_file(root):
    texts = pt.texts_of("docs/design.md", "# Design\r\n\r\n## Rows\r\n\r\nApply G7 and G8.\r\n\r\n## G8 Keys\r\n\r\nEach row has a key.\r\n")
    (record, message), = nc.undefined_ids(texts, {})
    assert (record.file, record.line) == ("docs/design.md", 5) and "defines G7." in message
    assert nc.undefined_ids(texts, {}, more=["G7"]) == [] == nc.undefined_ids(texts, {"items": [item("S01-02.G7")]}) == nc.undefined_ids([], {})


# ---- unknown-name

def test_a_name_that_differs_from_a_known_one_names_the_known_one_first(root):
    changes = [{"kind": "add", "new": "load_ledger_rows", "home": ["src/a.py"]}]
    for text, near in (("Call `load_ledger_row`.", "load_ledger_rows"), ("Call `Load_Ledger_Rows()`.", "load_ledger_rows")):
        assert reported(step(text, changes=changes), root, "unknown-name")[0].startswith(f"{near} is the known name")
    files = tree([{"changes": changes, "steps": [{"text": "Call `write_page_index`."}, {"text": "Call `load_ledger_row`."}]}])
    assert ["known name" in message for message in reported(files, root, "unknown-name")] == [True, False]


@pytest.mark.parametrize("git", [False, True])
def test_a_file_of_the_repository_defines_a_name_and_a_plan_does_not(root, git):
    if git:
        subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("def sort_rows():\n    pass\n", encoding="utf-8")
    (root / "planwise" / "Plans" / "Old").mkdir(parents=True)
    (root / "planwise" / "config.yaml").write_text("project:\n  name: Orchard\n  planwise_root: planwise\n  plans_dir: Plans\n", encoding="utf-8")
    (root / "planwise" / "Plans" / "Old" / "a.md").write_text("drop_rows\n", encoding="utf-8")
    assert reported(step("Call `sort_rows`, then `Table.sort_rows()`."), root, "unknown-name") == []
    assert "holds drop_rows" in reported(step("Call `drop_rows`."), root, "unknown-name")[0]
    assert reported(step("Call `Sort_Rows`."), root, "unknown-name")[0].startswith("sort_rows is the known name")


@pytest.mark.parametrize("text", [
    "Open `docs/some_rows.md`.", "Open `some_rows.md`.", "Run `ruff check`.", "Write `state`.", "Call `os.path.join`.", "Call `print()`.", "Set `--dry_run`.", "Call some_rows.", "Read `{fact:some_rows}`.", "Keep `__init__`."])
def test_a_span_that_is_no_name_of_the_plan_passes(root, text):
    assert reported(step(text), root, "unknown-name") == []


def _ran(root, files):
    done, notes = {}, []
    found = [row for row in run(files, root, at="lint", ran=done, notes=notes) if row["check"] == "unknown-name"]
    return "unknown-name" in done, [note for note in notes if note.startswith("unknown-name")], found


def test_a_name_that_nobody_could_search_for_leaves_the_check_incomplete(root, monkeypatch):
    files, plain = step("Call `drop_rows`."), step("Sort the rows.")
    done, notes, found = _ran(root, files)
    assert done and not notes and len(found) == 1
    (root / ".git").write_text("gitdir: nowhere\n", encoding="utf-8")
    done, notes, found = _ran(root, files)
    assert not done and "git" in notes[0] and found == []
    assert _ran(root, plain)[0], "nothing to search for"
    with simulated_errors() as sim:
        monkeypatch.setattr(nc.subprocess, "run", sim.side_effect(FileNotFoundError("git")))
        done, notes, found = _ran(root, files)
    assert not done and "git cannot search the files" in notes[0] and found == []


def test_a_config_template_that_cannot_be_read_leaves_the_check_incomplete(root, monkeypatch):
    monkeypatch.setattr(nc, "_config_keys", lambda: frozenset())
    done, notes, _found = _ran(root, step("Sort the rows."))
    assert not done and "config.yaml.template" in notes[0]


def test_a_config_key_as_a_value_names_the_brace_form(root):
    for text in ("Pass plugin_root to the script.", "Pass `plugin_root` to the script.", "Run `python plugin_root/scripts/a.py`.", "Run `python a.py --root plugin_root`."):
        assert "Write {plugin_root}" in reported(step(text), root, "unknown-name")[0], text
    assert "grep 'backlog_dir:'" in reported(step("Give backlog_dir to the script."), root, "unknown-name")[0]
    for text in ("Pass {plugin_root} to the script.", "Read the key `plugin_root`.", "The config names plugin_root.", "Pass the value of the key plugin_root to the script.", "Run `grep plugin_root: a.yaml`."):
        assert reported(step(text), root, "unknown-name") == [], text


# ---- open-token

@pytest.mark.parametrize(("text", "found"), [
    ("wc -l docs/<name>.md", ["<name>"]), ("wc -l docs/{name}.md", ["{name}"]), ("cat Sprint-NN/a.md", ["NN"]), ("cat a-NNN.md", ["NNN"]), ("cat SXX-YY.md", ["SXX-YY"]), ("cat '<plan folder>/a.md'", ["<plan folder>"]),
    ("sort <in >out", []), ("wc -l {fact:rows}", []), ("run {census:rows} {plugin_root} {base}", []), ("echo {{name}}", []), ("echo ${HOME}", []), ("grep -c '<name>' a.md", []), ("grep -c 'NNN' a.md", []), ("mktemp /tmp/a.XXXX", []),
    ("cat ANNEX.md MAXX.md", []), ("wc -l {lines:a.md}", []), ("cat <<EOF", []), ("python -c 'import re; re.match(\"(?P<name>a)\", x)'", []), ("", [])])
def test_the_placeholders_of_a_command(text, found):
    assert nc.open_tokens(text, True) == found


def test_a_command_a_path_and_a_part_are_read(root):
    files = tree([{"outputs": [{"path": "docs/<name>.md", "action": "create", "holds": [{"name": "Rows of XX", "kind": "section"}]}],
                   "steps": [{"text": "Read <name>.", "runs": [{"command": "wc -l docs/NNN.md"}], "reads": [{"path": "docs/a.md", "part": "{part}", "for": "x"}]}]}], facts=[{"id": "part", "kind": "name", "value": "Rows"}])
    rows = run(files, root, "open-token")
    assert {row["field"] for row in rows} == {"task[0].steps[0].runs[0].command", "task[0].outputs[0].path", "task[0].outputs[0].holds[0].name", "task[0].steps[0].reads[0].part"}
    assert "Write {fact:part}" in next(row["message"] for row in rows if row["field"].endswith("part"))
    for row in rows:
        assert row["command"] in files[row["file"]].split("\n")[row["line"] - 1] and row["session"] == "S01-01"


# ---- odd input

@pytest.mark.parametrize("task", [
    {"steps": "G7"}, {"steps": [3, {"text": "Apply G7 with `load_rows`.", "reads": [{"path": 4}, {"path": "a\0b"}, 5], "runs": [{"command": 4}]}], "criteria": 5, "claims": [3, {"id": 4}]},
    {"outputs": [{"path": 5, "holds": [{"name": 3}, 4]}], "untouched": [{"path": None}], "title": 4, "steps": [{"text": "Wait for S01-01-01 (Rows)."}]}])
def test_a_wrong_type_and_an_empty_file_end_in_no_crash(root, task):
    for text in ("", "| G7 | `load_rows` |\n- G7 a\n| x |\n"):
        for items in ([], [{"id": 5}, {"statement": "x"}, 4]):
            found = run(with_plan({**tree([task]), TASK: text}, items=items), root, at="lint")
            assert not [row for row in found if "crashed" in row["message"] and row["check"] in NAMES], found


def test_the_correct_sample_plan_gives_no_finding(tmp_path):
    from test_typed_surfaces import _build
    built = _build(tmp_path)
    found = [row for row in run(built / "planwise" / "Plans" / "OrchardLedger", built, at="lint") if row["check"] in NAMES]
    assert found == []


def shut(monkeypatch, sim, *names):
    """Each reading of a file with one of these names fails, though the file exists."""
    real = Path.read_bytes

    def read(path):
        if path.name in names:
            raise sim.error(PermissionError(13, "denied"))
        return real(path)
    monkeypatch.setattr(Path, "read_bytes", read)


def outcome(files, root, name):
    """(the check did its whole work, its notes, its messages)."""
    done, notes = {}, []
    found = [row["message"] for row in run(files, root, name, at="lint", ran=done, notes=notes)]
    return name in done, [note for note in notes if note.startswith(name)], found


# ---- the files of a task

def reading(text, path="build/gen.py", **more):
    return tree([{"steps": [{"text": text, "reads": [{"path": path, "for": "The loader"}]}], **more}])


@pytest.fixture
def ignored(root):
    """A project whose git ignores the folder of a file that the task reads."""
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / ".gitignore").write_text("build/\n", encoding="utf-8")
    (root / "build").mkdir()
    (root / "build" / "gen.py").write_text("class Table:\n    def sort(self):\n        pass\n\n\ndef load_ledger_rows():\n    pass\n\n\ndef a_b():\n    pass\n", encoding="utf-8")
    return root


@pytest.mark.parametrize("text", ["Call `load_ledger_rows`.", "Call `Table.sort()` first.", "Call `a_b()`.", "Read `gen.load_ledger_rows()`."])
def test_a_name_in_an_ignored_file_of_the_task_is_known(ignored, text):
    assert reported(reading(text), ignored, "unknown-name") == []
    assert reported(step(text, outputs=[{"path": "build/gen.py", "action": "edit"}]), ignored, "unknown-name") == []


@pytest.mark.parametrize(("text", "part"), [("Call `load_ledger_row`.", "load_ledger_rows is the known name"), ("Call `Load_Ledger_Rows`.", "load_ledger_rows is the known name"), ("Call `drop_rows`.", "holds drop_rows")])
def test_a_name_that_no_file_of_the_task_holds_is_still_reported(ignored, text, part):
    assert part in reported(reading(text), ignored, "unknown-name")[0]
    assert "holds load_ledger_rows" in reported(step("Call `load_ledger_rows`."), ignored, "unknown-name")[0]


def test_the_own_files_of_the_plan_define_no_name(root):
    folder = root / "planwise" / "Plans" / "Ledger"
    path = f"planwise/Plans/Ledger/{FOLDER}/QZX-S01-01-Orchestration.md"
    for name, text in reading("Call `drop_rows`.", path).items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(f"{text}\n" if name.endswith(".json") else f"{text}\n`drop_rows`\n", encoding="utf-8")
    assert "holds drop_rows" in reported(folder, root, "unknown-name")[0]


def test_a_path_with_the_sign_of_the_home_folder_is_read(root, tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    (tmp_path / "home" / "src").mkdir(parents=True)
    (tmp_path / "home" / "src" / "a.py").write_text("G7: x\n\n\ndef drop_rows():\n    pass\n", encoding="utf-8")
    assert reported(reading("Call `drop_rows`.", "~/src/a.py"), root, "unknown-name") == []
    assert reported(reading("Apply rule G7.", "~/src/a.py"), root, "id-defined") == []
    (root / "planwise").mkdir()
    for name in ("~/src", "~nobody-here/src"):
        (root / "planwise" / "config.yaml").write_text(f"project:\n  name: Orchard\nrepos:\n  - path: {name}\n", encoding="utf-8")
        assert [("crash" in row, "drop_rows" in row) for row in reported(step("Call `drop_rows`."), root, "unknown-name")] == ([] if name == "~/src" else [(False, True)])


def test_a_file_of_the_task_that_cannot_be_read_leaves_the_check_incomplete(ignored, monkeypatch):
    assert outcome(reading("Call `drop_rows`."), ignored, "unknown-name")[0] and outcome(reading("Call `drop_rows`.", "build/lost.py"), ignored, "unknown-name")[0]
    with simulated_errors() as sim:
        shut(monkeypatch, sim, "gen.py")
        for name, text in (("unknown-name", "Call `drop_rows`."), ("id-defined", "Apply rule G7.")):
            done, notes, _found = outcome(reading(text), ignored, name)
            assert not done and "build/gen.py" in notes[0] and "PermissionError" in notes[0]
